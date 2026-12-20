"""Bulk work on the selected books: CSV export/import of drafts, formula starting prices,
copying one Ozon matching to every selected book, and trimming the selection to ready books.
Nothing here writes to a marketplace; publishing still goes through the review step."""
import csv
import io
from datetime import datetime, timezone
import book_drafts
import ozon
from book_drafts import FIELDS, LIMITS, MAX_BATCH, book_state, defaults, read_drafts, resolved_fields
from import_catalog import save

# CSV column -> draft field. Dictionary-backed fields (brand, language, binding, age, ikpu,
# direction) and the category come from the Ozon matching page, so they are not imported.
COLUMNS = (('key', None), ('uzum_title', None), ('sku_id', 'skuId'), ('offer_id', 'offerId'),
           ('title', 'title'), ('author', 'author'), ('isbn', 'isbn'), ('publisher', 'publisher'),
           ('year', 'year'), ('pages', 'pages'), ('starting_price', 'startingPrice'),
           ('description', 'description'), ('images', 'images'),
           ('width_mm', 'width'), ('height_mm', 'height'), ('depth_mm', 'depth'), ('weight_g', 'weight'))
EDITABLE = {c: f for c, f in COLUMNS if f}
MAX_CSV = 3_000_000


def now(): return datetime.now(timezone.utc).isoformat()


def export_csv(catalog):
    state = book_state(catalog)
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow([c for c, _ in COLUMNS])
    for b in state['books']:
        f = b['fields']
        row = []
        for column, field in COLUMNS:
            if column == 'key':
                row.append(b['key'])
            elif column == 'uzum_title':
                row.append(b['source'].get('title') or '')
            elif field == 'images':
                row.append(' | '.join(book_drafts.image_urls(f.get('images', ''))))
            else:
                row.append(f.get(field, ''))
        writer.writerow(row)
    # BOM so Excel opens Cyrillic and Uzbek letters correctly.
    return ('﻿' + out.getvalue()).encode('utf-8')


def split_images(value):
    parts = value.replace('|', '\n').split()
    return '\n'.join(p.strip() for p in parts if p.strip())


def import_csv(body, catalog):
    """All-or-nothing: every row is validated before any draft is saved. Empty cells keep the current value."""
    text = body.get('csv') if isinstance(body, dict) else None
    if not isinstance(text, str) or not text.strip() or len(text) > MAX_CSV or '\x00' in text:
        raise ValueError('CSV fayl bo‘sh, juda katta yoki noto‘g‘ri.')
    reader = csv.DictReader(io.StringIO(text.lstrip('﻿')))
    header = [h.strip() for h in (reader.fieldnames or [])]
    if 'key' not in header:
        raise ValueError('CSV birinchi qatorida «key» ustuni bo‘lishi kerak. Avval eksport qilingan faylni ishlating.')
    unknown = [h for h in header if h and h not in dict(COLUMNS)]
    if unknown:
        raise ValueError('Noma’lum ustunlar: ' + ', '.join(unknown[:5]))
    selected = set(catalog['selection']['keys'])
    products = {p['key']: p for p in catalog['products']}
    drafts = read_drafts()
    errors, updates, seen = [], {}, set()
    for line, raw in enumerate(reader, start=2):
        row = {(k or '').strip(): (v or '') for k, v in raw.items() if k}
        key = row.get('key', '').strip()
        if not key and not any(v.strip() for v in row.values()):
            continue
        if key not in selected or key not in products:
            errors.append(f'{line}-qator: kitob tanlovda yo‘q ({key or "key bo‘sh"}).')
            continue
        if key in seen:
            errors.append(f'{line}-qator: kitob ikki marta uchradi.')
            continue
        seen.add(key)
        product = products[key]
        fields, _ = resolved_fields(product, drafts.get(key, {}))
        changed = False
        for column, field in EDITABLE.items():
            value = row.get(column)
            if value is None or not value.strip():
                continue
            value = split_images(value) if field == 'images' else value.strip()
            if len(value) > LIMITS.get(field, 500):
                errors.append(f'{line}-qator: «{column}» juda uzun.')
                break
            if value != fields.get(field):
                fields[field] = value
                changed = True
        else:
            if fields['skuId'] and fields['skuId'] not in {str(s['skuId']) for s in product['skuList']}:
                errors.append(f'{line}-qator: sku_id bu kitobga tegishli emas.')
            elif changed:
                updates[key] = fields
    if errors:
        raise ValueError('CSV import qilinmadi. ' + ' '.join(errors[:20]) + (' …' if len(errors) > 20 else ''))
    stamp = now()
    for key, fields in updates.items():
        old = drafts.get(key, {})
        auto = defaults(products[key], fields.get('skuId') or None)
        ozon.bind_mapping(key, old.get('fields', {}).get('skuId'))
        drafts[key] = book_drafts.preserve_variants(products[key], old, {'fields': {k: (fields.get(k) or '').strip() or auto[k] for k in FIELDS}, 'sourceFields': auto,
                       'revision': old.get('revision', 0) + 1, 'savedAt': stamp})
    if updates:
        save('book-drafts.json', drafts)
    return {'updated': len(updates), 'rows': len(seen), 'state': book_state(catalog)}


