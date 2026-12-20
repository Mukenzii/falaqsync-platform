"""Local editorial drafts and preview checks; deliberately no publishing code."""
import json
import re
import unicodedata
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from urllib.parse import urlsplit
from import_catalog import DATA, config, save

FIELDS = ('skuId', 'title', 'description', 'author', 'isbn', 'publisher', 'language',
          'year', 'pages', 'binding', 'age', 'brand', 'ikpu', 'direction', 'category',
          'offerId', 'startingPrice', 'images', 'width', 'height', 'depth', 'weight')
LIMITS = {'description': 10000, 'images': 12000, 'title': 500, 'offerId': 50}
MAX_BATCH = 100  # Ozon /v3/product/import accepts up to 100 items per call
CATEGORY = '200001483:971445087'
CATEGORY_NAME = 'Zamonaviy bosma kitoblar (2011-yildan)'


def read_drafts():
    path = DATA / 'book-drafts.json'
    return json.loads(path.read_text()) if path.exists() else {}


def generated_offer_id(sku_id, title):
    prefix = str(sku_id) + '-'
    title = unicodedata.normalize('NFKC', str(title or '')).upper()
    title = re.sub("['’‘ʻʼ`]+", '', title)
    slug = re.sub(r'[^\w]+', '-', title.replace('_', '-')).strip('-') or 'KITOB'
    return prefix + slug[:max(0, LIMITS['offerId'] - len(prefix))].rstrip('-')


def defaults(product, sku_id=None):
    """Map source values only; never guess bibliographic facts from the title."""
    fields = dict.fromkeys(FIELDS, '')
    fields.update(title=product.get('title') or '', images=product.get('image') or product.get('previewImg') or '')
    skus = product.get('skuList', [])
    sku = next((s for s in skus if str(s['skuId']) == str(sku_id)), None)
    if sku_id is None and len(skus) == 1:
        sku = skus[0]
    if sku:
        fields['skuId'] = str(sku['skuId'])
        fields['offerId'] = generated_offer_id(sku['skuId'], product.get('title'))
        fields['ikpu'] = str(sku.get('ikpu') or '')
        dims = sku.get('skuDimension') or {}
        for field, source in [('width', 'width'), ('height', 'length'), ('depth', 'height'), ('weight', 'weight')]:
            value = dims.get(source)
            if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0 and value == int(value):
                fields[field] = str(int(value))
    return fields


def resolved_fields(product, draft):
    saved = draft.get('fields', {})
    auto = defaults(product, saved.get('skuId') or None)
    previous = draft.get('sourceFields', {})
    # Old drafts with empty inputs must not hide newly available Uzum values.
    # Remember automatic values so subsequent imports can refresh them.
    fields = auto | {k: v for k, v in saved.items()
                     if v.strip() and (k == 'offerId' or k not in previous or v != previous[k])}
    return fields, auto


def variant_draft(product, draft, sku_id):
    """Return only the requested SKU's saved fields, never another variant's identity."""
    sid = str(sku_id)
    current = str(draft.get('fields', {}).get('skuId') or '')
    if current == sid or not current and len(product.get('skuList', [])) == 1:
        return {k: v for k, v in draft.items() if k != 'variants'}
    return draft.get('variants', {}).get(sid, {'fields': {'skuId': sid}})


def preserve_variants(product, old, new):
    if len(product.get('skuList', [])) < 2:
        return new
    variants = dict(old.get('variants', {}))
    for value in (old, new):
        sid = str(value.get('fields', {}).get('skuId') or '')
        if sid:
            variants[sid] = {k: v for k, v in value.items() if k != 'variants'}
    return dict(new, variants=variants)


def isbn_valid(value):
    value = re.sub(r'[-\s]', '', value).upper()
    if re.fullmatch(r'\d{9}[\dX]', value):
        return sum((10-i) * (10 if ch == 'X' else int(ch)) for i, ch in enumerate(value)) % 11 == 0
    if re.fullmatch(r'97[89]\d{10}', value):
        return sum(int(ch) * (1 if i % 2 == 0 else 3) for i, ch in enumerate(value)) % 10 == 0
    return False


