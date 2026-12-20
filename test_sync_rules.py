import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import fbs
import import_catalog
import sync_rules


def catalog(price=50000, title='Kitob'):
    return {'products': [{'key': '7:1', 'title': title, 'image': 'https://img/1.jpg',
                          'skuList': [{'skuId': 3, 'skuFullTitle': title + ' · qattiq', 'price': price}]}]}


class SyncRulesTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        for module in (fbs, import_catalog, sync_rules):
            p = patch.object(module, 'DATA', Path(temp.name))
            p.start()
            self.addCleanup(p.stop)
        import_catalog.save('fbs-settings.json', {'revision': 1, 'enabled': False, 'mappings': [{'sku': '3', 'warehouse': '10', 'offerId': 'BOOK'}]})
        import_catalog.save('catalog.json', catalog())
        self.rule = {'revision': 0, 'enabled': True, 'confirmed': True, 'currency': 'RUB', 'rate': '0.0075',
                     'multiplier': '1.2', 'addend': '0', 'roundingStep': '1', 'roundingMode': 'up'}
        p = patch.object(sync_rules, 'ozon_prices', return_value={'BOOK': {'price': '400.0000', 'currency': 'RUB'}})
        self.prices = p.start()
        self.addCleanup(p.stop)
        p = patch.object(sync_rules, 'write_prices', return_value={'result': [{'offer_id': 'BOOK', 'updated': True, 'errors': []}]})
        self.write = p.start()
        self.addCleanup(p.stop)

    def save_rule(self, **changes):
        body = dict(self.rule, **changes)
        return sync_rules.update_price_settings(body)

    def test_catalog_poll_replaces_variants_in_all_shops_without_writes(self):
        self.save_rule()
        old = catalog()
        old['products'][0]['skuList'] = [{'skuId': i} for i in (1,2,3,4)]
        import_catalog.save('catalog.json', old)
        replies = [[{'id':7,'name':'Lama'}, {'id':8,'name':'Falaq'}],
                   {'productList':[{'productId':1,'skuList':[{'skuId':99}]}], 'totalProductsAmount':1},
                   {'productList':[{'productId':9,'skuList':[{'skuId':100},{'skuId':101}]}], 'totalProductsAmount':1}]
        with patch.object(import_catalog, 'config',return_value={'UZUM_API_KEY':'test'}), \
             patch.object(import_catalog, 'request',side_effect=replies) as request:
            state=sync_rules.check_uzum(catalog_only=True)
        self.assertFalse(state['lastError'])
        self.assertEqual(request.call_count,3)
        self.assertEqual(state['lastChanges'],7)
        new=sync_rules.read('catalog.json',{})
        self.assertEqual(new['totalSkus'],3)
        self.assertEqual(set(sync_rules.sku_rows(new)),{'99','100','101'})
        new['products'][1]['skuList'].append({'skuId':102})
        with patch.object(import_catalog,'build_snapshot',return_value=new):
            self.assertEqual(sync_rules.check_uzum(catalog_only=True)['lastChanges'],1)
        self.write.assert_not_called()
        self.prices.assert_not_called()

    def test_catalog_poll_preserves_previous_on_incomplete_data(self):
        for result in [RuntimeError('HTTP 403'), {'productList':[{'productId':1}], 'totalProductsAmount':1},
                       {'productList':[{'productId':1,'skuList':[{'skuId':5},{'skuId':5}]}],'totalProductsAmount':1}]:
            with self.subTest(result=result), patch.object(import_catalog,'config',return_value={'UZUM_API_KEY':'test'}), \
                 patch.object(import_catalog,'request',side_effect=[[{'id':7,'name':'Lama'}],result]):
                self.assertTrue(sync_rules.check_uzum(catalog_only=True)['lastError'])
                self.assertEqual(sync_rules.read('catalog.json',{}),catalog())

    def test_formula_price_is_pushed(self):
        self.save_rule()
        self.assertEqual(sync_rules.push_prices()['status'], 'sent')
        # 50000 * 0.0075 * 1.2 = 450
        self.write.assert_called_once_with([{'offer_id': 'BOOK', 'price': '450.00', 'old_price': '0', 'currency_code': 'RUB'}])

    def test_equal_price_is_not_rewritten(self):
        self.save_rule()
        self.prices.return_value = {'BOOK': {'price': '450.0000', 'currency': 'RUB'}}
        self.assertEqual(sync_rules.push_prices()['status'], 'unchanged')
        self.write.assert_not_called()

    def test_currency_mismatch_is_skipped(self):
        self.save_rule()
        self.prices.return_value = {'BOOK': {'price': '400', 'currency': 'UZS'}}
        result = sync_rules.push_prices()
        self.assertEqual(result['status'], 'unchanged')
        self.assertIn('valyutasi', result['skipped'][0]['problem'])

    def test_disabled_formula_does_nothing(self):
        self.save_rule(enabled=False)
        self.assertEqual(sync_rules.push_prices()['status'], 'disabled')
        self.prices.assert_not_called()

    def test_enable_requires_confirmation(self):
        with self.assertRaises(ValueError):
            self.save_rule(confirmed=False)

    def test_stale_revision_is_rejected(self):
        self.save_rule()
        with self.assertRaises(RuntimeError):
            self.save_rule()

    def test_failure_pauses_until_operator_re_enables(self):
        self.save_rule()
        self.write.side_effect = TimeoutError()
        self.assertEqual(sync_rules.push_prices()['status'], 'paused')
        self.assertFalse(sync_rules.price_settings()['enabled'])
        self.assertEqual(sync_rules.push_prices()['status'], 'disabled')
        self.write.assert_called_once()

    def test_crash_during_send_blocks_until_checked(self):
        self.save_rule()
        import_catalog.save('price-history.json', [{'status': 'sending'}])
        self.assertEqual(sync_rules.push_prices()['status'], 'paused')
        self.write.assert_not_called()

    def test_partial_price_result_is_not_success(self):
        self.save_rule()
        self.write.return_value = {'result': [{'offer_id': 'BOOK', 'updated': False, 'errors': [{'code': 'X'}]}]}
        self.assertEqual(sync_rules.push_prices()['status'], 'paused')

    def test_uzum_check_records_changes_and_applies_formula(self):
        self.save_rule()
        with patch.object(import_catalog, 'build_snapshot', return_value=catalog(price=60000, title='Yangi nom')):
            state = sync_rules.check_uzum()
        fields = {c['field'] for c in sync_rules.read('uzum-changes.json', [])}
        self.assertEqual(fields, {'productTitle', 'skuFullTitle', 'price'})
        self.assertEqual(state['price']['status'], 'sent')
        self.assertEqual(self.write.call_args.args[0][0]['price'], '540.00')

    def test_uzum_check_failure_keeps_old_catalog(self):
        with patch.object(import_catalog, 'build_snapshot', side_effect=RuntimeError('Catalog count changed during import; retry')):
            state = sync_rules.check_uzum()
        self.assertIn('retry', state['lastError'])
        self.assertEqual(sync_rules.read('catalog.json', {})['products'][0]['skuList'][0]['price'], 50000)

    def test_unmatched_sku_changes_are_logged_without_offer(self):
        new = catalog()
        new['products'][0]['skuList'].append({'skuId': 4, 'skuFullTitle': 'Boshqa', 'price': 1})
        self.assertEqual(sync_rules.diff(catalog(), new, sync_rules.pairs()),
                         [{'skuId': '4', 'field': 'added', 'label': 'Yangi SKU', 'old': None, 'new': 'Boshqa', 'title': 'Kitob', 'ozonOffer': None}])


if __name__ == '__main__':
    unittest.main()


class DefaultCurrencyTests(unittest.TestCase):
    def test_new_formula_defaults_to_uzs_without_markup_or_auto_send(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(sync_rules,'DATA',Path(directory)):
            rule=sync_rules.price_settings()
            self.assertEqual((rule['currency'],rule['rate'],rule['multiplier'],rule['addend']),('UZS','1','1','0'))
            self.assertFalse(rule['enabled'])
            self.assertFalse(rule['confirmed'])
