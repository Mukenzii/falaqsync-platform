"""Variant isolation across drafts, publishing, presence and FBS matching."""
import copy
import json
import unittest
from unittest.mock import patch
import book_drafts as drafts
import catalog_status
import import_catalog
import ozon
import publishing
import stock_mirror
import wildberries as wb
import test_book_drafts
import test_wildberries


class OzonSkuTests(unittest.TestCase):
    def setUp(self):
        test_book_drafts.DraftTests.setUp(self)
        self.product['skuList'].append({'skuId':4,'price':99000})
        import_catalog.save('catalog.json', {'products':[self.product]})

    def save(self,sid,offer,revision):
        f=drafts.defaults(self.product,sid);f.update(offerId=offer,title='Edition '+str(sid))
        return drafts.update_draft({'key':'1:2','revision':revision,'fields':f},self.catalog)

    def test_switching_keeps_both_drafts_and_does_not_reuse_mapping(self):
        self.save(3,'CUSTOM-A',0)
        import_catalog.save('ozon-mappings.json',{'1:2':{'mode':'update','target':'7','category':'a','revision':4}})
        state=self.save(4,'CUSTOM-B',1)
        book=state['books'][0]
        self.assertEqual(book['skuDrafts']['3']['offerId'],'CUSTOM-A')
        self.assertEqual(book['skuDrafts']['4']['offerId'],'CUSTOM-B')
        self.assertEqual(book['mapping'],{'revision':4})
        self.assertEqual(ozon.mapping_for('1:2','3')['target'],'7')

    def test_partial_status_and_stock_use_exact_history_sku(self):
        self.save(3,'CUSTOM-A',0);self.save(4,'CUSTOM-B',1)
        records=[{'state':'imported','summary':[{'key':'1:2','skuId':'3','offerId':'CUSTOM-A'}],
                  'result':[{'offer_id':'CUSTOM-A','status':'imported'}]}]
        import_catalog.save('publish-history.json',records)
        items=[{'offer_id':'CUSTOM-A','product_id':8}]
        import_catalog.save('ozon-connection.json',{'checkedAt':'now','result':{'items':items}})
        status=catalog_status.annotate([copy.deepcopy(self.product)])[0]['ozonStatus']
        self.assertEqual((status['state'],status['presentCount'],status['exists']),('partial',1,False))
        self.assertTrue(status['skus']['3']['exists']);self.assertFalse(status['skus']['4']['exists'])
        rows=stock_mirror.sku_rows([self.product],{'3':{'amount':17},'4':{'amount':0}},'ozon:default',items,{},history=records)
        self.assertEqual([(r['sku'],r['status'],r['quantity']) for r in rows],[('3','ready',17),('4','skipped',0)])
        self.assertEqual(rows[0]['target'],'CUSTOM-A')

    def test_success_keeps_book_selected_until_both_skus_are_confirmed(self):
        self.save(3,'A',0);import_catalog.save('selection.json',{'keys':['1:2']})
        first={'state':'imported','summary':[{'key':'1:2','skuId':'3','offerId':'A'}],'result':[{'offer_id':'A','status':'imported'}]}
        self.assertEqual(publishing.complete_selection([first]),[])
        self.save(4,'B',1)
        second={'state':'imported','summary':[{'key':'1:2','skuId':'4','offerId':'B'}],'result':[{'offer_id':'B','status':'imported'}]}
        self.assertEqual(publishing.complete_selection([first,second]),['1:2'])

    def test_saved_custom_offers_match_after_switching_active_sku(self):
        self.save(3,'CUSTOM-A',0);self.save(4,'CUSTOM-B',1)
        rows=stock_mirror.sku_rows([self.product],{'3':{'amount':17},'4':{'amount':0}},'ozon:default',
             [{'offer_id':'CUSTOM-A'},{'offer_id':'CUSTOM-B'}],drafts.read_drafts())
        self.assertEqual([(r['target'],r['quantity'],r['status']) for r in rows],[('CUSTOM-A',17,'ready'),('CUSTOM-B',0,'ready')])

    def test_unknown_legacy_history_not_assigned_to_all_variants(self):
        rows=stock_mirror.sku_rows([self.product],{'3':{'amount':17},'4':{'amount':6}},'ozon:default',
             [{'offer_id':'UNIDENTIFIED'}],{},history=[{'summary':[{'key':'1:2','offerId':'UNIDENTIFIED'}]}])
        self.assertEqual([r['status'] for r in rows],['skipped','skipped'])


