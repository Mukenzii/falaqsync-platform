"""Two-hour, one-way Uzum FBS snapshots. No listing, price or Uzum writes.

Call under the application's workspace/state locks. Every write has a durable
intent; uncertain writes are read back, never blindly repeated.
"""
import hashlib
import json
import time
from collections import Counter
from datetime import datetime, timezone
import fbs
import ozon
import stores
import wildberries as wb
from import_catalog import DATA, config, save
from book_drafts import defaults, resolved_fields, variant_draft

FILE = 'stock-mirror.json'
INTERVAL = 7200


def state():
    path = DATA / FILE
    return json.loads(path.read_text()) if path.exists() else {'enabled': False, 'targets': {}, 'pending': {}, 'rows': []}


def stamp(epoch):
    return datetime.fromtimestamp(epoch, timezone.utc).isoformat()


def identity():
    return hashlib.sha256(config()['OZON_CLIENT_ID'].encode()).hexdigest()


def source():
    result = {}
    for row in fbs.stock_source():
        sku, amount = row.get('skuId'), row.get('amount')
        if type(sku) is not int or str(sku) in result or type(amount) is not int or amount < 0 or type(row.get('fbsLinked')) is not bool:
            raise ValueError('Uzum FBS javobi to‘liq yoki to‘g‘ri emas.')
        result[str(sku)] = {'amount': amount if row['fbsLinked'] else 0, 'linked': row['fbsLinked']}
    if not result: raise ValueError('Uzum FBS ro‘yxati bo‘sh; qoldiqlar yozilmadi.')
    return result


def assert_no_other_writer():
    for store in stores.all_stores():
        with stores.scope(store['id']):
            if fbs.settings().get('enabled'): raise ValueError('Avval eski umumiy ombor sinxronlashini o‘chiring.')


def enable():
    """Explicit deployment setup. Auto-select only a single unambiguous warehouse."""
    assert_no_other_writer()
    targets = {}
    for store in stores.all_stores():
        with stores.scope(store['id']):
            warehouses = [w for w in fbs.warehouses() if w.get('type') == 'fbs' and w.get('status') != 'disabled']
            if len(warehouses) != 1: raise ValueError('Ozon uchun bitta FBS ombori tanlanishi kerak.')
            targets['ozon:' + store['id']] = {'warehouse': str(warehouses[0]['id']), 'account': identity()}
    with wb.LOCK, wb.operation():
        warehouses = wb.api('marketplace', '/api/v3/warehouses')
        choices = [w for w in warehouses if w.get('deliveryType') == 1 and not w.get('isDeleting') and not w.get('isProcessing')]
        if len(choices) != 1: raise ValueError('WB uchun bitta FBS ombori tanlanishi kerak.')
        targets['wb'] = {'warehouse': str(choices[0]['id']), 'account': wb.account()}
    current = state()
    if current.get('pending') and current.get('targets') != targets:
        raise ValueError('Oldingi qoldiq so‘rovi natijasini tekshiring.')
    current.update(enabled=True, targets=targets, intervalSeconds=INTERVAL)
    save(FILE, current)
    return current


def sku_rows(products, amounts, provider, listings, drafts, wb_state=None, mappings=None, history=None):
    """Exact SKU offer/barcode matches only. Ambiguous mappings never write."""
    rows = []
    for product in products:
        common, _ = resolved_fields(product, drafts.get(product['key'], {}))
        for sku in product.get('skuList', []):
            sid = str(sku['skuId'])
            row = {'key': product['key'], 'sku': sid, 'title': product.get('title', ''), 'provider': provider,
                   'quantity': amounts.get(sid, {}).get('amount'), 'status': 'skipped', 'reason': 'Kartochka topilmadi'}
            offers = {defaults(product, sid)['offerId']}
            if str(common.get('skuId')) == sid: offers.add(common.get('offerId'))
            variant, _ = resolved_fields(product, variant_draft(product, drafts.get(product['key'], {}), sid))
            offers.add(variant.get('offerId'))
            if provider != 'wb':
                for record in history or []:
                    offers.update(entry.get('offerId') for entry in record.get('summary', [])
                                  if entry.get('key') == product['key'] and (str(entry.get('skuId')) == sid or not entry.get('skuId') and len(product.get('skuList', [])) == 1))
            if provider == 'wb':
                fields, _ = wb.fields(product, wb_state, sid)
                barcodes = {str(sku.get('barcode') or '')} - {''}
                if str(fields.get('skuId')) == sid:
                    offers.add(fields.get('vendorCode'))
                    if fields.get('barcode'): barcodes.add(str(fields['barcode']))
                card_ids = set()
                for record in wb_state.get('history', []):
                    item = record.get('item', {})
                    if item.get('key') == product['key'] and str(item.get('skuId')) == sid:
                        offers.add(wb.vendor(item))
                        if record.get('nmID'): card_ids.add(record['nmID'])
                matches = []
                for card in listings:
                    sizes = card.get('sizes', [])
                    barcode_matches = [z for z in sizes if barcodes.intersection(str(b) for b in z.get('skus', []))]
                    candidates = barcode_matches or (sizes if (card.get('vendorCode') in offers or card.get('nmID') in card_ids) and len(sizes) == 1 else [])
                    matches.extend(z.get('chrtID') for z in candidates if z.get('chrtID'))
            else:
                mapped = (ozon.mapping_for(product['key'], sid, drafts.get(product['key'], {}), mappings or {}) or {}).get('target')
                matches = [l['offer_id'] for l in listings if not l.get('archived') and (l.get('offer_id') in offers or (mapped and str(l.get('product_id')) == str(mapped)))]
            matches = list(dict.fromkeys(matches))
            if sid not in amounts: row['reason'] = 'Uzum FBS javobida SKU yo‘q'
            elif len(matches) > 1: row['reason'] = 'Bir nechta kartochka mos keldi'
            elif len(matches) == 1:
                row.update(target=matches[0], status='ready', reason='')
            rows.append(row)
    counts = Counter(str(r['target']) for r in rows if r.get('target') is not None)
    for row in rows:
        if row.get('target') is not None and counts[str(row['target'])] > 1:
            row.update(status='skipped', reason='Bir kartochkaga bir nechta Uzum SKU mos keldi')
    return rows


