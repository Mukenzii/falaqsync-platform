import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, Mock
import linko as l

P={'id':1,'title':'Book','barcode':'9781','vendor_code':'FN-1','available':'7.000000000','balance':'10.000000000','reserved':'3.000000000','measurement':{'name':'шт'}}
SKU={'skuId':12,'barcode':'9781','shopId':1,'title':'Book','shop':'Shop'}

class LinkoTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        for target,value in [('storage.DATA',Path(self.tmp.name)),('storage.config',lambda:{'LINKO_API_TOKEN':'secret','UZUM_API_KEY':'uzum'}),('skus',lambda:[SKU]),('assert_no_other_writer',lambda:None)]:
            p=patch('linko.'+target,value);p.start();self.addCleanup(p.stop)
        l.fbs.SKU_KEYS[12]='uzum';self.addCleanup(l.fbs.SKU_KEYS.clear)

    def page(self,rows=None,next=None,count=1):return {'results':rows if rows is not None else [P],'next':next,'count':count}

    def test_available_not_total_or_packaging(self):
        with patch.object(l.storage,'request',return_value=self.page()):
            p=l.snapshot()[0];self.assertEqual(p['available'],7);self.assertEqual(p['balance'],10)

    def test_cost_request_and_unit_cost_are_distinct_from_total(self):
        product=dict(P,net_cost='14858.123456789',price='104006.864197523',defects='2',given='5')
        with patch.object(l.storage,'request',return_value=self.page([product])) as request:
            row=l.snapshot()[0]
        self.assertIn('with_price=true',request.call_args.args[0])
        self.assertEqual(row['unitCost'],'14858.123456789')
        self.assertEqual(row['availableCost'],'104006.864197523')
        self.assertEqual(row['available'],7)
        self.assertEqual(row['defects'],2)
        self.assertEqual(row['given'],5)
        self.assertIs(row['eligible'],True)

    def test_non_piece_unit_is_not_eligible(self):
        with patch.object(l.storage,'request',return_value=self.page([dict(P,measurement={'name':'kg'})])):
            self.assertIs(l.snapshot()[0]['eligible'],False)

    def test_missing_and_zero_cost_are_not_confused(self):
        with patch.object(l.storage,'request',return_value=self.page()):
            row=l.snapshot()[0]
        self.assertIsNone(row['unitCost'])
        self.assertIsNone(row['availableCost'])
        self.assertEqual(l.money('0.000000000'),'0.000000000')
        for invalid in (True,-1,'NaN','Infinity','bad'):
            with self.subTest(invalid=invalid),self.assertRaises(ValueError):l.money(invalid)

    def test_pagination_must_preserve_cost_mode(self):
        nxt=l.BASE+l.PATH+'?stock=1&show_in=amount&page=2'
        with patch.object(l.storage,'request',return_value=self.page(next=nxt)),self.assertRaises(ValueError):l.snapshot()

    def test_invalid_quantities_rejected(self):
        for x in (None,True,-1,'NaN','Infinity','1.5','bad'):
            with self.subTest(x=x),self.assertRaises(ValueError):l.quantity(x)
        self.assertEqual(l.quantity('0.000000000'),0)

    def test_pagination_enforces_host_warehouse_and_complete_count(self):
        for nxt in ('https://evil.example/x','https://falaq.linko.uz'+l.PATH+'?stock=2&show_in=amount'):
            with patch.object(l.storage,'request',return_value=self.page(next=nxt)),self.assertRaises(ValueError):l.snapshot()
        with patch.object(l.storage,'request',return_value=self.page(count=2)),self.assertRaises(ValueError):l.snapshot()

    def test_duplicate_and_repeating_pages_fail(self):
        with patch.object(l.storage,'request',return_value=self.page([P,P],count=2)),self.assertRaises(ValueError):l.snapshot()

    def test_exact_matching_no_title_guess(self):
        self.assertEqual(l.exact_mappings([P])[0]['skuId'],12)
        p=dict(P,barcode='else',vendor_code='else')
        self.assertEqual(l.exact_mappings([p]),[])
        with patch.object(l,'skus',return_value=[SKU,dict(SKU,skuId=13)]):self.assertEqual(l.exact_mappings([P]),[])

    def prepare(self,amount=7):
        product=dict(P,available=amount,balance=10,reserved=3,unit='шт',eligible=True)
        s=l.state();s.update(products=[product],enabled=True,mappings=[dict(l.identity(SKU),linkoId=1)])
        l.storage.save(l.FILE,s)
        return product

    def test_mapping_duplicate_source_rejected(self):
        self.prepare()
        with patch.object(l,'skus',return_value=[SKU,dict(SKU,skuId=13)]),self.assertRaises(ValueError):
            l.configure({'revision':0,'enabled':True,'mappings':[{'skuId':12,'linkoId':1},{'skuId':13,'linkoId':1}]})

    def test_confirmed_write_has_durable_intent(self):
        p=self.prepare()
        def write(items):
            self.assertEqual(l.state()['pending'],{'12':7})
            self.assertEqual(items,[{'skuId':12,'amount':7}])
        with patch.object(l,'snapshot',return_value=[p]),patch.object(l.fbs,'stock_source',side_effect=[[{'skuId':12,'amount':2,'fbsLinked':True}],[{'skuId':12,'amount':7,'fbsLinked':True}]]),patch.object(l.fbs,'write_uzum_stocks',side_effect=write):
            result=l.run_due(True)
        self.assertEqual(result['rows'][0]['status'],'confirmed');self.assertEqual(l.state()['pending'],{})

    def test_uncertain_write_not_retried(self):
        p=self.prepare()
        with patch.object(l,'snapshot',return_value=[p]),patch.object(l.fbs,'stock_source',return_value=[{'skuId':12,'amount':2,'fbsLinked':True}]),patch.object(l.fbs,'write_uzum_stocks',side_effect=TimeoutError) as write:
            l.run_due(True);l.run_due(True);self.assertEqual(write.call_count,1)
            self.assertEqual(l.state()['rows'][0]['status'],'unconfirmed')

    def test_failed_source_does_not_write_zero(self):
        self.prepare()
        with patch.object(l,'snapshot',side_effect=ValueError),patch.object(l.fbs,'write_uzum_stocks') as write:
            l.run_due(True);write.assert_not_called();self.assertTrue(l.state()['error'])

    def test_zero_stock_sent_and_unchanged_skipped(self):
        p=self.prepare(0)
        with patch.object(l,'snapshot',return_value=[p]),patch.object(l.fbs,'stock_source',return_value=[{'skuId':12,'amount':0,'fbsLinked':True}]),patch.object(l.fbs,'write_uzum_stocks') as write:
            self.assertEqual(l.run_due(True)['rows'][0]['status'],'confirmed');write.assert_not_called()

    def test_changed_identity_or_unlinked_skipped(self):
        p=self.prepare()
        for remote in ({'skuId':12,'amount':2,'fbsLinked':False},):
            with patch.object(l,'snapshot',return_value=[p]),patch.object(l.fbs,'stock_source',return_value=[remote]),patch.object(l.fbs,'write_uzum_stocks') as write:
                l.run_due(True);write.assert_not_called()
        with patch.object(l,'skus',return_value=[dict(SKU,barcode='changed')]),patch.object(l,'snapshot',return_value=[p]),patch.object(l.fbs,'stock_source',return_value=[{'skuId':12,'amount':2,'fbsLinked':True}]),patch.object(l.fbs,'write_uzum_stocks') as write:
            l.run_due(True);write.assert_not_called()

    def test_schedule_and_secret_projection(self):
        self.prepare();s=l.state();s['nextEpoch']=10**12;l.storage.save(l.FILE,s)
        with patch.object(l,'snapshot') as fetch:l.run_due();fetch.assert_not_called()
        self.assertNotIn('secret',json.dumps(l.public_state()))

