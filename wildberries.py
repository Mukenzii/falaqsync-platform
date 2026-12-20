"""Wildberries book publishing. All external writes require a reviewed user action.

Content and prices are independent of Ozon. No stock writes are implemented here.
Documentation: https://dev.wildberries.ru/en/docs/openapi/item-management
"""
import wb_media
import base64
import hashlib
import json
import re
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_CEILING
from import_catalog import DATA, config, save
from book_drafts import resolved_fields, read_drafts, https_image, image_urls, defaults

LOCK = threading.RLock()
HOSTS = {'content': 'content-api.wildberries.ru', 'prices': 'discounts-prices-api.wildberries.ru',
         'marketplace': 'marketplace-api.wildberries.ru'}
SUBJECT = 381  # Verified "Книги"; the live schema is fetched, never hardcoded.
LAST_CALL = 0.0
COOLDOWN = {}
_TOKEN = ContextVar("wb_token", default=None)
LABELS = {'draft': 'Qoralama', 'pending': 'WB javobi kutilmoqda', 'unknown': 'Yuborish natijasi tekshirilmoqda',
          'failed': 'WB qabul qilmadi', 'created': 'WB’da mavjud — rasm/narxni tekshiring',
          'complete': 'WB’da mavjud — rasm va narx tasdiqlandi', 'exists': 'WB’da mavjud'}
SOURCE_FIELDS = {'Автор': 'author', 'ISBN/ISSN': 'isbn', 'Языки': 'language', 'Обложка': 'binding',
                 'Количество страниц': 'pages', 'Год выпуска': 'year', 'Возрастные ограничения': 'age',
                 'Наименование книги': 'title', 'ИКПУ': 'ikpu'}


def now():
    return datetime.now(timezone.utc).isoformat()


def token():
    value = _TOKEN.get() or config().get('WB_API_TOKEN', '').strip()
    if not value:
        raise ValueError('WB_API_TOKEN kiritilmagan. Server sozlamalariga token kiriting.')
    return value


@contextmanager
def operation():
    handle = _TOKEN.set(token())
    try: yield
    finally: _TOKEN.reset(handle)


def account():
    value = token()
    try:
        part = value.split('.')[1]
        claims = json.loads(base64.urlsafe_b64decode(part + '=' * (-len(part) % 4)))
        identity = 'seller:' + str(claims['sid']) if claims.get('sid') else value
    except (ValueError, KeyError, IndexError):
        identity = value
    return hashlib.sha256(identity.encode()).hexdigest()


def read_all():
    path = DATA / 'wb-state.json'
    return json.loads(path.read_text()) if path.exists() else {'accounts': {}}


def load():
    return read_all()['accounts'].get(account(), {'drafts': {}, 'history': [], 'reviews': {}, 'cards': [], 'selected': [], 'schemas': {}, 'subjects': []})


def store(state):
    data = read_all()
    data['accounts'][account()] = state
    save('wb-state.json', data)


class APIError(RuntimeError):
    def __init__(self, code=0):
        self.code = code
        super().__init__('WB so‘rovi bajarilmadi' + (f' (HTTP {code})' if code else '') + '. Ulanish va token ruxsatlarini tekshiring.')


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def api(service, path, body=None, method=None):
    """Fixed destination, no redirects and no mutation retries (including timeout/5xx)."""
    global LAST_CALL, COOLDOWN
    if service not in HOSTS or not path.startswith('/') or path.startswith('//'):
        raise ValueError('WB manzili noto‘g‘ri.')
    rate_key = account() + ':' + service
    rate_path = DATA / 'wb-cooldowns.json'
    saved_rates = json.loads(rate_path.read_text()) if rate_path.exists() else {}
    until = max(COOLDOWN.get(rate_key, 0), saved_rates.get(rate_key, 0))
    if time.time() < until:
        raise RuntimeError(f'WB so‘rovlar chegarasi. {int(until-time.time())+1} soniyadan keyin tekshiring.')
    time.sleep(max(0, 0.8 - (time.monotonic() - LAST_CALL)))
    headers = {'Authorization': token(), 'Content-Type': 'application/json', 'User-Agent': 'Nashr/1.0'}
    req = urllib.request.Request('https://' + HOSTS[service] + path, headers=headers,
                                 data=json.dumps(body, allow_nan=False).encode() if body is not None else None,
                                 method=method)
    LAST_CALL = time.monotonic()
    try:
        with urllib.request.build_opener(NoRedirect).open(req, timeout=30) as response:
            raw = response.read(16 * 1024 * 1024 + 1)
            if len(raw) > 16 * 1024 * 1024:
                raise APIError()
            result = json.loads(raw) if raw else {}
            if not isinstance(result, (dict, list)) or isinstance(result, dict) and result.get('error'):
                raise APIError(400)
            return result
    except urllib.error.HTTPError as exc:
        if exc.code == 429:
            try: delay = min(3600, max(60, int(exc.headers.get('X-Ratelimit-Retry', 60))))
            except (ValueError, TypeError): delay = 60
            COOLDOWN[rate_key] = time.time() + delay
            saved_rates[rate_key] = COOLDOWN[rate_key]
            save('wb-cooldowns.json', {k:v for k,v in saved_rates.items() if v > time.time()})
        raise APIError(exc.code) from None
    except (OSError, ValueError):
        raise APIError() from None


