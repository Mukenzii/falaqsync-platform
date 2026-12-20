import stores
"""Uzum change polling and the optional Uzum-based Ozon price formula.

Only matched pairs from the FBS page (Uzum SKU -> Ozon offer) are touched.
Titles are never pushed automatically: Ozon re-moderates name changes, so they
are listed for review in the existing publishing flow instead.
"""
import json
import sys
import logging
from contextlib import nullcontext
import urllib.request
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import fbs
import import_catalog
import ozon
from import_catalog import DATA, config, save
from pricing_settings import calculate, decimal

CURRENCIES = ('UZS', 'RUB', 'USD', 'EUR', 'CNY', 'KZT', 'BYN')
WATCHED = (('productTitle', 'Nomi'), ('skuFullTitle', 'SKU nomi'), ('price', 'Narx'), ('image', 'Rasm'))


def now(): return datetime.now(timezone.utc).isoformat()


def read(name, default):
    path = stores.path(DATA,name)
    return json.loads(path.read_text()) if path.exists() else default


def pairs():
    """Uzum SKU -> Ozon offer pairs that the operator already verified on the FBS page."""
    mappings=fbs.settings().get('mappings', [])
    stores.assert_skus([m['sku'] for m in mappings],read('catalog.json',{'products':[]}))
    return {m['sku']:m['offerId'] for m in mappings}


def sku_rows(catalog):
    rows = {}
    for p in catalog.get('products', []):
        for s in p.get('skuList', []):
            rows[str(s.get('skuId'))] = {'key': p.get('key'), 'productTitle': p.get('title'),
                                         'skuFullTitle': s.get('skuFullTitle') or s.get('skuTitle'),
                                         'price': s.get('price'), 'image': p.get('image')}
    return rows


def diff(old, new, mapped):
    changes = []
    before, after = sku_rows(old), sku_rows(new)
    for sku, row in after.items():
        prev = before.get(sku)
        if prev is None:
            changes.append({'skuId': sku, 'field': 'added', 'label': 'Yangi SKU', 'old': None,
                            'new': row['skuFullTitle'], 'title': row['productTitle'], 'ozonOffer': mapped.get(sku)})
            continue
        for field, label in WATCHED:
            if prev.get(field) != row.get(field):
                changes.append({'skuId': sku, 'field': field, 'label': label, 'old': prev.get(field),
                                'new': row.get(field), 'title': row['productTitle'], 'ozonOffer': mapped.get(sku)})
    for sku, prev in before.items():
        if sku not in after:
            changes.append({'skuId': sku, 'field': 'removed', 'label': 'SKU yo‘qoldi', 'old': prev['skuFullTitle'],
                            'new': None, 'title': prev['productTitle'], 'ozonOffer': mapped.get(sku)})
    return changes


def cost_inputs(catalog):
    return {p['key']: (p.get('title'), p.get('shopName'), {
        str(s['skuId']): tuple(s.get(k) for k in ('barcode', 'article', 'sellerItemCode', 'skuFullTitle', 'characteristics'))
        for s in p.get('skuList', [])}) for p in catalog['products']}


def check_uzum(*, catalog_only=False, lock=nullcontext):
    """Download outside the request lock. Never send prices from a catalog-only poll."""
    started = now()
    try:
        new = import_catalog.build_snapshot(log=lambda *_: None, uzum_only=catalog_only)
        error = ''
    except Exception as exc:
        error = str(exc) if isinstance(exc, RuntimeError) else 'Uzum katalogini o‘qib bo‘lmadi.'
    with lock():
        state = read('uzum-watch.json', {})
        if (state.get('lastCheck') or '') > started:
            return state  # A newer manual check finished during the download.
        state['lastCheck'] = started
        if not error:
            try:
                old = read('catalog.json', {'products': []})
                if new.get('unavailableShops'):
                    raise RuntimeError('Uzum: katalogga ruxsat yo‘q (403). Oldingi katalog saqlandi.')
                if catalog_only:
                    new['ozon'] = old.get('ozon', {})
                # Obsolete FBS mappings must not block future imports. Keep strict
                # store/SKU validation in pairs() for any price writes.
                mapped = {m['sku']:m['offerId'] for m in fbs.settings().get('mappings', [])}
                changes = diff(old, new, mapped)
                save('catalog.json', new)
                if changes:
                    log = read('uzum-changes.json', [])
                    at = now()
                    log.extend({**c, 'at': at} for c in changes)
                    save('uzum-changes.json', log[-500:])
                if (DATA / 'product-costs.json').exists() and cost_inputs(old) != cost_inputs(new):
                    try:
                        import product_costs
                        product_costs.reconcile()
                    except Exception as exc:
                        logging.error('catalog_cost_refresh_failed type=%s', type(exc).__name__)
                state.update(lastOk=now(), lastChanges=len(changes))
            except Exception as exc:
                error = str(exc) if isinstance(exc, RuntimeError) else 'Uzum katalogini o‘qib bo‘lmadi.'
        state['lastError'] = error
        save('uzum-watch.json', state)
        if not error and not catalog_only and price_settings()['enabled']:
            state['price'] = push_prices()
        return state