def formula_prices(body, catalog):
    """Fill Ozon starting prices for new listings from the Sinxron page formula."""
    import pricing_settings
    import sync_rules
    overwrite = body.get('overwrite') is True if isinstance(body, dict) else False
    rule = sync_rules.price_settings()
    send = pricing_settings.load()
    if not rule.get('rate'):
        raise ValueError('Avval «Sinxron» sahifasida narx formulasini kiriting va saqlang.')
    if not rule.get('confirmed'):
        raise ValueError('«Sinxron» sahifasida formulani tasdiqlang.')
    if send.get('currency') != rule['currency']:
        raise ValueError(f"Yuborish valyutasi {send.get('currency')}, formulada {rule['currency']}. Ikkalasini bir xil qiling.")
    mappings = ozon.mappings()
    drafts = read_drafts()
    state = book_state(catalog)
    filled, skipped = 0, []
    stamp = now()
    for b in state['books']:
        if (b.get('mapping') or {}).get('mode') == 'update':
            continue  # existing listings keep their current Ozon price
        if b['fields'].get('startingPrice') and not overwrite:
            continue
        sku = b.get('selectedSku')
        title = b['fields'].get('title') or b['key']
        if not sku:
            skipped.append(title + ' — SKU tanlanmagan (CSV’dagi sku_id yoki Ma’lumotlar sahifasi)')
            continue
        price = pricing_settings.calculate(sku.get('price'), rule)
        if price is None:
            skipped.append(title + ' — Uzum narxi yo‘q')
            continue
        old = drafts.get(b['key'], {})
        fields = dict(b['fields'], startingPrice=price)
        drafts[b['key']] = book_drafts.preserve_variants(b['source'], old, {'fields': fields, 'sourceFields': b['autoFields'],
                            'revision': old.get('revision', 0) + 1, 'savedAt': stamp})
        filled += 1
    if filled:
        save('book-drafts.json', drafts)
    return {'filled': filled, 'skipped': skipped, 'state': book_state(catalog)}


def copy_matching(body, catalog):
    """Copy one book's category and dictionary values to every other selected book.
    Books matched to an existing Ozon listing (update mode) are left alone."""
    source_key = body.get('key') if isinstance(body, dict) else None
    stored = ozon.mappings()
    selected = {b['key']: b for b in book_state(catalog)['books']}
    source = selected.get(source_key, {}).get('mapping')
    if source_key not in catalog['selection']['keys'] or not source or not source.get('category'):
        raise ValueError('Avval shu kitob uchun Ozon mosligini saqlang.')
    attributes = {aid: v['id'] if 'id' in v else v['value'] for aid, v in source['attributes'].items()}
    copied, kept = 0, []
    for key in catalog['selection']['keys']:
        if key == source_key:
            continue
        current = selected.get(key, {}).get('mapping') or {}
        if current.get('mode') == 'update':
            kept.append(key)
            continue
        drafts = read_drafts()
        ozon.save_matching({'key': key, 'category': source['category'], 'mode': 'create', 'target': '',
                            'attributes': attributes, 'revision': current.get('revision', 0),
                            'draftRevision': drafts.get(key, {}).get('revision', 0)}, catalog)
        stored = ozon.mappings()
        copied += 1
    return {'copied': copied, 'keptUpdate': len(kept)}


def keep_ready(catalog):
    state = book_state(catalog)
    ready = [b['key'] for b in state['books'] if not b['issues']]
    if not ready:
        raise ValueError('Hali tayyor kitob yo‘q. Kamchiliklarni to‘ldiring.')
    if len(ready) > MAX_BATCH:
        ready = ready[:MAX_BATCH]
    save('selection.json', {'keys': ready})
    return {'kept': len(ready), 'removed': len(state['books']) - len(ready)}
