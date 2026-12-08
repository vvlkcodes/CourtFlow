from datetime import datetime, timedelta, timezone
from io import BytesIO
import zipfile

import app as cf
import reminders
from tests.test_security import headers, isolated_database  # noqa: F401


def _future_day(days=5):
    return (datetime.now(timezone.utc).date() + timedelta(days=days)).isoformat()


def _minimal_docx():
    buf = BytesIO()
    with zipfile.ZipFile(buf, 'w') as zf:
        zf.writestr('[Content_Types].xml', '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"></Types>')
        zf.writestr('word/document.xml', '<?xml version="1.0"?><w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:p><w:r><w:t>Test</w:t></w:r></w:p></w:body></w:document>')
    buf.seek(0)
    return buf


def test_sql_dialect_translation_for_sqlite_and_mysql(monkeypatch):
    monkeypatch.setattr(cf, 'DATABASE_URL', '')
    assert 'case_id IS ?' in cf._sql('SELECT id FROM lawyer_requests WHERE case_id <=> ?')

    monkeypatch.setattr(cf, 'DATABASE_URL', 'mysql+pymysql://u:p@localhost/db')
    mysql_q = cf._sql('INSERT OR IGNORE INTO case_lawyers(case_id,lawyer_id) VALUES(?,?)')
    assert mysql_q.startswith('INSERT IGNORE INTO case_lawyers')
    assert '%s' in mysql_q
    assert 'case_id <=> %s' in cf._sql('SELECT id FROM lawyer_requests WHERE case_id IS ?')


def test_unknown_routes_and_method_errors_keep_http_status_codes():
    client = cf.app.test_client()
    missing = client.get('/this-route-does-not-exist')
    wrong_method = client.post('/')
    assert missing.status_code == 404
    assert missing.is_json
    assert wrong_method.status_code == 405
    assert wrong_method.is_json


def test_proceeding_next_hearing_normalization_and_validation(isolated_database):
    client = cf.app.test_client()
    admin_auth = headers(isolated_database['admin_id'])
    judge_auth = headers(isolated_database['judge_id'])
    case = isolated_database['case_id']

    h = client.post('/api/hearings', headers=admin_auth, json={'case_id': case, 'hearing_date': _future_day(3), 'hearing_time': '10:00'})
    assert h.status_code == 201
    hid = h.json['id']

    # Invalid format or past date rejected
    assert client.post(f'/api/hearings/{hid}/proceedings', headers=judge_auth, json={'proceedings': 'Note', 'next_hearing': 'not-a-date'}).status_code == 400
    assert client.post(f'/api/hearings/{hid}/proceedings', headers=judge_auth, json={'proceedings': 'Note', 'next_hearing': '2000-01-01'}).status_code == 400

    # Empty string normalized to NULL in DB
    ok = client.post(f'/api/hearings/{hid}/proceedings', headers=judge_auth, json={'proceedings': 'Heard', 'next_hearing': ''})
    assert ok.status_code == 200
    row = cf.one('SELECT next_hearing FROM proceedings WHERE hearing_id=?', (hid,))
    assert row['next_hearing'] is None


