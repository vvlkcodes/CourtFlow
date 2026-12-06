from datetime import datetime, timedelta, timezone
from io import BytesIO

import app as cf
from tests.test_security import headers, isolated_database  # noqa: F401


def _future_day(days=10):
    return (datetime.now(timezone.utc).date() + timedelta(days=days)).isoformat()


def _create_user(name, email, role, status='Active'):
    return cf.run(
        'INSERT INTO users(name,email,password,role,phone,status,created_at) VALUES(?,?,?,?,?,?,?)',
        (name, email, cf.generate_password_hash('StrongPassphrase22'), role, '+10000000999', status, cf.now()),
    )


def test_full_case_lifecycle_and_hearing_cleanup(isolated_database):
    client = cf.app.test_client()
    admin_auth = headers(isolated_database['admin_id'])
    judge_auth = headers(isolated_database['judge_id'])
    lawyer_id = _create_user('Lifecycle Lawyer', 'lifecycle-lawyer@test.local', 'LAWYER')
    client_id = _create_user('Lifecycle Client', 'lifecycle-client@test.local', 'CLIENT')
    lawyer_auth = headers(lawyer_id)
    client_auth = headers(client_id)

    # 1. Client submits private filing with additional parties
    submitted = client.post(
        '/api/cases',
        headers=client_auth,
        json={
            'title': 'Contract Breach Dispute',
            'category': 'Civil',
            'plaintiff': 'Alice Corp',
            'defendant': 'Beta LLC',
            'parties': [{'name': 'Co-Plaintiff Inc', 'role': 'Representative', 'represented_by': 'Lifecycle Lawyer'}],
            'description': 'Breach of commercial supply contract.',
        },
    )
    assert submitted.status_code == 201
    cid = submitted.json['id']

    # Admin also rejects a separate frivolous filing
    rejected_filing = client.post(
        '/api/cases',
        headers=client_auth,
        json={'title': 'Incomplete Filing', 'category': 'Civil', 'plaintiff': 'X', 'defendant': 'Y'},
    )
    assert rejected_filing.status_code == 201
    filings = client.get('/api/filings', headers=admin_auth).json['filings']
    f_reject = next(f for f in filings if f['case_id'] == rejected_filing.json['id'])
    assert client.patch(f"/api/filings/{f_reject['id']}", headers=admin_auth, json={'status': 'Rejected', 'review_note': 'Missing details'}).status_code == 200

    # 2. Admin accepts first filing with court, courtroom, judge, lawyer
    f_accept = next(f for f in filings if f['case_id'] == cid)
    accepted = client.patch(
        f"/api/filings/{f_accept['id']}",
        headers=admin_auth,
        json={
            'status': 'Accepted',
            'court_id': isolated_database['court_id'],
            'courtroom_id': isolated_database['room_id'],
            'judge_id': isolated_database['judge_id'],
            'lawyer_id': lawyer_id,
        },
    )
    assert accepted.status_code == 200
    assert cf.one('SELECT status FROM cases WHERE id=?', (cid,))['status'] == 'Registered'

    # 3. Schedule two hearings & verify conflict detection
    day1 = _future_day(5)
    day2 = _future_day(12)
    h1 = client.post('/api/hearings', headers=admin_auth, json={'case_id': cid, 'hearing_date': day1, 'hearing_time': '10:00', 'hearing_type': 'Preliminary'})
    assert h1.status_code == 201
    conflict = client.post('/api/hearings', headers=admin_auth, json={'case_id': isolated_database['case_id'], 'hearing_date': day1, 'hearing_time': '10:00'})
    assert conflict.status_code == 409

    # 4. Adjourn first hearing to day2, then schedule another hearing on day3
    adj = client.patch(f"/api/hearings/{h1.json['id']}/adjourn", headers=judge_auth, json={'new_date': day2, 'new_time': '11:00', 'reason': 'Witness unavailable'})
    assert adj.status_code == 201
    h2_id = adj.json['id']
    assert cf.one('SELECT status FROM hearings WHERE id=?', (h1.json['id'],))['status'] == 'Adjourned'

    day3 = _future_day(19)
    h3 = client.post('/api/hearings', headers=judge_auth, json={'case_id': cid, 'hearing_date': day3, 'hearing_time': '14:30', 'hearing_type': 'Arguments'})
    assert h3.status_code == 201

    # 5. Record proceedings on adjourned replacement hearing (advances Registered -> Under Hearing)
    proc = client.post(
        f'/api/hearings/{h2_id}/proceedings',
        headers=judge_auth,
        json={'proceedings': 'Heard preliminary submissions.', 'decision_action': 'Listed for arguments', 'next_hearing': ''},
    )
    assert proc.status_code == 200
    assert cf.one('SELECT status FROM cases WHERE id=?', (cid,))['status'] == 'Under Hearing'

    # 6. Publish court order & final judgment -> disposes case & cancels remaining scheduled hearing h3
    order = client.post('/api/orders', headers=judge_auth, json={'case_id': cid, 'title': 'Interim Order', 'content': 'Preserve records.', 'publish': True})
    assert order.status_code == 200
    judgment = client.post('/api/judgments', headers=judge_auth, json={'case_id': cid, 'title': 'Final Decree', 'content': 'Judgment for plaintiff.', 'publish': True})
    assert judgment.status_code == 200

    case_after = cf.one('SELECT status, next_hearing, disposal_date FROM cases WHERE id=?', (cid,))
    assert case_after['status'] == 'Disposed'
    assert case_after['next_hearing'] is None
    assert case_after['disposal_date'] is not None
    assert cf.one('SELECT status FROM hearings WHERE id=?', (h3.json['id'],))['status'] == 'Cancelled'
    assert cf.all('SELECT * FROM hearing_reservations WHERE hearing_id=?', (h3.json['id'],)) == []

    # Freed slot on day3 can now be booked for another case
    rebook = client.post('/api/hearings', headers=admin_auth, json={'case_id': isolated_database['case_id'], 'hearing_date': day3, 'hearing_time': '14:30'})
    assert rebook.status_code == 201


