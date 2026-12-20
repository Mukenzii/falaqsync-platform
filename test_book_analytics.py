import json
import unittest
from datetime import datetime,timezone
from unittest.mock import patch
import sales_dashboard as d

class BookAnalyticsTests(unittest.TestCase):
 def setUp(self):
  clock=patch.object(d,'now',return_value=datetime(2026,12,4,10,tzinfo=timezone.utc));clock.start();self.addCleanup(clock.stop)
  catalog=patch.object(d,'read_catalog',return_value={'products':[{'shopId':1,'productId':1,'title':'First'},{'shopId':1,'productId':2,'title':'No sales'}]});catalog.start();self.addCleanup(catalog.stop)
  self.data={'version':2,'coverageFrom':'2026-09-06','coverageTo':'2026-12-04','availability':dict(orders=True,sales=True,returns=True),'aggregates':[],'stock':[]}
 def rows(self,current,previous):
  return [d.event('2026-12-01','1:1','First',sold=current,order='PRIVATE',ordered=current),d.event('2026-11-24','1:1','First',sold=previous,ordered=previous)]
 def test_matching_weekdays_exclude_previous_weekend(self):
  rows=self.rows(15,10)+[d.event('2026-11-29','1:1','First',sold=100)]
  week=d.weekly_book(rows,self.data)
  self.assertEqual((week['current'],week['previous'],week['previousFull']),(15,10,110))
  self.assertEqual(week['percent'],50.0);self.assertEqual(week['trend'],'up')
  self.assertEqual((week['from'],week['previousTo']),('2026-11-30','2026-11-27'))
 def test_zero_baselines_and_declines(self):
  for a,b,trend,percent in [(4,0,'new',None),(0,0,'flat',None),(0,4,'down',-100.0),(3,4,'down',-25.0),(2,3,'down',-33.3)]:
   with self.subTest(a=a,b=b):
    week=d.weekly_book(self.rows(a,b),self.data);self.assertEqual(week['trend'],trend);self.assertEqual(week['percent'],percent)
 def test_missing_coverage_or_source_never_zero(self):
  self.data['coverageFrom']='2026-11-30'
  week=d.weekly_book(self.rows(10,5),self.data);self.assertIsNone(week['previous']);self.assertEqual(week['trend'],'unavailable')
  self.data['availability']['sales']=False
  self.assertIsNone(d.weekly_book(self.rows(10,5),self.data)['current'])
 def test_book_and_market_isolation_and_no_sale_books(self):
  self.data['aggregates']=d.aggregate_events(self.rows(10,5)+[d.event('2026-12-01','9:9','Other book',sold=100)])
  selected=d.date_range('monthly');books=d.books_analytics('uzum',self.data,selected)
  first=next(b for b in books if b['key']=='1:1');zero=next(b for b in books if b['key']=='1:2')
  self.assertEqual(first['week']['current'],10);self.assertEqual(zero['week']['current'],0)
  self.assertNotIn('PRIVATE',json.dumps(books));self.assertNotIn('orderTokens',json.dumps(books))
  self.assertNotIn('1:2',[b['key'] for b in d.books_analytics('ozon',self.data,selected)])
 def test_detail_respects_period_without_changing_week_comparison(self):
  self.data['aggregates']=d.aggregate_events(self.rows(10,5))
  b=d.books_analytics('uzum',self.data,d.date_range('custom','2026-11-23','2026-11-29'),'1:1')
  self.assertEqual(b['view']['metrics']['sold'],5);self.assertEqual(b['week']['current'],10);self.assertEqual(len(b['view']['daily']),7)
  with self.assertRaises(ValueError):d.books_analytics('uzum',self.data,d.date_range(),'absent')
 def test_week_across_year_and_tashkent_midnight(self):
  self.data['coverageTo']='2027-01-04'
  with patch.object(d,'now',return_value=datetime(2027,1,3,20,tzinfo=timezone.utc)):
   week=d.weekly_book([],self.data)
   self.assertEqual((week['from'],week['previousFrom'],len(week['daily'])),('2027-01-04','2026-12-28',1))

if __name__=='__main__':unittest.main()
