import io
import json
import os
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch
import stores,import_catalog,server,production,ozon,fbs,sync_rules,pricing_settings,publishing,book_drafts,auth

A='aaaaaaaaaaaaaaaa';B='bbbbbbbbbbbbbbbb'
ADMIN={'id':'admin','role':'admin'}
MEMBER={'id':'member','role':'member'}

class StoreTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup);self.root=Path(temp.name)
        for module in (import_catalog,server,ozon,fbs,sync_rules,pricing_settings,publishing,book_drafts,auth):
            p=patch.object(module,'DATA',self.root);p.start();self.addCleanup(p.stop)
        env=patch.dict(os.environ,{'NASHR_ENV_FILE':'/dev/null','OZON_CLIENT_ID':'100','OZON_API_KEY':'default-test-key','NASHR_PUBLIC_ORIGIN':''})
        env.start();self.addCleanup(env.stop)
        self.registry={'revision':0,'stores':[{'id':A,'name':'Noma','clientId':'200','apiKey':'noma-test-secret','currency':'UZS'},{'id':B,'name':'Marjon','clientId':'300','apiKey':'marjon-test-secret','currency':'RUB'}],'assignments':{'shop:2':A}}
        import_catalog.save(stores.REGISTRY,self.registry)
        self.catalog={'products':[{'key':'shop:1','title':'Book one','shopId':1,'shopName':'Uzum','skuList':[{'skuId':11}]},{'key':'shop:2','title':'Book two','shopId':1,'shopName':'Uzum','skuList':[{'skuId':22}]}],'shops':[{'id':1,'name':'Uzum'}]}
        import_catalog.save('catalog.json',self.catalog)
        import_catalog.save('selection.json',{'keys':['shop:1','shop:2']})

    def req(self,path,actor=ADMIN,body=None,store='default'):
        content=json.dumps(body).encode() if body is not None else b''
        environ={'REQUEST_METHOD':'POST' if body is not None else 'GET','PATH_INFO':path,'HTTP_HOST':f'127.0.0.1:{server.PORT}',
                 'HTTP_ORIGIN':f'http://127.0.0.1:{server.PORT}','HTTP_X_LOCAL_REQUEST':'catalog','HTTP_X_OZON_STORE':store,
                 'CONTENT_TYPE':'application/json','CONTENT_LENGTH':str(len(content)),'wsgi.url_scheme':'http','wsgi.input':io.BytesIO(content)}
        result={}
        with patch.object(auth,'current',return_value=actor):
            raw=b''.join(production.application(environ,lambda status,headers:result.update(status=int(status[:3]))))
        result['body']=json.loads(raw) if raw.startswith(b'{') else raw
        return result

    def test_state_and_credentials_are_isolated_and_context_restored(self):
        import_catalog.save('fbs-settings.json',{'enabled':False,'mappings':[],'revision':7})
        with stores.scope(A):
            self.assertEqual(import_catalog.config()['OZON_CLIENT_ID'],'200')
            import_catalog.save('fbs-settings.json',{'enabled':False,'mappings':[],'revision':8})
            import_catalog.save('publish-review.json',{'token':'a-token'})
        with stores.scope(B):
            self.assertEqual(fbs.settings()['revision'],0)
            self.assertEqual(ozon.read('publish-review.json',{}),{})
            self.assertEqual(pricing_settings.load()['currency'],'RUB')
        self.assertEqual(fbs.settings()['revision'],7)
        self.assertEqual(stores.current(),'default')
        self.assertEqual(import_catalog.config()['OZON_CLIENT_ID'],'100')
        self.assertEqual((self.root/stores.REGISTRY).stat().st_mode & 0o777,0o600)

    def test_context_is_thread_local(self):
        def run(sid):
            with stores.scope(sid):return stores.file_name('publish-history.json'),import_catalog.config()['OZON_CLIENT_ID']
        with ThreadPoolExecutor(2) as pool:results=list(pool.map(run,[A,B]))
        self.assertEqual(results,[(f'store-{A}-publish-history.json','200'),(f'store-{B}-publish-history.json','300')])
        self.assertEqual(stores.current(),'default')

    def test_catalog_and_selection_follow_admin_assignments(self):
        default=self.req('/api/catalog')['body']
        self.assertEqual([p['key'] for p in default['products']],['shop:1'])
        self.assertEqual(default['selection']['keys'],['shop:1'])
        result=self.req('/api/catalog',store=A)['body']
        self.assertEqual([p['key'] for p in result['products']],['shop:2'])
        self.assertEqual(result['totalProducts'],1)
        self.assertEqual(result['selection']['keys'],[])
        self.assertEqual(result['ozonStore']['name'],'Noma')

    def test_only_admin_can_connect_or_assign_and_secrets_are_never_returned(self):
        for actor in (None,MEMBER):
            expected=401 if actor is None else 403
            for endpoint in ('connect','assign'):
                self.assertEqual(self.req('/api/stores/'+endpoint,actor,{'revision':0})['status'],expected)
        response=self.req('/api/stores',MEMBER)
        self.assertEqual(response['status'],200)
        self.assertNotIn('books',response['body'])
        self.assertNotIn('secret',json.dumps(response))
        self.assertNotIn('clientId',json.dumps(response))
        self.assertEqual(self.req('/stores',MEMBER)['status'],403)

    def test_connect_checks_account_and_never_falls_back_to_default(self):
        body={'revision':0,'name':'New store','clientId':'400','apiKey':'new-test-secret','currency':'UZS'}
        with patch.object(import_catalog,'request',return_value={'result':{'items':[]}}) as request:
            result=stores.connect(ADMIN,body,self.catalog)
            self.assertEqual(request.call_args.args[1],{'Client-Id':'400','Api-Key':'new-test-secret'})
            self.assertNotIn('new-test-secret',json.dumps(result))
        with self.assertRaises(ValueError):stores.connect(ADMIN,{**body,'revision':1},self.catalog)
        with patch.object(import_catalog,'request',side_effect=RuntimeError('secret-value')):
            response=self.req('/api/stores/connect',body={**body,'revision':1,'clientId':'500','name':'Other'})
        self.assertEqual(response['status'],400)
        self.assertNotIn('secret-value',json.dumps(response))
        self.assertEqual(len(stores.registry()['stores']),3)

    def test_assign_validates_all_changes_before_saving(self):
        bad={'revision':0,'assignments':{'shop:1':A,'unknown':B}}
        self.assertEqual(self.req('/api/stores/assign',body=bad)['status'],400)
        self.assertEqual(stores.assigned('shop:1'),'default')
        good={'revision':0,'assignments':{'shop:1':B}}
        self.assertEqual(self.req('/api/stores/assign',body=good)['status'],200)
        self.assertEqual(stores.assigned('shop:1'),B)
        self.assertEqual(self.req('/api/stores/assign',body=good)['status'],409)

    def test_existing_stock_mapping_or_published_listing_cannot_be_silently_moved(self):
        import_catalog.save('fbs-settings.json',{'mappings':[{'sku':'11'}],'enabled':False})
        with self.assertRaises(ValueError):stores.assign(ADMIN,{'revision':0,'assignments':{'shop:1':A}},self.catalog)
        import_catalog.save('fbs-settings.json',{'mappings':[],'enabled':False})
        import_catalog.save('publish-history.json',[{'summary':[{'key':'shop:1'}],'state':'unknown'}])
        with self.assertRaises(ValueError):stores.assign(ADMIN,{'revision':0,'assignments':{'shop:1':A}},self.catalog)

    def test_wrong_store_selection_and_stock_sku_are_rejected(self):
        with stores.scope(A):
            with self.assertRaises(ValueError):publishing.build({**self.catalog,'selection':{'keys':['shop:1']}})
            with self.assertRaises(ValueError):stores.assert_skus(['11'],self.catalog)
            stores.assert_skus(['22'],self.catalog)
        self.assertEqual(self.req('/api/catalog',store='../other')['status'],400)
        self.assertEqual(self.req('/api/catalog',store='cccccccccccccccc')['status'],400)

    def test_all_ozon_write_adapters_use_selected_account(self):
        class Response:
            def __enter__(self):return self
            def __exit__(self,*args):pass
            def read(self,*args):return b'{"result":[]}'
        with patch('urllib.request.build_opener') as factory,stores.scope(A):
            factory.return_value.open.return_value=Response()
            for action,args in ((publishing.write_once,{'items':[]}),(fbs.write_stocks,[]),(sync_rules.write_prices,[])):
                action(args)
                headers=dict(factory.return_value.open.call_args.args[0].header_items())
                self.assertEqual(headers['Client-id'],'200')
                self.assertEqual(headers['Api-key'],'noma-test-secret')

    def test_currency_change_requires_a_new_starting_price(self):
        import_catalog.save('book-drafts.json',{'shop:1':{'fields':{'startingPrice':'50000'},'revision':2}})
        stores.assign(ADMIN,{'revision':0,'assignments':{'shop:1':B}},self.catalog)
        draft=book_drafts.read_drafts()['shop:1']
        self.assertEqual(draft['fields']['startingPrice'],'')
        self.assertEqual(draft['revision'],3)
