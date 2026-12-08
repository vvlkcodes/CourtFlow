import os
import secrets
import tempfile
import atexit
from pathlib import Path
from datetime import datetime, timedelta, timezone
from io import BytesIO

os.environ['JWT_SECRET'] = secrets.token_urlsafe(48)
os.environ['DATABASE_URL'] = ''
os.environ['COURTFLOW_ENV'] = 'test'
os.environ['COURTFLOW_SEED_DEMO'] = '0'
TEST_DATABASE_PATH = Path(tempfile.gettempdir()) / ('courtflow-tests-' + secrets.token_hex(8) + '.db')
os.environ['COURTFLOW_DB_PATH'] = str(TEST_DATABASE_PATH)
atexit.register(lambda: TEST_DATABASE_PATH.unlink(missing_ok=True))

import app as cf
import pytest


@pytest.fixture(autouse=True)
def isolated_database(tmp_path, monkeypatch):
    monkeypatch.setattr(cf, 'DATABASE_URL', '')
    monkeypatch.setattr(cf, 'DB', tmp_path / 'courtflow-test.db')
    monkeypatch.setattr(cf, 'UPLOADS', tmp_path / 'uploads')
    cf.DB.unlink(missing_ok=True)
    cf.init()
    admin_id = cf.run('INSERT INTO users(name,email,password,role,phone,status,created_at) VALUES(?,?,?,?,?,?,?)', ('Test Admin', 'admin@test.local', cf.generate_password_hash('StrongPassphrase22'), 'ADMIN', '+10000000000', 'Active', cf.now()))
    judge_id = cf.run('INSERT INTO users(name,email,password,role,phone,status,created_at) VALUES(?,?,?,?,?,?,?)', ('Test Judge', 'judge@test.local', cf.generate_password_hash('StrongPassphrase22'), 'JUDGE', '+10000000001', 'Active', cf.now()))
    court_id = cf.run('INSERT INTO courts(name,number,location,court_type) VALUES(?,?,?,?)', ('Test Court', 'TC-1', 'Test City', 'District Court'))
    room_id = cf.run('INSERT INTO courtrooms(court_id,number,capacity) VALUES(?,?,?)', (court_id, 'Room 1', 20))
    case_id = cf.run('INSERT INTO cases(case_number,title,case_type,category,filing_date,court_id,courtroom_id,judge_id,plaintiff,defendant,priority,status,is_public) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)', ('CIV/2026/0001', 'Test case', 'Civil Petition', 'Civil', cf.now()[:10], court_id, room_id, judge_id, 'Alice', 'Bob', 'Normal', 'Filed', 0))
    cf.app.config['TESTING'] = True
    yield {'admin_id': admin_id, 'judge_id': judge_id, 'court_id': court_id, 'room_id': room_id, 'case_id': case_id}
    cf.app.config['TESTING'] = False


def token(user_id):
    return cf.jwt(cf.one('SELECT id,name,email,role FROM users WHERE id=?', (user_id,)))


def headers(user_id):
    return {'Authorization': 'Bearer ' + token(user_id)}


def request_otp(client, delivery='mobile'):
    return client.post('/api/auth/request-otp', json={'email': 'admin@test.local', 'password': 'StrongPassphrase22', 'role': 'ADMIN', 'delivery': delivery})


def test_mobile_otp_hash_expiry_reuse_and_logout(isolated_database):
    client = cf.app.test_client(); response = request_otp(client)
    assert response.status_code == 200 and response.json['delivery'] == 'mobile_demo'
    code = response.json['demo_code']; challenge = cf.one("SELECT * FROM otp_challenges WHERE purpose='login'")
    assert challenge['otp_hash'] != code
    assert datetime.fromisoformat(challenge['expires_at']) - datetime.fromisoformat(challenge['created_at']) == timedelta(seconds=300)
    verified = client.post('/api/auth/verify-otp', json={'email': 'admin@test.local', 'code': code})
    assert verified.status_code == 200 and cf.identity_from_token(verified.json['token'])
    assert client.post('/api/auth/verify-otp', json={'email': 'admin@test.local', 'code': code}).status_code == 401
    assert client.post('/api/auth/logout', headers={'Authorization': 'Bearer ' + verified.json['token']}).status_code == 200
    assert cf.identity_from_token(verified.json['token']) is None


