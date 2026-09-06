"""Run: python backend/check_support.py. Temporary DB, loopback HTTP, fake Resend only."""
import base64
import hashlib
import hmac
import http.client
import json
from pathlib import Path
import re
import tempfile
import threading
import time
import urllib.parse
from unittest.mock import patch

import control
import portal
from check_portal import rejects


def run():
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        secret = 'whsec_plJ3nmyCDGBKInavdOK15jsl'
        (root/'webhook').write_text(secret)
        (root/'api-key').write_text('test-api-key')
        cfg = {'db':str(root/'control.db'), 'portal_origin':'https://portal.test', 'sni':'example.com',
               'api_host':'api.test', 'admin_host':'admin.test', 'download_host':'download.test',
               'admin_origin':'https://admin.test', 'support_email':'support@example.com',
               'resend_receive':{'api_key_file':str(root/'api-key'), 'webhook_secret_file':str(root/'webhook'), 'forward_to':'owner@example.net'}}
        password = control.init_db(cfg['db'])
        service = portal.Portal(control,cfg,b'x'*32)
        # Published Svix vector, independent of our signing implementation.
        assert service.receive_support(b'{"event_type":"ping","data":{"success":true}}',
            {'svix-id':'msg_loFOjxBNrRLzqYUf', 'svix-timestamp':'1731705121',
             'svix-signature':'v1,rAvfW3dJ/X/qxhsaXPOyyCGmRKsaKWcsNccKXlIktD0='},1731705121) == {'ignored':True}
        original = b'From: friend@example.net\r\nSubject: Help\r\n\r\nOriginal message and attachments.\r\n'
        state = {'sent':{}, 'attempts':[], 'fail_send':False, 'raw_status':200, 'raw_size':len(original), 'to':['support@example.com']}

        class Response:
            def __init__(self, status, body, length=None):
                self.status, self.body, self.length = status, body, length
            def read(self, size):
                return self.body[:size]
            def getheader(self, name, default):
                return str(self.length) if name=='Content-Length' and self.length is not None else default

        class HTTPS:
            def __init__(self, host, **kwargs):
                self.host = host
            def request(self, method, path, body=None, headers=None):
                self.method,self.path,self.body,self.headers = method,path,body,headers or {}
            def getresponse(self):
                if self.host=='api.resend.com':
                    assert self.headers['Authorization']=='Bearer test-api-key'
                    if self.method=='GET':
                        email_id=self.path.split('/')[3].split('?')[0]
                        data={'id':email_id, 'from':'Friend <friend@example.net>', 'to':state['to'], 'reply_to':['replies@example.net'],
                              'subject':'<img src=x onerror=alert(1)>', 'text':'<script>mail content</script>', 'message_id':'<original@example.net>',
                              'raw':{'download_url':'https://test.cloudfront.net/raw?Signature='+str(time.time())}}
                    else:
                        assert self.path=='/emails'
                        data=json.loads(self.body)
                        state['attempts'].append(data)
                        key=self.headers['Idempotency-Key']
                        if key in state['sent']:
                            assert state['sent'][key]==data, 'Retry changed its idempotent payload'
                        if state['fail_send']:
                            state['fail_send']=False
                            raise OSError('uncertain send result')
                        state['sent'][key]=data
                        data={'id':'accepted-test-id'}
                    return Response(200,json.dumps(data).encode())
                assert self.host=='test.cloudfront.net' and 'Authorization' not in self.headers
                return Response(state['raw_status'],original,state['raw_size'])
            def close(self):
                pass

        def event(number=1, offset=0):
            email_id=f'00000000-0000-4000-8000-{number:012d}'
            body=json.dumps({'type':'email.received','data':{'email_id':email_id}}).encode()
            stamp=str(int(time.time())+offset)
            signed=b'msg_test.'+stamp.encode()+b'.'+body
            digest=base64.b64encode(hmac.digest(base64.b64decode(secret[6:]),signed,'sha256')).decode()
            return email_id,body,{'svix-id':'msg_test','svix-timestamp':stamp,'svix-signature':'v1,'+digest}

        with patch('portal.http.client.HTTPSConnection',HTTPS):
            email_id,body,headers=event()
            rejects(lambda:service.receive_support(body+b' ',headers),403)
            for offset in (-301,301):
                _,bad,signature=event(offset=offset)
                rejects(lambda:service.receive_support(bad,signature),403)
            assert not state['sent']
            assert service.receive_support(body,headers)=={'ok':True}
            sent=next(iter(state['sent'].values()))
            assert sent['from']=='support@example.com' and sent['to']==['owner@example.net']
            assert base64.b64decode(sent['attachments'][0]['content'])==original
            assert service.receive_support(body,headers)=={'ok':True} and len(state['attempts'])==1
            state['fail_send']=True
            second,body2,headers2=event(2)
            rejects(lambda:service.receive_support(body2,headers2),503)
            with service.db() as db:
                assert db.execute('SELECT forwarded_at FROM support_inbox WHERE email_id=?',(second,)).fetchone()[0] is None
            assert service.receive_support(body2,headers2)=={'ok':True}
            assert state['attempts'][-1]==state['attempts'][-2]
            state['to']=['unrelated@example.com']
            _,other,other_headers=event(3)
            assert service.receive_support(other,other_headers)=={'ignored':True}
            assert len(state['sent'])==2
            state['to']=['support@example.com']
            for url in ('http://test.cloudfront.net/a','https://127.0.0.1/a','https://test.cloudfront.net.evil.test/a','https://user@test.cloudfront.net/a'):
                rejects(lambda:service.support_original({'raw':{'download_url':url}}),503)
            state['raw_status']=302
            rejects(lambda:service.support_original({'raw':{'download_url':'https://test.cloudfront.net/raw'}}),503)
            state['raw_status']=200
            state['raw_size']=25*1024**2
            _,large,large_headers=event(4)
            assert service.receive_support(large,large_headers)=={'ok':True}
            assert 'attachments' not in state['attempts'][-1] and '24 MiB' in state['attempts'][-1]['text']
            state['raw_size']=len(original)

            server=control.LimitedHTTPServer(('127.0.0.1',0),control.make_handler(cfg,b'x'*32,True,control.NodeRuntimeState()))
            thread=threading.Thread(target=server.serve_forever,daemon=True)
            thread.start()
            def request(path, body=None, headers=None, method=None):
                connection=http.client.HTTPConnection(*server.server_address,timeout=10)
                base={'Host':'portal.test','X-Real-IP':'192.0.2.3','X-Forwarded-Proto':'https','Content-Type':'application/json'}
                base.update(headers or {})
                connection.request(method or ('POST' if body is not None else 'GET'),path,body,base)
                response=connection.getresponse()
                result=response.status,response.getheaders(),response.read()
                connection.close()
                return result
            try:
                assert request('/portal-api/resend',body,headers)[0]==200  # Signature, no browser Origin or cookie.
                assert request('/portal-api/resend',body,{**headers,'svix-signature':'v1,invalid'})[0]==403
                assert request('/portal-api/resend',b'x'*65537,headers)[0]==400
                assert request('/portal-api/resend')[0]==405
                assert request('/portal-api/resend',body,{**headers,'Host':'api.test'})[0]!=200
                admin={'Host':'admin.test','Origin':'https://admin.test','Content-Type':'application/x-www-form-urlencoded'}
                form={'email_id':email_id,'body':'Thanks, please retry.'}
                assert request('/admin/portal/support-reply',urllib.parse.urlencode(form),admin)[0]==303
                status,cookies,_=request('/admin/login',urllib.parse.urlencode({'username':control.ADMIN_USERNAME,'password':password}),admin)
                assert status==303
                admin['Cookie']=next(value.split(';')[0] for key,value in cookies if key=='Set-Cookie' and value.startswith('sam_admin=') and 'Max-Age=0' not in value)
                status,_,page=request('/admin/portal',headers=admin)
                assert status==200 and b'<script>mail content' not in page and b'&lt;script&gt;mail content' in page
                csrf=re.search(rb'name="csrf" value="([^"]+)"',page).group(1).decode()
                count=len(state['sent'])
                assert request('/admin/portal/support-reply',urllib.parse.urlencode({**form,'csrf':'wrong'}),admin)[0]==403
                assert request('/admin/portal/support-reply',urllib.parse.urlencode({**form,'csrf':csrf}),{**admin,'Origin':'https://evil.test'})[0]==403
                assert len(state['sent'])==count
                form.update(csrf=csrf,body='已处理，请重试。'*200,to='attacker@example.net')
                assert request('/admin/portal/support-reply',urllib.parse.urlencode(form),admin)[0]==303
                reply=state['attempts'][-1]
                assert reply['to']==['replies@example.net'] and reply['from']=='support@example.com'
                assert reply['headers']['In-Reply-To']=='<original@example.net>'
                assert len(state['sent'])==count+1
                assert request('/admin/portal/support-reply',urllib.parse.urlencode(form),admin)[0]==303
                assert len(state['sent'])==count+1
                rejects(lambda:service.reply_support('missing','text'),404)
                rejects(lambda:service.reply_support(email_id,'x'*2001))
            finally:
                server.shutdown()
                server.server_close()
                thread.join()
    print('Support signature, forwarding, retry, attachments and authenticated reply checks passed (no real email sent)')


if __name__=='__main__':
    run()
