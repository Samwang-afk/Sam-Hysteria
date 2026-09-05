"""Run: python backend/check_portal.py. Uses a temporary DB and fake SMTP only."""
import concurrent.futures
import http.client
import json
import os
import re
import sys
import tempfile
import threading
import time
import urllib.parse
from contextlib import closing
from unittest.mock import patch

import control
import portal


def rejects(callback, status=None):
    try:
        callback()
    except (portal.Error, control.ActivationError, ValueError) as error:
        if status is not None:
            assert error.status == status
    else:
        raise AssertionError('Unsafe operation succeeded')


def run():
    with tempfile.TemporaryDirectory() as directory:
        cfg = {'db':os.path.join(directory, 'test.db'), 'portal_origin':'https://united.example.com',
               'api_host':'api.example.com', 'admin_host':'admin.example.com', 'download_host':'download.example.com',
               'admin_origin':'https://admin.example.com', 'sni':'example.com', 'support_email':'support@example.com',
               'mail':{'host':'smtp.example.com','from':'accounts@example.com','username':'test','password_file':'not-used'}}
        admin_password = control.init_db(cfg['db'])
        service = portal.Portal(control, cfg, b'x'*32)
        messages = []
        def send(_self, recipient, token):
            messages.append((recipient, token))
        with patch.object(portal.Portal, 'send_mail', send):
            service.admin_action('create', {'name':'alice','quota_gb':'250'})
            with service.db() as db:
                account = db.execute("SELECT * FROM accounts WHERE name = 'alice'").fetchone()
            identity = account['name'] + '#' + account['tag']
            account_id = account['id']
            assert service.profile(account, 'unused')['subscription']['quota_bytes'] == 0
            control.account_topup(cfg['db'], account_id, 250 * 1024 ** 3)
            old_credential = 'A'*43
            control.credential_import(cfg['db'], 'alice', 'shadowrocket_old_device', 'shadowrocket', old_credential)
            service.request_mail(account_id, 'alice@example.com', 'claim')
            token = messages[-1][1]
            with service.db() as db:
                assert db.execute('SELECT token_hash FROM portal_mail_tokens').fetchone()[0] != token.encode()
            rejects(lambda: service.finish_mail(token, 'short'))
            service.finish_mail(token, 'first-password')
            assert control.verify_account_password(cfg['db'], account['name'], account['tag'], 'first-password') == account_id
            assert control.authenticate(cfg['db'], old_credential)
            rejects(lambda: service.finish_mail(token, 'another-password'))
            rejects(lambda: service.request_mail(account_id, 'attacker@example.com', 'claim'), 409)
            session = service.login(identity, 'first-password')
            assert service.session(session)['id'] == account_id
            url = service.subscription(account_id)
            assert service.subscription(account_id) == url
            assert control.authenticate(cfg['db'], url.rsplit('/',1)[1])
            rotated = service.subscription(account_id, True)
            assert rotated != url and not control.authenticate(cfg['db'], url.rsplit('/',1)[1])
            assert control.authenticate(cfg['db'], old_credential)
            service.request_mail(account_id, 'alice@example.com', 'reset')
            reset = messages[-1][1]
            # Two simultaneous uses must have exactly one winner.
            def consume():
                try:
                    service.finish_mail(reset, 'second-password')
                    return True
                except portal.Error:
                    return False
            with concurrent.futures.ThreadPoolExecutor(2) as pool:
                assert sum(pool.map(lambda _: consume(), range(2))) == 1
            rejects(lambda: service.session(session), 401)
            assert control.authenticate(cfg['db'], rotated.rsplit('/',1)[1])
            with service.db() as db:
                db.execute('DELETE FROM portal_limits')
            service.request_mail(account_id, 'new@example.com', 'email')
            email_token = messages[-1][1]
            service.finish_mail(email_token, None)
            assert service.profile(account, 'unused')['email'] == 'new@example.com'
            service.request_mail(account_id, 'new@example.com', 'reset')
            expired = messages[-1][1]
            with service.db() as db:
                db.execute('UPDATE portal_mail_tokens SET expires_at = 1')
            rejects(lambda: service.finish_mail(expired, 'third-password'))
            # A failed send must not change a password or leave a usable token.
            with patch.object(service, 'send_mail', side_effect=portal.Error('SMTP failed',503)):
                rejects(lambda: service.request_mail(account_id, 'new@example.com', 'reset'), 503)
            assert control.verify_account_password(cfg['db'], account['name'], account['tag'], 'second-password') == account_id
            with service.db() as db:
                assert not db.execute('SELECT 1 FROM portal_mail_tokens').fetchone()
            unconfigured = portal.Portal(control, {**cfg,'mail':{}}, b'x'*32)
            rejects(lambda: unconfigured.request_mail(account_id, 'new@example.com','reset'),503)
            # Password changes through legacy paths invalidate Portal sessions too.
            session = service.login(identity, 'second-password')
            control.account_set_password(cfg['db'], account_id, 'third-password')
            rejects(lambda: service.session(session),401)
            # HTTP integration, including host isolation and existing admin CSRF.
            server = control.LimitedHTTPServer(('127.0.0.1',0), control.make_handler(cfg,b'x'*32,True,control.NodeRuntimeState()))
            thread = threading.Thread(target=server.serve_forever,daemon=True)
            thread.start()
            def request(path, data=None, cookie='', csrf='', origin=None, host='united.example.com', address='192.0.2.3'):
                connection = http.client.HTTPConnection(*server.server_address,timeout=10)
                headers = {'Host':host,'X-Real-IP':address,'X-Forwarded-Proto':'https','Cookie':cookie,'X-CSRF-Token':csrf}
                body = None
                if data is not None:
                    headers.update({'Origin':origin or cfg['portal_origin'],'Content-Type':'application/json'})
                    body = json.dumps(data)
                connection.request('POST' if data is not None else 'GET',path,body,headers)
                response = connection.getresponse()
                result = (response.status,dict(response.getheaders()),response.read())
                connection.close()
                return result
            try:
                for retired in ('/v1/activate', '/api/v2/session/upgrade', '/api/v2/account/claim', '/api/v2/account/claim/migration'):
                    assert request(retired, {}, host=cfg['api_host'])[0] == 410, retired
                status, headers, _ = request('/ios/', host=cfg['download_host'])
                assert status == 302 and headers['Location'].endswith('/portal#devices')
                status, headers, body = request('/portal', host=cfg['download_host'])
                assert status == 302 and headers['Location'] == cfg['portal_origin'] + '/'
                assert headers['Cache-Control'] == 'no-store' and body == b''
                assert request('/')[0] == 200
                for asset in portal.ASSETS:
                    assert request(asset)[0] == 200, asset
                assert request('/portal-api/documentation')[0] == 200
                assert request('/admin/',host='united.example.com')[0] == 421
                assert request('/portal-api/profile',host='api.example.com')[0] == 404
                assert request('/portal-api/profile')[0] == 401
                assert request('/portal-api/login',{'identity':identity,'password':'third-password'},origin='https://evil.example')[0] == 403
                status,headers,_ = request('/portal-api/login',{'identity':identity,'password':'third-password'})
                assert status == 200 and 'HttpOnly' in headers['Set-Cookie'] and 'Secure' in headers['Set-Cookie']
                cookie = headers['Set-Cookie'].split(';')[0]
                status,_,body = request('/portal-api/profile',cookie=cookie)
                data = json.loads(body)
                assert status == 200 and data['email'] == 'new@example.com'
                assert b'password_hash' not in body and old_credential.encode() not in body
                assert request('/portal-api/subscription',{},cookie=cookie)[0] == 403
                assert request('/portal-api/subscription',{},cookie=cookie,csrf=data['csrf'])[0] == 200
                assert request('/portal-api/logout',{},cookie=cookie,csrf=data['csrf'])[0] == 200
                assert request('/portal-api/profile',cookie=cookie)[0] == 401
                # Admin methods cannot be reached as public Portal endpoints.
                assert request('/admin/portal/create',{},cookie=cookie)[0] == 421
                def admin_request(path, data=None, cookie=''):
                    connection = http.client.HTTPConnection(*server.server_address,timeout=10)
                    headers = {'Host':cfg['admin_host'],'X-Real-IP':'192.0.2.3','X-Forwarded-Proto':'https','Origin':cfg['admin_origin'],'Cookie':cookie,'Content-Type':'application/x-www-form-urlencoded'}
                    connection.request('POST' if data is not None else 'GET',path,urllib.parse.urlencode(data) if data is not None else None,headers)
                    response = connection.getresponse()
                    result = response.status,response.getheaders(),response.read()
                    connection.close()
                    return result
                assert admin_request('/admin/portal')[0] == 302
                status,headers,_ = admin_request('/admin/login',{'username':control.ADMIN_USERNAME,'password':admin_password})
                assert status == 303
                admin_cookie = next(value.split(';')[0] for key,value in headers if key == 'Set-Cookie' and value.startswith('sam_admin=') and 'Max-Age=0' not in value)
                status,_,body = admin_request('/admin/portal',cookie=admin_cookie)
                assert status == 200 and b'new@example.com' in body
                csrf = re.search(rb'name="csrf" value="([^"]+)"',body).group(1).decode()
                assert admin_request('/admin/portal/create',{'name':'charlie','quota_gb':'100','csrf':'wrong'},admin_cookie)[0] == 403
                assert admin_request('/admin/portal/create',{'name':'charlie','quota_gb':'100','csrf':csrf},admin_cookie)[0] == 303
                status,_,body = admin_request('/admin/account/'+str(account_id),cookie=admin_cookie)
                assert status == 200 and b'/migration-code' not in body and b'/admin/portal/reset' in body
                assert admin_request('/admin/portal/reset',{'account_id':str(account_id),'csrf':csrf},admin_cookie)[0] == 303
                assert messages[-1][0] == 'new@example.com'
                with service.db() as db:
                    db.execute("INSERT INTO nodes(id,display_name,server_host,port_start,port_end,sni,key_ref) VALUES ('test','Test','node.test',443,443,'node.test','/fixture/key')")
                long_guide = '线路说明' * 400
                assert admin_request('/admin/portal/node-guide',{'node_id':'test','why':long_guide,'specs':long_guide,'csrf':csrf},admin_cookie)[0] == 303
                with service.db() as db:
                    assert db.execute("SELECT why_text FROM portal_node_guides WHERE node_id = 'test'").fetchone()[0] == long_guide
                    db.execute("UPDATE nodes SET active = 1, selectable = 1 WHERE id = 'test'")
                native = {'identity': identity, 'password': 'third-password', 'device_id': 'native-http-device-01', 'device_auth': control.secrets.token_urlsafe(32), 'platform': 'android', 'client_version': '0.2.8', 'device_name': 'OnePlus 15'}
                for index in range(6):
                    bad = {**native, 'identity': f'attacker{index}#1234', 'password': 'incorrect-password'}
                    for _ in range(5):
                        assert request('/api/v2/session/login', bad, host=cfg['api_host'], address=f'192.0.2.{10 + index}')[0] == 401
                    assert request('/api/v2/session/login', bad, host=cfg['api_host'], address=f'192.0.2.{10 + index}')[0] == 429
                status, _, body = request('/api/v2/session/login', native, host=cfg['api_host'])
                assert status == 200, body
                with patch.object(control, 'MAX_ACTIVE_ACCOUNT_DEVICES', 1):
                    assert request('/api/v2/session/login', {**native, 'device_id': 'over-limit-device-01'}, host=cfg['api_host'])[0] == 409
                    assert request('/api/v2/session/login', native, host=cfg['api_host'])[0] == 200
                assert json.loads(body)['subscription']['period_end_ts'] > time.time()
                with service.db() as db:
                    assert db.execute('SELECT display_name FROM devices WHERE id = ?', (native['device_id'],)).fetchone()[0] == 'OnePlus 15'
                service.device_action(account_id, native['device_id'], 'rename', 'Travel phone')
                assert request('/api/v2/session/login', native, host=cfg['api_host'])[0] == 200
                with service.db() as db:
                    assert db.execute('SELECT display_name FROM devices WHERE id = ?', (native['device_id'],)).fetchone()[0] == 'Travel phone'
                assert request('/api/v2/session/login', {**native, 'device_name': '\x00bad'}, host=cfg['api_host'])[0] == 401
                service.device_action(account_id, native['device_id'], 'revoke')
                assert request('/api/v2/session/login', native, host=cfg['api_host'])[0] == 401
            finally:
                server.shutdown(); server.server_close(); thread.join()
            # Exhausted users can still read their balance and reach support.
            with service.db() as db:
                db.execute('UPDATE account_plans SET charged_decibytes = ? WHERE account_id = ?', (250*1024**3*10, account_id))
            assert service.profile(account,'unused')['subscription']['status'] == 'quota_exhausted'
            with service.db() as db:
                db.execute('UPDATE account_plans SET charged_decibytes = ?', (100*1024**3*10,))
            rejects(lambda: service.admin_action('create',{'name':'replacement','replace_id':str(account_id),'transfer':'yes'}))
            service.admin_action('create',{'name':'replacement','replace_id':str(account_id)})
            rejects(lambda: service.login(identity,'third-password'),401)
            assert not control.authenticate(cfg['db'],old_credential)
            assert not control.authenticate(cfg['db'],rotated.rsplit('/',1)[1])
            with service.db() as db:
                replacement = db.execute("SELECT * FROM accounts WHERE name = 'replacement'").fetchone()
            data = service.profile(replacement,'unused')['subscription']
            assert data['quota_bytes'] == data['used_bytes'] == 0
            assert data['status'] == 'plan_inactive'
            service.limit('rate-test',maximum=1)
            rejects(lambda: service.limit('rate-test',maximum=1),429)
        secret_file = os.path.join(directory,'smtp-password')
        with open(secret_file,'w',encoding='utf-8') as destination:
            destination.write('smtp-test-secret')
        smtp = portal.Portal(control,{**cfg,'mail':{**cfg['mail'],'password_file':secret_file}},b'x'*32)
        with patch('portal.smtplib.SMTP_SSL') as transport:
            client = transport.return_value
            client.send_message.return_value = {}
            smtp.send_mail('recipient@example.com','fixture-token')
            sent = client.send_message.call_args.args[0]
            assert sent['Reply-To'] == 'support@example.com'
            assert 'https://united.example.com/#verify=fixture-token' in sent.get_content()
            assert 'smtp-test-secret' not in sent.get_content()
            client.login.assert_called_once_with('test','smtp-test-secret')
        print('portal checks: OK (SMTP mocked; no real emails sent)')


