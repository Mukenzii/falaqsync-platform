import copy
import unittest
from unittest.mock import patch
import book_drafts
import catalog_status
import import_catalog
import ozon
import publishing
import stores
import test_book_drafts as draft_tests


class CompletionTests(unittest.TestCase):
    def setUp(self):
        draft_tests.DraftTests.setUp(self)
        self.record={'id':'job','taskId':42,'state':'submitted','summary':[
            {'key':'1:2','offerId':'BOOK-A'},{'key':'1:5','offerId':'BOOK-B'}]}
        self.drafts={'1:2':{'fields':{'offerId':'BOOK-A'},'revision':1},
                     '1:5':{'fields':{'offerId':'BOOK-B'},'revision':1}}
        import_catalog.save('book-drafts.json',self.drafts)
        import_catalog.save('selection.json',{'keys':['1:2','1:5','1:9']})
        import_catalog.save('publish-history.json',[self.record])

    def check(self,items):
        with patch.object(ozon,'call',return_value={'result':{'items':items}}):
            return publishing.check_status('job')

    def row(self,offer,status='imported',errors=None):
        return {'offer_id':offer,'product_id':123,'status':status,'errors':errors or []}

    def test_partial_batch_removes_only_success_and_keeps_drafts(self):
        result=self.check([self.row('BOOK-A'),self.row('BOOK-B','failed',[{'code':'invalid'}])])
        self.assertEqual(result['state'],'needs_attention')
        self.assertEqual(result['removedKeys'],['1:2'])
        self.assertEqual(ozon.read('selection.json',{})['keys'],['1:5','1:9'])
        self.assertEqual(ozon.read('book-drafts.json',{}),self.drafts)

    def test_pending_or_imported_with_errors_stays_selected(self):
        result=self.check([self.row('BOOK-A','pending'),self.row('BOOK-B',errors=[{'code':'bad'}])])
        self.assertEqual(result['state'],'processing')
        self.assertEqual(result['removedKeys'],[])

    def test_unrelated_and_duplicate_results_cannot_complete_batch(self):
        result=self.check([self.row('UNRELATED'),self.row('BOOK-A'),self.row('BOOK-A')])
        self.assertEqual(result['state'],'processing')
        self.assertEqual(result['removedKeys'],[])

    def test_success_is_idempotent_and_does_not_remove_deliberate_reselection(self):
        rows=[self.row('BOOK-B'),self.row('BOOK-A')]
        self.assertEqual(self.check(rows)['state'],'imported')
        import_catalog.save('selection.json',{'keys':['1:2','1:9']})
        self.assertEqual(self.check(rows)['removedKeys'],[])
        self.assertEqual(ozon.read('selection.json',{})['keys'],['1:2','1:9'])

    def test_edits_made_during_import_are_not_discarded(self):
        self.record['draftRevisions']={'1:2':0,'1:5':1}
        import_catalog.save('publish-history.json',[self.record])
        self.assertEqual(self.check([self.row('BOOK-A'),self.row('BOOK-B')])['removedKeys'],['1:5'])

    def test_legacy_success_can_be_reconciled_without_remote_call(self):
        self.record.update(state='imported',result=[self.row('BOOK-A')])
        self.assertEqual(publishing.complete_selection([self.record]),['1:2'])

    def test_catalog_keeps_successful_book_and_marks_by_exact_offer(self):
        self.check([self.row('BOOK-A'),self.row('BOOK-B','failed')])
        products=[copy.deepcopy(self.product),dict(self.product,key='1:5'),dict(self.product,key='1:9')]
        catalog_status.annotate(products)
        self.assertEqual(len(products),3)
        self.assertEqual([p['ozonStatus']['state'] for p in products],['exists','failed','new'])
        self.assertEqual(products[0]['ozonStatus']['label'],'Ozon’da mavjud')

    def test_replacement_sku_does_not_inherit_removed_variant_status(self):
        self.record['summary'][0]['skuId']='99'
        self.drafts['1:2']['fields']['skuId']='99'
        import_catalog.save('book-drafts.json',self.drafts)
        import_catalog.save('publish-history.json',[self.record])
        import_catalog.save('ozon-mappings.json',{'1:2':{'skuId':'99','target':'8'}})
        import_catalog.save('ozon-connection.json',{'result':{'items':[{'offer_id':'BOOK-A','product_id':8}]}})
        self.assertEqual(catalog_status.annotate([self.product])[0]['ozonStatus']['state'],'new')

    def test_cache_match_is_exact_and_not_title_based(self):
        self.product['title']='A same title'
        import_catalog.save('ozon-connection.json',{'result':{'items':[{'offer_id':'BOOK-A','product_id':8}]}})
        a,b=catalog_status.annotate([copy.deepcopy(self.product),dict(self.product,key='1:9')])
        self.assertTrue(a['ozonStatus']['exists'])
        self.assertFalse(b['ozonStatus']['exists'])

    def test_other_store_history_and_selection_are_isolated(self):
        sid='a'*16
        import_catalog.save(stores.REGISTRY,{'stores':[{'id':sid,'name':'Second','currency':'UZS'}],'assignments':{}})
        self.check([self.row('BOOK-A'),self.row('BOOK-B')])
        with stores.scope(sid):
            import_catalog.save('selection.json',{'keys':['1:2']})
            self.assertEqual(publishing.complete_selection(publishing.history()),[])
            self.assertEqual(ozon.read('selection.json',{})['keys'],['1:2'])
            self.assertFalse(catalog_status.annotate([copy.deepcopy(self.product)])[0]['ozonStatus']['exists'])

    def test_manual_exists_completes_but_not_sent_does_not(self):
        self.record['state']='unknown';import_catalog.save('publish-history.json',[self.record])
        self.assertEqual(publishing.resolve_unknown({'id':'job','outcome':'exists','confirmed':True})['removedKeys'],['1:2','1:5'])
        self.record['id']='next';import_catalog.save('publish-history.json',[self.record])
        import_catalog.save('selection.json',{'keys':['1:2']})
        self.assertEqual(publishing.resolve_unknown({'id':'next','outcome':'not_sent','confirmed':True})['removedKeys'],[])

    def test_background_reads_pending_once_and_never_resubmits(self):
        with patch.object(ozon,'call',return_value={'result':{'items':[self.row('BOOK-A','pending')]}}) as call, patch.object(publishing,'write_once') as send:
            publishing.refresh_pending();publishing.refresh_pending()
            self.assertEqual(call.call_count,1)
            send.assert_not_called()
        self.assertEqual(ozon.read('selection.json',{})['keys'],['1:2','1:5','1:9'])

    def test_background_failure_keeps_selection_and_throttles_retry(self):
        with patch.object(ozon,'call',side_effect=TimeoutError) as call:
            publishing.refresh_pending();publishing.refresh_pending()
            self.assertEqual(call.call_count,1)
        self.assertEqual(ozon.read('selection.json',{})['keys'],['1:2','1:5','1:9'])
