import csv
import io
import unittest
from unittest.mock import patch
import book_drafts
import bulk
import import_catalog
import ozon
import publishing
import sync_rules
import test_workflow


def rows(data):
    return list(csv.DictReader(io.StringIO(data.decode('utf-8').lstrip('﻿'))))


def to_csv(table):
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=list(table[0]))
    writer.writeheader()
    writer.writerows(table)
    return out.getvalue()


class BulkTests(unittest.TestCase):
    def setUp(self):
        test_workflow.WorkflowTests.setUp(self)
        for module in (bulk, sync_rules):
            if hasattr(module, 'DATA'):
                p = patch.object(module, 'DATA', import_catalog.DATA)
                p.start()
                self.addCleanup(p.stop)
        # A third, untouched book: no draft details and no Ozon matching yet.
        self.catalog['products'].append({'key': '1:9', 'productId': 9, 'shopId': 1, 'shopName': 'Test', 'title': 'Yangi kitob',
                                         'image': 'https://example.com/n.jpg', 'skuList': [{'skuId': 30, 'price': 50000,
                                         'skuDimension': {'width': 130, 'length': 200, 'height': 15, 'weight': 250}}]})
        self.catalog['selection']['keys'].append('1:9')

    def book(self, key):
        return next(b for b in book_drafts.book_state(self.catalog)['books'] if b['key'] == key)

    def test_export_has_one_row_per_selected_book(self):
        table = rows(bulk.export_csv(self.catalog))
        self.assertEqual([r['key'] for r in table], ['1:2', '1:5', '1:9'])
        self.assertEqual(table[0]['author'], 'Test author')
        self.assertEqual(table[2]['uzum_title'], 'Yangi kitob')

    def test_round_trip_fills_new_book_and_keeps_empty_cells(self):
        table = rows(bulk.export_csv(self.catalog))
        table[2].update(author='Abdulla Qodiriy', isbn='978-0-306-40615-7', description='Qator 1\nQator 2',
                        images='https://example.com/a.jpg | https://example.com/b.jpg')
        table[0]['author'] = ''  # empty cell: keep the saved author
        result = bulk.import_csv({'csv': to_csv(table)}, self.catalog)
        self.assertEqual(result['updated'], 1)
        new = self.book('1:9')['fields']
        self.assertEqual(new['author'], 'Abdulla Qodiriy')
        self.assertEqual(new['description'], 'Qator 1\nQator 2')
        self.assertEqual(new['images'], 'https://example.com/a.jpg\nhttps://example.com/b.jpg')
        self.assertEqual(new['width'], '130')  # Uzum dimensions survive the import
        self.assertEqual(self.book('1:2')['fields']['author'], 'Test author')

    def test_one_bad_row_saves_nothing(self):
        table = rows(bulk.export_csv(self.catalog))
        table[2]['author'] = 'Saqlanmasligi kerak'
        table.append(dict(table[0], key='9:9'))
        with self.assertRaises(ValueError) as ctx:
            bulk.import_csv({'csv': to_csv(table)}, self.catalog)
        self.assertIn('tanlovda yo‘q', str(ctx.exception))
        self.assertNotEqual(self.book('1:9')['fields']['author'], 'Saqlanmasligi kerak')

    def test_unknown_column_and_missing_key_rejected(self):
        with self.assertRaises(ValueError):
            bulk.import_csv({'csv': 'key,brand\n1:2,X\n'}, self.catalog)
        with self.assertRaises(ValueError):
            bulk.import_csv({'csv': 'title\nX\n'}, self.catalog)

    def test_foreign_sku_rejected(self):
        with self.assertRaises(ValueError):
            bulk.import_csv({'csv': 'key,sku_id\n1:9,3\n'}, self.catalog)

    def test_formula_fills_only_empty_new_book_prices(self):
        sync_rules.update_price_settings({'revision': 0, 'enabled': False, 'confirmed': True, 'currency': 'UZS', 'rate': '1',
                                          'multiplier': '1.2', 'addend': '0', 'roundingStep': '1000', 'roundingMode': 'up'})
        result = bulk.formula_prices({}, self.catalog)
        self.assertEqual(result['filled'], 1)
        self.assertEqual(self.book('1:9')['fields']['startingPrice'], '60000.00')
        self.assertEqual(self.book('1:2')['fields']['startingPrice'], '112000')
        bulk.formula_prices({'overwrite': True}, self.catalog)
        self.assertEqual(self.book('1:2')['fields']['startingPrice'], '107000.00')  # 89000*1.2 rounded up to 1000

    def test_formula_currency_must_match_send_settings(self):
        sync_rules.update_price_settings({'revision': 0, 'enabled': False, 'confirmed': True, 'currency': 'RUB', 'rate': '0.0075',
                                          'multiplier': '1', 'addend': '0', 'roundingStep': '1', 'roundingMode': 'up'})
        with self.assertRaises(ValueError):
            bulk.formula_prices({}, self.catalog)

    def test_copy_matching_to_new_books_but_not_update_targets(self):
        maps = ozon.mappings()
        maps['1:5'].update(mode='update', target='777')
        import_catalog.save('ozon-mappings.json', maps)
        result = bulk.copy_matching({'key': '1:2'}, self.catalog)
        self.assertEqual(result, {'copied': 1, 'keptUpdate': 1})
        maps = ozon.mappings()
        self.assertEqual(maps['1:9']['attributes'], maps['1:2']['attributes'])
        self.assertEqual(maps['1:9']['mode'], 'create')
        self.assertEqual(maps['1:5']['target'], '777')
        self.assertEqual(self.book('1:9')['fields']['brand'], 'Brand')

    def test_keep_ready_drops_incomplete_books(self):
        result = bulk.keep_ready(self.catalog)
        self.assertEqual(result, {'kept': 2, 'removed': 1})
        self.assertEqual(import_catalog.DATA.joinpath('selection.json').read_text().count('1:9'), 0)

    def test_batch_of_one_and_of_four_build(self):
        one = dict(self.catalog, selection={'keys': ['1:2']})
        self.assertEqual(len(publishing.build(one)[0]['items']), 1)
        # Bring two fresh books to ready state with bulk tools only, then build a batch of 4.
        self.catalog['products'].append(dict(self.catalog['products'][2], key='1:11', productId=11,
                                             skuList=[dict(self.catalog['products'][2]['skuList'][0], skuId=31)]))
        self.catalog['selection']['keys'].append('1:11')
        table = [{'key': k, 'author': 'Muallif', 'isbn': '9780306406157', 'description': 'Tavsif', 'starting_price': '60000'}
                 for k in ('1:9', '1:11')]
        bulk.import_csv({'csv': to_csv(table)}, self.catalog)
        bulk.copy_matching({'key': '1:2'}, self.catalog)
        state = book_drafts.book_state(self.catalog)
        self.assertEqual(state['readyCount'], 4, [b['issues'] for b in state['books']])
        self.assertEqual(len(publishing.build(self.catalog)[0]['items']), 4)


if __name__ == '__main__':
    unittest.main()
