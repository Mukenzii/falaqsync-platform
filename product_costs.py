"""Local Linko unit costs. Never writes prices, stock or costs to a marketplace."""
import json
import re
import time
import unicodedata
from datetime import datetime
from decimal import Decimal
import linko

FILE = 'product-costs.json'


def state():
    p = linko.storage.DATA / FILE
    return json.loads(p.read_text()) if p.exists() else {'revision': 0, 'overrides': {}, 'rows': [], 'history': {}}


def norm(value):
    value = unicodedata.normalize('NFKC', str(value or '')).casefold()
    value = re.sub(r"['‘’ʻʼ`´ьъ]", '', value)
    return ' '.join(re.findall(r'[a-zа-яёқғҳў0-9]+', value))


def candidates(sku, products):
    """Prefer identifiers. Title matching never merges editions or guesses spelling."""
    identifiers = {str(sku[k]).strip() for k in ('barcode', 'article', 'sellerItemCode', 'skuFullTitle') if sku.get(k)}
    exact = [p for p in products if identifiers & {str(p.get(k) or '').strip() for k in ('barcode', 'vendor_code')}]
    if exact:
        return exact, 'identifier'
    # Multi-SKU books need explicit variant names; colour names and bundles cannot identify editions.
    variant = norm(sku.get('characteristics'))
    if sku.get('variantCount', 1) > 1:
        if re.fullmatch(r'\d+ qism', variant):
            # The catalog title may list all volumes; the SKU carries its own volume.
            base = norm(re.split(r'[,—]', sku['title'], maxsplit=1)[0])
            target = base+' '+variant
            matches = [p for p in products if norm(p['title']) == target]
            return matches, 'variant_title'
        if len(variant) < 5 or not any(norm(p['title']) == variant for p in products):
            return [], 'variant'
        target = variant
    else:
        target = norm(sku['title'])
    matches = [p for p in products if len(norm(p['title'])) >= 5 and
               (' '+norm(p['title'])+' ') in (' '+target+' ')]
    # A short title with both Cyrillic/Latin or volume editions is ambiguous even when
    # one source title omits its edition suffix. Do not silently pick that base title.
    family = {p['id']: p for p in matches}
    for p in matches:
        base = ' '+norm(p['title'])+' '
        for other in products:
            if (' '+norm(other['title'])+' ').startswith(base):
                family[other['id']] = other
    return list(family.values()), 'title'


def reconcile(source=None):
    source = linko.state() if source is None else source
    s = state()
    products = {p['id']: p for p in source.get('products', []) if p.get('eligible')}
    stock = {(str(m['shopId']), str(m['skuId'])): m for m in source.get('mappings', [])}
    at = source.get('sourceAt')
    rows = []
    for sku in linko.skus():
        key = str(sku['shopId'])+':'+str(sku['skuId'])
        identity = linko.identity(sku)
        row = dict(identity, key=key, title=sku['title'], variant=sku.get('characteristics') or sku.get('skuFullTitle') or '',
                   shop=sku['shop'], unitCost=None, linkoId=None, linkoTitle=None, status='unmatched', method=None,
                   sourceAt=at, currency=s.get('currency'), candidates=[])
        override = s['overrides'].get(key)
        mapped = stock.get((str(sku['shopId']), str(sku['skuId'])))
        pid = None
        if override is not None:
            if override.get('identity') != identity:
                row['status'] = 'identity_changed'
            elif override.get('linkoId') is None:
                row['status'] = 'excluded'
            else:
                pid = override['linkoId']; row['method'] = 'manual'
        elif mapped and {k: mapped.get(k) for k in identity} == identity:
            pid = mapped['linkoId']; row['method'] = 'stock_mapping'
        else:
            options, method = candidates(sku, list(products.values()))
            row['candidates'] = [p['id'] for p in options]
            if len(options) == 1:
                pid = options[0]['id']; row['method'] = method
            elif options:
                row['status'] = 'ambiguous'
            elif method == 'variant':
                row['status'] = 'variant_review'
        if pid is not None:
            p = products.get(pid)
            row.update(linkoId=pid, status='source_missing')
            if p:
                row.update(linkoTitle=p['title'], unitCost=linko.money(p.get('unitCost')),
                           status='matched' if p.get('unitCost') is not None else 'cost_missing')
        history = s['history'].setdefault(key, [])
        # Record changes and missing values; never backdate observed costs.
        observed = {k: row[k] for k in ('linkoId', 'unitCost', 'status', 'currency', 'barcode', 'method')}
        if at and (not history or any(history[-1].get(k) != v for k,v in observed.items())):
            history.append(dict(observed, observedAt=linko.fbs.now(), sourceAt=at))
        rows.append(row)
    s.update(rows=rows, sourceAt=at, revision=s['revision']+1, checkedAt=linko.fbs.now())
    linko.storage.save(FILE, s)
    return s