def price_settings():
    return {'revision': 0, 'enabled': False, 'confirmed': False, 'currency': stores.get()['currency'], 'rate': '1', 'multiplier': '1',
            'addend': '0', 'roundingStep': '1', 'roundingMode': 'up'} | read('price-sync.json', {})


def update_price_settings(body):
    old = price_settings()
    keys = {'revision', 'enabled', 'confirmed', 'currency', 'rate', 'multiplier', 'addend', 'roundingStep', 'roundingMode'}
    if not isinstance(body, dict) or set(body) != keys:
        raise ValueError('Narx formulasi sozlamalari to‘liq emas.')
    if type(body['revision']) is not int or body['revision'] != old['revision']:
        raise RuntimeError('Narx formulasi boshqa oynada o‘zgargan. Sahifani yangilang.')
    if body['currency'] not in CURRENCIES:
        raise ValueError('Ozon kabineti valyutasini tanlang.')
    if body['roundingMode'] not in ('up', 'nearest'):
        raise ValueError('Yaxlitlash usulini tanlang.')
    if type(body['enabled']) is not bool or type(body['confirmed']) is not bool:
        raise ValueError('Tasdiq qiymati noto‘g‘ri.')
    decimal(body['rate'], 'Kurs', Decimal('0.000000001'), Decimal('1000000'))
    decimal(body['multiplier'], 'Koeffitsiyent', Decimal('0.01'), Decimal('100'))
    decimal(body['addend'], 'Qo‘shimcha summa', Decimal('-1000000'), Decimal('1000000'))
    decimal(body['roundingStep'], 'Yaxlitlash qadami', Decimal('0.01'), Decimal('100000'))
    if body['enabled'] and not body['confirmed']:
        raise ValueError('Avtomatik narx yuborishdan oldin formulani tasdiqlang.')
    value = dict(body, revision=old['revision'] + 1)
    save('price-sync.json', value)
    return value


def ozon_prices(offers):
    result = {}
    cursor = ''
    for _ in range(100):
        r = ozon.call('/v5/product/info/prices', {'filter': {'offer_id': offers, 'visibility': 'ALL'}, 'limit': 1000, 'cursor': cursor})
        items = r.get('items')
        if not isinstance(items, list):
            raise RuntimeError('Ozon narxlari olinmadi.')
        for i in items:
            price = i.get('price') or {}
            result[i.get('offer_id')] = {'price': str(price.get('price', '')), 'currency': price.get('currency_code', '')}
        nxt = r.get('cursor')
        count = ozon.ozon_total(r) if 'total_items' in r or 'total' in r else None
        if count is not None:
            if len(result) == count: return result
            if len(result) > count or not items or not nxt or nxt == cursor:
                raise RuntimeError('Ozon narxlar ro‘yxati to‘liq olinmadi.')
        elif not nxt or nxt == cursor or len(result) >= len(offers):
            return result
        cursor = nxt
    raise RuntimeError('Ozon narx sahifalari chegarasi.')


def same(a, b):
    try:
        return Decimal(str(a)) == Decimal(str(b))
    except (InvalidOperation, ValueError):
        return False