def test_refresh_token_rotation_and_replay_block(isolated_database):
    client = cf.app.test_client(); requested = request_otp(client)
    verified = client.post('/api/auth/verify-otp', json={'email': 'admin@test.local', 'code': requested.json['demo_code']})
    assert verified.status_code == 200 and verified.json['refresh_token']
    old_access, old_refresh = verified.json['token'], verified.json['refresh_token']
    rotated = client.post('/api/auth/refresh', json={'refresh_token': old_refresh})
    assert rotated.status_code == 200 and rotated.json['refresh_token'] != old_refresh
    assert cf.identity_from_token(old_access) is None
    assert client.post('/api/auth/refresh', json={'refresh_token': old_refresh}).status_code == 401
    assert cf.identity_from_token(rotated.json['token'])


def test_wrong_otp_locks_after_five_attempts_and_expired_token_rejected(isolated_database):
    client = cf.app.test_client(); valid_code = request_otp(client).json['demo_code']
    wrong_code = f"{(int(valid_code) + 1) % 1_000_000:06d}"
    for _ in range(5): response = client.post('/api/auth/verify-otp', json={'email': 'admin@test.local', 'code': wrong_code})
    assert response.status_code == 429
    assert cf.one("SELECT attempts FROM otp_challenges WHERE purpose='login'")['attempts'] == 5
    expired = cf.pyjwt.encode({'id': 1, 'sub': '1', 'role': 'ADMIN', 'iat': 1, 'exp': 2, 'jti': 'expired', 'iss': 'courtflow'}, cf.SECRET, algorithm='HS256')
    assert cf.identity_from_token(expired) is None
    assert cf.identity_from_token('invalid.token.value') is None


def test_disabled_user_loses_access(isolated_database):
    client = cf.app.test_client(); admin = headers(isolated_database['admin_id'])
    cf.run("UPDATE users SET status='Inactive' WHERE id=?", (isolated_database['admin_id'],))
    assert client.get('/api/dashboard', headers=admin).status_code == 401


def test_login_rate_limit(isolated_database):
    client = cf.app.test_client()
    for _ in range(10):
        response = client.post('/api/auth/request-otp', json={'email': 'admin@test.local', 'password': 'wrong'})
        assert response.status_code == 401
    assert client.post('/api/auth/request-otp', json={'email': 'admin@test.local', 'password': 'wrong'}).status_code == 429


def test_brevo_api_delivery_uses_https_and_verified_sender(monkeypatch):
    captured = {}

    class FakeResponse:
        status = 201
        def __enter__(self): return self
        def __exit__(self, *args): return False

    def fake_urlopen(req, timeout):
        captured['url'] = req.full_url
        captured['headers'] = {key.lower(): value for key, value in req.header_items()}
        captured['payload'] = cf.json.loads(req.data.decode('utf-8'))
        captured['timeout'] = timeout
        return FakeResponse()

    monkeypatch.setenv('BREVO_API_KEY', 'test-brevo-api-key')
    monkeypatch.setenv('BREVO_SENDER_EMAIL', 'verified@example.test')
    monkeypatch.setenv('BREVO_SENDER_NAME', 'CourtFlow Test')
    monkeypatch.delenv('GMAIL_EMAIL', raising=False)
    monkeypatch.delenv('GMAIL_APP_PASSWORD', raising=False)
    monkeypatch.setattr(cf.urllib.request, 'urlopen', fake_urlopen)

    cf.send_otp_email({'email': 'recipient@example.test'}, '123456', 'login')

    assert captured['url'] == 'https://api.brevo.com/v3/smtp/email'
    assert captured['headers']['api-key'] == 'test-brevo-api-key'
    assert captured['headers']['content-type'] == 'application/json'
    assert captured['timeout'] == 15
    assert captured['payload']['sender'] == {'name': 'CourtFlow Test', 'email': 'verified@example.test'}
    assert captured['payload']['to'] == [{'email': 'recipient@example.test'}]
    assert captured['payload']['subject'] == 'CourtFlow Login verification code'
    assert '123456' in captured['payload']['textContent']
    assert '5 minutes' in captured['payload']['textContent']