def wb_stock(target, ids):
    result = {}
    for pos in range(0, len(ids), 1000):
        response = wb.api('marketplace', '/api/v3/stocks/' + target['warehouse'], {'chrtIds': ids[pos:pos+1000]})
        rows = response.get('stocks')
        if not isinstance(rows, list): raise ValueError('WB qoldiq javobi noto‘g‘ri.')
        for row in rows:
            key, amount = row.get('chrtId'), row.get('amount')
            if type(key) is not int or key not in ids or key in result or type(amount) is not int or amount < 0:
                raise ValueError('WB qoldiq satri noto‘g‘ri.')
            result[key] = {'quantity': amount, 'reserved': 0}
    return result


def ozon_stock(target, listings):
    ids = [l['sku'] for l in listings if l.get('sku') and not l.get('archived')]
    result = {}
    for pos in range(0, len(ids), 1000):
        cursor, seen = '', set()
        for _ in range(1000):
            response = ozon.call('/v2/product/info/stocks-by-warehouse/fbs', {'sku': ids[pos:pos+1000], 'limit': 1000, 'cursor': cursor})
            if not isinstance(response.get('products'), list): raise ValueError('Ozon qoldiq javobi noto‘g‘ri.')
            for row in response['products']:
                if str(row.get('warehouse_id')) != target['warehouse']: continue
                key, quantity, reserved = row.get('offer_id'), row.get('free_stock'), row.get('reserved')
                if not key or key in result or type(quantity) is not int or quantity < 0 or type(reserved) is not int or reserved < 0:
                    raise ValueError('Ozon qoldiq satri noto‘g‘ri.')
                result[key] = {'quantity': quantity, 'reserved': reserved}
            if not response.get('has_next'): break
            cursor = response.get('cursor')
            if not cursor or cursor in seen: raise ValueError('Ozon qoldiq sahifasi takrorlandi.')
            seen.add(cursor)
        else: raise ValueError('Ozon qoldiq sahifalari to‘liq olinmadi.')
    return result


def transfer(current, provider, target, rows, read_stock, write_stock):
    """One write per batch; each row is confirmed independently by remote readback."""
    ready = [r for r in rows if r['status'] == 'ready']
    stocks = read_stock()
    pending = current.setdefault('pending', {}).setdefault(provider, {})
    changed = []
    for row in ready:
        remote = stocks.get(row['target'])
        key = str(row['target'])
        if key in pending:
            if remote and remote['quantity'] == pending[key]['quantity']:
                del pending[key]
            else:
                row.update(status='unconfirmed', reason='Oldingi yuborish tasdiqlanmadi; qayta yozilmadi')
                continue
        if remote and remote['quantity'] == row['quantity']:
            row.update(status='confirmed', reason='Marketplace qoldig‘i tekshirildi')
        else:
            row['reserved'] = (remote or {}).get('reserved', 0)
            changed.append(row)
    save(FILE, current)
    for pos in range(0, len(changed), 100):
        batch = changed[pos:pos+100]
        for row in batch:
            pending[str(row['target'])] = {'quantity': row['quantity'], 'at': stamp(time.time())}
            row.update(status='unconfirmed', reason='Yuborish natijasi tekshirilmoqda')
        save(FILE, current)  # intent survives timeout, process death, and partial success
        try:
            accepted = write_stock(batch)
        except (OSError, RuntimeError, ValueError, KeyError, TypeError):
            accepted = set()
        try: after = read_stock()
        except (OSError, RuntimeError, ValueError, KeyError, TypeError): after = {}
        for row in batch:
            key = row['target']
            if key in after and after[key]['quantity'] == row['quantity']:
                row.update(status='confirmed', reason='Yozildi va marketplace javobidan tekshirildi')
                pending.pop(str(key), None)
            else:
                row.update(status='unconfirmed', reason='Qoldiq hali tasdiqlanmadi; avtomatik takrorlanmaydi')
            row['accepted'] = key in accepted
        save(FILE, current)


