import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import production
import runtime
import import_catalog
import auth
from storage_lock import workspace_lock


class ProductionTests(unittest.TestCase):
    def setUp(self):
        self.env=patch.dict(os.environ, {'NASHR_PUBLIC_ORIGIN':'', 'NASHR_BACKGROUND_SYNC':'0', 'NASHR_STOCK_SYNC_VERIFIED':'0'})
        self.env.start();self.addCleanup(self.env.stop)

    def request(self,path='/login',method='GET',body=b'',**overrides):
        environ={'REQUEST_METHOD':method,'PATH_INFO':path,'HTTP_HOST':f'127.0.0.1:{production.server.PORT}',
                 'REMOTE_ADDR':'127.0.0.1','wsgi.url_scheme':'http','wsgi.input':io.BytesIO(body),
                 'CONTENT_LENGTH':str(len(body))}
        environ.update(overrides);result={}
        def start(status,headers):result.update(status=int(status.split()[0]),headers=dict(headers))
        result['body']=b''.join(production.application(environ,start));return result

    def test_presence_check_requires_login_and_same_origin(self):
        headers={'HTTP_ORIGIN':f'http://127.0.0.1:{production.server.PORT}',
                 'HTTP_X_LOCAL_REQUEST':'catalog','CONTENT_TYPE':'application/json'}
        with patch.object(auth,'current',return_value=None), patch.object(production.server.marketplace_presence,'check') as check:
            self.assertEqual(self.request('/api/marketplaces/check','POST',b'{}',**headers)['status'],401)
            check.assert_not_called()
        with patch.object(auth,'current',return_value={'role':'admin'}), patch.object(production.server.marketplace_presence,'check',return_value={'checks':[],'products':[]}) as check:
            self.assertEqual(self.request('/api/marketplaces/check','POST',b'{}',**headers)['status'],200)
            self.assertEqual(self.request('/api/marketplaces/check','POST',b'{}',**dict(headers,HTTP_ORIGIN='https://evil.test'))['status'],403)
            self.assertEqual(check.call_count,1)

    def test_sales_reports_require_auth_and_same_origin(self):
        headers={'HTTP_ORIGIN':f'http://127.0.0.1:{production.server.PORT}', 'HTTP_X_LOCAL_REQUEST':'catalog','CONTENT_TYPE':'application/json'}
        with patch.object(auth,'current',return_value=None),patch.object(production.server.sales_dashboard,'refresh') as refresh:
            self.assertEqual(self.request('/api/sales')['status'],401)
            self.assertEqual(self.request('/api/sales/refresh','POST',b'{"market":"uzum"}',**headers)['status'],401)
            refresh.assert_not_called()
        with patch.object(auth,'current',return_value={'role':'admin'}),patch.object(production.server.sales_dashboard,'refresh') as refresh,patch.object(production.server.sales_dashboard,'public_state',return_value={'market':'uzum'}):
            self.assertEqual(self.request('/api/sales/refresh','POST',b'{"market":"uzum"}',**headers)['status'],200)
            self.assertEqual(self.request('/api/sales/refresh','POST',b'{"market":"uzum"}',**dict(headers,HTTP_ORIGIN='https://evil.test'))['status'],403)
            self.assertEqual(refresh.call_count,1)

    def test_book_report_auth_and_validation(self):
        with patch.object(auth,'current',return_value=None):
            self.assertEqual(self.request('/api/sales/book')['status'],401)
        with patch.object(auth,'current',return_value={'role':'admin'}),patch.object(production.server.sales_dashboard,'public_book',return_value={'book':{'title':'test'}}) as book,patch.object(production.server.sales_dashboard,'refresh') as refresh:
            self.assertEqual(self.request('/api/sales/book',QUERY_STRING='market=uzum&book=1%3A1&period=weekly')['status'],200)
            self.assertEqual(book.call_args.args,('uzum','1:1'))
            self.assertEqual(self.request('/api/sales/book',QUERY_STRING='market=uzum&book=1%3A1&period=custom&dateFrom=invalid')['status'],400)
            refresh.assert_not_called()

    def test_static_health_head_and_host(self):
        self.assertEqual(self.request()['status'],200)
        self.assertIn(b'Tizimga kirish',self.request()['body'])
        self.assertEqual(self.request('/healthz')['status'],200)
        self.assertEqual(self.request(method='HEAD')['body'],b'')
        self.assertEqual(self.request(HTTP_HOST='evil.test')['status'],403)
        self.assertEqual(self.request(method='DELETE')['status'],405)

    def test_https_origin_and_secure_cookie(self):
        with patch.dict(os.environ,{'NASHR_PUBLIC_ORIGIN':'https://books.example.test'}):
            self.assertIn('; Secure',auth.cookie('test'))
            self.assertIn('; Secure',auth.cookie(clear=True))
            self.assertEqual(self.request(HTTP_HOST='books.example.test')['status'],403)
            result=self.request(HTTP_HOST='books.example.test',**{'wsgi.url_scheme':'https'})
            self.assertEqual(result['status'],200)
            self.assertIn('Strict-Transport-Security',result['headers'])
        self.assertNotIn('; Secure',auth.cookie('test'))
        with patch.dict(os.environ,{'NASHR_PUBLIC_ORIGIN':'http://books.example.test'}):
            with self.assertRaises(ValueError):runtime.public_origin()

    def test_body_limits_invalid_json_and_csrf(self):
        self.assertEqual(self.request(method='POST',CONTENT_LENGTH=str(production.MAX_BODY+1))['status'],413)
        self.assertEqual(self.request(method='POST',CONTENT_LENGTH='-1')['status'],400)
        self.assertEqual(self.request(method='POST',CONTENT_LENGTH='5')['status'],400)
        self.assertEqual(self.request('/api/auth/login',method='POST',body=b'{}')['status'],403)
        headers={'HTTP_ORIGIN':f'http://127.0.0.1:{production.server.PORT}',
                 'HTTP_X_LOCAL_REQUEST':'catalog','CONTENT_TYPE':'application/json'}
        self.assertEqual(self.request('/api/auth/login',method='POST',body=b'{bad',**headers)['status'],400)

    def test_unauthenticated_routes_and_error_redaction(self):
        self.assertEqual(self.request('/api/catalog')['status'],401)
        self.assertEqual(self.request('/')['status'],303)
        with self.assertLogs('nashr',level='ERROR'), patch.object(production.Request,'do_GET',side_effect=RuntimeError('secret-example')):
            result=self.request()
        self.assertEqual(result['status'],500)
        self.assertNotIn(b'secret-example',result['body'])

    def test_no_network_without_live_stock_verification(self):
        with patch.object(production.server.fbs,'settings',return_value={'enabled':True}), patch.object(production.server.fbs,'stock_source') as network:
            self.assertEqual(production.server.fbs.sync()['status'],'disabled')
            network.assert_not_called()
        with self.assertRaises(ValueError):production.server.fbs.configure({'enabled':True},{})
        self.assertFalse(runtime.background_enabled())

    def test_atomic_save_failure_preserves_old_data_and_permissions(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(import_catalog,'DATA',Path(directory)):
            import_catalog.save('test.json',{'version':1})
            with patch.object(import_catalog.os,'replace',side_effect=OSError('disk failure')):
                with self.assertRaises(OSError):import_catalog.save('test.json',{'version':2})
            self.assertEqual(json.loads((Path(directory)/'test.json').read_text()),{'version':1})
            self.assertEqual((Path(directory)/'test.json').stat().st_mode & 0o777,0o600)
            self.assertEqual(len(list(Path(directory).iterdir())),1)
            with self.assertRaises(ValueError):import_catalog.save('../escape.json',{})

    def test_exclusive_workspace_lock(self):
        with tempfile.TemporaryDirectory() as directory:
            with workspace_lock(Path(directory)):
                with self.assertRaises(RuntimeError):
                    with workspace_lock(Path(directory)):pass
            with workspace_lock(Path(directory)):pass

    def test_wsgi_login_private_catalog_and_logout(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            with patch.object(auth,'DATA',root), patch.object(import_catalog,'DATA',root), patch.object(production.server,'DATA',root):
                auth.ATTEMPTS.clear()
                state={'users':[], 'sessions':{}}
                auth.new_user(state,{'username':'owner','name':'Owner','password':'test-password-8765'},'admin')
                import_catalog.save('accounts.json',state)
                import_catalog.save('catalog.json',{'products':[]})
                headers={'HTTP_ORIGIN':f'http://127.0.0.1:{production.server.PORT}',
                         'HTTP_X_LOCAL_REQUEST':'catalog','CONTENT_TYPE':'application/json'}
                login=self.request('/api/auth/login',method='POST',body=json.dumps({'username':'owner','password':'test-password-8765'}).encode(),**headers)
                self.assertEqual(login['status'],200)
                cookie=login['headers']['Set-Cookie'].split(';')[0]
                self.assertEqual(self.request('/api/catalog',HTTP_COOKIE=cookie)['status'],200)
                self.assertEqual(self.request('/api/auth/logout',method='POST',body=b'{}',HTTP_COOKIE=cookie,**headers)['status'],200)
                self.assertEqual(self.request('/api/catalog',HTTP_COOKIE=cookie)['status'],401)


    def test_domain_and_ip_hosts_are_allowed_but_other_hosts_are_not(self):
        with patch.dict(os.environ,{'NASHR_PUBLIC_ORIGIN':'https://falaqsync.uz','NASHR_ADDITIONAL_ORIGINS':'https://8.8.8.8'}):
            for host in ('falaqsync.uz','8.8.8.8'):
                self.assertEqual(self.request(HTTP_HOST=host,**{'wsgi.url_scheme':'https'})['status'],200)
            self.assertEqual(self.request(HTTP_HOST='evil.example',**{'wsgi.url_scheme':'https'})['status'],403)

    def test_domain_login_keeps_secure_cookie_and_csrf_validation(self):
        with patch.dict(os.environ,{'NASHR_PUBLIC_ORIGIN':'https://falaqsync.uz','NASHR_ADDITIONAL_ORIGINS':'https://8.8.8.8'}),patch.object(auth,'login',return_value=({'ok':True},'synthetic-session')) as login:
            headers={'HTTP_HOST':'falaqsync.uz','HTTP_ORIGIN':'https://falaqsync.uz','HTTP_X_LOCAL_REQUEST':'catalog','CONTENT_TYPE':'application/json','wsgi.url_scheme':'https'}
            result=self.request('/api/auth/login',method='POST',body=b'{}',**headers)
            self.assertEqual(result['status'],200)
            self.assertIn('; Secure',result['headers']['Set-Cookie'])
            login.assert_called_once()
            login.reset_mock();headers['HTTP_ORIGIN']='https://evil.example'
            self.assertEqual(self.request('/api/auth/login',method='POST',body=b'{}',**headers)['status'],403)
            login.assert_not_called()

    def test_cross_host_post_is_rejected_even_between_allowed_origins(self):
        with patch.dict(os.environ,{'NASHR_PUBLIC_ORIGIN':'https://falaqsync.uz','NASHR_ADDITIONAL_ORIGINS':'https://8.8.8.8'}):
            headers={'HTTP_HOST':'falaqsync.uz','HTTP_ORIGIN':'https://8.8.8.8','HTTP_X_LOCAL_REQUEST':'catalog','CONTENT_TYPE':'application/json','wsgi.url_scheme':'https'}
            self.assertEqual(self.request('/api/auth/login',method='POST',body=b'{}',**headers)['status'],403)

    def test_additional_origins_are_explicit_https_only(self):
        for extra in ('http://falaqsync.uz','https://falaqsync.uz/path','https://*.falaqsync.uz','https://user:pass@falaqsync.uz'):
            with self.subTest(origin=extra),patch.dict(os.environ,{'NASHR_PUBLIC_ORIGIN':'https://8.8.8.8','NASHR_ADDITIONAL_ORIGINS':extra}):
                with self.assertRaises(ValueError):runtime.public_origins()


class ProxyConfigurationTests(unittest.TestCase):
    def test_default_remains_loopback_and_untrusted(self):
        with patch.dict(os.environ, {'NASHR_BIND_HOST':'127.0.0.1','NASHR_PUBLIC_ORIGIN':''}):
            self.assertEqual(runtime.transport_options(), {'host':'127.0.0.1'})

    def test_bridge_proxy_is_explicit(self):
        with patch.dict(os.environ, {'NASHR_BIND_HOST':'172.18.0.1','NASHR_TRUSTED_PROXY':'172.18.0.7','NASHR_PUBLIC_ORIGIN':'https://8.8.8.8'}):
            options=runtime.transport_options()
            self.assertEqual(options['host'],'172.18.0.1')
            self.assertEqual(options['trusted_proxy'],'172.18.0.7')
            self.assertEqual(options['trusted_proxy_count'],1)
            self.assertEqual(options['trusted_proxy_headers'],{'x-forwarded-proto','x-forwarded-for'})

    def test_public_or_wildcard_bind_is_rejected(self):
        for host in ('0.0.0.0','::','8.8.8.8','224.0.0.1','*'):
            with self.subTest(host=host),patch.dict(os.environ,{'NASHR_BIND_HOST':host}):
                with self.assertRaises(ValueError):runtime.transport_options()

    def test_wildcard_proxy_is_rejected(self):
        with patch.dict(os.environ,{'NASHR_BIND_HOST':'127.0.0.1','NASHR_TRUSTED_PROXY':'*','NASHR_PUBLIC_ORIGIN':'https://8.8.8.8'}):
            with self.assertRaises(ValueError):runtime.transport_options()