class WbSkuTests(unittest.TestCase):
    def setUp(self):
        test_wildberries.WildberriesTests.setUp(self)
        self.product['skuList'].append(dict(self.product['skuList'][0],skuId=43,barcode='9876543210123'))
        (self.root/'catalog.json').write_text(json.dumps({'products':[self.product]}))
        state=wb.load();state['drafts'][self.product['key']]['fields']['skuId']='42';wb.store(state)

    def save(self,sid,code):
        state=wb.load();f,attrs=wb.fields(self.product,state,str(sid))
        f.update(skuId=str(sid),vendorCode=code,title='Edition '+str(sid),description='Description',price='750')
        attrs.update({'1':'Author','2':'240'})
        wb.save_draft({'key':self.product['key'],'revision':state['drafts'][self.product['key']].get('revision',0), 'fields':f,'attributes':attrs})

    def test_sibling_can_publish_but_same_sku_timeout_remains_blocked(self):
        self.save(42,'ONE')
        review=wb.prepare({'key':self.product['key']})
        with patch.object(wb,'api',side_effect=[{'cards':[]},wb.APIError()]):
            wb.publish({'reviewId':review['id'],'confirm':True})
        self.save(43,'TWO')
        second=wb.prepare({'key':self.product['key']})
        self.assertEqual(second['item']['skuId'],'43')
        self.save(42,'RENAMED')
        with self.assertRaises(ValueError): wb.prepare({'key':self.product['key']})

    def test_active_sibling_card_does_not_block_new_sku_and_preserves_draft(self):
        self.save(42,'ONE');self.save(43,'TWO')
        state=wb.load();state.update(presenceCheckedAt='now',cards=[{'nmID':1,'vendorCode':'ONE','barcodes':[]}])
        wb.store(state)
        status=wb.status(self.product,state)
        self.assertEqual((status['state'],status['presentCount'],status['exists']),('partial',1,False))
        self.assertEqual(wb.fields(self.product,state,'42')[0]['vendorCode'],'ONE')
        self.assertEqual(wb.prepare({'key':self.product['key']})['item']['skuId'],'43')
        with patch.object(wb,'api',side_effect=[{'cards':[]},{'error':False}]) as api:
            result=wb.publish({'reviewId':wb.prepare({'key':self.product['key']})['id'],'confirm':True})
        self.assertEqual(result['state'],'pending');self.assertEqual(api.call_count,2)

    def test_wb_stock_is_separate_for_both_saved_custom_codes(self):
        self.save(42,'ONE');self.save(43,'TWO')
        rows=stock_mirror.sku_rows([self.product],{'42':{'amount':23},'43':{'amount':0}},'wb',
          [{'nmID':1,'vendorCode':'ONE','sizes':[{'chrtID':101,'skus':[]}]},
           {'nmID':2,'vendorCode':'TWO','sizes':[{'chrtID':102,'skus':[]}]}],{},wb.load())
        self.assertEqual([(r['target'],r['quantity'],r['status']) for r in rows],[(101,23,'ready'),(102,0,'ready')])

    def test_foreign_sku_is_rejected(self):
        with self.assertRaises(ValueError): self.save(999,'INVALID')

    def test_legacy_unknown_identity_still_blocks_duplicates(self):
        self.save(42,'ONE');state=wb.load();item=wb.build(self.product,state);item.pop('skuId')
        state['history']=[{'item':item,'state':'unknown'}];wb.store(state);self.save(43,'TWO')
        with self.assertRaises(ValueError):wb.prepare({'key':self.product['key']})
