import copy
import unittest
from unittest.mock import patch
import wildberries as wb
import test_wildberries


class RestoreTests(unittest.TestCase):
    def setUp(self):
        test_wildberries.WildberriesTests.setUp(self)
        self.card={'nmID':7,'vendorCode':'BOOK-42','trashedAt':'2026-12-01T10:00:00Z','sizes':[],'photos':[]}
        s=wb.load();s['history']=[{'id':'old','state':'created','item':wb.build(self.product,s),'nmID':7}];wb.store(s)
        for name,result in [('list_cards',[]),('list_trash',[self.card])]:
            p=patch.object(wb,name,return_value=result);mock=p.start();self.addCleanup(p.stop);setattr(self,name,mock)

    def review(self):return wb.prepare_restore({'key':'shop:1'})

    def test_review_reads_only_and_retains_draft(self):
        before=wb.load()['drafts']
        with patch.object(wb,'api',side_effect=AssertionError('Unexpected marketplace write')):
            review=self.review()
        self.assertEqual(review['nmID'],7)
        self.assertEqual(review['kind'],'restore')
        self.assertEqual(wb.load()['drafts'],before)

    def test_confirm_required_and_single_durable_restore(self):
        review=self.review()
        with patch.object(wb,'api') as api,self.assertRaises(ValueError):wb.restore({'reviewId':review['id']})
        api.assert_not_called()
        def send(service,path,body):
            self.assertEqual(wb.load()['recoveries'][-1]['state'],'unknown')
            self.assertEqual((service,path,body),('content','/content/v2/cards/recover',{'nmIDs':[7]}))
            return {'error':False}
        with patch.object(wb,'api',side_effect=send) as api:
            body={'reviewId':review['id'],'confirm':True}
            self.assertEqual(wb.restore(body)['state'],'pending')
            self.assertEqual(wb.restore(body)['state'],'pending')
            self.assertEqual(api.call_count,1)
        self.assertEqual(wb.load()['history'][0]['state'],'created')

    def test_uncertain_response_is_not_retried(self):
        review=self.review()
        with patch.object(wb,'api',side_effect=TimeoutError) as api:
            self.assertEqual(wb.restore({'reviewId':review['id'],'confirm':True})['state'],'unknown')
            with self.assertRaises(ValueError):self.review()
            self.assertEqual(api.call_count,1)

    def test_active_card_prevents_restore(self):
        self.list_cards.return_value=[self.card]
        with self.assertRaises(ValueError):self.review()

    def test_card_changed_since_review_prevents_write(self):
        review=self.review();self.list_trash.return_value=[dict(self.card,trashedAt='later')]
        with patch.object(wb,'api') as api,self.assertRaises(ValueError):wb.restore({'reviewId':review['id'],'confirm':True})
        api.assert_not_called()

    def test_ambiguous_or_absent_trash_blocks_restore(self):
        for cards in [[],[self.card,dict(self.card,nmID=8)]]:
            self.list_trash.return_value=cards
            with self.assertRaises(ValueError):self.review()

    def test_recovery_confirmed_only_by_live_card(self):
        review=self.review()
        with patch.object(wb,'api',return_value={'error':False}):wb.restore({'reviewId':review['id'],'confirm':True})
        state=wb.load();wb.project_cards(state,[])
        self.assertEqual(state['recoveries'][0]['state'],'pending')
        wb.project_cards(state,[self.card]);self.assertEqual(state['recoveries'][0]['state'],'confirmed')
        wb.store(state)
        self.list_trash.return_value=[dict(self.card,trashedAt='next-deletion')]
        self.assertNotEqual(self.review()['id'],review['id'])


class TrashPagingTests(unittest.TestCase):
    def test_trash_cursor_uses_trashed_time(self):
        rows=[{'nmID':i+1,'vendorCode':str(i),'trashedAt':'first'} for i in range(100)]
        with patch.object(wb,'api',side_effect=[{'cards':rows,'cursor':{'total':100,'nmID':100,'trashedAt':'first'}},{'cards':[],'cursor':{'total':0}}]) as api:
            self.assertEqual(len(wb.list_trash()),100)
        self.assertEqual(api.call_args_list[1].args[2]['settings']['cursor'],{'limit':100,'nmID':100,'trashedAt':'first'})

    def test_malformed_trash_is_not_absence(self):
        for result in [{},{'cards':[],'cursor':{}},{'cards':[{'nmID':1}],'cursor':{'total':1}}]:
            with patch.object(wb,'api',return_value=result),self.assertRaises(RuntimeError):wb.list_trash()