def catalog_products():
    path = DATA / 'catalog.json'
    return json.loads(path.read_text()).get('products', []) if path.exists() else []


def schema(state):
    return state.get('schemas', {}).get(str(SUBJECT), [])


def shared_source(product, state, sku_id=None):
    from book_drafts import variant_draft
    draft = read_drafts().get(product['key'], {})
    if sku_id: draft = variant_draft(product, draft, sku_id)
    common, _ = resolved_fields(product, draft)
    base = {k: common.get(k, '') for k in ('title', 'description', 'brand', 'images', 'skuId', 'width', 'height', 'depth', 'weight')}
    base['brand'] = base['brand'] or common.get('publisher', '')
    base.update(vendorCode=common.get('offerId', ''))
    values = {}
    for attr in schema(state):
        source = SOURCE_FIELDS.get(attr['name'])
        if source: values[str(attr['charcID'])] = common.get(source, '')
    return base, values


def fields(product, state, sku_id=None):
    from book_drafts import variant_draft
    saved = state['drafts'].get(product['key'], {})
    if sku_id: saved = variant_draft(product, saved, sku_id)
    base, values = shared_source(product, state, sku_id or saved.get('fields', {}).get('skuId'))
    base.update(price='', barcode='')
    for target, name, provenance in ((base, 'fields', 'sourceFields'), (values, 'attributes', 'sourceAttributes')):
        previous = saved.get(provenance, {})
        for key, value in saved.get(name, {}).items():
            if not (saved.get('linkedFromOzon') and key in previous and value == previous[key]):
                target[key] = value
    base['images'] = '\n'.join(wb_media.original_url(url) for url in image_urls(base['images']))
    return base, values


def from_ozon(body):
    """Opt a saved Ozon draft into WB preparation. Never writes to a marketplace."""
    if type(body.get('enabled')) is not bool: raise ValueError('WB tanlovini belgilang.')
    state = load()
    product = next((p for p in catalog_products() if p['key'] == body.get('key')), None)
    if product is None: raise ValueError('Kitob topilmadi.')
    source = read_drafts().get(product['key'], {})
    if not source or body.get('sourceRevision') != source.get('revision'):
        raise ValueError('Kitob ma’lumotlari o‘zgargan. Ozon qoralamasini qayta yuklang.')
    old = state['drafts'].get(product['key'], {})
    if type(body.get('revision')) is not int or body['revision'] != old.get('revision', 0):
        raise ValueError('WB qoralamasi boshqa oynada o‘zgargan. Sahifani yangilang.')
    if body['enabled'] and not schema(state): raise ValueError('Avval Wildberries sahifasida WB ma’lumotlarini yangilang.')
    from book_drafts import variant_draft, preserve_variants
    previous_draft = old
    base, values = shared_source(product, state)
    if body['enabled'] and base.get('skuId'):
        old = variant_draft(product, previous_draft, base['skuId'])
        f, attrs = fields(product, state, base['skuId'])
    else:
        f, attrs = fields(product, state)
    if body['enabled']:
        # Existing WB edits win; untouched source-derived fields follow the shared draft.
        for target, incoming, name, provenance in ((f,base,'fields','sourceFields'),(attrs,values,'attributes','sourceAttributes')):
            for key,value in incoming.items():
                previous = old.get(name, {}).get(key)
                if previous is None or previous == '' and key not in old.get(provenance,{}) or key in old.get(provenance,{}) and previous == old[provenance][key]:
                    target[key] = value
    state['drafts'][product['key']] = preserve_variants(product, previous_draft, dict(old, fields=f, attributes=attrs, linkedFromOzon=body['enabled'],
        sourceFields=base, sourceAttributes=values, revision=previous_draft.get('revision',0)+1, updatedAt=now()))
    current_status = status(product, state)['state']
    if body['enabled'] and current_status in ('draft','failed','partial') and product['key'] not in state['selected']:
        if len(state['selected']) >= 100: raise ValueError('WB tanlovida ko‘pi bilan 100 ta kitob bo‘lishi mumkin.')
        state['selected'].append(product['key'])
    elif not body['enabled'] and product['key'] in state['selected']:
        state['selected'].remove(product['key'])
    store(state)
    return {'ok': True, 'revision': state['drafts'][product['key']]['revision'], 'linkedFromOzon': body['enabled']}


