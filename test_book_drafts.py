import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import book_drafts as drafts
import import_catalog
import ozon
import pricing_settings


class DraftTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        for module in (drafts, import_catalog, ozon, pricing_settings):
            p = patch.object(module, 'DATA', root)
            p.start()
            self.addCleanup(p.stop)
        (root/'ozon-categories.json').write_text(json.dumps({'result':[{'category_name':'Книги','description_category_id':1,'children':[{'category_name':'Современные печатные издания (с 2011 г.)','description_category_id':200001483,'children':[{'type_name':'Печатная книга','type_id':971445087,'children':[]}]}]}]}))
        p = patch.object(ozon, 'call', side_effect=AssertionError('Unexpected network request'))
        p.start()
        self.addCleanup(p.stop)
        p = patch.object(drafts, 'config', return_value={})
        p.start()
        self.addCleanup(p.stop)
        self.product = {'key': '1:2', 'title': 'Original', 'image': 'https://example.com/cover.jpg',
                        'skuList': [{'skuId': 3, 'article': 'BOOK-3', 'price': 89000}]}
        self.catalog = {'products': [self.product], 'selection': {'keys': ['1:2']}}

    def body(self):
        return {'key': '1:2', 'revision': 0, 'fields': drafts.defaults(self.product)}

    def test_draft_round_trip_keeps_source_unchanged(self):
        before = copy.deepcopy(self.catalog)
        body = self.body()
        body['fields']['title'] = 'Edited'
        result = drafts.update_draft(body, self.catalog)
        self.assertEqual(result['books'][0]['fields']['title'], 'Edited')
        self.assertEqual(drafts.book_state(self.catalog)['books'][0]['revision'], 1)
        self.assertEqual(self.catalog, before)
        self.assertFalse(result['canPublish'])

    def test_partial_draft_saved_with_issues(self):
        result = drafts.update_draft(self.body(), self.catalog)
        self.assertIn('isbn', {i['field'] for i in result['books'][0]['issues']})

    def test_stale_revision_cannot_overwrite(self):
        body = self.body()
        drafts.update_draft(body, self.catalog)
        with self.assertRaises(RuntimeError):
            drafts.update_draft(body, self.catalog)

    def test_unknown_fields_and_foreign_sku_rejected(self):
        for change in ({'secret': 'x'}, {'skuId': '999'}):
            body = self.body()
            body['fields'].update(change)
            with self.assertRaises(ValueError):
                drafts.update_draft(body, self.catalog)

    def test_unselected_book_rejected(self):
        self.catalog['selection']['keys'] = []
        with self.assertRaises(ValueError):
            drafts.update_draft(self.body(), self.catalog)

    def test_multiple_skus_require_explicit_choice(self):
        self.product['skuList'].append({'skuId': 4})
        self.assertEqual(drafts.defaults(self.product)['skuId'], '')

    def test_source_dimensions_ikpu_and_generated_article(self):
        self.product['skuList'][0].update(article=None, ikpu='04901001001000000',
            skuDimension={'length': 207, 'width': 140, 'height': 20, 'weight': 335})
        f = drafts.defaults(self.product)
        self.assertEqual([f[k] for k in ('width','height','depth','weight')], ['140','207','20','335'])
        self.assertEqual(f['ikpu'], '04901001001000000')
        self.assertEqual(f['offerId'], '3-ORIGINAL')
        self.product['shopId'] = 2
        self.assertEqual(drafts.defaults(self.product)['offerId'], '3-ORIGINAL')

    def test_empty_legacy_fields_do_not_hide_source(self):
        self.product['skuList'][0]['skuDimension'] = {'weight': 335}
        old = {'fields': dict.fromkeys(drafts.FIELDS, '')}
        fields, _ = drafts.resolved_fields(self.product, old)
        self.assertEqual(fields['weight'], '335')
        self.assertEqual(fields['skuId'], '3')
        self.assertEqual(fields['offerId'], '3-ORIGINAL')

    def test_source_refresh_preserves_manual_override(self):
        self.product['skuList'][0]['skuDimension'] = {'weight': 335, 'width': 140}
        body = self.body()
        body['fields']['width'] = '150'
        body['fields']['offerId'] = 'MY-EXISTING-OFFER'
        drafts.update_draft(body, self.catalog)
        self.product['skuList'][0]['skuDimension'].update(weight=400, width=145)
        f = drafts.book_state(self.catalog)['books'][0]['fields']
        self.assertEqual(f['weight'], '400')
        self.assertEqual(f['width'], '150')
        self.assertEqual(f['offerId'], 'MY-EXISTING-OFFER')

    def test_variant_defaults_are_scoped_to_selected_sku(self):
        self.product['skuList'].append({'skuId': 4, 'skuDimension': {'weight': 900}})
        self.assertEqual(drafts.defaults(self.product)['weight'], '')
        self.assertEqual(drafts.defaults(self.product, '4')['weight'], '900')
        self.assertEqual(drafts.defaults(self.product, '3')['weight'], '')

    def test_missing_metadata_is_not_invented_from_title_or_barcode(self):
        self.product['title'] = 'Kitob, Author name'
        self.product['skuList'][0]['barcode'] = 1000117878706
        f = drafts.defaults(self.product)
        self.assertTrue(all(not f[k] for k in ('author','isbn','description','year','category','publisher')))

    def test_invalid_source_dimensions_are_not_filled(self):
        self.product['skuList'][0]['skuDimension'] = {'weight': 0, 'width': -4, 'height': True, 'length': 'unknown'}
        f = drafts.defaults(self.product)
        self.assertTrue(all(not f[k] for k in ('weight','width','height','depth')))

    def test_article_uses_sku_title_and_respects_limit(self):
        self.assertEqual(drafts.generated_offer_id(11787870, 'Qalbi Singanlarga, Adxam Sharkoviy'),
                         '11787870-QALBI-SINGANLARGA-ADXAM-SHARKOVIY')
        self.assertEqual(drafts.generated_offer_id(12, 'O‘zbek / kitobi!'), '12-OZBEK-KITOBI')
        self.assertEqual(drafts.generated_offer_id(12, 'Китоб номи'), '12-КИТОБ-НОМИ')
        long = drafts.generated_offer_id(123, 'Very long book title ' * 30)
        self.assertLessEqual(len(long), 50)
        self.assertTrue(long.startswith('123-'))
        self.assertFalse(long.endswith('-'))
        self.assertNotEqual(long, drafts.generated_offer_id(124, 'Very long book title ' * 30))

    def test_isbn_checksums(self):
        self.assertTrue(drafts.isbn_valid('978-0-306-40615-7'))
        self.assertTrue(drafts.isbn_valid('0-306-40615-2'))
        self.assertFalse(drafts.isbn_valid('9780306406158'))
        self.assertFalse(drafts.isbn_valid('1000135637255'))

    def test_unsafe_images_and_invalid_dimensions_flagged(self):
        body = self.body()
        body['fields'].update(images='javascript:alert(1)', width='²', year='abc')
        issues = drafts.update_draft(body, self.catalog)['books'][0]['issues']
        self.assertTrue({'images', 'width', 'year'} <= {i['field'] for i in issues})

    def test_price_estimate_requires_valid_numbers(self):
        rule = {'rate': '1', 'multiplier': '1.2', 'addend': '1000'}
        self.assertEqual(drafts.price_preview({'price': 89000}, rule), '107800.00')
        rule['rate'] = 'NaN'
        self.assertIsNone(drafts.price_preview({'price': 89000}, rule))

    def test_same_offer_id_blocks_batch(self):
        other = copy.deepcopy(self.product)
        other['key'] = '1:5'
        self.catalog['products'].append(other)
        self.catalog['selection']['keys'].append('1:5')
        state = drafts.book_state(self.catalog)
        self.assertTrue(all(any(i['field'] == 'offerId' for i in b['issues']) for b in state['books']))


if __name__ == '__main__':
    unittest.main()