def test_referential_integrity_and_role_validation(isolated_database):
    client = cf.app.test_client()
    admin_auth = headers(isolated_database['admin_id'])
    client_user = cf.run('INSERT INTO users(name,email,password,role,status,created_at) VALUES(?,?,?,?,?,?)', ('Not Judge', 'notjudge@test.local', cf.generate_password_hash('StrongPassphrase22'), 'CLIENT', 'Active', cf.now()))
    inactive_lawyer = cf.run('INSERT INTO users(name,email,password,role,status,created_at) VALUES(?,?,?,?,?,?)', ('Inactive Lawyer', 'inactivelaw@test.local', cf.generate_password_hash('StrongPassphrase22'), 'LAWYER', 'Inactive', cf.now()))
    other_court = cf.run('INSERT INTO courts(name,number,location,court_type) VALUES(?,?,?,?)', ('Other Court', 'OC-2', 'City', 'District Court'))
    other_room = cf.run('INSERT INTO courtrooms(court_id,number,capacity) VALUES(?,?,?)', (other_court, 'Other Room', 15))

    base = {'title': 'Ref Test', 'category': 'Civil', 'court_id': isolated_database['court_id'], 'judge_id': isolated_database['judge_id'], 'plaintiff': 'A', 'defendant': 'B'}
    # Non-judge as judge_id -> 400
    assert client.post('/api/cases', headers=admin_auth, json={**base, 'judge_id': client_user}).status_code == 400
    # Room from different court -> 400
    assert client.post('/api/cases', headers=admin_auth, json={**base, 'courtroom_id': other_room}).status_code == 400
    # Inactive lawyer -> 400
    assert client.post('/api/cases', headers=admin_auth, json={**base, 'lawyer_id': inactive_lawyer}).status_code == 400
    # Assign wrong role -> 400
    assert client.post(f"/api/cases/{isolated_database['case_id']}/assign", headers=admin_auth, json={'lawyer_id': client_user}).status_code == 400
    assert client.post(f"/api/cases/{isolated_database['case_id']}/assign", headers=admin_auth, json={'client_id': isolated_database['judge_id']}).status_code == 400
    # Courtroom validation -> 400
    assert client.post('/api/courtrooms', headers=admin_auth, json={'court_id': 99999, 'number': 'Ghost Room', 'capacity': 10}).status_code == 400
    assert client.post('/api/courtrooms', headers=admin_auth, json={'court_id': isolated_database['court_id'], 'number': 'Neg Room', 'capacity': -5}).status_code == 400


def test_schedule_and_judgment_transition_guards(isolated_database):
    client = cf.app.test_client()
    admin_auth = headers(isolated_database['admin_id'])
    judge_auth = headers(isolated_database['judge_id'])

    # Case without judge cannot schedule hearing
    no_judge_case = cf.run('INSERT INTO cases(case_number,title,case_type,category,filing_date,court_id,plaintiff,defendant,priority,status,is_public) VALUES(?,?,?,?,?,?,?,?,?,?,?)', ('CIV/2026/0099', 'Unassigned', 'Civil', 'Civil', cf.now()[:10], isolated_database['court_id'], 'A', 'B', 'Normal', 'Filed', 0))
    assert client.post('/api/hearings', headers=admin_auth, json={'case_id': no_judge_case, 'hearing_date': _future_day(5), 'hearing_time': '10:00'}).status_code == 400

    # Publishing judgment from Filed state is blocked (must be Under Hearing / Evidence / Arguments / Reserved for Judgment)
    case = isolated_database['case_id']
    assert client.post('/api/judgments', headers=judge_auth, json={'case_id': case, 'title': 'Early', 'content': 'Too early', 'publish': True}).status_code == 409
    assert client.post('/api/judgments', headers=judge_auth, json={'case_id': case, 'title': 'Draft', 'content': 'Draft'}).status_code == 200
    assert client.patch(f'/api/judgments/{case}/publish', headers=judge_auth).status_code == 409

    # Terminal case cannot schedule hearings or publish judgment
    assert client.post(f'/api/cases/{case}/close', headers=admin_auth, json={'status': 'Closed', 'remarks': 'Withdrawn by court'}).status_code == 200
    assert client.post('/api/hearings', headers=admin_auth, json={'case_id': case, 'hearing_date': _future_day(6), 'hearing_time': '11:00'}).status_code == 409
    assert client.patch(f'/api/judgments/{case}/publish', headers=judge_auth).status_code == 409


def test_upload_mime_aliases_still_enforce_magic_bytes(isolated_database):
    client = cf.app.test_client()
    admin_auth = headers(isolated_database['admin_id'])
    case = isolated_database['case_id']

    # Windows browser PDF alias application/x-pdf with valid magic bytes succeeds
    ok_pdf = client.post('/api/documents', headers=admin_auth, data={'case_id': str(case), 'file': (BytesIO(b'%PDF-1.4\nValid\n%%EOF'), 'alias.pdf', 'application/x-pdf')}, content_type='multipart/form-data')
    assert ok_pdf.status_code == 201

    # application/octet-stream with valid DOCX ZIP/XML succeeds
    ok_docx = client.post('/api/documents', headers=admin_auth, data={'case_id': str(case), 'file': (_minimal_docx(), 'brief.docx', 'application/octet-stream')}, content_type='multipart/form-data')
    assert ok_docx.status_code == 201

    # application/octet-stream with fake DOCX bytes fails magic-byte check
    bad_docx = client.post('/api/documents', headers=admin_auth, data={'case_id': str(case), 'file': (BytesIO(b'not a docx'), 'fake.docx', 'application/octet-stream')}, content_type='multipart/form-data')
    assert bad_docx.status_code == 400