def save_draft(body):
    state = load()
    product = next((p for p in catalog_products() if p['key'] == body.get('key')), None)
    if product is None: raise ValueError('Kitob topilmadi.')
    revision = state['drafts'].get(product['key'], {}).get('revision', 0)
    if body.get('revision', 0) != revision: raise ValueError('Qoralama boshqa oynada o‘zgargan. Sahifani yangilang.')
    old = state['drafts'].get(product['key'], {})
    if old.get('linkedFromOzon') and body.get('sourceRevision') != read_drafts().get(product['key'], {}).get('revision', 0):
        raise ValueError('Umumiy kitob ma’lumotlari o‘zgargan. WB sahifasini yangilang.')
    f, attrs = fields(product, state)
    supplied, attributes = body.get('fields'), body.get('attributes')
    if not isinstance(supplied, dict) or not isinstance(attributes, dict): raise ValueError('Maydonlar noto‘g‘ri.')
    allowed = set(f)
    attr_ids = {str(a['charcID']) for a in schema(state) if not a.get('existNamedField') and a.get('charcType') in (1, 4)}
    if set(supplied) - allowed or set(attributes) - attr_ids: raise ValueError('Noma’lum WB maydoni.')
    if any(not isinstance(v, str) or len(v) > 12000 for v in [*supplied.values(), *attributes.values()]):
        raise ValueError('Maydon qiymati juda uzun yoki noto‘g‘ri.')
    from book_drafts import preserve_variants
    sid = supplied.get('skuId', f.get('skuId'))
    if sid and sid not in {str(s['skuId']) for s in product.get('skuList', [])}: raise ValueError('SKU bu kitobga tegishli emas.')
    source_fields, source_attrs = shared_source(product, state, sid)
    linked = bool(old.get('linkedFromOzon')) and sid == read_drafts().get(product['key'], {}).get('fields', {}).get('skuId')
    state['drafts'][product['key']] = preserve_variants(product, old, dict(old, fields=f | supplied, attributes=attrs | attributes, updatedAt=now(), revision=revision+1,
        sourceFields=source_fields, sourceAttributes=source_attrs, linkedFromOzon=linked))
    store(state)
    return {'ok': True, 'revision': revision + 1}


def numbers(value, label, maximum=100000):
    try:
        number = Decimal(str(value))
        if not number.is_finite() or not 0 < number <= maximum: raise ValueError()
        return number
    except (InvalidOperation, ValueError):
        raise ValueError(label + ': musbat son kiriting.') from None


def build(product, state):
    f, attrs = fields(product, state)
    if not schema(state): raise ValueError('Avval WB ma’lumotlarini yangilang.')
    if state.get('currency') != 'RUB': raise ValueError('WB narx valyutasi RUB sifatida tasdiqlanmagan. WB ma’lumotlarini yangilang.')
    sku = next((s for s in product.get('skuList', []) if str(s['skuId']) == f['skuId']), None)
    if not sku: raise ValueError('Uzum SKU tanlang.')
    for name, label, limit in [('title', 'Kitob nomi', 60), ('description', 'Tavsif', 2000), ('vendorCode', 'WB artikuli', 72)]:
        if not f[name].strip() or len(f[name]) > limit: raise ValueError(f'{label}: 1–{limit} belgi kiriting.')
    price = numbers(f['price'], 'WB narxi', 100000000)
    if price != int(price): raise ValueError('WB narxini butun RUB bilan kiriting.')
    # Source dimensions are mm/g. WB packed dimensions are whole cm / kg.
    dimensions = {dest: int((numbers(f[src], src) / 10).to_integral_value(rounding=ROUND_CEILING))
                  for src, dest in [('width', 'width'), ('height', 'length'), ('depth', 'height')]}
    dimensions['weightBrutto'] = float(numbers(f['weight'], 'Vazn') / 1000)
    images = image_urls(f['images'])
    if not 1 <= len(images) <= 30 or any(not https_image(url) for url in images):
        raise ValueError('1–30 ta ochiq HTTPS rasm havolasini kiriting.')
    chars = []
    for attr in schema(state):
        value = attrs.get(str(attr['charcID']), '').strip()
        if attr.get('existNamedField') or attr.get('charcType') == 0: continue
        if not value:
            if attr.get('required'): raise ValueError(attr['name'] + ': majburiy maydon.')
            continue
        if attr['charcType'] == 4:
            val = float(numbers(value, attr['name'], 100000000))
        elif attr['charcType'] == 1:
            val = list(dict.fromkeys(x.strip() for x in value.splitlines() if x.strip()))
            if attr.get('maxCount') and len(val) > attr['maxCount']: raise ValueError(attr['name'] + ': qiymatlar soni ortiqcha.')
            if any(len(x) > 1000 for x in val): raise ValueError(attr['name'] + ': qiymat juda uzun.')
        else: raise ValueError(attr['name'] + ': WB maydon turi qo‘llab-quvvatlanmaydi.')
        chars.append({'id': attr['charcID'], 'value': val})
    size = {'techSize': '0', 'price': int(price)}
    if f['barcode'].strip():
        if not re.fullmatch(r'[0-9]{8,30}', f['barcode'].strip()): raise ValueError('Shtrix-kod: 8–30 raqam kiriting yoki bo‘sh qoldiring.')
        size['skus'] = [f['barcode'].strip()]
    variant = {'vendorCode': f['vendorCode'].strip(), 'title': f['title'].strip(), 'description': f['description'].strip(),
               'brand': f['brand'].strip(), 'dimensions': dimensions, 'sizes': [size], 'characteristics': chars}
    return {'key': product['key'], 'skuId': str(sku['skuId']), 'title': f['title'], 'images': images,
            'price': int(price), 'currency': 'RUB', 'payload': {'subjectID': SUBJECT, 'variants': [variant]}}


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def vendor(item):
    return item['payload']['variants'][0]['vendorCode']


