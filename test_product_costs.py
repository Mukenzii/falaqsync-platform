import json
import tempfile
import unittest
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch
import linko
import product_costs as c
import sales_dashboard as d

class CostTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        p=patch.object(linko.storage,'DATA',Path(tmp.name));p.start();self.addCleanup(p.stop)
        self.product={'shopId':1,'shopName':'Shop','productId':2,'title':'Book title — Author','skuList':[{'skuId':3,'barcode':'100','skuFullTitle':'FN-BOOK'}]}
        self.source={'revision':1,'enabled':False,'products':[{'id':4,'title':'Book title','barcode':'978','vendor_code':'BOOK','eligible':True,'unitCost':'12.3456'}],'mappings':[],'rows':[],'sourceAt':datetime.now(timezone.utc).isoformat(),'error':''}
        self.save()
        s=c.state();s['currency']='UZS';linko.storage.save(c.FILE,s)
    def save(self):
        linko.storage.save('catalog.json',{'products':[self.product]});linko.storage.save(linko.FILE,self.source)
    def reconcile(self):self.save();return c.reconcile()['rows']
    def test_title_match_and_decimal_cost(self):
        r=self.reconcile()[0];self.assertEqual(r['unitCost'],'12.3456');self.assertEqual(r['method'],'title');self.assertEqual(self.source['mappings'],[])
    def test_new_product_matched_on_next_refresh_and_history(self):
        original=self.source['products'].pop();self.reconcile();self.assertIsNone(c.state()['rows'][0]['unitCost'])
        self.source['products'].append(original);self.reconcile();self.assertEqual(c.state()['rows'][0]['unitCost'],'12.3456')
        self.source['products'][0]['unitCost']='20';self.reconcile();self.assertEqual(c.state()['history']['1:3'][-1]['unitCost'],'20')
        n=len(c.state()['history']['1:3']);self.reconcile();self.assertEqual(len(c.state()['history']['1:3']),n)
    def test_editions_are_not_guessed(self):
        self.source['products'].append(dict(self.source['products'][0],id=5,title='Book title lotin'))
        r=self.reconcile()[0];self.assertEqual(r['status'],'ambiguous');self.assertIsNone(r['unitCost'])
    def test_different_volumes_and_bundles(self):
        self.product['title']='Farzand tarbiyasida 700 saboq, 1-2-3 qismlari'
        self.product['skuList']=[{'skuId':3,'characteristics':'1 qism'},{'skuId':4,'characteristics':'2 Qism'},{'skuId':5,'characteristics':'3 ta qismdan iborat toplam'}]
        self.source['products']=[{'id':1,'title':'Farzand tarbiyasida 700 saboq (1-qism)','eligible':True,'unitCost':'10'}, {'id':2,'title':'Farzand tarbiyasida 700 saboq (2-qism)','eligible':True,'unitCost':'20'}]
        rows=self.reconcile();self.assertEqual([r['unitCost'] for r in rows],['10','20',None])
    def test_same_cost_source_can_serve_distinct_skus_without_stock_mapping(self):
        self.product['skuList'].append({'skuId':5,'barcode':'101','skuFullTitle':'FN-BOOK-2'})
        self.reconcile();c.configure({'revision':c.state()['revision'],'mappings':[{'key':'1:3','linkoId':4},{'key':'1:5','linkoId':4}]})
        self.assertEqual([r['unitCost'] for r in c.state()['rows']],['12.3456','12.3456']);self.assertEqual(linko.state()['mappings'],[])
    def test_manual_override_identity_change_and_missing_source(self):
        self.reconcile();c.configure({'revision':c.state()['revision'],'mappings':[{'key':'1:3','linkoId':4}]})
        self.product['skuList'][0]['barcode']='changed';self.assertEqual(self.reconcile()[0]['status'],'identity_changed')
        self.product['skuList'][0]['barcode']='100';self.source['products']=[];self.assertEqual(self.reconcile()[0]['status'],'source_missing')
    def test_zero_missing_and_excluded(self):
        self.source['products'][0]['unitCost']='0';self.assertEqual(self.reconcile()[0]['unitCost'],'0')
        self.source['products'][0]['unitCost']=None;self.assertEqual(self.reconcile()[0]['status'],'cost_missing')
        c.configure({'revision':c.state()['revision'],'mappings':[{'key':'1:3','linkoId':None}]});self.assertEqual(self.reconcile()[0]['status'],'excluded')
    def test_refresh_runs_even_when_stock_sync_disabled(self):
        with patch.object(linko.storage,'config',return_value={'LINKO_API_TOKEN':'test'}),patch.object(linko,'snapshot',return_value=self.source['products']) as fetch,patch.object(linko.fbs,'write_uzum_stocks') as write:
            linko.refresh_costs_due();linko.refresh_costs_due();self.assertEqual(fetch.call_count,1);write.assert_not_called()
        self.assertEqual(c.state()['rows'][0]['unitCost'],'12.3456')
    def test_estimate_decimal_coverage_and_sku_identity(self):
        self.reconcile()
        rows=[d.event('2026-12-01','1:2','Book',sold=3,revenue='100',currency='UZS',skuTitle='FN-BOOK'),d.event('2026-12-01','1:2','Book',sold=2,revenue='50',currency='UZS',skuTitle='MISSING')]
        v=c.estimate(rows,'2026-12-01','2026-12-01');self.assertEqual(Decimal(v['estimatedCost']),Decimal('37.0368'));self.assertEqual(v['coveredUnits'],3);self.assertEqual(v['missingUnits'],2);self.assertEqual(Decimal(v['beforeFeesAndReturns']),Decimal('62.9632'))
    def test_old_product_aggregate_does_not_guess_multi_sku_cost(self):
        self.product['skuList'].append({'skuId':5});self.reconcile()
        v=c.estimate([d.event('2026-12-01','1:2','Book',sold=4,revenue='100',currency='UZS')],'2026-12-01','2026-12-01')
        self.assertEqual(v['missingUnits'],4);self.assertIsNone(v['estimatedCost'])
    def test_unconfirmed_currency_preserves_cost_coverage_but_never_subtracts(self):
        self.reconcile();c.configure({'revision':c.state()['revision'],'mappings':[],'currency':None})
        v=c.estimate([d.event('2026-12-01','1:2','Book',sold=1,revenue='100',currency='UZS')],'2026-12-01','2026-12-01')
        self.assertEqual(v['coveredUnits'],1);self.assertEqual(v['estimatedCost'],'12.3456');self.assertIsNone(v['beforeFeesAndReturns']);self.assertFalse(v['currencyConfirmed'])
    def test_stale_cost_cannot_produce_margin(self):
        self.source['sourceAt']='2020-01-01T00:00:00+00:00';self.reconcile()
        v=c.estimate([d.event('2026-12-01','1:2','Book',sold=1,revenue='100',currency='UZS')],'2026-12-01','2026-12-01')
        self.assertTrue(v['stale']);self.assertIsNone(v['beforeFeesAndReturns']);self.assertEqual(v['missingUnits'],1)
    def test_sales_aggregation_preserves_distinct_variants_and_order_dedupe(self):
        rows=[d.event('2026-12-01','1:2','Book',order='same',sold=1,skuTitle=s,currency='UZS',revenue='10') for s in ('A','B')]
        agg=d.aggregate_events(rows);self.assertEqual(len(agg),2)
        summary=d.summarize(agg,1,datetime(2026,12,1,tzinfo=timezone.utc),{'sales':True,'orders':True})
        self.assertEqual(summary['metrics']['orders'],1);self.assertEqual(summary['metrics']['sold'],2)
    def test_bad_revision_or_product_does_not_change_override(self):
        self.reconcile()
        for body in ({'revision':-1,'mappings':[]},{'revision':c.state()['revision'],'mappings':[{'key':'1:3','linkoId':999}]}):
            with self.assertRaises(ValueError):c.configure(body)
        self.assertEqual(c.state()['overrides'],{})

class CostRouteTests(unittest.TestCase):
    def test_cost_mapping_is_admin_only(self):
        from test_production import ProductionTests
        import auth, production
        h=ProductionTests();h.setUp();self.addCleanup(h.doCleanups)
        headers={'HTTP_ORIGIN':f'http://127.0.0.1:{production.server.PORT}','HTTP_X_LOCAL_REQUEST':'catalog','CONTENT_TYPE':'application/json'}
        with patch.object(auth,'current',return_value={'role':'staff'}),patch.object(c,'configure') as change:
            self.assertEqual(h.request('/api/linko/costs','POST',b'{}',**headers)['status'],403);change.assert_not_called()
        with patch.object(auth,'current',return_value={'role':'admin'}),patch.object(c,'configure') as change,patch.object(linko,'public_state',return_value={'costs':{}}):
            self.assertEqual(h.request('/api/linko/costs','POST',b'{}',**headers)['status'],200);change.assert_called_once()
if __name__=='__main__':unittest.main()
