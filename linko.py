"""Linko warehouse 1 → Uzum. Call mutations under server/workspace locks."""
import json
import time
from collections import Counter
from decimal import Decimal, InvalidOperation
from urllib.parse import urlsplit, parse_qs, urlencode
import import_catalog as storage
import fbs
import stores

BASE = 'https://falaq.linko.uz'
PATH = '/ru/api/v1/stock/all_balances/'
FILE = 'linko-stock.json'
INTERVAL = 7200


def state():
    p = storage.DATA / FILE
    return json.loads(p.read_text()) if p.exists() else {
        'revision': 0, 'enabled': False, 'products': [], 'mappings': [], 'rows': [], 'pending': {}}


def catalog():
    path = storage.DATA / 'catalog.json'
    return json.loads(path.read_text()) if path.exists() else {'products':[]}


def quantity(value):
    if isinstance(value, bool) or value is None:
        raise ValueError('Linko quantity is missing or invalid.')
    try:
        n = Decimal(str(value))
        if not n.is_finite() or n < 0 or n != n.to_integral_value():
            raise ValueError('Linko quantity must be a non-negative whole number.')
        return int(n)
    except InvalidOperation:
        raise ValueError('Linko quantity is invalid.') from None


def money(value):
    """Preserve decimal precision and distinguish absent costs from genuine zero."""
    if value is None or value == '':
        return None
    if isinstance(value, bool):
        raise ValueError('Linko cost is invalid.')
    try:
        n = Decimal(str(value))
        if not n.is_finite() or n < 0:
            raise ValueError('Linko cost is invalid.')
        return format(n, 'f')
    except InvalidOperation:
        raise ValueError('Linko cost is invalid.') from None


def snapshot():
    token = storage.config().get('LINKO_API_TOKEN', '')
    if not token or any(c.isspace() for c in token):
        raise ValueError('LINKO_API_TOKEN is missing or invalid.')
    url = BASE + PATH + '?' + urlencode({'in_way':'true','page':1,'page_size':25,'stock':1,'show_in':'amount','with_price':'true'})
    seen_urls, products, ids = set(), [], set()
    expected = None
    for _ in range(1000):
        u = urlsplit(url)
        q = parse_qs(u.query)
        if (u.scheme != 'https' or u.netloc != 'falaq.linko.uz' or u.path != PATH
                or q.get('stock') != ['1'] or q.get('show_in') != ['amount']
                or q.get('with_price') != ['true'] or url in seen_urls):
            raise ValueError('Linko pagination changed warehouse or repeated a page.')
        seen_urls.add(url)
        page = storage.request(url, {'Authorization': 'Token ' + token})
        count = page.get('count')
        if type(count) is not int or count < 0 or (expected is not None and count != expected):
            raise ValueError('Linko product count changed; retry a complete snapshot.')
        expected = count
        if not isinstance(page.get('results'), list):
            raise ValueError('Linko response is incomplete.')
        for p in page['results']:
            pid = p.get('id')
            if type(pid) is not int or pid < 1 or pid in ids:
                raise ValueError('Linko product ID is invalid or duplicated.')
            ids.add(pid)
            row = {k:p.get(k) for k in ('id','title','barcode','vendor_code')}
            row.update({k:quantity(p.get(k)) for k in ('available','balance','reserved')})
            row.update({k:quantity(p.get(k, 0)) for k in ('defects','given')})
            row['unitCost'] = money(p.get('net_cost'))
            row['availableCost'] = money(p.get('price')) if row['unitCost'] is not None else None
            row['unit'] = (p.get('measurement') or {}).get('name')
            row['eligible'] = row['unit'] == 'шт'
            products.append(row)
        url = page.get('next')
        if not url:
            if len(products) != expected or not products:
                raise ValueError('Linko snapshot is empty or incomplete.')
            return products
        if not isinstance(url, str) or not page['results']:
            raise ValueError('Linko pagination is invalid.')
    raise ValueError('Linko pagination limit exceeded.')