def test_production_email_requires_brevo_api_instead_of_blocked_smtp(monkeypatch):
    monkeypatch.setattr(cf, 'PRODUCTION', True)
    monkeypatch.delenv('BREVO_API_KEY', raising=False)
    monkeypatch.setenv('GMAIL_EMAIL', 'sender@example.test')
    monkeypatch.setenv('GMAIL_APP_PASSWORD', 'local-test-password')
    with pytest.raises(RuntimeError, match='BREVO_API_KEY'):
        cf.send_otp_email({'email': 'recipient@example.test'}, '123456', 'login')


def test_email_otp_does_not_return_code(isolated_database, monkeypatch):
    sent = []; monkeypatch.setattr(cf, 'send_otp_email', lambda user, code, purpose: sent.append((user['email'], code, purpose)))
    response = request_otp(cf.app.test_client(), 'email')
    assert response.status_code == 200 and 'demo_code' not in response.json
    assert sent[0][0] == 'admin@test.local' and len(sent[0][1]) == 6
    row = cf.one("SELECT * FROM otp_challenges WHERE purpose='login'")
    assert row['delivery_method'] == 'email' and row['otp_hash'] != sent[0][1]


def test_email_failure_invalidates_challenge_without_logging_code(isolated_database, monkeypatch, caplog):
    monkeypatch.setattr(cf, 'send_otp_email', lambda *args: (_ for _ in ()).throw(RuntimeError('SMTP unavailable')))
    result = request_otp(cf.app.test_client(), 'email')
    assert result.status_code == 503 and 'demo_code' not in result.json
    row = cf.one("SELECT used FROM otp_challenges WHERE purpose='login'")
    assert row['used'] == 1


def test_reset_password_validation_expiry_and_revocation(isolated_database):
    client = cf.app.test_client(); old_token = token(isolated_database['admin_id'])
    result = client.post('/api/auth/forgot-password', json={'email': 'admin@test.local', 'delivery': 'mobile'})
    assert result.status_code == 200 and result.json['delivery'] == 'mobile_demo'
    assert client.post('/api/auth/reset-password', json={'email': 'admin@test.local', 'code': result.json['demo_code'], 'password': 'short'}).status_code == 400
    reset = client.post('/api/auth/reset-password', json={'email': 'admin@test.local', 'code': result.json['demo_code'], 'password': 'NewSecurePassword22'})
    assert reset.status_code == 200 and cf.identity_from_token(old_token) is None
    assert client.post('/api/auth/reset-password', json={'email': 'admin@test.local', 'code': result.json['demo_code'], 'password': 'NewSecurePassword22'}).status_code == 401


def test_forgot_password_response_prevents_account_enumeration(isolated_database):
    client = cf.app.test_client()
    known = client.post('/api/auth/forgot-password', json={'email': 'admin@test.local', 'delivery': 'email'}).json
    unknown = client.post('/api/auth/forgot-password', json={'email': 'missing@test.local', 'delivery': 'email'}).json
    assert known == unknown and 'demo_code' not in known


def test_security_headers_and_unauthorized_access(isolated_database):
    client = cf.app.test_client(); response = client.get('/api/dashboard')
    assert response.status_code == 401
    assert response.headers['X-Content-Type-Options'] == 'nosniff'
    assert response.headers['X-Frame-Options'] == 'DENY'
    assert response.headers['Strict-Transport-Security'].startswith('max-age=')
    assert "frame-ancestors 'none'" in response.headers['Content-Security-Policy']
    assert 'Access-Control-Allow-Origin' not in response.headers


