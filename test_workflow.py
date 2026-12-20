import copy
import json
import unittest
from unittest.mock import patch
import book_drafts
import import_catalog
import ozon
import pricing_settings
import publishing
import test_book_drafts as draft_tests


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        draft_tests.DraftTests.setUp(self)
        p=patch.object(publishing,'DATA',import_catalog.DATA);p.start();self.addCleanup(p.stop)
        self.category='200001483:971445087'
        self.schema=[{'id':i,'name':name,'is_required':True,'type':'String','dictionary_id':d,'attribute_complex_id':0}
                     for i,name,d in [(4184,'ISBN',0),(4182,'Author',0),(4180,'Title',0),(85,'Brand',1),(23215,'IKPU',2),(23273,'Direction',3),(8229,'Type',4)]]
        self.schema.append({'id':4191,'name':'Description','is_required':False,'type':'String','dictionary_id':0,'attribute_complex_id':0})
        import_catalog.save('ozon-schema-200001483-971445087.json',{'attributes':self.schema})
        self.rule={'revision':0,'currency':'UZS','vat':'0','confirmed':True,'manualPublishEnabled':True}
        pricing_settings.update(self.rule)
        self.catalog={'selection':{'keys':['1:2','1:5']},'products':[]}
        drafts={};maps={};dictionary={self.category:{}}
        for i,key in enumerate(self.catalog['selection']['keys']):
            product={'key':key,'productId':2+i,'shopId':1,'shopName':'Test','title':'Test book '+str(i),'image':'https://example.com/a.jpg','skuList':[{'skuId':3+i,'price':89000,'quantityFbs':10}]}
            self.catalog['products'].append(product)
            fields=book_drafts.defaults(product)|{'startingPrice':'112000','description':'Test description','author':'Test author','isbn':'9780306406157','offerId':'TEST-'+str(i),'category':self.category,'width':'140','height':'200','depth':'20','weight':'300','brand':'Brand','ikpu':'04901001001000000','direction':'Prose'}
            drafts[key]={'fields':fields,'revision':1,'savedAt':'2026-11-20T00:00:00Z'}
            attrs={str(a):{'id':a+1,'value':fields[f]} for a,f in [(85,'brand'),(23215,'ikpu'),(23273,'direction')]}
            maps[key]={'category':self.category,'attributes':attrs,'mode':'create','target':'','revision':1}
            for aid,v in attrs.items():dictionary[self.category].setdefault(aid,{})[str(v['id'])]=v
        import_catalog.save('book-drafts.json',drafts);import_catalog.save('ozon-mappings.json',maps);import_catalog.save('ozon-dictionary-cache.json',dictionary)

    def prepared(self):
        payload,summary=publishing.build(self.catalog)
        with patch.object(publishing,'refresh_source',return_value=self.catalog),patch.object(publishing,'build',return_value=(payload,summary)):
            review=publishing.prepare(self.catalog)
        return review,payload,summary

    def test_independent_price_and_settings_validation(self):
        self.assertEqual(book_drafts.independent_price('112000'),'112000.00')
        rule=pricing_settings.load();rule['rate']='2'
        with self.assertRaises(ValueError):pricing_settings.update(rule)
        rule['rate']='NaN'
        with self.assertRaises(ValueError):pricing_settings.update(rule)

    def test_payload_uses_dictionary_ids_and_not_uzum_barcode(self):
        payload,_=publishing.build(self.catalog)
        self.assertEqual(payload['items'][0]['price'],'112000.00')
        self.assertNotIn('barcode',payload['items'][0])
        brand=next(a for a in payload['items'][0]['attributes'] if a['id']==85)
        self.assertEqual(brand['values'][0]['dictionary_value_id'],86)
        self.assertNotIn('stock',payload['items'][0])

    def test_uzum_price_changes_do_not_change_ozon_price(self):
        before,_=publishing.build(self.catalog)
        self.catalog['products'][0]['skuList'][0]['price']=1
        after,_=publishing.build(self.catalog)
        self.assertEqual(before['items'][0]['price'],after['items'][0]['price'])

    def test_starting_price_required_only_for_new_books(self):
        drafts=book_drafts.read_drafts();drafts['1:2']['fields']['startingPrice']=''
        import_catalog.save('book-drafts.json',drafts)
        self.assertFalse(book_drafts.book_state(self.catalog)['canPublish'])

    def test_forged_dictionary_id_rejected(self):
        body={'key':'1:2','revision':1,'draftRevision':1,'category':self.category,'mode':'create','target':'','attributes':{'85':999}}
        with self.assertRaises(ValueError):ozon.save_matching(body,self.catalog)

    def test_dictionary_text_change_invalidates_match(self):
        drafts=book_drafts.read_drafts();drafts['1:2']['fields']['brand']='Other';import_catalog.save('book-drafts.json',drafts)
        self.assertFalse(book_drafts.book_state(self.catalog)['canPublish'])

    def test_schema_new_required_field_blocks(self):
        changed=self.schema+[{'id':999,'name':'New required','type':'String','is_required':True}]
        with self.assertRaises(ValueError):publishing.attribute_payload(book_drafts.book_state(self.catalog)['books'][0],changed)

    def test_stale_review_rejected(self):
        review,_,_=self.prepared();rule=pricing_settings.load();rule['currency']='RUB';pricing_settings.update(rule)
        with patch.object(publishing,'write_once') as send:
            with self.assertRaises(ValueError):publishing.publish({'token':review['token'],'confirmed':True},self.catalog)
            send.assert_not_called()

    def test_price_change_blocks_send(self):
        review,payload,summary=self.prepared();payload['items'][0]['price']='999999.00'
        with patch.object(publishing,'refresh_source',return_value=self.catalog),patch.object(publishing,'build',return_value=(payload,summary)),patch.object(publishing,'write_once') as send:
            with self.assertRaises(ValueError):publishing.publish({'token':review['token'],'confirmed':True},self.catalog)
            send.assert_not_called()

    def test_schema_order_does_not_change_review_payload(self):
        before,_=publishing.build(self.catalog)
        with patch.object(ozon,'schema',return_value=list(reversed(self.schema))):
            after,_=publishing.build(self.catalog)
        self.assertEqual(publishing.digest(before),publishing.digest(after))

    def test_confirmation_required(self):
        review,_,_=self.prepared()
        with self.assertRaises(ValueError):publishing.publish({'token':review['token'],'confirmed':False},self.catalog)

    def test_duplicate_click_sends_once(self):
        review,payload,summary=self.prepared()
        with patch.object(publishing,'refresh_source',return_value=self.catalog),patch.object(publishing,'build',return_value=(payload,summary)),patch.object(publishing,'write_once',return_value={'result':{'task_id':123}}) as send:
            result=publishing.publish({'token':review['token'],'confirmed':True},self.catalog)
            self.assertEqual(result['state'],'submitted')
            with self.assertRaises(ValueError):publishing.publish({'token':review['token'],'confirmed':True},self.catalog)
            self.assertEqual(send.call_count,1)

    def test_timeout_is_unknown_and_not_retried(self):
        review,payload,summary=self.prepared()
        with patch.object(publishing,'refresh_source',return_value=self.catalog),patch.object(publishing,'build',return_value=(payload,summary)),patch.object(publishing,'write_once',side_effect=TimeoutError) as send:
            result=publishing.publish({'token':review['token'],'confirmed':True},self.catalog)
            self.assertEqual(result['state'],'unknown');self.assertEqual(send.call_count,1)
            next_review=publishing.prepare(self.catalog)
            with self.assertRaises(ValueError):publishing.publish({'token':next_review['token'],'confirmed':True},self.catalog)
            self.assertEqual(send.call_count,1)

    def test_imported_with_errors_is_not_success(self):
        import_catalog.save('publish-history.json',[{'id':'x','taskId':1,'state':'submitted','summary':[{'key':'1:2','offerId':'TEST-0'},{'key':'1:5','offerId':'TEST-1'}]}])
        with patch.object(ozon,'call',return_value={'result':{'items':[{'offer_id':'TEST-0','status':'imported','errors':[{'code':'bad'}]},{'offer_id':'TEST-1','status':'imported','errors':[]}]}}):
            self.assertEqual(publishing.check_status('x')['state'],'needs_attention')

    def test_partial_errors_do_not_allow_pending_items_to_resend(self):
        import_catalog.save('publish-history.json',[{'id':'x','taskId':1,'state':'submitted','summary':[{'key':'1:2','offerId':'TEST-0'},{'key':'1:5','offerId':'TEST-1'}]}])
        with patch.object(ozon,'call',return_value={'result':{'items':[{'offer_id':'TEST-0','status':'failed','errors':[{'code':'bad'}]},{'offer_id':'TEST-1','status':'pending','errors':[]}]}}):
            self.assertEqual(publishing.check_status('x')['state'],'processing')

    def test_existing_offer_is_not_silently_updated(self):
        import_catalog.save('ozon-connection.json',{'result':{'items':[{'offer_id':'TEST-0','product_id':55}]}})
        with self.assertRaises(ValueError):publishing.build(self.catalog)

    def test_update_preserves_other_attributes(self):
        maps=ozon.mappings();maps['1:2'].update(mode='update',target='55');import_catalog.save('ozon-mappings.json',maps)
        import_catalog.save('ozon-connection.json',{'result':{'items':[{'offer_id':'TEST-0','product_id':55}]}})
        old={'id':55,'name':'Existing','description_category_id':200001483,'type_id':971445087,'attributes':[{'id':888,'values':[{'value':'keep'}]}],'complex_attributes':[{'attributes':[]}],'barcode':'OZN55'}
        with patch.object(ozon,'existing',return_value=(old,{'currency_code':'UZS','price':'100000','old_price':'120000'})):
            payload,_=publishing.build(self.catalog)
            self.assertIn(888,{a['id'] for a in payload['items'][0]['attributes']})
            self.assertEqual(payload['items'][0]['barcode'],'OZN55')
            self.assertEqual(payload['items'][0]['price'],'100000.00')


if __name__=='__main__':unittest.main()

class VatTests(unittest.TestCase):
    def test_vat_is_always_zero(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as d, patch.object(pricing_settings,'DATA',Path(d)), patch('import_catalog.DATA',Path(d)):
            self.assertEqual(pricing_settings.load()['vat'],'0')
            saved=pricing_settings.update({'revision':0,'currency':'UZS','vat':'0.05','confirmed':True,'manualPublishEnabled':True})
            self.assertEqual(saved['vat'],'0');self.assertEqual(pricing_settings.load()['vat'],'0')
            saved=pricing_settings.update({'revision':1,'currency':'UZS','confirmed':True,'manualPublishEnabled':True})
            self.assertEqual(saved['vat'],'0')