def matching(product, state, sku_id=None):
    if sku_id is None:
        cards = [c for sku in product.get('skuList', []) for c in matching(product, state, str(sku['skuId']))]
        return list({str(c['nmID']): c for c in cards}.values())
    sid = str(sku_id)
    f, _ = fields(product, state, sid)
    codes = {f.get('vendorCode'), defaults(product, sid).get('offerId')} - {None, ''}
    ids = set()
    for h in state['history']:
        item = h['item']
        if item['key'] != product['key']: continue
        if str(item.get('skuId')) == sid or not item.get('skuId') and (len(product.get('skuList', [])) == 1 or vendor(item) in codes):
            codes.add(vendor(item))
            if h.get('nmID'): ids.add(str(h['nmID']))
    barcodes = {str(s.get('barcode') or '') for s in product.get('skuList', []) if str(s['skuId']) == sid} | {f.get('barcode') or ''}
    barcodes.discard('')
    return [c for c in state['cards'] if str(c['nmID']) in ids or c['vendorCode'] in codes or barcodes.intersection(str(b) for b in c.get('barcodes', []))]


def status(product, state, sku_id=None):
    skus = product.get('skuList', [])
    if sku_id is None and len(skus) > 1:
        statuses = {str(s['skuId']): status(product, state, str(s['skuId'])) for s in skus}
        count = sum(s.get('exists') is True or s['state'] in ('exists','created','complete') for s in statuses.values())
        if count == len(skus): result = {'state':'exists','label':'WB’da mavjud','exists':True}
        elif count: result = {'state':'partial','label':'WB’da qisman mavjud','exists':False}
        else: result = {'state':'draft','label':'WB’ga yuborilmagan','exists':False}
        result.update(skus=statuses, presentCount=count, totalCount=len(skus))
        result['label'] += f" · {count}/{len(skus)} SKU"
        return result
    sid = str(sku_id or (skus[0]['skuId'] if skus else ''))
    codes = {c['vendorCode'] for c in matching(product, state, sid)}
    records = [h for h in state['history'] if h['item']['key'] == product['key'] and (str(h['item'].get('skuId')) == sid or not h['item'].get('skuId') and (len(skus) == 1 or vendor(h['item']) in codes))]
    current = next((h for h in reversed(records) if h['state'] != 'failed'), records[-1] if records else None)
    present = bool(matching(product, state, sid))
    if state.get('presenceCheckedAt'):
        if present:
            kind = current['state'] if current and current['state'] in ('created', 'complete') else 'exists'
            return {'state':kind, 'label':LABELS[kind], 'exists':True}
        if current and current['state'] in ('created','complete','exists'):
            return {'state':'missing','label':'WB’da hozir topilmadi','exists':False}
    if current and (current['state'] != 'failed' or not present):
        return {'state':current['state'], 'label':LABELS[current['state']]}
    return {'state':'exists','label':LABELS['exists'],'exists':True} if present else {'state':'draft','label':'WB’ga yuborilmagan','exists':False}


def blocked(item, state):
    code = vendor(item)
    if any(c['vendorCode'] == code for c in state['cards']): return True
    barcodes = item['payload']['variants'][0]['sizes'][0].get('skus', [])
    if any(set(barcodes) & set(c.get('barcodes', [])) for c in state['cards']): return True
    return any(h['state'] != 'failed' and (h['item']['key'] == item['key'] and (not h['item'].get('skuId') or str(h['item']['skuId']) == str(item.get('skuId'))) or vendor(h['item']) == code) for h in state['history'])


def credential_version():
    return hashlib.sha256(token().encode()).hexdigest()


def fresh_state():
    state = load()
    changed_key = state.get('credentialFingerprint') != credential_version()
    if changed_key or time.time() - state.get('checkedEpoch', 0) > 900:
        refresh(include_schema=changed_key)
        state = load()
    return state


def prepare(body):
    state = fresh_state()
    product = next((p for p in catalog_products() if p['key'] == body.get('key')), None)
    if product is None: raise ValueError('Kitob topilmadi.')
    item = build(product, state)
    if blocked(item, state) or matching(product, state, item['skuId']): raise ValueError('Bu kitob WB’da mavjud yoki yuborish natijasi hali kutilmoqda.')
    review_id = secrets.token_urlsafe(24)
    review = {'id': review_id, 'item': item, 'fingerprint': fingerprint(item), 'expires': time.time() + 900}
    state['reviews'] = {k: v for k, v in state['reviews'].items() if v['expires'] > time.time()}
    state['reviews'][review_id] = review
    store(state)
    return review