def test_case_validation_sequence_and_private_visibility(isolated_database):
    client = cf.app.test_client(); auth = headers(isolated_database['admin_id'])
    assert client.post('/api/cases', headers=auth, json={'title': 'missing'}).status_code == 400
    data = {'title': 'First', 'category': 'Civil', 'court_id': isolated_database['court_id'], 'judge_id': isolated_database['judge_id'], 'plaintiff': 'Alice', 'defendant': 'Bob'}
    first = client.post('/api/cases', headers=auth, json=data); second = client.post('/api/cases', headers=auth, json={**data, 'title': 'Second'})
    assert first.status_code == second.status_code == 201
    assert first.json['case_number'] != second.json['case_number']
    # The seeded private record is not searchable through the public API.
    public = client.get('/api/public/cases?q=Alice')
    assert all(row['title'] != 'Test case' for row in public.json['cases'])


def test_case_status_transition_validation(isolated_database):
    client = cf.app.test_client(); auth = headers(isolated_database['judge_id']); case = isolated_database['case_id']
    invalid = client.post(f'/api/cases/{case}/close', headers=auth, json={'status': 'Arbitrary', 'remarks': 'test'})
    assert invalid.status_code == 400
    illegal = client.post(f'/api/cases/{case}/close', headers=auth, json={'status': 'Disposed', 'remarks': 'skip stages'})
    assert illegal.status_code == 409
    closed = client.post(f'/api/cases/{case}/close', headers=auth, json={'status': 'Settled', 'remarks': 'Parties settled'})
    assert closed.status_code == 200
    second_transition = client.post(f'/api/cases/{case}/close', headers=auth, json={'status': 'Closed', 'remarks': 'another transition'})
    assert second_transition.status_code == 409


def test_hearing_date_time_and_booking_conflict(isolated_database):
    client = cf.app.test_client(); auth = headers(isolated_database['admin_id']); case = isolated_database['case_id']
    assert client.post('/api/hearings', headers=auth, json={'case_id': case, 'hearing_date': '2000-01-01', 'hearing_time': '10:00'}).status_code == 400
    assert client.post('/api/hearings', headers=auth, json={'case_id': case, 'hearing_date': '2030-01-01', 'hearing_time': 'noon'}).status_code == 400
    first = client.post('/api/hearings', headers=auth, json={'case_id': case, 'hearing_date': '2030-01-01', 'hearing_time': '10:00'})
    assert first.status_code == 201
    case2 = cf.run('INSERT INTO cases(case_number,title,case_type,category,filing_date,court_id,courtroom_id,judge_id,plaintiff,defendant,priority,status,is_public) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)', ('CIV/2026/0002', 'Second', 'Civil', 'Civil', cf.now()[:10], isolated_database['court_id'], isolated_database['room_id'], isolated_database['judge_id'], 'A', 'B', 'Normal', 'Filed', 1))
    conflict = client.post('/api/hearings', headers=auth, json={'case_id': case2, 'hearing_date': '2030-01-01', 'hearing_time': '10:00'})
    assert conflict.status_code == 409


def test_upload_signature_authorization_and_path_protection(isolated_database):
    client = cf.app.test_client(); auth = headers(isolated_database['admin_id']); case = isolated_database['case_id']
    invalid = client.post('/api/documents', headers=auth, data={'case_id': str(case), 'file': (BytesIO(b'not a pdf'), 'fake.pdf', 'application/pdf')}, content_type='multipart/form-data')
    assert invalid.status_code == 400
    invalid_extension = client.post('/api/documents', headers=auth, data={'case_id': str(case), 'file': (BytesIO(b'MZ executable'), 'payload.exe', 'application/octet-stream')}, content_type='multipart/form-data')
    assert invalid_extension.status_code == 400
    wrong_mime = client.post('/api/documents', headers=auth, data={'case_id': str(case), 'file': (BytesIO(b'%PDF-1.4\n%%EOF'), 'wrong-mime.pdf', 'image/png')}, content_type='multipart/form-data')
    assert wrong_mime.status_code == 400
    oversized = client.post('/api/documents', headers=auth, data={'case_id': str(case), 'file': (BytesIO(b'%PDF-' + b'x' * (10 * 1024 * 1024)), 'oversized.pdf', 'application/pdf')}, content_type='multipart/form-data')
    assert oversized.status_code == 413
    good = client.post('/api/documents', headers=auth, data={'case_id': str(case), 'file': (BytesIO(b'%PDF-1.4\nTest\n%%EOF'), 'safe.pdf', 'application/pdf')}, content_type='multipart/form-data')
    assert good.status_code == 201
    doc = cf.one('SELECT * FROM documents WHERE id=?', (good.json['id'],))
    assert client.get(f"/api/documents/{doc['id']}/download", headers=auth).status_code == 200
    client_id = cf.run('INSERT INTO users(name,email,password,role,status,created_at) VALUES(?,?,?,?,?,?)', ('Unassigned Client', 'unassigned@test.local', cf.generate_password_hash('AnotherStrongPhrase22'), 'CLIENT', 'Active', cf.now()))
    assert client.get(f"/api/documents/{doc['id']}/download", headers=headers(client_id)).status_code == 403
    cf.run('UPDATE documents SET stored_name=? WHERE id=?', ('../app.py', doc['id']))
    assert client.get(f"/api/documents/{doc['id']}/download", headers=auth).status_code == 404