def skus():
    return [dict(s, shopId=p['shopId'], title=p.get('title',str(s.get('skuId',''))), shop=p.get('shopName',''), variantCount=len(p.get('skuList', [])))
            for p in catalog()['products'] for s in p.get('skuList', [])]


def identity(s):
    return {'skuId':s['skuId'], 'shopId':s['shopId'], 'barcode':str(s.get('barcode') or '')}


def exact_mappings(products):
    source = {}
    for p in products:
        for value in (p.get('barcode'), p.get('vendor_code')):
            if value: source.setdefault(str(value), set()).add(p['id'])
    candidates = []
    for s in skus():
        matches = set()
        for value in (s.get('barcode'), s.get('article'), s.get('sellerItemCode')):
            if value: matches.update(source.get(str(value), set()))
        if len(matches) == 1: candidates.append(dict(identity(s), linkoId=next(iter(matches))))
    counts = Counter(r['linkoId'] for r in candidates)
    return [r for r in candidates if counts[r['linkoId']] == 1]


def refresh():
    s = state()
    try:
        s['products'] = snapshot()
        s['sourceAt'] = fbs.now()
        s['costSource'] = 'net_cost'
        s['costCurrencyLabel'] = 'Linko asosiy valyutasi'
        s['error'] = ''
        if not s.get('mappings') and not s.get('mappingReviewed'):
            s['mappings'] = exact_mappings(s['products'])
        s['revision'] += 1
        s['costNextEpoch'] = time.time()+INTERVAL
        storage.save(FILE, s)
        import product_costs
        product_costs.reconcile(s)
        return s
    except (ValueError, RuntimeError, OSError):
        s['error'] = 'Linko qoldig‘i olinmadi. Token va ulanishni tekshiring; eski qoldiq yuborilmadi.'
        storage.save(FILE, s)
        raise


def configure(body):
    s = state()
    if type(body.get('revision')) is not int or body['revision'] != s['revision']:
        raise ValueError('Ma’lumot o‘zgardi. Sahifani yangilang.')
    if type(body.get('enabled')) is not bool or not isinstance(body.get('mappings'), list):
        raise ValueError('Sozlamalar noto‘g‘ri.')
    if s.get('pending'):
        raise ValueError('Oldingi yuborish tekshirilmoqda; avval natijani tekshiring.')
    valid = {str(x['skuId']):x for x in skus()}
    products = {str(x['id']):x for x in s['products'] if x['eligible']}
    mappings, used_skus, used_products = [], set(), set()
    for row in body['mappings']:
        sid, pid = str(row.get('skuId')), str(row.get('linkoId'))
        if sid not in valid or pid not in products or sid in used_skus or pid in used_products:
            raise ValueError('Har bir Linko mahsuloti va Uzum SKU faqat bir marta bog‘lanadi.')
        used_skus.add(sid); used_products.add(pid)
        mappings.append(dict(identity(valid[sid]), linkoId=int(pid)))
    s.update(mappings=mappings, enabled=body['enabled'], mappingReviewed=True, revision=s['revision']+1)
    if s['enabled']: assert_no_other_writer()
    storage.save(FILE, s)
    return public_state()


def assert_no_other_writer():
    for store in stores.all_stores():
        with stores.scope(store['id']):
            if fbs.settings().get('enabled'):
                raise ValueError('Eski umumiy ombor sinxronlashini avval o‘chiring.')


def refresh_costs_due():
    if not storage.config().get('LINKO_API_TOKEN'): return
    s = state()
    if time.time() < s.get('costNextEpoch', 0): return
    # Back off failed imports; retain previous costs with a stale/error marker.
    s['costNextEpoch'] = time.time()+INTERVAL
    storage.save(FILE, s)
    refresh()


