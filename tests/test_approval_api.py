import pytest
from test_api_beta_integration import env, _admin, GOOD_PASSWORD
import approval_beta as beta
import accounts
import db
from sqlalchemy import select


def test_access_and_recovery(env, monkeypatch):
    monkeypatch.setenv('APPROVAL_BETA_ENABLED', 'true')
    admin_id = _admin(env)
    with env['Maker']() as s:
        s.add(beta.BetaControl(id=1, completed=0, registration_open=True, generation_enabled=True))
        s.add(beta.BetaApplication(user_id=admin_id, name='Owner', intended_use='Existing owner', counted=False, status='approved'))
        user = db.User(email='new@example.com', email_normalised='new@example.com', password_hash=accounts.hash_password(GOOD_PASSWORD), status=db.UserStatus.active)
        s.add(user); s.flush()
        s.add(beta.GoogleIdentity(subject='test-google', user_id=user.id))
        s.commit()
    c = env['client']
    login = c.post('/api/auth/login', json={'email':'new@example.com','password':GOOD_PASSWORD})
    assert login.status_code == 200
    c.headers['X-CSRF-Token'] = login.json()['csrfToken']
    assert c.get('/api/auth/me').json()['user']['betaStatus'] == 'application_required'
    assert c.get('/api/admin/beta/overview').status_code == 403
    assert c.post('/api/beta/application', json={'name':'New','intended_use':'Create narrated videos'}).status_code == 200
    assert c.get('/api/auth/me').json()['user']['betaStatus'] == 'pending'
    user_id = c.get('/api/auth/me').json()['user']['id']
    with env['Maker']() as s:
        asset = db.Asset(user_id=user_id, kind=db.AssetKind.upload, storage_key='pending-source', display_name='video.mp4', content_type='video/mp4', size_bytes=1, completed_at=db.utcnow())
        s.add(asset); s.commit(); asset_id = asset.id
    assert c.post('/api/process', json={'upload_id':asset_id}).status_code == 403
    for email in ('new@example.com','absent@example.com'):
        assert c.post('/api/auth/request-password-reset', json={'email':email}).json() == {'ok':True}
    c.headers.pop('X-CSRF-Token')
    assert c.post('/api/beta/application', json={'name':'New','intended_use':'Create narrated videos'}).status_code == 403
    login = c.post('/api/auth/login', json={'email':'admin@example.com','password':GOOD_PASSWORD})
    c.headers['X-CSRF-Token'] = login.json()['csrfToken']
    assert c.get('/api/admin/beta/overview').status_code == 200
    assert c.get('/api/admin/beta/audit').status_code == 200


def test_google_state_and_verified_identity(env, monkeypatch):
    import google_login
    monkeypatch.setenv('APPROVAL_BETA_ENABLED','true')
    monkeypatch.setenv('GOOGLE_OAUTH_ENABLED','true')
    monkeypatch.setenv('GOOGLE_CLIENT_ID','test-client')
    monkeypatch.setenv('GOOGLE_CLIENT_SECRET','test-secret')
    monkeypatch.setenv('GOOGLE_REDIRECT_URI','http://localhost/api/auth/google/callback')
    with env['Maker']() as s:
        s.add(beta.BetaControl(id=1, registration_open=True, generation_enabled=False)); s.commit()
    c = env['client']
    # A browser NAVIGATES to the callback, so a failure has to come back as a
    # redirect into the app carrying a reason. A JSON body renders as a blank
    # page, which is what a rejected sign-in used to look like.
    wrong = c.get('/api/auth/google/callback?state=wrong&code=test',
                  follow_redirects=False)
    assert wrong.status_code == 303
    assert wrong.headers['location'] == '/?signin=expired'
    result = c.get('/api/auth/google/start', follow_redirects=False)
    assert result.status_code == 303
    from urllib.parse import urlsplit, parse_qs
    params = parse_qs(urlsplit(result.headers['location']).query)
    assert params['code_challenge_method'] == ['S256']
    nonce = params['nonce'][0]
    class TokenResponse:
        def raise_for_status(self): pass
        def json(self): return {'id_token':'signed-test-token'}
    monkeypatch.setattr(google_login.httpx, 'post', lambda *a, **k: TokenResponse())
    monkeypatch.setattr(google_login.id_token, 'verify_oauth2_token', lambda *a, **k: {'sub':'google-sub','email':'verified@example.com','email_verified':True,'iss':'https://accounts.google.com','nonce':nonce})
    callback = '/api/auth/google/callback?state=' + params['state'][0] + '&code=test'
    result = c.get(callback, follow_redirects=False)
    assert result.status_code == 303
    assert c.get('/api/auth/me').json()['user']['betaStatus'] == 'application_required'
    # Replaying a spent state signs nobody in a second time. Still refused,
    # now as a redirect rather than as a JSON body.
    replay = c.get(callback, follow_redirects=False)
    assert replay.status_code == 303
    assert replay.headers['location'] == '/?signin=expired'