def image_urls(value):
    return [url.strip() for url in value.splitlines() if url.strip()]


def https_image(value):
    try:
        url = urlsplit(value)
        return url.scheme == 'https' and bool(url.hostname) and not url.username and not url.password
    except ValueError:
        return False


def pricing():
    from pricing_settings import load
    rule = load()
    return dict(rule, currencyConfirmed=bool(rule['confirmed']))


def price_preview(sku, rule):
    from pricing_settings import calculate
    return calculate(sku.get('price'), rule) if sku else None


def independent_price(value):
    try:
        n = Decimal(str(value))
        if not n.is_finite() or not Decimal('0.01') <= n <= Decimal('1000000000'):
            return None
        return str(n.quantize(Decimal('.01'), rounding=ROUND_HALF_UP))
    except (InvalidOperation, ValueError, TypeError):
        return None


def checks(fields, product, rule):
    issues = []
    def issue(field, message):
        issues.append({'field': field, 'message': message})
    sku = next((s for s in product.get('skuList', []) if str(s['skuId']) == fields['skuId']), None)
    if not sku:
        issue('skuId', 'Bitta SKU tanlang.')
    for field, label in [('title', 'Kitob nomi'), ('description', 'Tavsif'), ('author', 'Muallif'),
                         ('isbn', 'ISBN'), ('offerId', 'Ozon artikuli')]:
        if not fields[field].strip():
            issue(field, label + ' kiritilmagan.')
    if fields['isbn'] and not isbn_valid(fields['isbn']):
        issue('isbn', 'ISBN-10 yoki ISBN-13 nazorat raqamini tekshiring.')
    from ozon import categories
    if fields['category'] not in {c['value'] for c in categories()}:
        issue('category', 'Ozon kitob kategoriyasini tanlang.')
    if fields['year'] and (not bool(re.fullmatch(r'[0-9]+', fields['year'])) or not 1000 <= int(fields['year']) <= 2100):
        issue('year', 'Nashr yilini 4 ta raqam bilan kiriting.')
    elif fields['year'] and fields['category'] == CATEGORY and int(fields['year']) < 2011:
        issue('category', 'Bu kategoriya 2011-yildan boshlab chop etilgan kitoblar uchun.')
    for field, label in [('width', 'Eni'), ('height', 'Bo‘yi'), ('depth', 'Qalinligi'), ('weight', 'Vazni')]:
        if not bool(re.fullmatch(r'[0-9]+', fields[field])) or not 0 < int(fields[field]) <= 100000:
            issue(field, label + ' musbat butun son bo‘lishi kerak.')
    if fields['pages'] and (not bool(re.fullmatch(r'[0-9]+', fields['pages'])) or not 0 < int(fields['pages']) <= 100000):
        issue('pages', 'Sahifalar soni musbat butun son bo‘lishi kerak.')
    urls = image_urls(fields['images'])
    if not urls:
        issue('images', 'Kamida bitta rasm havolasini kiriting.')
    elif len(urls) > 15 or not all(https_image(u) for u in urls):
        issue('images', 'Ko‘pi bilan 15 ta HTTPS rasm havolasi kiriting, har biri alohida qatorda.')
    if not rule['confirmed'] or not rule['currencyConfirmed']:
        issue('pricing', 'Ozon valyutasi hali tasdiqlanmagan.')
    if not rule.get('manualPublishEnabled'):
        issue('pricing', 'Yuborish sozlamalarida qo‘lda yuborishga ruxsat bering.')
    return issues, sku