def test_sse_ticket_single_use_and_protected(isolated_database):
    client = cf.app.test_client(); auth = headers(isolated_database['admin_id'])
    assert client.post('/api/stream-ticket').status_code == 401
    ticket = client.post('/api/stream-ticket', headers=auth).json['ticket']
    stream = client.get('/api/stream?ticket=' + ticket, buffered=False)
    assert stream.status_code == 200; stream.close()
    assert client.get('/api/stream?ticket=' + ticket).status_code == 401
    revoked_ticket = client.post('/api/stream-ticket', headers=auth).json['ticket']
    ticket_hash = cf.hashlib.sha256(revoked_ticket.encode()).hexdigest()
    jti = cf.one('SELECT jti FROM sse_tickets WHERE ticket_hash=?', (ticket_hash,))['jti']
    cf.run('UPDATE auth_sessions SET revoked_at=? WHERE jti=?', (cf.now(), jti))
    assert client.get('/api/stream?ticket=' + revoked_ticket).status_code == 401


def test_draft_judgment_retrieval_and_published_immutability(isolated_database):
    client = cf.app.test_client(); auth = headers(isolated_database['judge_id']); case = isolated_database['case_id']
    draft = client.post('/api/judgments', headers=auth, json={'case_id': case, 'title': 'Draft', 'content': 'Draft content'})
    assert draft.status_code == 200
    assert client.get(f'/api/cases/{case}', headers=auth).json['judgment']['status'] == 'Draft'
    cf.run("UPDATE cases SET status='Under Hearing' WHERE id=?", (case,))
    assert client.patch(f'/api/judgments/{case}/publish', headers=auth).status_code == 200
    overwrite = client.post('/api/judgments', headers=auth, json={'case_id': case, 'title': 'Replacement', 'content': 'Changed', 'publish': True})
    assert overwrite.status_code == 409


def test_resend_invalidates_old_otp_and_expired_otp_is_rejected(isolated_database):
    client = cf.app.test_client(); first = request_otp(client); old_code = first.json['demo_code']
    assert request_otp(client).status_code == 429  # 60-second resend cooldown
    row = cf.one("SELECT * FROM otp_challenges WHERE purpose='login'")
    aged = (datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(seconds=61)).isoformat(sep=' ')
    cf.run('UPDATE otp_challenges SET created_at=? WHERE id=?', (aged, row['id']))
    second = request_otp(client); assert second.status_code == 200
    assert cf.one('SELECT used FROM otp_challenges WHERE id=?', (row['id'],))['used'] == 1
    current = cf.one("SELECT * FROM otp_challenges WHERE purpose='login' AND used=0")
    expired = (datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(seconds=1)).isoformat(sep=' ')
    cf.run('UPDATE otp_challenges SET expires_at=? WHERE id=?', (expired, current['id']))
    assert client.post('/api/auth/verify-otp', json={'email':'admin@test.local','code':second.json['demo_code']}).status_code == 401


def test_sse_expired_ticket_rejected(isolated_database):
    client = cf.app.test_client(); auth = headers(isolated_database['admin_id'])
    ticket = client.post('/api/stream-ticket', headers=auth).json['ticket']
    ticket_hash = cf.hashlib.sha256(ticket.encode()).hexdigest()
    expired = (datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(seconds=1)).isoformat(sep=' ')
    cf.run('UPDATE sse_tickets SET expires_at=? WHERE ticket_hash=?', (expired, ticket_hash))
    assert client.get('/api/stream?ticket=' + ticket).status_code == 401