def plan_prices():
    rule = price_settings()
    mapped = pairs()
    if not mapped:
        return {'rows': [], 'settings': rule, 'message': 'Avval FBS sahifasida Uzum SKU va Ozon mahsulotini moslang.'}
    skus = sku_rows(read('catalog.json', {'products': []}))
    current = ozon_prices(sorted(set(mapped.values())))
    rows = []
    for sku, offer in mapped.items():
        row = {'sku': sku, 'offerId': offer, 'title': (skus.get(sku) or {}).get('productTitle'),
               'uzumPrice': (skus.get(sku) or {}).get('price'), 'ozonPrice': None, 'target': None, 'change': False, 'problem': ''}
        live = current.get(offer)
        if live:
            row['ozonPrice'] = live['price']
        if type(row['uzumPrice']) is not int or row['uzumPrice'] <= 0:
            row['problem'] = 'Uzum narxi yo‘q.'
        elif not rule['rate']:
            row['problem'] = 'Kurs kiritilmagan.'
        elif not live:
            row['problem'] = 'Ozon narxi topilmadi.'
        elif live['currency'] and live['currency'] != rule['currency']:
            row['problem'] = f"Ozon valyutasi {live['currency']}, formulada {rule['currency']}."
        else:
            row['target'] = calculate(row['uzumPrice'], rule)
            if row['target'] is None:
                row['problem'] = 'Formula natijasi noto‘g‘ri.'
            else:
                row['change'] = not same(row['target'], live['price'])
        rows.append(row)
    return {'rows': rows, 'settings': rule}


def write_prices(items):
    c = config()

    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *a, **k): return None
    req = urllib.request.Request('https://api-seller.ozon.ru/v1/product/import/prices', data=json.dumps({'prices': items}).encode(),
                                 headers={'Client-Id': c['OZON_CLIENT_ID'], 'Api-Key': c['OZON_API_KEY'], 'Content-Type': 'application/json'})
    with urllib.request.build_opener(NoRedirect).open(req, timeout=30) as r:
        return json.load(r)


def push_prices():
    """Send formula prices for matched pairs. Uncertain results pause the formula; nothing is retried."""
    rule = price_settings()
    log = read('price-history.json', [])
    attempt = {'at': now(), 'status': 'checking', 'items': []}
    try:
        if not rule['enabled'] or not rule['confirmed']:
            return {'status': 'disabled'}
        if log and log[-1].get('status') == 'sending':
            raise ValueError('Oldingi narx yuborish natijasi noma’lum. Ozon kabinetini tekshirib formulani qayta yoqing.')
        plan = plan_prices()
        attempt['items'] = [{'offer_id': r['offerId'], 'price': r['target'], 'old_price': '0', 'currency_code': rule['currency']}
                            for r in plan['rows'] if r['change'] and not r['problem']]
        attempt['skipped'] = [{'offerId': r['offerId'], 'problem': r['problem']} for r in plan['rows'] if r['problem']]
        if not attempt['items']:
            attempt['status'] = 'unchanged'
        else:
            attempt['status'] = 'sending'
            log.append(attempt)
            save('price-history.json', log[-200:])
            results = write_prices(attempt['items']).get('result')
            if (not isinstance(results, list) or len(results) != len(attempt['items'])
                    or any(not isinstance(r,dict) or r.get('updated') is not True or r.get('errors') for r in results)
                    or {r.get('offer_id') for r in results}!={i['offer_id'] for i in attempt['items']}):
                raise ValueError('Ozon barcha narxlarni tasdiqlamadi. Kabinetni tekshirib formulani qayta yoqing.')
            attempt['status'] = 'sent'
    except Exception:
        exc = sys.exc_info()[1]
        attempt['status'] = 'paused'
        attempt['message'] = str(exc) if isinstance(exc, ValueError) else 'Narx so‘rovi bajarilmadi yoki natijasi noma’lum. Formulani tekshirib qayta yoqing.'
        rule = price_settings()
        rule.update(enabled=False, revision=rule['revision'] + 1)
        save('price-sync.json', rule)
    if not log or log[-1] is not attempt:
        log.append(attempt)
    save('price-history.json', log[-200:])
    return attempt


def overview():
    return {'settings': price_settings(), 'watch': read('uzum-watch.json', {}),
            'changes': read('uzum-changes.json', [])[-100:], 'history': read('price-history.json', [])[-30:],
            'pairs': len(pairs())}