def test_email_validation_self_deactivation_block_and_session_revocation(isolated_database):
    client = cf.app.test_client()
    admin_auth = headers(isolated_database['admin_id'])

    # Invalid emails rejected
    assert client.post('/api/auth/register', json={'name': 'Bad Email', 'email': 'not-an-email', 'password': 'StrongPassphrase22'}).status_code == 400
    assert client.post('/api/users', headers=admin_auth, json={'name': 'Bad', 'email': 'bad@', 'role': 'CLIENT', 'password': 'StrongPassphrase22'}).status_code == 400

    # Admin cannot deactivate themselves
    assert client.patch(f"/api/users/{isolated_database['admin_id']}/status", headers=admin_auth, json={'active': False}).status_code == 400

    # Deactivating another user revokes all active auth_sessions immediately
    target = client.post('/api/users', headers=admin_auth, json={'name': 'Temp User', 'email': 'temp@test.local', 'role': 'CLIENT', 'password': 'StrongPassphrase22'}).json['id']
    target_tok, target_refresh = cf.jwt(cf.one('SELECT id,name,email,role FROM users WHERE id=?', (target,)), with_refresh=True)
    assert cf.identity_from_token(target_tok) is not None
    assert client.patch(f'/api/users/{target}/status', headers=admin_auth, json={'active': False}).status_code == 200
    assert cf.identity_from_token(target_tok) is None
    assert client.post('/api/auth/refresh', json={'refresh_token': target_refresh}).status_code == 401


def test_reminders_opt_out_and_worker_shutdown(isolated_database, monkeypatch):
    case = isolated_database['case_id']
    u1 = cf.run('INSERT INTO users(name,email,password,role,status,created_at) VALUES(?,?,?,?,?,?)', ('Opted In', 'in@test.local', cf.generate_password_hash('StrongPassphrase22'), 'CLIENT', 'Active', cf.now()))
    u2 = cf.run('INSERT INTO users(name,email,password,role,status,created_at) VALUES(?,?,?,?,?,?)', ('Opted Out', 'out@test.local', cf.generate_password_hash('StrongPassphrase22'), 'CLIENT', 'Active', cf.now()))
    cf.run('INSERT OR IGNORE INTO case_clients(case_id,client_id) VALUES(?,?)', (case, u1))
    cf.run('INSERT OR IGNORE INTO case_clients(case_id,client_id) VALUES(?,?)', (case, u2))
    cf.run("INSERT OR REPLACE INTO notification_preferences(user_id,kind,enabled) VALUES(?,'Hearing Reminder',0)", (u2,))
    day = (datetime.now(timezone.utc).date() + timedelta(days=1)).isoformat()
    cf.run('INSERT INTO hearings(case_id,hearing_date,hearing_time,courtroom_id,judge_id,hearing_type,purpose,status) VALUES(?,?,?,?,?,?,?,?)', (case, day, '10:00', isolated_database['room_id'], isolated_database['judge_id'], 'Regular', 'Reminder', 'Scheduled'))

    assert cf.dispatch_hearing_reminders(days_ahead=1) == 2  # claims recorded for both
    assert cf.dispatch_hearing_reminders(days_ahead=1) == 0  # idempotent on re-run
    assert cf.one("SELECT COUNT(*) c FROM notifications WHERE user_id=? AND kind='Hearing Reminder'", (u1,))['c'] == 1
    assert cf.one("SELECT COUNT(*) c FROM notifications WHERE user_id=? AND kind='Hearing Reminder'", (u2,))['c'] == 0

    # Verify graceful worker shutdown via signal handler
    reminders._stop_event.clear()
    calls = []
    monkeypatch.setattr(reminders, 'dispatch_hearing_reminders', lambda: calls.append(1) or reminders._handle_shutdown(15, None) or 0)
    reminders.run_worker(poll_interval=0.01)
    assert len(calls) == 1 and reminders._stop_event.is_set()