def test_close_case_cancels_scheduled_hearings_and_frees_reservations(isolated_database):
    client = cf.app.test_client()
    admin_auth = headers(isolated_database['admin_id'])
    case = isolated_database['case_id']
    day = _future_day(8)
    h = client.post('/api/hearings', headers=admin_auth, json={'case_id': case, 'hearing_date': day, 'hearing_time': '09:30'})
    assert h.status_code == 201
    assert len(cf.all('SELECT * FROM hearing_reservations WHERE hearing_id=?', (h.json['id'],))) == 2

    closed = client.post(f'/api/cases/{case}/close', headers=admin_auth, json={'status': 'Settled', 'remarks': 'Mutual settlement reached'})
    assert closed.status_code == 200
    assert cf.one('SELECT status FROM hearings WHERE id=?', (h.json['id'],))['status'] == 'Cancelled'
    assert cf.one('SELECT next_hearing FROM cases WHERE id=?', (case,))['next_hearing'] is None
    assert cf.all('SELECT * FROM hearing_reservations WHERE hearing_id=?', (h.json['id'],)) == []


def test_lawyer_requests_on_sqlite_with_and_without_case_id(isolated_database):
    client = cf.app.test_client()
    client_id = _create_user('Req Client', 'req-client@test.local', 'CLIENT')
    lawyer_id = _create_user('Req Lawyer', 'req-lawyer@test.local', 'LAWYER')
    lawyer2_id = _create_user('Req Lawyer 2', 'req-lawyer2@test.local', 'LAWYER')
    cf.run('INSERT OR IGNORE INTO case_clients(case_id,client_id) VALUES(?,?)', (isolated_database['case_id'], client_id))

    # Without case_id (tests NULL <=> ? SQLite compatibility)
    r_general = client.post('/api/lawyer-requests', headers=headers(client_id), json={'lawyer_id': lawyer_id, 'message': 'General inquiry'})
    assert r_general.status_code == 201
    dup_general = client.post('/api/lawyer-requests', headers=headers(client_id), json={'lawyer_id': lawyer_id, 'message': 'Duplicate'})
    assert dup_general.status_code == 409

    # With case_id
    r_case = client.post('/api/lawyer-requests', headers=headers(client_id), json={'lawyer_id': lawyer_id, 'case_id': isolated_database['case_id'], 'message': 'Case help'})
    assert r_case.status_code == 201
    r_case2 = client.post('/api/lawyer-requests', headers=headers(client_id), json={'lawyer_id': lawyer2_id, 'case_id': isolated_database['case_id'], 'message': 'Backup'})
    assert r_case2.status_code == 201

    # Lawyer accepts case request and declines second lawyer request
    reqs = client.get('/api/lawyer-requests', headers=headers(lawyer_id)).json['requests']
    assert len(reqs) == 2
    assert client.patch(f"/api/lawyer-requests/{r_case.json['id']}", headers=headers(lawyer_id), json={'status': 'Accepted'}).status_code == 200
    assert cf.one('SELECT 1 FROM case_lawyers WHERE case_id=? AND lawyer_id=?', (isolated_database['case_id'], lawyer_id))
    assert client.patch(f"/api/lawyer-requests/{r_case2.json['id']}", headers=headers(lawyer2_id), json={'status': 'Declined'}).status_code == 200