if __name__=='__main__':unittest.main()

class LinkoRouteTests(unittest.TestCase):
    def test_api_permissions_and_page(self):
        from test_production import ProductionTests
        import auth, production
        helper=ProductionTests();helper.setUp()
        self.addCleanup(helper.doCleanups)
        headers={'HTTP_ORIGIN':f'http://127.0.0.1:{production.server.PORT}','HTTP_X_LOCAL_REQUEST':'catalog','CONTENT_TYPE':'application/json'}
        with patch.object(auth,'current',return_value=None):
            self.assertEqual(helper.request('/api/linko')['status'],401)
        with patch.object(auth,'current',return_value={'role':'staff'}),patch.object(l,'refresh') as refresh:
            self.assertEqual(helper.request('/api/linko/refresh','POST',b'{}',**headers)['status'],403);refresh.assert_not_called()
        with patch.object(auth,'current',return_value={'role':'admin'}),patch.object(l,'refresh'),patch.object(l,'public_state',return_value={'warehouseId':1}):
            self.assertEqual(helper.request('/api/linko/refresh','POST',b'{}',**headers)['status'],200)
            self.assertEqual(helper.request('/api/linko/refresh','POST',b'{}',**dict(headers,HTTP_ORIGIN='https://evil.example'))['status'],403)
            page=helper.request('/linko');self.assertEqual(page['status'],200);self.assertIn(b'/linko.js',page['body'])
