import copy
import json
import time
import unittest
from unittest.mock import patch
import catalog_status
import import_catalog
import marketplace_presence as presence
import ozon
import wildberries as wb
import test_wildberries


class Checks(unittest.TestCase):
    def setUp(self):
        test_wildberries.WildberriesTests.setUp(self)
        p=patch.object(ozon, 'DATA', self.root);p.start();self.addCleanup(p.stop)

    def test_independent_checks_and_coalescing(self):
        with patch.object(ozon,'listings',side_effect=TimeoutError), patch.object(wb,'refresh_presence',return_value=2) as read:
            result=presence.check();presence.check()
        self.assertFalse(result['checks'][0]['ok'])
        self.assertTrue(result['checks'][1]['ok'])
        self.assertEqual(read.call_count,1)
        self.assertEqual(result['products'][0]['ozonStatus']['state'],'unverified')

    def test_failure_preserves_last_success_and_never_reports_absent(self):
        saved={'x':{'checkedAt':'previous','count':3,'attemptEpoch':0,'ok':True}}
        presence.run_check(saved,'x','Ozon',lambda:1/0)
        self.assertEqual(saved['x']['checkedAt'],'previous')
        self.assertEqual(saved['x']['count'],3)
        self.assertIsNone(presence.verified_status({'state':'new','exists':False},saved['x'],'Ozon')['exists'])

    def test_content_presence_does_not_read_prices_or_change_drafts(self):
        before=wb.load()
        with patch.object(wb,'list_cards',return_value=[{'nmID':8,'vendorCode':'BOOK-42','sizes':[],'photos':[]}]), patch.object(wb,'list_prices',side_effect=AssertionError):
            self.assertEqual(wb.refresh_presence(),1)
        after=wb.load()
        self.assertEqual(before['drafts'],after['drafts'])
        self.assertEqual(before['checkedAt'],after['checkedAt'])
        self.assertTrue(wb.status(self.product,after)['exists'])

    def test_removed_wb_card_overrides_historical_upload(self):
        state=wb.load();item=wb.build(self.product,state)
        state['history']=[{'state':'complete','nmID':8,'item':item}]
        wb.project_cards(state,[])
        self.assertEqual(wb.status(self.product,state)['state'],'missing')
        wb.project_cards(state,[{'nmID':8,'vendorCode':'RENAMED','sizes':[],'photos':[]}])
        self.assertTrue(wb.status(self.product,state)['exists'])

    def test_missing_or_malformed_wb_cards_dont_replace_snapshot(self):
        original=wb.load()
        with patch.object(wb,'list_cards',return_value=[{'nmID':8}]),self.assertRaises(RuntimeError):wb.refresh_presence()
        self.assertEqual(wb.load(),original)

    def test_ozon_incomplete_pagination_preserves_previous_snapshot(self):
        import_catalog.save('ozon-connection.json',{'checkedAt':'old','result':{'items':[]}})
        with patch.object(ozon,'call',return_value={'result':{'items':[],'total':1}}),self.assertRaises(ValueError):ozon.listings()
        self.assertEqual(ozon.read('ozon-connection.json',{})['checkedAt'],'old')
        with patch.object(ozon,'call',return_value={'result':{}}),self.assertRaises(ValueError):ozon.listings()

    def test_ozon_deleted_and_archived_are_not_currently_present(self):
        record={'state':'manually_reconciled','resolution':'exists','summary':[{'key':self.product['key'],'offerId':'BOOK-42'}]}
        import_catalog.save('publish-history.json',[record])
        import_catalog.save('ozon-connection.json',{'checkedAt':'now','result':{'items':[]}})
        self.assertEqual(catalog_status.annotate([copy.deepcopy(self.product)])[0]['ozonStatus']['state'],'missing')
        import_catalog.save('ozon-connection.json',{'checkedAt':'now','result':{'items':[{'offer_id':'BOOK-42','product_id':3,'archived':True}]}})
        self.assertFalse(catalog_status.annotate([copy.deepcopy(self.product)])[0]['ozonStatus']['exists'])

    def test_complete_pagination_and_current_store_mapping(self):
        with patch.object(ozon,'call',side_effect=[{'result':{'items':[{'offer_id':'A','product_id':1}],'total':2,'last_id':'next'}},{'result':{'items':[{'offer_id':'B','product_id':2}],'total':2}}]):
            self.assertEqual(len(ozon.listings()),2)
        import_catalog.save('ozon-mappings.json',{self.product['key']:{'target':'2'}})
        self.assertTrue(catalog_status.annotate([copy.deepcopy(self.product)])[0]['ozonStatus']['exists'])

    def test_no_token_does_not_prevent_ozon_check(self):
        with patch.object(wb,'token',side_effect=ValueError),patch.object(ozon,'listings',return_value=[]):result=presence.check()
        self.assertTrue(result['checks'][0]['ok'])
        self.assertFalse(result['checks'][1]['ok'])

    def test_stale_success_is_unverified(self):
        report={'ok':True,'attemptEpoch':time.time()-121}
        self.assertEqual(presence.verified_status({'state':'exists','exists':True},report,'WB')['state'],'unverified')