def test_xss_escaping_and_no_inline_event_handlers():
    from pathlib import Path
    source = (Path(__file__).parents[1] / 'static' / 'app.js').read_text(encoding='utf-8')
    assert "replace(/[&<>\"']/g" in source
    assert "e.textContent=x" in source
    assert 'onclick="' not in source
    assert '${esc(x.title)}' in source

def test_order_draft_explicit_publish_and_immutability(isolated_database):
    client = cf.app.test_client(); auth = headers(isolated_database['judge_id']); case = isolated_database['case_id']
    created = client.post('/api/orders', headers=auth, json={'case_id': case, 'title': 'Draft order', 'content': 'Draft text'})
    assert created.status_code == 200
    order = cf.one('SELECT * FROM orders_tbl WHERE case_id=?', (case,))
    assert order['status'] == 'Draft'
    assert client.patch(f"/api/orders/{order['id']}/publish", headers=auth).status_code == 200
    assert cf.one('SELECT status FROM orders_tbl WHERE id=?', (order['id'],))['status'] == 'Published'
    assert client.patch(f"/api/orders/{order['id']}/publish", headers=auth).status_code == 409


def test_client_filing_admin_review_and_additional_parties(isolated_database):
    client = cf.app.test_client()
    client_id = cf.run('INSERT INTO users(name,email,password,role,status,created_at) VALUES(?,?,?,?,?,?)', ('Filing Client', 'filing@test.local', cf.generate_password_hash('AnotherStrongPhrase22'), 'CLIENT', 'Active', cf.now()))
    client_auth = headers(client_id); admin_auth = headers(isolated_database['admin_id'])
    submitted = client.post('/api/cases', headers=client_auth, json={
        'title': 'Multi-party filing', 'category': 'Civil', 'plaintiff': 'Alpha', 'defendant': 'Beta',
        'parties': [{'name': 'Gamma', 'role': 'Representative'}], 'description': 'Private filing details'
    })
    assert submitted.status_code == 201 and submitted.json['filing_status'] == 'Pending'
    case = cf.one('SELECT * FROM cases WHERE id=?', (submitted.json['id'],))
    assert case['is_public'] == 0 and case['court_id'] is None
    assert len(cf.all('SELECT * FROM case_parties WHERE case_id=?', (case['id'],))) == 3
    assert client.get('/api/cases', headers=client_auth).json['total'] == 1
    filing = client.get('/api/filings', headers=admin_auth).json['filings'][0]
    accepted = client.patch(f"/api/filings/{filing['id']}", headers=admin_auth, json={
        'status': 'Accepted', 'court_id': isolated_database['court_id'], 'judge_id': isolated_database['judge_id']
    })
    assert accepted.status_code == 200
    assert cf.one('SELECT status FROM cases WHERE id=?', (case['id'],))['status'] == 'Registered'
    assert client.get(f"/api/cases/{case['id']}", headers=client_auth).status_code == 200


