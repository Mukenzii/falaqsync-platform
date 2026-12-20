import json
import unittest
from datetime import datetime, timezone
from unittest.mock import patch
import sales_dashboard as d

class PeriodTests(unittest.TestCase):
    def setUp(self):
        self.clock=patch.object(d,'now',return_value=datetime(2026,12,3,12,tzinfo=timezone.utc))
        self.clock.start();self.addCleanup(self.clock.stop)
        self.avail=dict(orders=True,sales=True,returns=True)
    def test_calendar_presets_and_tashkent_midnight(self):
        self.assertEqual(d.date_range('daily')['from'],'2026-12-03')
        self.assertEqual(d.date_range('weekly')['from'],'2026-11-30')
        self.assertEqual(d.date_range('monthly')['from'],'2026-12-01')
        with patch.object(d,'now',return_value=datetime(2026,12,6,20,tzinfo=timezone.utc)):
            self.assertEqual(d.date_range('weekly')['from'],'2026-12-07')
    def test_custom_boundary_and_invalid_ranges(self):
        r=d.date_range();self.assertEqual(d.date_range('custom',r['min'],r['max'])['from'],r['min'])
        for first,last in [('2026-12-04','2026-12-04'),('2026-12-03','2026-12-01'),('2026-01-01','2026-12-03'),('2026-02-30','2026-12-03'),(None,None),('20261201','2026-12-03')]:
            with self.subTest(first=first,last=last),self.assertRaises(ValueError):d.date_range('custom',first,last)
        with self.assertRaises(ValueError):d.selection({'market':'uzum','days':True})
        with self.assertRaises(ValueError):d.selection({'market':'other'})
    def test_leap_month_and_year_boundary(self):
        with patch.object(d,'now',return_value=datetime(2028,3,1,0,tzinfo=timezone.utc)):
            self.assertEqual(d.date_range('custom','2028-02-29','2028-03-01')['from'],'2028-02-29')
        with patch.object(d,'now',return_value=datetime(2027,1,1,0,tzinfo=timezone.utc)):
            self.assertEqual(d.date_range('weekly')['from'],'2026-12-28')
    def test_aggregates_preserve_distinct_orders_missing_money_and_daily_revenue(self):
        rows=[d.event('2026-12-01','A','Book',order='PRIVATE-ORDER',ordered=1,sold=1,revenue='0.10',currency='UZS'),
              d.event('2026-12-01','A','Book',order='two',ordered=2,sold=2,revenue=None,currency='UZS'),
              d.event('2026-12-02','B','Book B',order='PRIVATE-ORDER',ordered=1,sold=1,revenue='0.20',currency='UZS'),
              d.event('2026-12-02','B','Book B',sold=1,revenue='9',currency='RUB')]
        cube=d.aggregate_events(rows);self.assertNotIn('PRIVATE-ORDER',json.dumps(cube))
        result=d.summarize(cube,3,d.now(),self.avail)
        self.assertEqual(result['metrics']['orders'],2);self.assertEqual(result['metrics']['sold'],5)
        self.assertEqual(result['revenue'],{'UZS':'0.30','RUB':'9'});self.assertEqual(result['revenueMissingUnits'],2)
        self.assertEqual(result['daily'][0]['revenue'],{'UZS':'0.10'})
        self.assertEqual(result['daily'][0]['revenueMissingUnits'],2)
        self.assertEqual(d.summarize(cube,1,d.now(),self.avail)['metrics']['sold'],0)
        self.assertEqual(result,d.summarize(rows,3,d.now(),self.avail))
    def test_filtered_view_never_exposes_private_order_tokens(self):
        cube=d.aggregate_events([d.event('2026-12-01','A','A',order='PRIVATE',sold=1)])
        data={'version':2,'coverageFrom':'2026-09-05','coverageTo':'2026-12-03','aggregates':cube,'availability':self.avail}
        with patch.object(d,'account_key',return_value='test'),patch.object(d,'cached',return_value=data):
            result=d.public_state('uzum',period='custom',date_from='2026-12-01',date_to='2026-12-01')
            self.assertEqual(result['view']['metrics']['sold'],1)
            self.assertEqual(len(result['view']['daily']),1)
            self.assertNotIn('orderTokens',json.dumps(result));self.assertNotIn('PRIVATE',json.dumps(result))
            data['coverageTo']='2026-12-02'
            self.assertIsNone(d.public_state('uzum',period='daily')['view'])
    def test_unknown_revenue_and_daily_counts_remain_unknown(self):
        result=d.summarize([],1,d.now(),{})
        self.assertIsNone(result['daily'][0]['revenue']);self.assertIsNone(result['daily'][0]['sold'])
    def test_wb_schema_upgrade_respects_rate_limit(self):
        with patch.object(d,'account_key',return_value='period-test'),patch.object(d,'cached',return_value={'epoch':d.time.time()}),patch.object(d.threading,'Thread') as thread:
            d.refresh('wb');thread.assert_not_called()
    def test_empty_legacy_cache_is_usable_during_wb_cooldown(self):
        legacy=d.summarize([],30,d.now(),self.avail)
        data={'views':{'30':legacy},'availability':self.avail}
        with patch.object(d,'account_key',return_value='test'),patch.object(d,'cached',return_value=data):
            self.assertEqual(d.public_state('wb',period='monthly')['view']['metrics']['sold'],0)
            partial=d.public_state('wb',period='custom',date_from='2026-09-05',date_to='2026-12-03')
            self.assertTrue(partial['partial'])
            self.assertEqual(partial['view']['from'],legacy['from'])
            legacy['metrics']['orders']=1
            self.assertIsNone(d.public_state('wb',period='monthly')['view'])
    def test_cached_days_remain_visible_without_fabricating_new_days(self):
        data={'version':2,'coverageFrom':'2026-09-05','coverageTo':'2026-12-02','aggregates':d.aggregate_events([d.event('2026-12-01','A','Book',sold=4)]),'availability':self.avail}
        with patch.object(d,'account_key',return_value='partial'),patch.object(d,'cached',return_value=data),patch.object(d,'books_analytics',return_value=[]):
            result=d.public_state('uzum',period='monthly')
        self.assertTrue(result['partial']);self.assertEqual(result['view']['metrics']['sold'],4)
        self.assertEqual(result['view']['to'],'2026-12-02')
        self.assertEqual(len(result['view']['daily']),2)

    def test_full_ninety_day_window(self):
        start,end=d.window();self.assertEqual((end.astimezone(d.TZ).date()-start.date()).days,89)

if __name__=='__main__':unittest.main()