def browser_fixture():
    # Loopback-only, disposable fixture. No SMTP and no production account data.
    with tempfile.TemporaryDirectory() as directory:
        cfg = {'db':os.path.join(directory,'fixture.db'), 'portal_origin':'https://portal.test',
               'api_host':'api.test','admin_host':'admin.test','download_host':'download.test',
               'admin_origin':'https://admin.test','sni':'test'}
        control.init_db(cfg['db'])
        service = portal.Portal(control,cfg,b't'*32)
        service.admin_action('create',{'name':'browser','quota_gb':'250'})
        with service.db() as db:
            db.execute("UPDATE accounts SET tag = '1234' WHERE name = 'browser'")
            row = db.execute("SELECT id FROM accounts WHERE name = 'browser'").fetchone()
            db.execute('INSERT INTO portal_emails VALUES (?, ?, ?)',(row['id'],'browser@example.com',int(time.time())))
            db.execute("INSERT INTO nodes(id,display_name,server_host,port_start,port_end,sni,key_ref) VALUES ('kl','Kuala Lumpur, Malaysia','node.test',443,443,'node.test','/fixture/key')")
            db.execute("INSERT INTO portal_node_guides VALUES ('kl', 'Streaming and downloads <script>must stay text</script>', 'CN2 Carrier 跨国专线')")
        control.account_set_password(cfg['db'],row['id'],'browser-test-password')
        port = int(os.environ.get('SAM_PORTAL_TEST_PORT', '8767'))
        server = control.LimitedHTTPServer(('127.0.0.1',port),control.make_handler(cfg,b't'*32,True,control.NodeRuntimeState()))
        print(f'Browser fixture ready on loopback port {port}',flush=True)
        try:
            server.serve_forever()
        finally:
            server.server_close()


if __name__ == '__main__':
    browser_fixture() if '--serve-browser' in sys.argv else run()
