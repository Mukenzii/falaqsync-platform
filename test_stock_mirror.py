import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, Mock
import import_catalog
import stock_mirror as m


class MirrorTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name)
        for module in (m, import_catalog):
            p = patch.object(module, 'DATA', self.path); p.start(); self.addCleanup(p.stop)
        self.product = {'key':'a','title':'Book','skuList':[{'skuId':12,'barcode':'100012'}]}
        self.amounts = {'12':{'amount':7,'linked':True}}
        self.offer = m.defaults(self.product, '12')['offerId']

    def test_exact_mapping_and_missing_source(self):
        rows=m.sku_rows([self.product],self.amounts,'ozon:default',[{'offer_id':self.offer}],{})
        self.assertEqual(rows[0]['target'],self.offer)
        self.assertEqual(rows[0]['quantity'],7)
        self.assertEqual(m.sku_rows([self.product],{},'ozon:default',[{'offer_id':self.offer}],{})[0]['status'],'skipped')

    def test_duplicate_target_never_writes(self):
        product=dict(self.product,key='b')
        rows=m.sku_rows([self.product,product],self.amounts,'ozon:default',[{'offer_id':self.offer}],{})
        self.assertTrue(all(r['status']=='skipped' for r in rows))

    def test_wb_barcode_chooses_specific_size(self):
        cards=[{'vendorCode':'different','sizes':[{'chrtID':80,'skus':['100012']},{'chrtID':81,'skus':['else']}]}]
        with patch.object(m.wb,'fields',return_value=({},{})):
            rows=m.sku_rows([self.product],self.amounts,'wb',cards,{}, {})
        self.assertEqual(rows[0]['target'],80)

    def test_wb_multisize_vendor_only_does_not_duplicate_quantity(self):
        cards=[{'vendorCode':self.offer,'sizes':[{'chrtID':80,'skus':[]},{'chrtID':81,'skus':[]}]}]
        with patch.object(m.wb,'fields',return_value=({},{})):
            rows=m.sku_rows([self.product],self.amounts,'wb',cards,{}, {})
        self.assertEqual(rows[0]['status'],'skipped')

    def test_source_zero_and_unlinked_are_zero(self):
        with patch.object(m.fbs,'stock_source',return_value=[{'skuId':12,'amount':99,'fbsLinked':False},{'skuId':13,'amount':0,'fbsLinked':True}]):
            self.assertEqual([v['amount'] for v in m.source().values()],[0,0])

    def test_invalid_source_never_becomes_zero(self):
        for rows in ([],[{'skuId':12,'amount':None,'fbsLinked':True}],[{'skuId':12,'amount':True,'fbsLinked':True}]):
            with self.subTest(rows=rows),patch.object(m.fbs,'stock_source',return_value=rows),self.assertRaises(ValueError):m.source()

    def transfer(self, read, write, quantity=7, current=None):
        row={'target':80,'quantity':quantity,'status':'ready'}
        current=current or {'rows':[row],'pending':{}}
        m.transfer(current,'wb',{'warehouse':'1'},[row],read,write)
        return row,current

    def test_success_requires_readback_and_intent_saved_before_write(self):
        def write(batch):
            self.assertEqual(m.state()['pending']['wb']['80']['quantity'],7)
            return {80}
        row,state=self.transfer(Mock(side_effect=[{}, {80:{'quantity':7,'reserved':0}}]),write)
        self.assertEqual(row['status'],'confirmed');self.assertFalse(state['pending']['wb'])

    def test_204_with_no_change_is_not_success_or_retried(self):
        read=Mock(return_value={80:{'quantity':0,'reserved':0}});write=Mock(return_value={80})
        row,state=self.transfer(read,write)
        self.assertEqual(row['status'],'unconfirmed')
        row2,_=self.transfer(read,write,current=state)
        self.assertEqual(row2['status'],'unconfirmed');self.assertEqual(write.call_count,1)

    def test_timeout_can_be_confirmed_without_second_write(self):
        read=Mock(side_effect=[{}, {80:{'quantity':7,'reserved':0}}]);write=Mock(side_effect=TimeoutError)
        row,state=self.transfer(read,write)
        self.assertEqual(row['status'],'confirmed');self.assertFalse(state['pending']['wb'])
        self.assertFalse(row['accepted'])

    def test_zero_propagates(self):
        write=Mock(return_value={80})
        row,_=self.transfer(Mock(side_effect=[{80:{'quantity':7,'reserved':0}},{80:{'quantity':0,'reserved':0}}]),write,0)
        self.assertEqual(row['status'],'confirmed');self.assertEqual(write.call_args.args[0][0]['quantity'],0)

    def test_unchanged_does_not_write(self):
        write=Mock()
        row,_=self.transfer(Mock(return_value={80:{'quantity':7,'reserved':0}}),write)
        self.assertEqual(row['status'],'confirmed');write.assert_not_called()

    def test_wb_chrt_id_contract_and_validation(self):
        with patch.object(m.wb,'api',return_value={'stocks':[{'chrtId':80,'amount':9}]}) as api:
            self.assertEqual(m.wb_stock({'warehouse':'5'},[80])[80]['quantity'],9)
            api.assert_called_once_with('marketplace','/api/v3/stocks/5',{'chrtIds':[80]})
        with patch.object(m.wb,'api',return_value={'stocks':[{'sku':'100012','amount':9}]}),self.assertRaises(ValueError):
            m.wb_stock({'warehouse':'5'},[80])

    def test_ozon_stock_requires_complete_pagination(self):
        with patch.object(m.ozon,'call',return_value={'products':[],'has_next':True,'cursor':'repeat'}),self.assertRaises(ValueError):
            m.ozon_stock({'warehouse':'5'},[{'sku':99}])

    def test_schedule_survives_restart_and_source_failure(self):
        import_catalog.save(m.FILE,{'enabled':True,'targets':{}})
        with patch.object(m,'assert_no_other_writer'),patch.object(m,'source',side_effect=RuntimeError) as read,patch.object(m.time,'time',return_value=100000):
            first=m.run_due();m.run_due()
        self.assertEqual(first['nextEpoch'],107200);self.assertEqual(read.call_count,1)
        self.assertTrue(first['errors'])

    def test_provider_failure_does_not_prevent_other_provider(self):
        import_catalog.save('catalog.json',{'products':[self.product]})
        import_catalog.save(m.FILE,{'enabled':True,'targets':{'ozon:default':{},'wb':{'account':'wb','warehouse':'5'}}})
        with patch.object(m,'assert_no_other_writer'),patch.object(m,'source',return_value=self.amounts),patch.object(m,'identity',side_effect=RuntimeError),patch.object(m.wb,'operation'),patch.object(m.wb,'account',return_value='wb'),patch.object(m.wb,'api',return_value=[{'id':5,'deliveryType':1}]),patch.object(m.wb,'list_cards',return_value=[]),patch.object(m.wb,'load',return_value={}),patch.object(m.wb,'fields',return_value=({},{})),patch.object(m,'transfer') as transfer:
            result=m.run_due()
        transfer.assert_called_once();self.assertEqual(transfer.call_args.args[1],'wb')
        self.assertTrue(result['errors'])

    def test_wb_full_run_uses_chrt_id_and_reads_after_put(self):
        import_catalog.save('catalog.json',{'products':[self.product]})
        import_catalog.save(m.FILE,{'enabled':True,'targets':{'wb':{'account':'wb','warehouse':'5'}}})
        card={'vendorCode':self.offer,'sizes':[{'chrtID':80,'skus':['100012']}]}
        balance=[0]
        def api(service,path,body=None,method=None):
            if path=='/api/v3/warehouses':return [{'id':5,'deliveryType':1}]
            self.assertEqual(path,'/api/v3/stocks/5')
            if method=='PUT':
                self.assertEqual(body,{'stocks':[{'chrtId':80,'amount':7}]})
                balance[0]=7;return {}
            self.assertEqual(body,{'chrtIds':[80]})
            return {'stocks':[{'chrtId':80,'amount':balance[0]}]}
        with patch.object(m,'assert_no_other_writer'),patch.object(m,'source',return_value=self.amounts),patch.object(m.wb,'operation'),patch.object(m.wb,'account',return_value='wb'),patch.object(m.wb,'api',side_effect=api),patch.object(m.wb,'list_cards',return_value=[card]),patch.object(m.wb,'load',return_value={}),patch.object(m.wb,'fields',return_value=({},{})):
            result=m.run_due()
        self.assertEqual(result['rows'][0]['status'],'confirmed');self.assertEqual(result['errors'],[])

    def test_ozon_full_run_does_not_add_reservations_to_available_stock(self):
        import_catalog.save('catalog.json',{'products':[self.product]})
        import_catalog.save(m.FILE,{'enabled':True,'targets':{'ozon:default':{'account':'oz','warehouse':'5'}}})
        listings=[{'offer_id':self.offer,'sku':9}]
        with patch.object(m,'assert_no_other_writer'),patch.object(m,'source',return_value=self.amounts),patch.object(m,'identity',return_value='oz'),patch.object(m.fbs,'warehouses',return_value=[{'id':'5','type':'fbs'}]),patch.object(m.ozon,'listings',return_value=listings),patch.object(m.ozon,'read',side_effect=lambda name,default:default),patch.object(m.ozon,'mappings',return_value={}),patch.object(m,'ozon_stock',side_effect=[{self.offer:{'quantity':2,'reserved':3}},{self.offer:{'quantity':7,'reserved':3}}]),patch.object(m.fbs,'write_stocks',return_value={'result':[{'offer_id':self.offer,'warehouse_id':5,'updated':True,'errors':[]}]}) as write:
            result=m.run_due()
        write.assert_called_once_with([{'offer_id':self.offer,'warehouse_id':5,'stock':7}])
        self.assertEqual(result['rows'][0]['status'],'confirmed');self.assertEqual(result['errors'],[])

    def test_public_state_hides_account_and_intents(self):
        import_catalog.save(m.FILE,{'enabled':True,'targets':{'account':'private'},'pending':{'private':7},'source':{},'rows':[]})
        self.assertNotIn('private',json.dumps(m.public_state()))

    def test_catalog_projection_keeps_unknown_quantity(self):
        import_catalog.save(m.FILE,{'source':self.amounts})
        products=[self.product,{'skuList':[{'skuId':99,'quantityFbs':15}],'quantityFbs':15}]
        m.project(products)
        self.assertEqual(products[0]['quantityFbs'],7);self.assertEqual(products[1]['quantityFbs'],15)

if __name__=='__main__':unittest.main()