def run_due(force=False):
    current = state()
    epoch = time.time()
    if not current.get('enabled') or (not force and epoch < current.get('nextEpoch', 0)):
        return current
    if force and epoch - current.get('lastEpoch', 0) < 60:
        return current
    current.update(lastEpoch=epoch, lastRun=stamp(epoch), nextEpoch=epoch+INTERVAL, nextRun=stamp(epoch+INTERVAL), errors=[], rows=[])
    save(FILE, current)  # schedule survives restart even if an API stalls
    try:
        assert_no_other_writer()
        amounts = source()
        products = json.loads((DATA / 'catalog.json').read_text())['products']
        current.update(source=amounts, sourceAt=stamp(epoch))
        save(FILE, current)
    except (OSError, ValueError, RuntimeError, KeyError, TypeError):
        current['errors'].append('Uzum FBS tekshiruvi bajarilmadi yoki boshqa sinxronlash yoqilgan. Hech qanday qoldiq yozilmadi.')
        save(FILE, current)
        return current
    for provider, target in current['targets'].items():
        try:
            if provider == 'wb':
                with wb.LOCK, wb.operation():
                    if wb.account() != target['account']: raise ValueError('Account changed')
                    warehouses = wb.api('marketplace', '/api/v3/warehouses')
                    if not any(str(w['id']) == target['warehouse'] and w.get('deliveryType') == 1 and not w.get('isDeleting') and not w.get('isProcessing') for w in warehouses): raise ValueError('Warehouse changed')
                    cards = wb.list_cards()
                    rows = sku_rows(products, amounts, provider, cards, {}, wb.load())
                    current['rows'].extend(rows)
                    ids = [r['target'] for r in rows if r['status'] == 'ready']
                    def read_stock(): return wb_stock(target, ids)
                    def write_stock(batch):
                        wb.api('marketplace', '/api/v3/stocks/' + target['warehouse'], {'stocks': [{'chrtId': r['target'], 'amount': r['quantity']} for r in batch]}, method='PUT')
                        return {r['target'] for r in batch}
                    transfer(current, provider, target, rows, read_stock, write_stock)
            else:
                with stores.scope(provider.split(':', 1)[1]):
                    if identity() != target['account']: raise ValueError('Account changed')
                    if not any(w['id'] == target['warehouse'] and w.get('type') == 'fbs' and w.get('status') != 'disabled' for w in fbs.warehouses()): raise ValueError('Warehouse changed')
                    listings = ozon.listings()
                    rows = sku_rows([p for p in products if stores.assigned(p['key']) == stores.current()], amounts, provider, listings, ozon.read('book-drafts.json', {}), mappings=ozon.mappings(), history=ozon.read('publish-history.json', []))
                    # A card that has not been created has no sellable SKU yet.
                    usable = {l['offer_id'] for l in listings if l.get('sku') and not l.get('archived')}
                    for row in rows:
                        if row['status'] == 'ready' and row['target'] not in usable:
                            row.update(status='skipped', reason='Ozon kartochkasi hali sotuv uchun yaratilmagan')
                    current['rows'].extend(rows)
                    def read_stock(): return ozon_stock(target, listings)
                    def write_stock(batch):
                        # Ozon writes available stock; reservations are separate and
                        # must not be added to the available quantity (even at zero).
                        response = fbs.write_stocks([{'offer_id': r['target'], 'warehouse_id': int(target['warehouse']), 'stock': r['quantity']} for r in batch])
                        result = response.get('result', [])
                        if not isinstance(result, list): return set()
                        return {r.get('offer_id') for r in result if str(r.get('warehouse_id')) == target['warehouse'] and r.get('updated') is True and not r.get('errors')}
                    transfer(current, provider, target, rows, read_stock, write_stock)
        except (OSError, ValueError, RuntimeError, KeyError, TypeError):
            current['errors'].append(provider + ': qoldiq tekshiruvi bajarilmadi. Hisob, ombor yoki API ruxsatlarini tekshiring.')
            for row in current['rows']:
                if row['provider'] == provider and row['status'] == 'ready': row.update(status='unconfirmed', reason='Marketplace tekshiruvi bajarilmadi')
        save(FILE, current)
    current['finishedAt'] = stamp(time.time())
    current.setdefault('history', []).append({'at': current['finishedAt'], 'counts': dict(Counter(r['provider'] + ':' + r['status'] for r in current['rows'])), 'errors': current['errors']})
    current['history'] = current['history'][-50:]
    save(FILE, current)
    return current


def public_state():
    current = state()
    return {k: current[k] for k in ('enabled', 'lastRun', 'nextRun', 'sourceAt', 'errors', 'rows', 'finishedAt') if k in current} | {'intervalHours': 2}


def project(products):
    amounts = state().get('source', {})
    for product in products:
        for sku in product.get('skuList', []):
            if str(sku['skuId']) in amounts: sku['quantityFbs'] = amounts[str(sku['skuId'])]['amount']
        if product.get('skuList') and all(str(s['skuId']) in amounts for s in product['skuList']):
            product['quantityFbs'] = sum(s['quantityFbs'] for s in product['skuList'])
