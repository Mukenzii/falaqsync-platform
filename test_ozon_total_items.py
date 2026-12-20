import unittest
from unittest.mock import patch
import import_catalog as source
import ozon,sync_rules

class TotalItems(unittest.TestCase):
    def test_prefer_new_field_even_when_zero(self):
        self.assertEqual(source.ozon_total({'total_items':0,'total':99}),0)
        self.assertEqual(source.ozon_total({'total':3}),3)
    def test_bad_new_count_is_not_replaced_by_legacy(self):
        for value in (None,True,-1,'5'):
            with self.subTest(value=value),self.assertRaises(ValueError):source.ozon_total({'total_items':value,'total':5})
    def test_product_pages_work_without_total(self):
        pages=[{'result':{'items':[{'offer_id':'A','product_id':1}],'total_items':2,'last_id':'next'}},{'result':{'items':[{'offer_id':'B','product_id':2}],'total_items':2}}]
        with patch.object(ozon,'call',side_effect=pages) as call,patch.object(ozon,'save') as save:
            self.assertEqual(len(ozon.listings()),2)
        self.assertEqual(call.call_args.args[1]['last_id'],'next')
        self.assertEqual(save.call_args.args[1]['result']['total_items'],2)
    def test_incomplete_new_pages_preserve_cache(self):
        with patch.object(ozon,'call',return_value={'result':{'items':[],'total_items':1}}),patch.object(ozon,'save') as save,self.assertRaises(ValueError):ozon.listings()
        save.assert_not_called()
    def test_prices_new_count_and_pagination(self):
        pages=[{'items':[{'offer_id':'A','price':{'price':'5','currency_code':'UZS'}}],'total_items':2,'total':0,'cursor':'next'},{'items':[{'offer_id':'B','price':{'price':'7','currency_code':'UZS'}}],'total_items':2}]
        with patch.object(ozon,'call',side_effect=pages):self.assertEqual(len(sync_rules.ozon_prices(['A','B'])),2)
    def test_prices_cannot_accept_partial_new_count(self):
        with patch.object(ozon,'call',return_value={'items':[],'total_items':1}),self.assertRaises(RuntimeError):sync_rules.ozon_prices(['A'])
