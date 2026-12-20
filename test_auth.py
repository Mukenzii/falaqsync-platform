import http.client
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from http.server import ThreadingHTTPServer
import auth
import server
import import_catalog

class AuthTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup)
        root=Path(temp.name)
        for module in (auth,server,import_catalog):
            p=patch.object(module,'DATA',root);p.start();self.addCleanup(p.stop)
        auth.ATTEMPTS.clear()
        import_catalog.save('catalog.json',{'products':[]})
        self.http=ThreadingHTTPServer(('127.0.0.1',0),server.Handler)
        self.port=self.http.server_address[1]
        p=patch.object(server,'PORT',self.port);p.start();self.addCleanup(p.stop)
        self.thread=threading.Thread(target=lambda:self.http.serve_forever(poll_interval=.01),daemon=True);self.thread.start()
        self.addCleanup(self.stop)
        self.password='long-test-password-9836'

    def stop(self):
        self.http.shutdown();self.http.server_close();self.thread.join()

    def req(self,path,body=None,cookie=None,origin=True):
        connection=http.client.HTTPConnection('127.0.0.1',self.port)
        headers={}
        if body is not None:
            headers={'Content-Type':'application/json','X-Local-Request':'catalog'}
            if origin:headers['Origin']=f'http://127.0.0.1:{self.port}'
        if cookie:headers['Cookie']=cookie
        connection.request('POST' if body is not None else 'GET',path,json.dumps(body) if body is not None else None,headers)
        r=connection.getresponse();data=r.read();result=(r.status,dict(r.getheaders()),data);connection.close();return result

    def admin(self,username='owner'):
        s=auth.store();auth.new_user(s,{'username':username,'name':username,'password':self.password},'admin');import_catalog.save('accounts.json',s)
        status,headers,data=self.req('/api/auth/login',{'username':username,'password':self.password})
        self.assertEqual(status,200)
        return json.loads(data),headers.get('Set-Cookie','').split(';')[0]

    def add(self,cookie,username='employee',**extra):
        return self.req('/api/auth/users/create',{'username':username,'name':'Xodim','password':self.password,**extra},cookie)

    def test_private_pages_and_all_api_operations_require_login(self):
        self.assertEqual(self.req('/')[0],303)
        self.assertEqual(self.req('/api/catalog')[0],401)
        self.assertEqual(self.req('/api/fbs/sync',{})[0],401)
        self.assertEqual(self.req('/api/selection',{'keys':[]})[0],401)
        self.assertEqual(self.req('/login')[0],200)

    def test_no_public_registration(self):
        self.assertNotEqual(self.req('/register')[0],200)
        self.assertEqual(self.req('/api/auth/register',{'username':'intruder','name':'X','password':self.password})[0],401)
        self.assertEqual(self.req('/api/auth/users/create',{'username':'intruder','name':'X','password':self.password})[0],403)
        self.assertFalse(auth.store()['users'])
        self.assertNotIn(b'register',self.req('/login')[2])

    def test_secure_storage_and_cookie(self):
        data,cookie=self.admin()
        self.assertEqual(data['user']['role'],'admin')
        self.assertEqual(self.req('/api/catalog',cookie=cookie)[0],200)
        stored=(auth.DATA/'accounts.json').read_text()
        self.assertNotIn(self.password,stored);self.assertNotIn(cookie.split('=',1)[1],stored)
        self.assertNotIn('passwordHash',json.dumps(data))
        self.assertIn('HttpOnly',auth.cookie('token'));self.assertIn('SameSite=Strict',auth.cookie('token'))

    def test_only_admin_adds_users(self):
        _,cookie=self.admin()
        status,_,data=self.add(cookie);self.assertEqual(status,200)
        member=json.loads(data)['user'];self.assertEqual(member['role'],'member');self.assertTrue(member['active'])
        status,headers,_=self.req('/api/auth/login',{'username':'employee','password':self.password});self.assertEqual(status,200)
        employee_cookie=headers['Set-Cookie'].split(';')[0]
        self.assertEqual(self.add(employee_cookie,'second')[0],403)
        self.assertEqual(self.req('/api/auth/users',cookie=employee_cookie)[0],403)
        self.assertEqual(self.req('/users',cookie=employee_cookie)[0],403)
        self.assertEqual(self.req('/api/auth/approve',{'id':member['id'],'active':False},employee_cookie)[0],403)
        self.assertEqual(self.req('/api/auth/approve',{'id':member['id'],'active':False},cookie)[0],200)
        self.assertEqual(self.req('/api/catalog',cookie=employee_cookie)[0],401)
        self.assertEqual(self.req('/api/auth/login',{'username':'employee','password':self.password})[0],403)

    def test_admin_can_add_admin_but_not_unknown_role(self):
        _,cookie=self.admin()
        self.assertEqual(self.add(cookie,'boss',role='admin')[0],200)
        self.assertEqual(self.add(cookie,'root',role='superuser')[0],400)
        self.assertEqual(self.add(cookie,'OWNER')[0],400)

    def test_injection_like_input_is_rejected(self):
        _,cookie=self.admin()
        for username in ("admin' OR '1'='1","x\"; DROP TABLE users;--","a b",'<script>','../../etc','x'*300,['owner'],{'$ne':''}):
            self.assertEqual(self.add(cookie,username)[0],400,username)
        for name in ('<img src=x onerror=alert(1)>','a"b','line\nbreak','x'*101,''):
            self.assertEqual(self.req('/api/auth/users/create',{'username':'safe','name':name,'password':self.password},cookie)[0],400,name)
        self.assertEqual(self.add(cookie,'weak',password='short')[0],400)
        self.assertEqual(self.add(cookie,'weak',password=['x'*10])[0],400)
        for username in ("owner' OR '1'='1",{'$ne':None},"owner'--"):
            self.assertEqual(self.req('/api/auth/login',{'username':username,'password':"' OR '1'='1"})[0],400)
        self.assertEqual(len(auth.store()['users']),1)

    def test_logout_revokes_existing_session(self):
        _,cookie=self.admin();self.assertEqual(self.req('/api/auth/logout',{},cookie)[0],200)
        self.assertEqual(self.req('/api/catalog',cookie=cookie)[0],401)

    def test_session_expiration_and_forgery(self):
        _,cookie=self.admin();s=auth.store()
        for value in s['sessions'].values():value['expires']=time.time()-1
        import_catalog.save('accounts.json',s)
        self.assertEqual(self.req('/api/catalog',cookie=cookie)[0],401)
        self.assertEqual(self.req('/api/catalog',cookie='nashr_session=forged')[0],401)

    def test_wrong_password_and_case_insensitive_login(self):
        self.admin()
        self.assertEqual(self.req('/api/auth/login',{'username':'owner','password':'wrong'})[0],400)
        self.assertEqual(self.req('/api/auth/login',{'username':'OWNER','password':self.password})[0],200)

    def test_csrf_and_rate_limit_including_localhost(self):
        self.assertEqual(self.req('/api/auth/login',{},origin=False)[0],403)
        for ip in ('192.0.2.1','127.0.0.1'):
            for _ in range(10):auth.throttle(ip)
            with self.assertRaises(RuntimeError):auth.throttle(ip)

    def test_admin_deletes_users_but_not_self_or_last_admin(self):
        owner,cookie=self.admin()
        member=json.loads(self.add(cookie)[2])['user']
        status,headers,_=self.req('/api/auth/login',{'username':'employee','password':self.password})
        employee_cookie=headers['Set-Cookie'].split(';')[0]
        self.assertEqual(self.req('/api/auth/users/delete',{'id':owner['user']['id']},employee_cookie)[0],403)
        self.assertEqual(self.req('/api/auth/users/delete',{'id':owner['user']['id']},cookie)[0],400)
        self.assertEqual(self.req('/api/auth/users/delete',{'id':['x']},cookie)[0],400)
        self.assertEqual(self.req('/api/auth/users/delete',{'id':member['id']},cookie)[0],200)
        self.assertEqual(self.req('/api/catalog',cookie=employee_cookie)[0],401)
        self.assertEqual(self.req('/api/auth/login',{'username':'employee','password':self.password})[0],400)
        self.assertEqual([u['username'] for u in auth.store()['users']],['owner'])