def publish(body):
    state = load()
    if body.get('confirm') is not True: raise ValueError('Ko‘rib chiqilgan kitobni yuborishni tasdiqlang.')
    review = state['reviews'].get(body.get('reviewId'))
    if not review or review['expires'] < time.time(): raise ValueError('Ko‘rib chiqish muddati tugagan. Qayta tekshiring.')
    prior = next((h for h in state['history'] if h.get('reviewId') == review['id']), None)
    if prior: return {'id': prior['id'], 'state': prior['state']}
    product = next((p for p in catalog_products() if p['key'] == review['item']['key']), None)
    if product is None or fingerprint(build(product, state)) != review['fingerprint']: raise ValueError('Qoralama o‘zgargan. Qayta ko‘rib chiqing.')
    item = review['item']
    if blocked(item, state) or matching(product, state, item['skuId']): raise ValueError('Bu kitob yuborilgan yoki allaqachon mavjud.')
    # Last read before creation prevents duplicates introduced outside this application.
    live = api('content', '/content/v2/get/cards/list', {'settings': {'filter': {'withPhoto': -1, 'textSearch': vendor(item)}, 'cursor': {'limit': 100}}})
    if not isinstance(live.get('cards'), list): raise RuntimeError('WB tekshiruv javobi noto‘g‘ri. Yuborilmadi.')
    if any(c.get('vendorCode') == vendor(item) for c in live['cards']): raise ValueError('Bu artikul WB’da mavjud. Ma’lumotlarni yangilang.')
    for barcode in item['payload']['variants'][0]['sizes'][0].get('skus', []):
        live = api('content', '/content/v2/get/cards/list', {'settings': {'filter': {'withPhoto': -1, 'textSearch': barcode}, 'cursor': {'limit': 100}}})
        if not isinstance(live.get('cards'), list): raise RuntimeError('WB shtrix-kod tekshiruvi bajarilmadi.')
        if any(barcode in z.get('skus', []) for c in live['cards'] for z in c.get('sizes', [])):
            raise ValueError('Bu shtrix-kod WB’da mavjud. Yuborilmadi.')
    record = {'id': secrets.token_hex(12), 'reviewId': review['id'], 'item': item, 'state': 'unknown', 'createdAt': now(), 'createdEpoch': time.time(), 'mediaAuthorized': body.get('uploadImages') is True}
    state['history'].append(record)
    store(state)  # Durable intent BEFORE the only creation attempt.
    try:
        api('content', '/content/v2/cards/upload', [item['payload']])
        record['state'] = 'pending'
    except APIError as exc:
        record['message'] = str(exc)
        if exc.code in (400, 401, 402, 403, 413, 422, 429): record['state'] = 'failed'
    except (RuntimeError, OSError):
        record['message'] = 'Natija noma’lum. Qayta yubormang; WB holatini tekshiring.'
    store(state)
    return {'id': record['id'], 'state': record['state']}


def list_cards():
    cards, cursor, seen = [], {'limit': 100}, set()
    for _ in range(100):
        response = api('content', '/content/v2/get/cards/list', {'settings': {'sort': {'ascending': True}, 'filter': {'withPhoto': -1}, 'cursor': cursor}})
        rows, new = response.get('cards'), response.get('cursor')
        if not isinstance(rows, list) or not isinstance(new, dict): raise RuntimeError('WB katalog javobi noto‘g‘ri.')
        cards.extend(rows)
        if new.get('total', len(rows)) < 100: return cards
        key = (new.get('updatedAt'), new.get('nmID'))
        if None in key or key in seen: raise RuntimeError('WB sahifalash javobi noto‘g‘ri.')
        seen.add(key)
        cursor = {'limit': 100, 'updatedAt': key[0], 'nmID': key[1]}
    raise RuntimeError('WB katalogi juda katta; qisman natija saqlanmadi.')


def list_trash():
    cards, cursor, seen, ids = [], {'limit': 100}, set(), set()
    for _ in range(100):
        response = api('content', '/content/v2/get/cards/trash', {'settings': {'sort': {'ascending': True}, 'cursor': cursor}})
        rows, new = response.get('cards'), response.get('cursor')
        if not isinstance(rows, list) or not isinstance(new, dict) or type(new.get('total')) is not int:
            raise RuntimeError('WB savati to‘liq tekshirilmadi.')
        for card in rows:
            if not isinstance(card, dict) or not card.get('nmID') or not card.get('vendorCode') or not card.get('trashedAt') or card['nmID'] in ids:
                raise RuntimeError('WB savati javobi noto‘g‘ri.')
            ids.add(card['nmID'])
        cards.extend(rows)
        if new['total'] < 100: return cards
        key = (new.get('trashedAt'), new.get('nmID'))
        if None in key or key in seen: raise RuntimeError('WB savati sahifalari takrorlandi.')
        seen.add(key)
        cursor = {'limit': 100, 'trashedAt': key[0], 'nmID': key[1]}
    raise RuntimeError('WB savati to‘liq olinmadi.')


def recovery_target(product, state):
    project_cards(state, list_cards())
    sid = fields(product, state)[0].get('skuId')
    if not sid: raise ValueError('Avval tiklanadigan SKU ni tanlang va saqlang.')
    if matching(product, state, sid): raise ValueError('Kitob WB’da mavjud. Holatni yangilang.')
    trash = list_trash()
    projected = dict(state, cards=[{'nmID': c['nmID'], 'vendorCode': c['vendorCode'],
                                  'barcodes': [b for z in c.get('sizes', []) for b in z.get('skus', [])]} for c in trash])
    matches = matching(product, projected, sid)
    if len(matches) != 1:
        raise ValueError('WB savatida bitta aniq kartochka topilmadi. WB seller kabinetida tekshiring.')
    return next(c for c in trash if c['nmID'] == matches[0]['nmID'])


