import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import fbs
import import_catalog

class FbsTests(unittest.TestCase):
    def setUp(self):
        gate=patch.object(fbs.runtime,'stock_verified',return_value=True);gate.start();self.addCleanup(gate.stop)
        cfg=patch.object(fbs,'config',return_value={'UZUM_API_KEY':'test-only-key'});cfg.start();self.addCleanup(cfg.stop)
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup)
        for module in (fbs,import_catalog):
            p=patch.object(module,'DATA',Path(temp.name));p.start();self.addCleanup(p.stop)
        self.cfg={'revision':1,'enabled':True,'mappings':[{'sku':'3','warehouse':'10','offerId':'BOOK'}]}
        import_catalog.save('fbs-settings.json',self.cfg)
        import_catalog.save('fbs-ledger.json',{'pairs':{'3':{'balance':4,'offerId':'BOOK','warehouse':'10','startedAt':'2026-11-20T00:00:00+00:00','counted':{},'lastUzum':None}},'events':[]})
        import_catalog.save('catalog.json',{'products':[{'shopId':7,'skuList':[{'skuId':3}]}]})
        for name,value in [('stock_source',[{'skuId':3,'amount':4,'fbsLinked':True,'dbsLinked':False,'barcode':'100'}]),
                           ('ozon_stocks',[{'warehouse_id':10,'offer_id':'BOOK','present':2,'free_stock':2,'reserved':0}]),('ozon_orders',[]),('uzum_orders',[])]:
            p=patch.object(fbs,name,return_value=value);mock=p.start();setattr(self,name,mock);self.addCleanup(p.stop)
        p=patch.object(fbs,'write_stocks',return_value={'result':[{'offer_id':'BOOK','updated':True,'errors':[]}]});self.write=p.start();self.addCleanup(p.stop)
        p=patch.object(fbs,'write_uzum_stocks',return_value={'payload':{'skuAmountList':[{'skuId':3}]},'errors':[]});self.uwrite=p.start();self.addCleanup(p.stop)
        # The fake marketplaces remember successful writes, like the real ones.
        def remember_uzum(items):
            for i in items:self.stock_source.return_value[0]['amount']=i['amount']
            return {'payload':{'skuAmountList':items},'errors':[]}
        def remember_ozon(items):
            for i in items:
                row=self.ozon_stocks.return_value[0];row['present']=i['stock'];row['free_stock']=i['stock']-row['reserved']
            return {'result':[{'offer_id':i['offer_id'],'updated':True,'errors':[]} for i in items]}
        self.uwrite.side_effect=remember_uzum;self.write.side_effect=remember_ozon

    def balance(self):return fbs.ledger()['pairs']['3']['balance']
    def ozon_order(self,number,status='awaiting_packaging',qty=1,created='2026-11-21T00:00:00Z'):
        return {'posting_number':number,'status':status,'in_process_at':created,'delivery_method':{'warehouse_id':10},'products':[{'offer_id':'BOOK','sku':9,'quantity':qty}]}

    def test_first_sync_writes_balance_to_both(self):
        self.assertEqual(fbs.sync()['status'],'sent')
        self.write.assert_called_once_with([{'offer_id':'BOOK','warehouse_id':10,'stock':4}])
        self.uwrite.assert_called_once_with([{'skuId':3,'barcode':'100','amount':4,'fbsLinked':True,'dbsLinked':False}])
        self.assertEqual(fbs.ledger()['pairs']['3']['lastUzum'],4)

    def test_ozon_sale_lowers_uzum_and_keeps_ozon_reservation(self):
        self.ozon_orders.return_value=[self.ozon_order('A-1')]
        self.ozon_stocks.return_value[0].update(present=4,reserved=1,free_stock=3)
        self.assertEqual(fbs.sync()['status'],'sent');self.assertEqual(self.balance(),3)
        self.assertEqual(self.uwrite.call_args.args[0][0]['amount'],3)
        self.write.assert_not_called()  # 3 free + 1 reserved = 4 on hand already

    def test_order_is_counted_once(self):
        self.ozon_orders.return_value=[self.ozon_order('A-1')]
        fbs.sync();fbs.sync();self.assertEqual(self.balance(),3)

    def test_uzum_sale_lowers_ozon(self):
        self.ozon_stocks.return_value[0].update(present=4,free_stock=4)
        self.uzum_orders.return_value=[{'id':55,'status':'CREATED','dateCreated':'2026-11-21T00:00:00Z','orderItems':[{'skuId':3,'amount':2}]}]
        fbs.sync();self.assertEqual(self.balance(),2)
        self.assertEqual(self.write.call_args.args[0][0]['stock'],2)

    def test_cancellation_returns_units(self):
        self.ozon_orders.return_value=[self.ozon_order('A-1')];fbs.sync()
        self.ozon_orders.return_value=[self.ozon_order('A-1',status='cancelled')];fbs.sync()
        self.assertEqual(self.balance(),4)

    def test_orders_before_start_are_ignored(self):
        self.ozon_orders.return_value=[self.ozon_order('OLD',created='2026-11-19T00:00:00Z')]
        fbs.sync();self.assertEqual(self.balance(),4)

    def test_manual_uzum_change_moves_shared_balance(self):
        fbs.sync();self.write.reset_mock()
        self.stock_source.return_value[0]['amount']=10
        self.ozon_stocks.return_value[0].update(present=4,free_stock=4)
        fbs.sync();self.assertEqual(self.balance(),10)
        self.assertEqual(self.write.call_args.args[0][0]['stock'],10)

    def test_uzum_self_decrement_is_not_a_manual_change(self):
        fbs.sync()
        self.uzum_orders.return_value=[{'id':55,'status':'CREATED','orderItems':[{'skuId':3,'amount':1}]}]
        self.stock_source.return_value[0]['amount']=3
        fbs.sync();self.assertEqual(self.balance(),3)

    def test_ambiguous_uzum_change_pauses(self):
        fbs.sync()
        self.uzum_orders.return_value=[{'id':55,'status':'CREATED','orderItems':[{'skuId':3,'amount':1}]}]
        self.stock_source.return_value[0]['amount']=9
        self.assertEqual(fbs.sync()['status'],'paused');self.assertFalse(fbs.settings()['enabled'])

    def test_oversell_writes_zero_and_pauses(self):
        self.ozon_orders.return_value=[self.ozon_order('A-1',qty=6)]
        r=fbs.sync();self.assertIn('Ortiqcha',r['message']);self.assertEqual(self.uwrite.call_args.args[0][0]['amount'],0)
        self.assertFalse(fbs.settings()['enabled'])

    def test_zero_is_written_not_treated_as_missing(self):
        fbs.sync();self.uwrite.reset_mock()
        led=fbs.ledger();led['pairs']['3']['balance']=0;import_catalog.save('fbs-ledger.json',led)
        fbs.sync();self.assertEqual(self.uwrite.call_args.args[0][0]['amount'],0)

    def test_missing_sku_never_becomes_zero(self):
        self.stock_source.return_value=[]
        self.assertEqual(fbs.sync()['status'],'paused');self.write.assert_not_called();self.uwrite.assert_not_called()

    def test_missing_balance_pauses(self):
        import_catalog.save('fbs-ledger.json',{'pairs':{},'events':[]})
        self.assertEqual(fbs.sync()['status'],'paused');self.stock_source.assert_not_called()

    def test_no_duplicate_write_for_unchanged_stock(self):
        self.ozon_stocks.return_value[0].update(present=4,free_stock=4);fbs.sync()
        self.write.reset_mock();self.uwrite.reset_mock()
        self.assertEqual(fbs.sync()['status'],'unchanged');self.write.assert_not_called();self.uwrite.assert_not_called()

    def test_timeout_pauses_and_is_not_retried(self):
        self.write.side_effect=TimeoutError()
        self.assertEqual(fbs.sync()['status'],'paused')
        self.assertEqual(fbs.sync()['status'],'disabled');self.write.assert_called_once()
        self.assertIsNone(fbs.ledger()['pairs']['3']['lastUzum'])

    def test_partial_failure_is_not_success(self):
        self.write.side_effect=None;self.write.return_value={'result':[{'updated':False,'errors':[{'code':'BAD'}]}]}
        self.assertEqual(fbs.sync()['status'],'paused')

    def test_wrong_or_missing_stock_acknowledgments_pause(self):
        self.uwrite.side_effect=None
        self.uwrite.return_value={'payload':{'skuAmountList':[]}}
        self.assertEqual(fbs.sync()['status'],'paused')
        self.write.assert_not_called()

    def test_wrong_uzum_amount_does_not_count_as_success(self):
        self.uwrite.side_effect=None
        self.uwrite.return_value={'payload':{'skuAmountList':[{'skuId':3,'amount':999}]}}
        self.assertEqual(fbs.sync()['status'],'paused')
        self.write.assert_not_called()

    def test_unrelated_ozon_acknowledgment_pauses(self):
        self.write.side_effect=None
        self.write.return_value={'result':[{'offer_id':'OTHER','updated':True,'errors':[]}]}
        self.assertEqual(fbs.sync()['status'],'paused')

    def test_wrong_warehouse_acknowledgment_pauses(self):
        self.write.side_effect=None
        self.write.return_value={'result':[{'offer_id':'BOOK','warehouse_id':999,'updated':True,'errors':[]}]}
        self.assertEqual(fbs.sync()['status'],'paused')

    def test_uzum_error_stops_before_ozon(self):
        self.uwrite.side_effect=None;self.uwrite.return_value={'errors':[{'code':'storage-service-05'}]}
        self.assertEqual(fbs.sync()['status'],'paused');self.write.assert_not_called()

    def test_restart_after_unfinished_send_pauses(self):
        import_catalog.save('fbs-history.json',[{'status':'sending'}])
        self.assertEqual(fbs.sync()['status'],'paused');self.write.assert_not_called()

    def test_fbs_not_linked_blocks_positive_stock(self):
        self.stock_source.return_value[0]['fbsLinked']=False
        self.assertEqual(fbs.sync()['status'],'paused');self.write.assert_not_called()

    def test_disable_needs_no_network(self):
        self.cfg['enabled']=False;import_catalog.save('fbs-settings.json',self.cfg)
        self.assertEqual(fbs.sync()['status'],'disabled');self.stock_source.assert_not_called()

    def test_unknown_order_cannot_request_label(self):
        with self.assertRaises(ValueError):fbs.label({'market':'ozon','id':'foreign'})

    def test_label_pdf_validation(self):
        import_catalog.save('fbs-dashboard.json',{'orders':[{'market':'uzum','id':'1'}]})
        with patch.object(fbs,'uzum',return_value={'document':['bm90LXBkZg==']}):
            with self.assertRaises(ValueError):fbs.label({'market':'uzum','id':'1'})

    def test_mapping_requires_known_pairs_and_revision(self):
        catalog={'products':[{'skuList':[{'skuId':3}]}]}
        import_catalog.save('fbs-dashboard.json',{'source':[{'skuId':3}],'stocks':[{'warehouse_id':10,'offer_id':'BOOK'}]})
        with self.assertRaises(ValueError):fbs.configure({'revision':1,'enabled':True,'mappings':[{'sku':'999','warehouse':'10','offerId':'BOOK','balance':1}]},catalog)
        with self.assertRaises(ValueError):fbs.configure({'revision':1,'enabled':True,'mappings':[{'sku':'3','warehouse':'10','offerId':'BOOK'}]},catalog)
        with self.assertRaises(RuntimeError):fbs.configure({'revision':0,'enabled':False,'mappings':[]},catalog)

    def test_configure_starts_and_corrects_balance(self):
        catalog={'products':[{'title':'T','shopName':'S','skuList':[{'skuId':3}]}]}
        import_catalog.save('fbs-ledger.json',{'pairs':{},'events':[]})
        import_catalog.save('fbs-dashboard.json',{'source':[{'skuId':3}],'stocks':[{'warehouse_id':10,'offer_id':'BOOK'}]})
        fbs.configure({'revision':1,'enabled':True,'mappings':[{'sku':'3','warehouse':'10','offerId':'BOOK','balance':7}]},catalog)
        self.assertEqual(self.balance(),7)
        fbs.configure({'revision':2,'enabled':True,'mappings':[{'sku':'3','warehouse':'10','offerId':'BOOK','balance':5}]},catalog)
        self.assertEqual(self.balance(),5);self.assertEqual(fbs.ledger()['events'][-1]['kind'],'operator')
        self.assertNotIn('balance',fbs.settings()['mappings'][0])

    def test_uzum_label_string_and_array_formats(self):
        import base64
        document=base64.b64encode(b'%PDF-1.4 test').decode()
        import_catalog.save('fbs-dashboard.json',{'orders':[{'market':'uzum','id':'1'}]})
        for value in [document,[document]]:
            with patch.object(fbs,'uzum',return_value={'document':value}):
                self.assertEqual(fbs.label({'market':'uzum','id':'1'})['documents'],[document])

    def test_ozon_label_tasks_pending_then_ready(self):
        import_catalog.save('fbs-dashboard.json',{'orders':[{'market':'ozon','id':'1-1'}]})
        with patch.object(fbs.ozon,'call',side_effect=[{'result':{'tasks':[{'task_id':7}]}},{'result':{'status':'pending'}}]) as call:
            self.assertTrue(fbs.label({'market':'ozon','id':'1-1'})['pending'])
            self.assertEqual(call.call_args.args[0],'/v2/posting/fbs/package-label/get')
        with patch.object(fbs.ozon,'call',return_value={'result':{'status':'completed','file_url':'https://example.com/label.pdf'}}) as call:
            self.assertEqual(fbs.label({'market':'ozon','id':'1-1'})['urls'],['https://example.com/label.pdf'])
            call.assert_called_once()


