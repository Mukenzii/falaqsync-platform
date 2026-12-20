import json
import tempfile
import unittest
from pathlib import Path
from datetime import datetime,timezone
from unittest.mock import patch
import import_catalog,ozon,stores
import sales_dashboard as d

class DashboardTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name)
        for module in (d,import_catalog):
            p=patch.object(module,'DATA',self.root);p.start();self.addCleanup(p.stop)
        self.end=datetime(2026,12,3,12,tzinfo=timezone.utc)
        self.avail={'orders':True,'sales':True,'returns':True}
    def test_distinct_orders_and_separate_currencies(self):
        rows=[d.event('2026-12-03','A','A',order='same',ordered=2,sold=2,revenue='20',currency='UZS'),d.event('2026-12-03','B','B',order='same',ordered=1,sold=1,revenue='5',currency='RUB')]
        result=d.summarize(rows,7,self.end,self.avail)
        self.assertEqual(result['metrics']['orders'],1);self.assertEqual(result['metrics']['sold'],3)
        self.assertEqual(result['revenue'],{'UZS':'20','RUB':'5'})
    def test_returns_are_not_additional_orders_or_gross_revenue(self):
        result=d.summarize([d.event('2026-12-03','A','A',returned=1)],7,self.end,self.avail)
        self.assertEqual(result['metrics']['orders'],0);self.assertEqual(result['metrics']['returned'],1);self.assertEqual(result['revenue'],{})
    def test_window_and_timezone(self):
        self.assertEqual(d.day('2026-12-02T22:00:00Z'),'2026-12-03')
        rows=[d.event('2026-11-26','A','A',sold=9),d.event('2026-11-27','A','A',sold=2),d.event('2026-12-04','A','A',sold=7)]
        result=d.summarize(rows,7,self.end,self.avail)
        self.assertEqual(result['metrics']['sold'],2);self.assertEqual(len(result['daily']),7)
    def test_failed_source_is_unknown_not_zero(self):
        result=d.summarize([],7,self.end,{'orders':False,'sales':False,'returns':False})
        self.assertIsNone(result['metrics']['orders']);self.assertIsNone(result['metrics']['sold']);self.assertIsNone(result['revenue']);self.assertIsNone(result['daily'][0]['sold'])
    def test_missing_money_is_explicit(self):
        result=d.summarize([d.event('2026-12-03','A','A',sold=3)],7,self.end,self.avail)
        self.assertEqual(result['revenueMissingUnits'],3)
    def test_wb_sales_returns_and_cancellations(self):
        sales=d.wb_events([{'saleID':'S1','nmId':1,'date':'2026-12-03','finishedPrice':10},{'saleID':'R1','nmId':1,'date':'2026-12-03','finishedPrice':10}],'sales')
        orders=d.wb_events([{'srid':'one','nmId':1,'date':'2026-12-03','isCancel':True}],'orders')
        result=d.summarize(sales+orders,7,self.end,self.avail)
        self.assertEqual(result['metrics']['sold'],1);self.assertEqual(result['metrics']['returned'],1);self.assertEqual(result['metrics']['cancelled'],1);self.assertEqual(result['revenue'],{'RUB':'10'})
    def test_wb_bad_sale_type_rejected(self):
        with self.assertRaises(ValueError):d.wb_events([{'saleID':'?','nmId':1,'date':'2026-12-03'}],'sales')
    def test_uzum_never_counts_unissued_order_as_sale(self):
        rows=[{'id':1,'shopId':1,'orderId':5,'productId':7,'date':1796252400000,'status':'PROCESSING','amount':2,'dateIssued':None,'sellPrice':10,'amountReturns':0},
              {'id':2,'shopId':1,'orderId':6,'productId':8,'date':1796252400000,'status':'TO_WITHDRAW','amount':3,'dateIssued':1796252400000,'sellPrice':10,'amountReturns':1},
              {'id':3,'shopId':1,'orderId':7,'productId':9,'date':1796252400000,'status':'CANCELED','amount':1,'dateIssued':None,'sellPrice':10,'amountReturns':1}]
        with patch.object(d,'config',return_value={'UZUM_API_KEY':'test'}),patch.object(d,'read_catalog',return_value={'shops':[{'id':1}]}),patch.object(d,'request',return_value={'orderItems':rows,'totalElements':3}):
            events=d.uzum_events(self.end,self.end)
        self.assertEqual([r['sold'] for r in events],[0,3,0]);self.assertEqual([r['returned'] for r in events],[0,1,0])
    def test_uzum_incomplete_pagination_rejected(self):
        with patch.object(d,'config',return_value={'UZUM_API_KEY':'test'}),patch.object(d,'read_catalog',return_value={'shops':[{'id':1}]}),patch.object(d,'request',return_value={'orderItems':[],'totalElements':3}),self.assertRaises(ValueError):d.uzum_events(self.end,self.end)
    def test_ozon_current_endpoint_and_cursor(self):
        pages=[{'postings':[{'posting_number':'1','order_id':8,'created_at':'2026-12-03','status':'delivered','products':[{'offer_id':'A','quantity':2,'price':'10','currency_code':'UZS'}]}],'has_next':True,'cursor':'next'}, {'postings':[],'has_next':False}]
        with patch.object(ozon,'call',side_effect=pages) as call:result=d.ozon_postings(self.end,self.end,'fbo')
        self.assertEqual(call.call_args.args[0],'/v3/posting/fbo/list');self.assertEqual(call.call_args.args[1]['cursor'],'next');self.assertEqual(result[0]['sold'],2)
    def test_ozon_stock_total_items_only(self):
        response={'items':[{'offer_id':'A','stocks':[{'type':'fbs','present':10,'reserved':3},{'type':'fbo','present':50,'reserved':1}]}],'total_items':1}
        with patch.object(d,'read_catalog',return_value={'products':[]}),patch.object(ozon,'call',return_value=response):result=d.inventory('ozon')
        self.assertEqual(result[0]['quantity'],7)
    def test_ozon_incomplete_stocks_rejected(self):
        with patch.object(d,'read_catalog',return_value={'products':[]}),patch.object(ozon,'call',return_value={'items':[],'total_items':1}),self.assertRaises(ValueError):d.inventory('ozon')
    def test_ozon_account_cache_isolation(self):
        with patch.object(d,'config',return_value={'OZON_CLIENT_ID':'1'}),patch.object(stores,'current',return_value='default'):one=d.account_key('ozon')
        with patch.object(d,'config',return_value={'OZON_CLIENT_ID':'2'}),patch.object(stores,'current',return_value='default'):two=d.account_key('ozon')
        self.assertNotEqual(one,two)
    def test_cache_contains_aggregates_not_order_identifiers(self):
        rows=[d.event('2026-12-03','A','A',order='PRIVATE-ORDER-ID',ordered=1)]
        with patch.object(d,'uzum_events',return_value=rows),patch.object(d,'inventory',return_value=[]):result=d.fetch('uzum')
        self.assertNotIn('PRIVATE-ORDER-ID',json.dumps(result))
    def test_failed_refresh_preserves_successful_cache(self):
        class ImmediateThread:
            def __init__(self, target, **kw):self.target=target
            def start(self):self.target()
        prior={'version':2,'availability':{'sales':True},'epoch':0}
        failed={'availability':{'sales':False},'errors':['API denied']}
        with patch.object(d,'account_key',return_value='failed-test'),patch.object(d,'cached',return_value=prior),patch.object(d,'fetch',return_value=failed),patch.object(d,'save') as save,patch.object(d.threading,'Thread',ImmediateThread):
            d.JOBS.pop('failed-test',None);d.refresh('uzum')
            save.assert_not_called();self.assertFalse(d.JOBS['failed-test']['running'])
            self.assertIn('API denied',d.JOBS['failed-test']['error']);d.JOBS.pop('failed-test')

    def test_uzum_reports_progress_and_uses_larger_pages(self):
        from unittest.mock import Mock
        progress=Mock()
        with patch.object(d,'config',return_value={'UZUM_API_KEY':'test'}),patch.object(d,'read_catalog',return_value={'shops':[{'id':1}]}),patch.object(d,'request',return_value={'orderItems':[],'totalElements':0}) as request:
            d.uzum_events(self.end,self.end,progress)
        self.assertIn('size=500',request.call_args.args[0])
        self.assertEqual(progress.call_args.kwargs['received'],0)
        self.assertEqual(progress.call_args.kwargs['total'],0)

    def test_refresh_coalesces_background_jobs(self):
        with patch.object(d,'account_key',return_value='test'),patch.object(d.threading,'Thread') as thread:
            d.JOBS.pop('test',None);d.refresh('uzum');d.refresh('uzum',force=True)
            thread.assert_called_once();d.JOBS.pop('test',None)

if __name__=='__main__':unittest.main()