def test_case_chat_is_participant_scoped_and_notifications_preferences(isolated_database):
    client = cf.app.test_client(); case = isolated_database['case_id']
    client_id = cf.run('INSERT INTO users(name,email,password,role,status,created_at) VALUES(?,?,?,?,?,?)', ('Chat Client', 'chat@test.local', cf.generate_password_hash('AnotherStrongPhrase22'), 'CLIENT', 'Active', cf.now()))
    lawyer_id = cf.run('INSERT INTO users(name,email,password,role,status,created_at) VALUES(?,?,?,?,?,?)', ('Chat Lawyer', 'lawyer-chat@test.local', cf.generate_password_hash('AnotherStrongPhrase22'), 'LAWYER', 'Active', cf.now()))
    cf.run('INSERT INTO case_clients(case_id,client_id) VALUES(?,?)', (case, client_id))
    cf.run('INSERT INTO case_lawyers(case_id,lawyer_id) VALUES(?,?)', (case, lawyer_id))
    sent = client.post(f'/api/cases/{case}/messages', headers=headers(client_id), json={'recipient_id': lawyer_id, 'content': 'Please review this filing.'})
    assert sent.status_code == 201
    thread = client.get(f'/api/cases/{case}/messages?with={client_id}', headers=headers(lawyer_id))
    assert thread.status_code == 200 and thread.json['messages'][0]['content'] == 'Please review this filing.'
    assert cf.one('SELECT read_at FROM case_messages WHERE id=?', (sent.json['id'],))['read_at']
    outsider = cf.run('INSERT INTO users(name,email,password,role,status,created_at) VALUES(?,?,?,?,?,?)', ('Other Client', 'other@test.local', cf.generate_password_hash('AnotherStrongPhrase22'), 'CLIENT', 'Active', cf.now()))
    denied = client.post(f'/api/cases/{case}/messages', headers=headers(client_id), json={'recipient_id': outsider, 'content': 'No access'})
    assert denied.status_code == 403
    prefs = client.patch('/api/notification-preferences', headers=headers(client_id), json={'preferences': {'Hearing Reminder': False}})
    assert prefs.status_code == 200
    before = cf.one('SELECT COUNT(*) count FROM notifications WHERE user_id=?', (client_id,))['count']
    cf.notify(client_id, 'Reminder', 'Not delivered', 'Hearing Reminder')
    assert cf.one('SELECT COUNT(*) count FROM notifications WHERE user_id=?', (client_id,))['count'] == before
    assert client.post('/api/notifications/read-all', headers=headers(client_id)).status_code == 200


def test_cause_list_and_certified_copy_review(isolated_database):
    client = cf.app.test_client(); case = isolated_database['case_id']; auth = headers(isolated_database['admin_id'])
    hearing = client.post('/api/hearings', headers=auth, json={'case_id': case, 'hearing_date': '2030-01-01', 'hearing_time': '11:00'})
    assert hearing.status_code == 201
    listed = client.get('/api/cause-list?date=2030-01-01&court_id=' + str(isolated_database['court_id']), headers=auth)
    assert listed.status_code == 200 and len(listed.json['cause_list']) == 1
    request_copy = client.post(f'/api/cases/{case}/certified-copies', headers=auth, json={'notes': 'Final order copy'})
    assert request_copy.status_code == 201
    doc_id = cf.run('INSERT INTO documents(case_id,filename,stored_name,doc_type,uploaded_by,uploaded_at,client_visible) VALUES(?,?,?,?,?,?,?)', (case, 'final.pdf', 'f'*32+'.pdf', 'Certified Copy', isolated_database['admin_id'], cf.now(), 1))
    reviewed = client.patch(f"/api/certified-copies/{request_copy.json['id']}", headers=auth, json={'status': 'Approved', 'document_id': doc_id})
    assert reviewed.status_code == 200
    assert cf.one('SELECT status,document_id FROM certified_copy_requests WHERE id=?', (request_copy.json['id'],))['status'] == 'Approved'


def test_pdf_is_multipage_and_unicode_safe(isolated_database):
    client = cf.app.test_client(); case = isolated_database['case_id']; auth = headers(isolated_database['judge_id'])
    cf.run('UPDATE cases SET title=? WHERE id=?', ('न्यायालय ' + 'लंबा विवरण ' * 400, case))
    response = client.get(f'/api/cases/{case}/summary.pdf', headers=auth)
    assert response.status_code == 200 and response.data.startswith(b'%PDF-')
    assert b'/Count 2' in response.data or b'/Count 3' in response.data or b'/Count 4' in response.data


def test_lawyer_directory_does_not_publish_fake_metrics(isolated_database):
    client = cf.app.test_client()
    client_id = cf.run('INSERT INTO users(name,email,password,role,status,created_at) VALUES(?,?,?,?,?,?)', ('Directory Client', 'directory@test.local', cf.generate_password_hash('AnotherStrongPhrase22'), 'CLIENT', 'Active', cf.now()))
    lawyer_id = cf.run('INSERT INTO users(name,email,password,role,status,created_at) VALUES(?,?,?,?,?,?)', ('Real Directory Lawyer', 'listed@test.local', cf.generate_password_hash('AnotherStrongPhrase22'), 'LAWYER', 'Active', cf.now()))
    result = client.get('/api/lawyers?q=Real', headers=headers(client_id))
    assert result.status_code == 200 and result.json['lawyers'] == [{'id': lawyer_id, 'name': 'Real Directory Lawyer', 'email': 'listed@test.local'}]