class StoreKeyTests(unittest.TestCase):
    CFG = {'UZUM_API_KEY': 'main', 'UZUM_API_KEY_200': 'second', 'UZUM_API_KEY_300': ''}

    def test_store_key_falls_back_to_main(self):
        self.assertEqual(import_catalog.uzum_key(self.CFG, 200), 'second')
        self.assertEqual(import_catalog.uzum_key(self.CFG, 300), 'main')
        self.assertEqual(import_catalog.uzum_key(self.CFG, 100), 'main')
        self.assertEqual(import_catalog.uzum_keys(self.CFG), ['main', 'second'])

    def test_stocks_are_merged_and_written_with_their_own_key(self):
        pages = {'main': [{'skuId': 1, 'amount': 2}], 'second': [{'skuId': 2, 'amount': 5}, {'skuId': 1, 'amount': 9}]}
        with patch.object(fbs, 'config', return_value=self.CFG), patch.object(fbs, 'key_stocks', side_effect=lambda k: pages[k]):
            rows = fbs.stock_source()
        self.assertEqual({r['skuId']: r['amount'] for r in rows}, {1: 2, 2: 5})
        self.assertEqual(fbs.SKU_KEYS, {1: 'main', 2: 'second'})
        sent = []
        class Resp:
            def __init__(self, body): self.body = body
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def read(self, *a): return json.dumps(self.body).encode()
        class Opener:
            def open(self, req, timeout=None):
                payload = json.loads(req.data)
                sent.append((req.headers['Authorization'], [i['skuId'] for i in payload['skuAmountList']]))
                return Resp({'payload': payload, 'errors': []})
        with patch.object(fbs, 'config', return_value=self.CFG), patch.object(fbs.urllib.request, 'build_opener', return_value=Opener()):
            result = fbs.write_uzum_stocks([{'skuId': 1, 'amount': 0}, {'skuId': 2, 'amount': 3}])
        self.assertEqual(sorted(sent), [('main', [1]), ('second', [2])])
        self.assertEqual(len(result['payload']['skuAmountList']), 2)