def prepare_restore(body):
    state = load()
    product = next((p for p in catalog_products() if p['key'] == body.get('key')), None)
    if product is None: raise ValueError('Kitob topilmadi.')
    card = recovery_target(product, state)
    if any(r['nmID'] == card['nmID'] and r['trashedAt'] == card['trashedAt'] and r['state'] in ('pending', 'unknown') for r in state.get('recoveries', [])):
        raise ValueError('Tiklash so‘rovi yuborilgan. WB tasdig‘ini kuting; qayta yuborilmadi.')
    review = {'id': secrets.token_urlsafe(24), 'kind': 'restore', 'key': product['key'], 'title': product['title'],
              'nmID': card['nmID'], 'vendorCode': card['vendorCode'], 'trashedAt': card['trashedAt'], 'expires': time.time() + 900}
    state['restoreReviews'] = {k:v for k,v in state.get('restoreReviews', {}).items() if v['expires'] > time.time()}
    state['restoreReviews'][review['id']] = review
    store(state)
    return review


def restore(body):
    if body.get('confirm') is not True: raise ValueError('WB kartochkasini tiklashni tasdiqlang.')
    state = load()
    review = state.get('restoreReviews', {}).get(body.get('reviewId'))
    if not review or review['expires'] < time.time(): raise ValueError('Tiklash tekshiruvi eskirgan. Qayta tekshiring.')
    previous = next((r for r in state.get('recoveries', []) if r['reviewId'] == review['id']), None)
    if previous: return {'state': previous['state']}
    product = next((p for p in catalog_products() if p['key'] == review['key']), None)
    if product is None: raise ValueError('Kitob topilmadi.')
    card = recovery_target(product, state)
    if any(card.get(k) != review[k] for k in ('nmID', 'vendorCode', 'trashedAt')):
        raise ValueError('WB kartochkasi o‘zgargan. Qayta tekshiring.')
    if any(r['nmID'] == card['nmID'] and r['trashedAt'] == card['trashedAt'] and r['state'] in ('pending', 'unknown') for r in state.get('recoveries', [])):
        raise ValueError('Tiklash so‘rovi allaqachon yuborilgan.')
    record = {'reviewId': review['id'], 'key': review['key'], 'nmID': card['nmID'], 'trashedAt': card['trashedAt'],
              'state': 'unknown', 'createdAt': now()}
    state.setdefault('recoveries', []).append(record)
    store(state)  # Durable intent before a single recovery request; never auto-retry.
    try:
        api('content', '/content/v2/cards/recover', {'nmIDs': [card['nmID']]})
        record['state'] = 'pending'
    except APIError as exc:
        record['message'] = str(exc)
        if exc.code in (400, 401, 402, 403, 413, 422, 429): record['state'] = 'failed'
    except (RuntimeError, OSError):
        record['message'] = 'Tiklash natijasi noma’lum. WB holatini tekshiring; qayta yubormang.'
    state['checkedEpoch'] = 0
    store(state)
    return {'state': record['state'], 'message': record.get('message', '')}


def list_prices():
    goods = []
    for offset in range(0, 100000, 1000):
        result = api('prices', f'/api/v2/list/goods/filter?limit=1000&offset={offset}')
        rows = result.get('data', {}).get('listGoods')
        if not isinstance(rows, list): raise RuntimeError('WB narx javobi noto‘g‘ri.')
        goods.extend(rows)
        if len(rows) < 1000: return goods
    raise RuntimeError('WB narxlar ro‘yxati to‘liq olinmadi.')


def errors():
    result, cursor, seen = {}, {'limit': 100}, set()
    for page in range(20):
        if page: time.sleep(7.5)
        data = api('content', '/content/v2/cards/error/list', {'cursor': cursor, 'order': {'ascending': True}}).get('data', {})
        if not isinstance(data.get('items'), list): raise RuntimeError('WB xatolar javobi noto‘g‘ri.')
        for batch in data['items']:
            for code, msgs in batch.get('errors', {}).items():
                result[code] = {'messages': msgs, 'updatedAt': batch.get('updatedAt', '')}
        new = data.get('cursor', {})
        if not new.get('next'): return result
        key = (new.get('updatedAt'), new.get('batchUUID'))
        if None in key or key in seen: raise RuntimeError('WB xatolar sahifalashi noto‘g‘ri.')
        seen.add(key)
        cursor = {'limit': 100, 'updatedAt': key[0], 'batchUUID': key[1]}
    raise RuntimeError('WB xatolar ro‘yxati to‘liq olinmadi.')


def clean_message(value):
    text = str(value).replace(token(), '[maxfiy]')
    return re.sub(r'eyJ[A-Za-z0-9_.-]{30,}', '[maxfiy]', text)[:500]


def project_cards(state, cards):
    if any(not isinstance(c, dict) or not c.get('nmID') or not c.get('vendorCode') for c in cards) or len({c['nmID'] for c in cards}) != len(cards):
        raise RuntimeError('WB katalog satrlari noto‘g‘ri yoki takrorlangan.')
    state['cards'] = [{'nmID': c['nmID'], 'vendorCode': c['vendorCode'], 'title': c.get('title', ''),
                       'photoCount': len(c.get('photos') or []), 'needKiz': c.get('needKiz'),
                       'barcodes': [s for z in c.get('sizes', []) for s in z.get('skus', [])],
                       'chrtIds': [z.get('chrtID') for z in c.get('sizes', []) if z.get('chrtID')]}
                      for c in cards]
    state['presenceCheckedAt'] = now()
    active_ids = {c['nmID'] for c in state['cards']}
    for recovery in state.get('recoveries', []):
        if recovery['nmID'] in active_ids and recovery['state'] in ('pending', 'unknown'):
            recovery['state'] = 'confirmed'