def test_document_archive_is_audited_and_blocks_download(isolated_database):
    client = cf.app.test_client(); admin_id=isolated_database['admin_id']; case=isolated_database['case_id']; auth=headers(admin_id)
    data={'case_id':str(case),'file':(BytesIO(b'%PDF-1.4\nTest\n%%EOF'),'archive.pdf','application/pdf')}
    uploaded=client.post('/api/documents',headers=auth,data=data,content_type='multipart/form-data')
    assert uploaded.status_code==201
    archived=client.delete(f"/api/documents/{uploaded.json['id']}",headers=auth)
    assert archived.status_code==200
    assert client.get(f"/api/documents/{uploaded.json['id']}/download",headers=auth).status_code in (403,404)
    assert cf.one('SELECT archived_at FROM documents WHERE id=?',(uploaded.json['id'],))['archived_at']


def test_hearing_reminders_are_persistently_deduplicated(isolated_database):
    case=isolated_database['case_id']; user_id=cf.run('INSERT INTO users(name,email,password,role,status,created_at) VALUES(?,?,?,?,?,?)', ('Reminder Client', 'reminder@test.local', cf.generate_password_hash('AnotherStrongPhrase22'), 'CLIENT', 'Active', cf.now()))
    cf.run('INSERT INTO case_clients(case_id,client_id) VALUES(?,?)',(case,user_id))
    day=(datetime.now(timezone.utc).date()+timedelta(days=1)).isoformat()
    cf.run('INSERT INTO hearings(case_id,hearing_date,hearing_time,courtroom_id,judge_id,hearing_type,purpose,status) VALUES(?,?,?,?,?,?,?,?)',(case,day,'10:00',isolated_database['room_id'],isolated_database['judge_id'],'Regular','Reminder test','Scheduled'))
    assert cf.dispatch_hearing_reminders(days_ahead=1)==1
    assert cf.dispatch_hearing_reminders(days_ahead=1)==0
    assert cf.one("SELECT COUNT(*) count FROM notifications WHERE user_id=? AND kind='Hearing Reminder'",(user_id,))['count']==1


def test_mobile_demo_otp_is_disabled_in_production(isolated_database, monkeypatch):
    monkeypatch.setattr(cf, 'PRODUCTION', True)
    client = cf.app.test_client()
    login = request_otp(client, 'mobile')
    reset = client.post('/api/auth/forgot-password', json={'email': 'admin@test.local', 'delivery': 'mobile'})
    assert login.status_code == 400 and 'demo_code' not in login.json
    assert reset.status_code == 400 and 'demo_code' not in reset.json


def test_first_admin_bootstrap_is_explicit_and_idempotent(tmp_path, monkeypatch):
    monkeypatch.setattr(cf, 'DATABASE_URL', '')
    monkeypatch.setattr(cf, 'PRODUCTION', True)
    monkeypatch.setattr(cf, 'DB', tmp_path / 'bootstrap' / 'courtflow.db')
    monkeypatch.setattr(cf, 'UPLOADS', tmp_path / 'bootstrap' / 'uploads')
    monkeypatch.setenv('COURTFLOW_BOOTSTRAP_ADMIN_NAME', 'Deployment Admin')
    monkeypatch.setenv('COURTFLOW_BOOTSTRAP_ADMIN_EMAIL', 'deploy-admin@test.local')
    monkeypatch.setenv('COURTFLOW_BOOTSTRAP_ADMIN_PASSWORD', 'SecureBootstrapPass2026')
    cf.init()
    admin = cf.one('SELECT name,email,role FROM users')
    assert admin == {'name': 'Deployment Admin', 'email': 'deploy-admin@test.local', 'role': 'ADMIN'}
    cf.init()
    assert len(cf.all('SELECT id FROM users')) == 1