def book_state(catalog):
    from ozon import mapping_for, matching_issues, categories, read
    drafts, rule = read_drafts(), pricing()
    selected = catalog['selection']['keys']
    products = {p['key']: p for p in catalog['products']}
    books = []
    for key in selected:
        if key not in products:
            continue
        product = products[key]
        draft = drafts.get(key, {})
        fields, auto = resolved_fields(product, draft)
        mapping = mapping_for(key, fields.get('skuId'), draft)
        issues, sku = checks(fields, product, rule)
        initial_price = independent_price(fields.get('startingPrice'))
        if (mapping or {}).get('mode') != 'update' and initial_price is None:
            issues.append({'field':'startingPrice','message':'Yangi kitob uchun mustaqil Ozon boshlang‘ich narxini kiriting.'})
        issues.extend(matching_issues(fields, mapping))
        books.append({'key': key, 'source': product, 'fields': fields,
                      'autoFields': auto, 'skuDefaults': {str(s['skuId']): defaults(product, s['skuId']) for s in product.get('skuList', [])},
                      'revision': draft.get('revision', 0), 'savedAt': draft.get('savedAt'), 'mapping': mapping,
                      'skuDrafts': {str(s['skuId']): resolved_fields(product, variant_draft(product, draft, s['skuId']))[0] for s in product.get('skuList', [])},
                      'issues': issues, 'selectedSku': sku, 'estimatedPrice': initial_price})
    # Offer IDs must be unique within the selected batch; an existing Ozon ID needs explicit mapping.
    offers = [b['fields']['offerId'].strip() for b in books]
    existing = {i.get('offer_id') for i in read('ozon-connection.json', {}).get('result', {}).get('items', [])}
    for book in books:
        offer = book['fields']['offerId'].strip()
        if offer and offers.count(offer) > 1:
            book['issues'].append({'field': 'offerId', 'message': 'Bu artikul boshqa tanlangan kitobda ham ishlatilgan.'})
        if offer and offer in existing and (book.get('mapping') or {}).get('mode') != 'update':
            book['issues'].append({'field': 'offerId', 'message': 'Bu artikul Ozon’da mavjud. Yangilash uchun mahsulot mosligini tekshirish kerak.'})
    return {'books': books, 'pricing': rule, 'category': {'value': CATEGORY, 'label': CATEGORY_NAME},
            'categories': categories(), 'missingSelected': len(selected) - len(books),
            'canPublish': 1 <= len(books) <= MAX_BATCH and not any(b['issues'] for b in books),
            'readyCount': sum(1 for b in books if not b['issues']), 'maxBatch': MAX_BATCH}


def update_draft(body, catalog):
    if not isinstance(body, dict) or body.get('key') not in catalog['selection']['keys']:
        raise ValueError('Tanlangan kitob topilmadi. Katalogdagi tanlovni tekshiring.')
    fields = body.get('fields')
    if not isinstance(fields, dict) or set(fields) != set(FIELDS):
        raise ValueError('Kitob maydonlari noto‘g‘ri.')
    for key, value in fields.items():
        if not isinstance(value, str) or len(value) > LIMITS.get(key, 500) or '\x00' in value:
            raise ValueError('Maydon qiymati noto‘g‘ri yoki juda uzun.')
    product = next((p for p in catalog['products'] if p['key'] == body['key']), None)
    if product is None:
        raise ValueError('Kitob katalogda topilmadi.')
    if fields['skuId'] and fields['skuId'] not in {str(s['skuId']) for s in product['skuList']}:
        raise ValueError('SKU bu kitobga tegishli emas.')
    from ozon import categories
    if fields['category'] not in [''] + [c['value'] for c in categories()]:
        raise ValueError('Kategoriya qo‘llab-quvvatlanmaydi.')
    drafts = read_drafts()
    old = drafts.get(body['key'], {})
    if type(body.get('revision')) is not int or body['revision'] != old.get('revision', 0):
        raise RuntimeError('Qoralama boshqa oynada o‘zgargan. Kiritilgan matnni nusxalab, sahifani yangilang.')
    clean = {k: v.strip() for k, v in fields.items()}
    auto = defaults(product, clean.get('skuId') or None)
    clean = {k: v or auto[k] for k, v in clean.items()}
    from ozon import bind_mapping
    bind_mapping(body['key'], old.get('fields', {}).get('skuId'))
    drafts[body['key']] = preserve_variants(product, old, {'fields': clean, 'sourceFields': auto,
                           'revision': old.get('revision', 0) + 1,
                           'savedAt': datetime.now(timezone.utc).isoformat()})
    save('book-drafts.json', drafts)
    return book_state(catalog)