def refresh_presence():
    state = load()
    project_cards(state, list_cards())
    store(state)
    return len(state['cards'])


def reconcile(state, cards, goods, failures):
    price_map = {g['nmID']: g for g in goods}
    project_cards(state, cards)
    currencies = {g.get('currencyIsoCode4217') for g in goods if g.get('currencyIsoCode4217')}
    state['currency'] = next(iter(currencies)) if len(currencies) == 1 else ''
    for rec in state['history']:
        matches = [c for c in state['cards'] if c['vendorCode'] == vendor(rec['item'])]
        if len(matches) == 1:
            card = matches[0]
            rec['nmID'] = card['nmID']
            rec['photoCount'] = card['photoCount']
            price = price_map.get(card['nmID'], {})
            rec['priceConfirmed'] = bool(price.get('sizes')) and price.get('currencyIsoCode4217') == rec['item']['currency'] and price.get('discount', 0) == 0 and all(s.get('price') == rec['item']['price'] for s in price.get('sizes', []))
            # A 200 media response alone does not prove images were uploaded.
            rec['photosConfirmed'] = card['photoCount'] >= len(rec['item']['images'])
            rec['state'] = 'complete' if rec['photosConfirmed'] and rec['priceConfirmed'] else 'created'
            rec.pop('message', None)
            product = next((p for p in catalog_products() if p['key'] == rec['item']['key']), None)
            if rec['item']['key'] in state['selected'] and (not product or status(product, state).get('exists') is True): state['selected'].remove(rec['item']['key'])
        elif rec['state'] in ('pending', 'unknown'):
            failure = failures.get(vendor(rec['item']))
            try: recent = failure and datetime.fromisoformat(failure['updatedAt'].replace('Z', '+00:00')).timestamp() >= rec['createdEpoch']
            except (ValueError, TypeError): recent = False
            if recent:
                rec['state'] = 'failed'
                rec['message'] = '; '.join(clean_message(x) for x in failure['messages'])
    state['checkedAt'] = now()
    state['checkedEpoch'] = time.time()


def refresh(include_schema=False):
    state = load()
    if time.time() - state.get('checkedEpoch', 0) < 15 and state.get('credentialFingerprint') == credential_version(): return {'ok': True}
    # Actual content/price reads verify their scopes; extra pings can exhaust shared limits.
    if include_schema or not schema(state):
        subjects = api('content', '/content/v2/object/all?locale=ru&name=' + urllib.parse.quote('Книги') + '&limit=1000').get('data', [])
        if not any(s.get('subjectID') == SUBJECT and s.get('subjectName') == 'Книги' for s in subjects): raise RuntimeError('WB kitob kategoriyasi tasdiqlanmadi.')
        state['subjects'] = [{'id': SUBJECT, 'name': 'Kitoblar / Книги'}]
        attrs = api('content', f'/content/v2/object/charcs/{SUBJECT}?locale=ru').get('data')
        if not isinstance(attrs, list) or not attrs: raise RuntimeError('WB kitob maydonlari olinmadi.')
        state['schemas'][str(SUBJECT)] = attrs
    cards, goods = list_cards(), list_prices()
    pending = any(h['state'] in ('pending', 'unknown') for h in state['history'])
    failures = errors() if pending else {}
    reconcile(state, cards, goods, failures)
    state['credentialFingerprint'] = credential_version()
    store(state)
    return {'ok': True}


def finish(body):
    """Explicit follow-up after nmID exists. Only the originally reviewed data is sent."""
    if body.get('confirm') is not True: raise ValueError('Rasm va narx yuborilishini tasdiqlang.')
    state = fresh_state()
    rec = next((h for h in state['history'] if h['id'] == body.get('id')), None)
    if not rec or rec['state'] not in ('created', 'complete') or not rec.get('nmID'): raise ValueError('Avval WB kartochkasi yaratilganini tekshiring.')
    if rec['state'] == 'complete': return {'ok': True}
    if time.time() - state.get('checkedEpoch', 0) > 900: raise ValueError('Avval WB holatini yangilang.')
    # Existing photos are never overwritten; do not silently replace manual seller edits.
    if not rec.get('photosConfirmed') and not rec.get('photoCount'):
        if any(h.get('nmID') == rec['nmID'] and h.get('mediaAttempted') for h in state['history']): raise ValueError('Rasm so‘rovi yuborilgan. WB holatini yangilang; qayta avtomatik yuborilmaydi.')
        live = list_cards()
        card = next((c for c in live if c.get('nmID') == rec['nmID'] and c.get('vendorCode') == vendor(rec['item'])), None)
        if card is None: raise ValueError('WB kartochkasi hozir topilmadi. Rasm yuborilmadi.')
        if card.get('photos'):
            rec['photoCount'] = len(card['photos']);store(state)
            return {'ok': True, 'existingPhotos': True}
        images = wb_media.checked_images(rec['item']['images'])
        rec['mediaImages'] = images
        rec['mediaAttempted'] = now()
        store(state)
        try: api('content', '/content/v3/media/save', {'nmId': rec['nmID'], 'data': images})
        except APIError as exc:
            if exc.code in (400, 401, 402, 403, 409, 422, 429): rec.pop('mediaAttempted', None)
            rec['message'] = str(exc)
            store(state)
            raise
    if body.get('imagesOnly') is not True and not rec.get('priceConfirmed'):
        if state.get('currency') != rec['item']['currency']: raise ValueError('WB valyutasi o‘zgargan. Narx yuborilmadi.')
        if rec.get('priceAttempted'): raise ValueError('Narx so‘rovi yuborilgan. WB holatini yangilang; qayta avtomatik yuborilmaydi.')
        rec['priceAttempted'] = now()
        store(state)
        try:
            result = api('prices', '/api/v2/upload/task', {'data': [{'nmID': rec['nmID'], 'price': rec['item']['price'], 'discount': 0}]})
            rec['priceTaskId'] = result.get('data', {}).get('id')
        except APIError as exc:
            if exc.code in (400, 401, 402, 403, 409, 422, 429): rec.pop('priceAttempted', None)
            rec['message'] = str(exc)
            store(state)
            raise
    state['checkedEpoch'] = 0
    store(state)
    return {'ok': True}