def run_due(force=False):
    s = state()
    if not s.get('enabled') or (not force and time.time() < s.get('nextEpoch',0)):
        return public_state()
    assert_no_other_writer()
    s['lastRun'] = fbs.now(); s['nextEpoch'] = time.time()+INTERVAL
    storage.save(FILE, s)
    try:
        refresh(); s = state()
        current_skus = {x['skuId']:x for x in skus()}
        products = {x['id']:x for x in s['products']}
        live = {r['skuId']:r for r in fbs.stock_source()}
        pending = s.setdefault('pending', {})
        # Resolve an uncertain write through readback, never blind retry.
        for sid, qty in list(pending.items()):
            if live.get(int(sid), {}).get('amount') == qty: del pending[sid]
        rows, writes = [], []
        cfg = storage.config()
        for m in s['mappings']:
            sid, pid = m['skuId'], m['linkoId']
            p, sku, remote = products.get(pid), current_skus.get(sid), live.get(sid)
            row = dict(m, title=sku['title'] if sku else str(sid), status='skipped', reason='Moslik yoki FBS ulanishini tekshiring.')
            rows.append(row)
            if (not p or not p['eligible'] or not sku or identity(sku) != {k:m[k] for k in ('skuId','shopId','barcode')}
                    or not remote or not remote.get('fbsLinked')): continue
            # Explicit shop credentials, checked against the owner returned by Uzum.
            key = storage.uzum_key(cfg, sku['shopId'])
            if fbs.SKU_KEYS.get(sid) != key:
                row['reason'] = 'Uzum do‘koni API kaliti mos emas.'; continue
            row['quantity'] = p['available']
            if str(sid) in pending:
                row.update(status='unconfirmed',reason='Oldingi yuborish tasdiqlanmadi. Avtomatik takrorlanmaydi.'); continue
            if remote['amount'] == p['available']:
                row.update(status='confirmed',reason='Uzum qoldig‘i tasdiqlandi.'); continue
            pending[str(sid)] = p['available']
            writes.append({'skuId':sid,'amount':p['available']})
            row.update(status='pending',reason='Uzum natijasi tekshirilmoqda.')
        s['rows'] = rows
        storage.save(FILE, s)
        if writes:
            # Keep intent durable before any request; write helper does not retry.
            try: fbs.write_uzum_stocks(writes)
            except (OSError, RuntimeError, ValueError): pass
            after = {r['skuId']:r for r in fbs.stock_source()}
            for row in rows:
                if row['status'] != 'pending': continue
                sid = row['skuId']
                if after.get(sid,{}).get('amount') == row['quantity']:
                    pending.pop(str(sid),None)
                    row.update(status='confirmed',reason='Uzum qoldig‘i tasdiqlandi.')
                else: row.update(status='unconfirmed',reason='Uzum hali tasdiqlamadi. Avtomatik takrorlanmaydi.')
        s['error'] = ''
        storage.save(FILE,s)
    except (ValueError, RuntimeError, OSError):
        s = state()
        s['error'] = 'Sinxronlash yakunlanmadi. Linko/Uzum ulanishi va natijalarni tekshiring.'
        storage.save(FILE,s)
    return public_state()


def public_state():
    import product_costs
    s = state()
    candidates = [{'skuId':x['skuId'],'shopId':x['shopId'],'title':x['title'],'shop':x['shop'],
                   'barcode':str(x.get('barcode') or '')} for x in skus()]
    return {**{k:s.get(k) for k in ('revision','enabled','sourceAt','lastRun','nextEpoch','error','products','mappings','rows','costSource','costCurrencyLabel')},
            'costs':product_costs.public_state(), 'warehouseId':1,'warehouse':'Основной Ташкент','intervalSeconds':INTERVAL,
            'configured':bool(storage.config().get('LINKO_API_TOKEN')),'skus':candidates,
            'unmappedCount':len(candidates)-len(s['mappings'])}