def test_case_messaging_and_document_sharing_authorization(isolated_database):
    client = cf.app.test_client()
    case = isolated_database['case_id']
    client_id = _create_user('Msg Client', 'msg-client@test.local', 'CLIENT')
    lawyer_id = _create_user('Msg Lawyer', 'msg-lawyer@test.local', 'LAWYER')
    cf.run('INSERT OR IGNORE INTO case_clients(case_id,client_id) VALUES(?,?)', (case, client_id))
    cf.run('INSERT OR IGNORE INTO case_lawyers(case_id,lawyer_id) VALUES(?,?)', (case, lawyer_id))

    # Lawyer uploads one hidden doc and one client-visible doc
    hidden_doc = client.post('/api/documents', headers=headers(lawyer_id), data={'case_id': str(case), 'client_visible': '0', 'file': (BytesIO(b'%PDF-1.4\nhidden\n%%EOF'), 'hidden.pdf', 'application/pdf')}, content_type='multipart/form-data').json['id']
    visible_doc = client.post('/api/documents', headers=headers(lawyer_id), data={'case_id': str(case), 'client_visible': '1', 'file': (BytesIO(b'%PDF-1.4\nvisible\n%%EOF'), 'visible.pdf', 'application/pdf')}, content_type='multipart/form-data').json['id']
    client_doc = client.post('/api/documents', headers=headers(client_id), data={'case_id': str(case), 'doc_type': 'Evidence', 'file': (BytesIO(b'%PDF-1.4\nclient\n%%EOF'), 'client.pdf', 'application/pdf')}, content_type='multipart/form-data').json['id']

    # Lawyer cannot share non-client-visible doc or client's doc
    assert client.post(f'/api/cases/{case}/messages', headers=headers(lawyer_id), json={'recipient_id': client_id, 'content': 'Hidden', 'document_id': hidden_doc}).status_code == 403
    assert client.post(f'/api/cases/{case}/messages', headers=headers(lawyer_id), json={'recipient_id': client_id, 'content': 'Not mine', 'document_id': client_doc}).status_code == 403

    # Lawyer can share client-visible doc
    ok = client.post(f'/api/cases/{case}/messages', headers=headers(lawyer_id), json={'recipient_id': client_id, 'content': 'See attached brief', 'document_id': visible_doc})
    assert ok.status_code == 201

    # Archived doc cannot be shared
    assert client.delete(f'/api/documents/{visible_doc}', headers=headers(lawyer_id)).status_code == 200
    assert client.post(f'/api/cases/{case}/messages', headers=headers(lawyer_id), json={'recipient_id': client_id, 'content': 'Archived', 'document_id': visible_doc}).status_code == 403


def test_certified_copy_rejects_archived_document_and_allows_valid_download(isolated_database):
    client = cf.app.test_client()
    admin_auth = headers(isolated_database['admin_id'])
    case = isolated_database['case_id']
    client_id = _create_user('Cert Client', 'cert-client@test.local', 'CLIENT')
    cf.run('INSERT OR IGNORE INTO case_clients(case_id,client_id) VALUES(?,?)', (case, client_id))

    archived_doc = client.post('/api/documents', headers=admin_auth, data={'case_id': str(case), 'client_visible': '1', 'file': (BytesIO(b'%PDF-1.4\nold\n%%EOF'), 'old.pdf', 'application/pdf')}, content_type='multipart/form-data').json['id']
    assert client.delete(f'/api/documents/{archived_doc}', headers=admin_auth).status_code == 200
    active_doc = client.post('/api/documents', headers=admin_auth, data={'case_id': str(case), 'client_visible': '1', 'file': (BytesIO(b'%PDF-1.4\nfinal\n%%EOF'), 'final.pdf', 'application/pdf')}, content_type='multipart/form-data').json['id']

    req = client.post(f'/api/cases/{case}/certified-copies', headers=headers(client_id), json={'notes': 'Judgment copy'})
    assert req.status_code == 201
    rid = req.json['id']

    # Reject approving with archived document
    assert client.patch(f'/api/certified-copies/{rid}', headers=admin_auth, json={'status': 'Approved', 'document_id': archived_doc}).status_code == 400

    # Approve with active document belonging to same case
    assert client.patch(f'/api/certified-copies/{rid}', headers=admin_auth, json={'status': 'Approved', 'document_id': active_doc}).status_code == 200
    listed = client.get('/api/certified-copies', headers=headers(client_id)).json['requests']
    assert listed[0]['status'] == 'Approved' and listed[0]['document_name'] == 'final.pdf'
    assert client.get(f'/api/documents/{active_doc}/download', headers=headers(client_id)).status_code == 200


def test_pdf_summary_and_ics_calendar_outputs(isolated_database):
    client = cf.app.test_client()
    admin_auth = headers(isolated_database['admin_id'])
    case = isolated_database['case_id']
    day = _future_day(7)
    h = client.post('/api/hearings', headers=admin_auth, json={'case_id': case, 'hearing_date': day, 'hearing_time': '10:30', 'purpose': 'Status conference'})
    assert h.status_code == 201

    pdf_resp = client.get(f'/api/cases/{case}/summary.pdf', headers=admin_auth)
    assert pdf_resp.status_code == 200
    assert pdf_resp.mimetype == 'application/pdf'
    assert pdf_resp.data.startswith(b'%PDF-')

    cal_all = client.get('/api/calendar.ics', headers=admin_auth)
    assert cal_all.status_code == 200
    assert b'BEGIN:VCALENDAR' in cal_all.data and b'BEGIN:VEVENT' in cal_all.data and b'END:VCALENDAR' in cal_all.data

    cal_one = client.get(f"/api/hearings/{h.json['id']}/calendar.ics", headers=admin_auth)
    assert cal_one.status_code == 200
    assert b'Status conference' in cal_one.data