def public_state():
    s = state(); source = linko.state()
    try: age = time.time()-datetime.fromisoformat(s.get('sourceAt') or '').timestamp()
    except ValueError: age = float('inf')
    stale = age > linko.INTERVAL*2 or bool(source.get('error'))
    rows = [dict(r, stale=stale, override=s['overrides'].get(r['key'], {}).get('linkoId', 'auto')) for r in s['rows']]
    return {'revision':s['revision'], 'rows':rows, 'sourceAt':s.get('sourceAt'), 'stale':stale,
            'matched':sum(r['status']=='matched' for r in rows), 'total':len(rows),
            'intervalSeconds':linko.INTERVAL, 'nextEpoch':source.get('costNextEpoch'), 'currency':s.get('currency')}


def configure(body):
    s = state()
    if type(body.get('revision')) is not int or body['revision'] != s['revision']:
        raise ValueError('Tannarx ma’lumotlari o‘zgardi. Sahifani yangilang.')
    if not isinstance(body.get('mappings'), list): raise ValueError('Mosliklar noto‘g‘ri.')
    valid = {str(x['shopId'])+':'+str(x['skuId']):x for x in linko.skus()}
    products = {x['id'] for x in linko.state().get('products', []) if x.get('eligible')}
    if 'currency' in body:
        if body['currency'] not in (None, 'UZS', 'USD', 'RUB'): raise ValueError('Valyuta noto‘g‘ri.')
        s['currency'] = body['currency']
    overrides = dict(s['overrides']); seen = set()
    for r in body['mappings']:
        if not isinstance(r, dict): raise ValueError('SKU mosligi noto‘g‘ri.')
        key, pid = r.get('key'), r.get('linkoId')
        if key not in valid or key in seen: raise ValueError('SKU mosligi noto‘g‘ri.')
        seen.add(key)
        if pid == 'auto': overrides.pop(key, None)
        elif pid is None or (type(pid) is int and pid in products):
            overrides[key] = dict(identity=linko.identity(valid[key]), linkoId=pid)
        else: raise ValueError('Linko mahsuloti topilmadi.')
    s['overrides'] = overrides
    linko.storage.save(FILE, s)
    reconcile()
    return public_state()


def project(products):
    costs = {r['key']:r for r in public_state()['rows']}
    for p in products:
        for sku in p.get('skuList', []):
            sku['linkoCost'] = costs.get(str(p['shopId'])+':'+str(sku['skuId']))


def estimate(rows, first, last):
    """Current-cost estimate, not historical COGS or net profit. UZS only."""
    source = public_state(); costs = {r['key']:r for r in source['rows']}
    catalog = linko.catalog().get('products', [])
    books = {str(p['shopId'])+':'+str(p['productId']):p for p in catalog}
    total = Decimal(0); revenue = Decimal(0); covered = missing = comparable = 0
    for r in rows:
        if not first <= r['day'] <= last or r['currency'] != 'UZS' or not r['sold']: continue
        p = books.get(r['key'], {}); skus = p.get('skuList', [])
        sku = next((s for s in skus if r.get('skuTitle') and s.get('skuFullTitle') == r['skuTitle']), None)
        # Legacy aggregates can only be priced when the product has exactly one SKU.
        if sku is None and not r.get('skuTitle') and len(skus) == 1: sku = skus[0]
        cost = costs.get(str(p.get('shopId'))+':'+str((sku or {}).get('skuId')))
        if source['stale'] or not cost or cost['status'] != 'matched': missing += r['sold']; continue
        value = Decimal(cost['unitCost'])*r['sold']; total += value; covered += r['sold']
        if source['currency'] == 'UZS' and r.get('revenue') is not None and not r.get('revenueMissingUnits'):
            revenue += Decimal(r['revenue'])-value; comparable += r['sold']
    return {'basis':'current_linko_cost', 'currency':source['currency'], 'currencyConfirmed':source['currency']=='UZS', 'sourceAt':source['sourceAt'], 'stale':source['stale'],
            'coveredUnits':covered, 'missingUnits':missing, 'comparableUnits':comparable,
            'estimatedCost':str(total) if covered else None,
            'beforeFeesAndReturns':str(revenue) if comparable == covered and covered else None}
