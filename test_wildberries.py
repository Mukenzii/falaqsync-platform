import copy
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
import wildberries as wb
import import_catalog
import book_drafts


class WildberriesTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        for mod in (wb, import_catalog, book_drafts):
            p = patch.object(mod, 'DATA', self.root); p.start(); self.addCleanup(p.stop)
        p = patch.object(wb, 'token', return_value='test-token'); p.start(); self.addCleanup(p.stop)
        self.product = {'key':'shop:1', 'title':'Test book', 'shopName':'Test', 'image':'https://example.test/book.jpg',
                        'skuList':[{'skuId':42,'barcode':'1234567890123','price':150000,'skuDimension':{'width':145,'length':210,'height':16,'weight':350}}]}
        (self.root/'catalog.json').write_text(json.dumps({'products':[self.product]}))
        self.attrs = [{'charcID':1,'name':'Автор','charcType':1,'maxCount':3,'required':True},
                      {'charcID':2,'name':'Количество страниц','charcType':4,'maxCount':0},
                      {'charcID':3,'name':'Описание','charcType':0,'existNamedField':True}]
        state=wb.load();state.update(credentialFingerprint=wb.credential_version(),currency='RUB',checkedEpoch=time.time(),checkedAt=wb.now(),schemas={'381':self.attrs})
        state['drafts']['shop:1']={'fields':{'title':'Test book','description':'A book description','price':'750','vendorCode':'BOOK-42'},'attributes':{'1':'Test Author','2':'240'}}
        wb.store(state)

    def prepare(self): return wb.prepare({'key':'shop:1'})

    def publish(self, side_effect=None):
        review=self.prepare()
        with patch.object(wb,'api',side_effect=side_effect or [{'cards':[]},{'error':False}]) as api:
            result=wb.publish({'reviewId':review['id'],'confirm':True})
        return result,api

    def test_units_and_currency_are_explicit(self):
        item=wb.build(self.product,wb.load());v=item['payload']['variants'][0]
        self.assertEqual(v['dimensions'],{'width':15,'length':21,'height':2,'weightBrutto':.35})
        self.assertEqual(v['sizes'],[{'techSize':'0','price':750}])
        self.assertEqual(item['currency'],'RUB')
        self.assertNotIn('stock',str(item))

    def test_uzum_price_not_copied(self):
        state=wb.load();state['drafts']={}
        f,a=wb.fields(self.product,state)
        self.assertEqual(f['price'],'');self.assertEqual(f['barcode'],'')
        self.assertEqual(f['width'],'145')

    def test_rejects_wrong_currency_missing_required_and_too_many_values(self):
        state=wb.load()
        for change in ('currency','missing','too_many','nan','title'):
            s=copy.deepcopy(state)
            if change=='currency':s['currency']='UZS'
            if change=='missing':s['drafts']['shop:1']['attributes']['1']=''
            if change=='too_many':s['drafts']['shop:1']['attributes']['1']='a\nb\nc\nd'
            if change=='nan':s['drafts']['shop:1']['fields']['price']='NaN'
            if change=='title':s['drafts']['shop:1']['fields']['title']='x'*61
            with self.subTest(change=change),self.assertRaises(ValueError):wb.build(self.product,s)

    def test_common_draft_prefill_preserves_wb_override(self):
        (self.root/'book-drafts.json').write_text(json.dumps({'shop:1':{'fields':{'author':'Common author','pages':'100','title':'Common title'}}}))
        f,a=wb.fields(self.product,wb.load())
        self.assertEqual(f['title'],'Test book');self.assertEqual(a['1'],'Test Author')
        state=wb.load();state['drafts']={}
        f,a=wb.fields(self.product,state)
        self.assertEqual(a['1'],'Common author');self.assertEqual(a['2'],'100')

    def test_double_click_only_creates_once(self):
        review=self.prepare()
        with patch.object(wb,'api',side_effect=[{'cards':[]},{'error':False}]) as api:
            a=wb.publish({'reviewId':review['id'],'confirm':True})
            b=wb.publish({'reviewId':review['id'],'confirm':True})
        self.assertEqual(a,b);self.assertEqual(api.call_count,2)
        self.assertEqual(a['state'],'pending')

    def test_timeout_is_durable_and_cannot_resubmit_even_with_new_vendor(self):
        result,api=self.publish([{'cards':[]},wb.APIError()])
        self.assertEqual(result['state'],'unknown')
        state=wb.load();state['drafts']['shop:1']['fields']['vendorCode']='OTHER';wb.store(state)
        with self.assertRaises(ValueError):self.prepare()

    def test_intent_saved_before_request(self):
        def call(service,path,body):
            if path.endswith('/list'):return {'cards':[]}
            self.assertEqual(wb.load()['history'][0]['state'],'unknown')
            return {'error':False}
        self.publish(call)

    def test_changed_draft_invalidates_review(self):
        review=self.prepare();state=wb.load();state['drafts']['shop:1']['fields']['price']='800';wb.store(state)
        with patch.object(wb,'api') as api,self.assertRaises(ValueError):wb.publish({'reviewId':review['id'],'confirm':True})
        api.assert_not_called()

    def test_external_duplicate_rejected_before_write(self):
        review=self.prepare()
        with patch.object(wb,'api',return_value={'cards':[{'vendorCode':'BOOK-42'}]}) as api,self.assertRaises(ValueError):
            wb.publish({'reviewId':review['id'],'confirm':True})
        self.assertEqual(api.call_count,1);self.assertEqual(wb.load()['history'],[])

    def test_rejection_can_be_corrected_but_old_review_never_resends(self):
        result,api=self.publish([{'cards':[]},wb.APIError(400)])
        self.assertEqual(result['state'],'failed')
        self.assertTrue(self.prepare()['id'])

    def test_only_confirmed_card_removes_selection_and_completion_requires_images_price(self):
        result,_=self.publish();state=wb.load();state['selected']=['shop:1']
        wb.reconcile(state,[],[],{})
        self.assertEqual(state['selected'],['shop:1'])
        cards=[{'nmID':7,'vendorCode':'BOOK-42','sizes':[],'photos':[]}]
        goods=[{'nmID':7,'currencyIsoCode4217':'RUB','discount':0,'sizes':[{'price':750}]}]
        wb.reconcile(state,cards,goods,{})
        self.assertEqual(state['selected'],[]);self.assertEqual(state['history'][0]['state'],'created')
        cards[0]['photos']=[{'big':'https://example.test/photo.jpg'}]
        wb.reconcile(state,cards,goods,{})
        self.assertEqual(state['history'][0]['state'],'complete')
        goods[0]['currencyIsoCode4217']='UZS'
        wb.reconcile(state,cards,goods,{})
        self.assertEqual(state['history'][0]['state'],'created')

    def test_old_wb_error_does_not_reject_new_attempt(self):
        self.publish();state=wb.load()
        wb.reconcile(state,[],[],{'BOOK-42':{'updatedAt':'2000-01-01T00:00:00Z','messages':['old error']}})
        self.assertEqual(state['history'][0]['state'],'pending')
        wb.reconcile(state,[],[],{'BOOK-42':{'updatedAt':wb.now(),'messages':['current error']}})
        self.assertEqual(state['history'][0]['state'],'failed')

    def test_paginated_cards_and_broken_cursor(self):
        rows=[{'nmID':i} for i in range(100)]
        with patch.object(wb,'api',side_effect=[{'cards':rows,'cursor':{'total':100,'updatedAt':'a','nmID':99}},{'cards':[{'nmID':101}],'cursor':{'total':1}}]):
            self.assertEqual(len(wb.list_cards()),101)
        with patch.object(wb,'api',return_value={'cards':rows,'cursor':{'total':100,'updatedAt':'a','nmID':99}}),self.assertRaises(RuntimeError):wb.list_cards()

    def test_failed_refresh_preserves_previous_snapshot(self):
        state=wb.load();state['checkedEpoch']=0;state['cards']=[{'nmID':9}];wb.store(state)
        with patch.object(wb,'api',return_value={}),patch.object(wb,'list_cards',side_effect=wb.APIError()),self.assertRaises(wb.APIError):wb.refresh()
        self.assertEqual(wb.load()['cards'],[{'nmID':9}])

    def test_account_isolation(self):
        with patch.object(wb,'token',return_value='other-token'):
            self.assertEqual(wb.load()['drafts'],{})
            state=wb.load();state['selected']=['different'];wb.store(state)
        self.assertEqual(wb.load()['selected'],[])

    def test_stock_endpoints_are_never_called(self):
        result,api=self.publish()
        self.assertTrue(all('/stocks' not in call.args[1] for call in api.call_args_list))

    def test_finish_requires_confirmation_and_does_not_overwrite_existing_photos(self):
        result,_=self.publish();state=wb.load();rec=state['history'][0];rec.update(state='created',nmID=7,photoCount=1,photosConfirmed=False,priceConfirmed=True);wb.store(state)
        with self.assertRaises(ValueError):wb.finish({'id':rec['id']})
        with patch.object(wb,'api') as api:wb.finish({'id':rec['id'],'confirm':True})
        api.assert_not_called()

    def test_media_timeout_cannot_be_automatically_repeated(self):
        self.publish();state=wb.load();rec=state['history'][0];rec.update(state='created',nmID=7,photoCount=0,photosConfirmed=False,priceConfirmed=True);wb.store(state)
        with patch.object(wb,'list_cards',return_value=[{'nmID':7,'vendorCode':'BOOK-42','photos':[]}]),patch.object(wb,'api',side_effect=wb.APIError()),self.assertRaises(wb.APIError):wb.finish({'id':rec['id'],'confirm':True})
        with patch.object(wb,'api') as api,self.assertRaises(ValueError):wb.finish({'id':rec['id'],'confirm':True})
        api.assert_not_called()

    def test_messages_redact_tokens(self):
        self.assertNotIn('test-token',wb.clean_message('rejected test-token'))

    def test_stale_editor_cannot_overwrite_another_admin(self):
        first = {'key':'shop:1','fields':{'title':'First edit'},'attributes':{},'revision':0}
        self.assertEqual(wb.save_draft(first)['revision'],1)
        with self.assertRaises(ValueError):wb.save_draft(dict(first,fields={'title':'Stale edit'}))
        self.assertEqual(wb.load()['drafts']['shop:1']['fields']['title'],'First edit')

    def test_malformed_preflight_prevents_creation(self):
        review=self.prepare()
        with patch.object(wb,'api',return_value={}) as api,self.assertRaises(RuntimeError):
            wb.publish({'reviewId':review['id'],'confirm':True})
        self.assertEqual(api.call_count,1)
        self.assertEqual(wb.load()['history'],[])

    def test_wb_routes_require_authentication_and_origin(self):
        import test_production,production
        req=test_production.ProductionTests().request
        with patch.dict('os.environ',{'NASHR_PUBLIC_ORIGIN':''}),patch.object(production.server.auth,'current',return_value=None):
            self.assertEqual(req('/api/wb')['status'],401)
            self.assertEqual(req('/wildberries')['status'],303)
            self.assertEqual(req('/api/wb/publish',method='POST',body=b'{}')['status'],403)
        with patch.dict('os.environ',{'NASHR_PUBLIC_ORIGIN':''}),patch.object(production.server.auth,'current',return_value={'role':'admin'}),patch.object(wb,'public_state',return_value={'configured':True}):
            self.assertEqual(req('/api/wb')['status'],200)
            self.assertEqual(req('/wildberries')['status'],200)
            self.assertEqual(req('/wb-guide')['status'],200)

    def test_live_existing_barcode_blocks_duplicate(self):
        state=wb.load();state['drafts']['shop:1']['fields']['barcode']='1234567890123';wb.store(state)
        review=self.prepare()
        with patch.object(wb,'api',side_effect=[{'cards':[]},{'cards':[{'vendorCode':'OTHER','sizes':[{'skus':['1234567890123']}]}]}]) as api,self.assertRaises(ValueError):
            wb.publish({'reviewId':review['id'],'confirm':True})
        self.assertEqual(api.call_count,2)
        self.assertEqual(wb.load()['history'],[])

    def test_rate_limit_is_persistent_and_does_not_retry(self):
        import urllib.error
        from unittest.mock import Mock
        opener=Mock();opener.open.side_effect=urllib.error.HTTPError('https://discounts-prices-api.wildberries.ru/test',429,'limit',{'X-Ratelimit-Retry':'90'},None)
        with patch.object(wb.urllib.request,'build_opener',return_value=opener),patch.object(wb.time,'sleep'):
            with self.assertRaises(wb.APIError):wb.api('prices','/test',{'data':[]})
            self.assertEqual(opener.open.call_count,1)
            wb.COOLDOWN.clear()  # Simulate restarting the process; disk cooldown must still apply.
            with self.assertRaises(RuntimeError):wb.api('prices','/test',{'data':[]})
            self.assertEqual(opener.open.call_count,1)
        self.assertTrue((self.root/'wb-cooldowns.json').exists())

    def test_server_error_never_retries_mutation_or_leaks_token(self):
        import urllib.error
        from unittest.mock import Mock
        opener=Mock();opener.open.side_effect=urllib.error.HTTPError('https://content-api.wildberries.ru/test',503,'test-token',{},None)
        with patch.object(wb.urllib.request,'build_opener',return_value=opener),patch.object(wb.time,'sleep'):
            with self.assertRaises(wb.APIError) as error:wb.api('content','/test',{'data':[]})
            self.assertEqual(opener.open.call_count,1)
            self.assertNotIn('test-token',str(error.exception))

    def shared(self, **changes):
        path=self.root/'book-drafts.json'
        data=json.loads(path.read_text()) if path.exists() else {}
        old=data.get('shop:1',{})
        fields={'title':'Shared title','author':'Shared author','isbn':'9780306406157','language':'Узбекский','pages':'240','binding':'Мягкая обложка','description':'Shared description','publisher':'Publisher','skuId':'42','images':'https://example.test/shared.jpg','width':'145','height':'210','depth':'16','weight':'350'}
        fields.update(old.get('fields',{}));fields.update(changes)
        revision=old.get('revision',0)+1
        data['shop:1']={'fields':fields,'revision':revision}
        path.write_text(json.dumps(data))
        return revision

    def link(self, enabled=True):
        state=wb.load()
        return wb.from_ozon({'key':'shop:1','enabled':enabled,'sourceRevision':wb.read_drafts()['shop:1']['revision'],
                             'revision':state['drafts'].get('shop:1',{}).get('revision',0)})

    def test_shared_choice_selects_wb_and_maps_fields_without_external_calls(self):
        state=wb.load();state['drafts']={};wb.store(state);self.shared()
        with patch.object(wb,'api',side_effect=AssertionError('No external writes')):self.link()
        state=wb.load();f,a=wb.fields(self.product,state)
        self.assertEqual(state['selected'],['shop:1'])
        self.assertEqual(f['title'],'Shared title');self.assertEqual(a['1'],'Shared author')
        self.assertEqual(a['2'],'240');self.assertEqual(f['price'],'')
        self.assertEqual(f['brand'],'Publisher');self.assertEqual(f['images'],'https://example.test/shared.jpg')

    def test_linked_fields_follow_shared_edits_and_preserve_wb_specific_values(self):
        state=wb.load();state['drafts']={};wb.store(state);self.shared();self.link()
        state=wb.load();f,a=wb.fields(self.product,state)
        wb.save_draft({'key':'shop:1','revision':1,'sourceRevision':1,'fields':dict(f,title='Short WB title',price='900'),'attributes':a})
        self.shared(title='New long shared title',author='New shared author',weight='500')
        f,a=wb.fields(self.product,wb.load())
        self.assertEqual(f['title'],'Short WB title');self.assertEqual(f['price'],'900')
        self.assertEqual(f['weight'],'500');self.assertEqual(a['1'],'New shared author')

    def test_unlink_preserves_draft_and_freezes_shared_values(self):
        state=wb.load();state['drafts']={};wb.store(state);self.shared();self.link()
        self.shared(author='Second author');self.link(False)
        self.shared(author='Third author')
        state=wb.load();self.assertEqual(state['selected'],[])
        self.assertEqual(wb.fields(self.product,state)[1]['1'],'Second author')
        self.assertFalse(state['drafts']['shop:1']['linkedFromOzon'])

    def test_stale_shared_revision_cannot_link(self):
        self.shared()
        with self.assertRaises(ValueError):wb.from_ozon({'key':'shop:1','enabled':True,'revision':0,'sourceRevision':0})
        self.assertEqual(wb.load()['selected'],[])

    def test_stale_wb_editor_cannot_overwrite_new_shared_fields(self):
        state=wb.load();state['drafts']={};wb.store(state);self.shared();self.link()
        f,a=wb.fields(self.product,wb.load());self.shared(author='New author')
        with self.assertRaises(ValueError):wb.save_draft({'key':'shop:1','revision':1,'sourceRevision':1,'fields':f,'attributes':a})
        self.assertEqual(wb.fields(self.product,wb.load())[1]['1'],'New author')

    def test_existing_wb_draft_overrides_survive_opt_in(self):
        self.shared();self.link()
        f,a=wb.fields(self.product,wb.load())
        self.assertEqual(f['title'],'Test book');self.assertEqual(f['price'],'750')
        self.assertEqual(a['1'],'Test Author')

    def test_already_submitted_book_is_not_selected_again_when_linked(self):
        self.publish();self.shared();self.link()
        self.assertEqual(wb.load()['selected'],[])
        self.assertEqual(len(wb.load()['history']),1)

    def test_explicit_blank_wb_override_survives_later_ozon_save(self):
        state=wb.load();state['drafts']={};wb.store(state);self.shared();self.link()
        f,a=wb.fields(self.product,wb.load());a['1']=''
        wb.save_draft({'key':'shop:1','revision':1,'sourceRevision':1,'fields':f,'attributes':a})
        self.shared(author='Changed author');self.link()
        self.assertEqual(wb.fields(self.product,wb.load())[1]['1'],'')

    def test_prepare_automatically_refreshes_stale_metadata(self):
        state=wb.load();state['checkedEpoch']=time.time()-901;wb.store(state)
        def refresh(include_schema=False):
            state=wb.load();state['checkedEpoch']=time.time();wb.store(state)
        with patch.object(wb,'refresh',side_effect=refresh) as check:
            review=self.prepare()
        self.assertTrue(review['id']);check.assert_called_once_with(include_schema=False)

    def test_changed_key_forces_refresh_even_when_metadata_is_recent(self):
        state=wb.load();state['credentialFingerprint']='old-key';wb.store(state)
        def refresh(include_schema=False):
            state=wb.load();state['credentialFingerprint']=wb.credential_version();wb.store(state)
        with patch.object(wb,'refresh',side_effect=refresh) as check:self.prepare()
        check.assert_called_once_with(include_schema=True)

    def test_failed_auto_refresh_cannot_produce_publish_review(self):
        state=wb.load();state['checkedEpoch']=0;wb.store(state)
        with patch.object(wb,'refresh',side_effect=wb.APIError(401)),self.assertRaises(wb.APIError):self.prepare()
        self.assertEqual(wb.load()['reviews'],{})

    def test_recent_metadata_does_not_spend_another_api_request(self):
        with patch.object(wb,'refresh') as check:self.prepare()
        check.assert_not_called()


if __name__=='__main__':unittest.main()