def select(body):
    keys = body.get('keys')
    state = load()
    products = {p['key']: p for p in catalog_products()}
    if not isinstance(keys, list) or len(keys) > 100 or any(not isinstance(k, str) or k not in products for k in keys): raise ValueError('1–100 ta mavjud kitob tanlang.')
    state['selected'] = list(dict.fromkeys(k for k in keys if status(products[k], state)['state'] in ('draft', 'failed', 'partial')))
    store(state)
    return {'ok': True}


def public_state():
    import stock_mirror
    try: state = load()
    except ValueError: return {'configured': False, 'products': [], 'history': [], 'selected': [], 'schema': []}
    products = []
    for p in catalog_products():
        f, attrs = fields(p, state)
        products.append({'key': p['key'], 'title': p['title'], 'shopName': p.get('shopName'), 'image': p.get('image') or p.get('previewImg'),
                         'skus': [{'id': str(s['skuId']), 'barcode': s.get('barcode', ''), 'price': s.get('price'), 'defaults': defaults(p, str(s['skuId'])), 'fields': fields(p, state, str(s['skuId']))[0], 'attributes': fields(p, state, str(s['skuId']))[1], 'status': status(p, state, str(s['skuId']))} for s in p.get('skuList', [])],
                         'fields': f, 'attributes': attrs, 'linkedFromOzon': bool(state['drafts'].get(p['key'], {}).get('linkedFromOzon')),
                         'sourceRevision': read_drafts().get(p['key'], {}).get('revision', 0), 'revision': state['drafts'].get(p['key'], {}).get('revision', 0), 'status': status(p, state)})
    history = [{'id': h['id'], 'key': h['item']['key'], 'title': h['item']['title'], 'skuId': h['item'].get('skuId'), 'state': h['state'], 'label': LABELS[h['state']],
                'createdAt': h['createdAt'], 'nmID': h.get('nmID'), 'message': h.get('message', ''), 'price': h['item']['price'],
                'photoCount': h.get('photoCount', 0), 'imageCount': len(h['item']['images']), 'priceConfirmed': h.get('priceConfirmed', False),
                'mediaAttempted': bool(h.get('mediaAttempted')), 'priceAttempted': bool(h.get('priceAttempted'))} for h in reversed(state['history'])]
    missing = {p['key'] for p in products if p['status']['state'] == 'missing'}
    for entry in history:
        if entry['key'] in missing:
            entry.update(state='missing', label='WB’da hozir topilmadi — savatni tekshiring')
    return {'configured': True, 'checkedAt': state.get('checkedAt'), 'currency': state.get('currency', ''), 'listingCount': len(state['cards']),
            'products': products, 'selected': state['selected'], 'schema': schema(state), 'history': history, 'stockEnabled': bool(stock_mirror.state().get('enabled'))}


def annotate(products):
    try: state = load()
    except ValueError: return
    for p in products: p['wbStatus'] = status(p, state)


def send_authorized_images():
    state = load()
    for rec in state['history']:
        if not rec.get('mediaAuthorized') or rec.get('mediaAutoAttempted') or rec.get('mediaAttempted') or rec.get('photoCount') or rec['state'] != 'created': continue
        rec['mediaAutoAttempted'] = now()
        store(state)
        try: finish({'id': rec['id'], 'confirm': True, 'imagesOnly': True})
        except (ValueError, RuntimeError, OSError) as exc:
            latest = load()
            target = next(h for h in latest['history'] if h['id'] == rec['id'])
            target['message'] = clean_message(exc)
            store(latest)
        state = load()
        break  # One approved image set per worker pass, without automatic mutation retries.


def refresh_pending():
    with LOCK:
        try:
            state = load()
            if time.time() - state.get('checkedEpoch', 0) < 120: return
            if any(h['state'] in ('unknown', 'pending', 'created') for h in state['history']):
                with operation():
                    refresh()
                    send_authorized_images()
        except (ValueError, RuntimeError, OSError):
            pass  # Keep last verified state; uncertain image writes are never retried.
