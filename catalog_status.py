"""Store-scoped catalog badges from exact SKU identities; no remote calls."""
import ozon
from book_drafts import resolved_fields, defaults, variant_draft
from publishing import successful_items

LABELS = {'exists': 'Ozon’da mavjud', 'pending': 'Ozon tekshirmoqda',
          'failed': 'Yuborishda xatolik', 'unknown': 'Natijani tekshiring',
          'missing': 'Ozon’da hozir topilmadi', 'new': 'Ozon’ga yuborilmagan'}


def sku_status(product, draft, records, snapshot, mapping, sku_id=None):
    scoped = variant_draft(product, draft, sku_id) if sku_id else draft
    fields, _ = resolved_fields(product, scoped)
    offers = {fields.get('offerId')}
    offers.update(defaults(product, s['skuId'])['offerId'] for s in product.get('skuList', []) if sku_id is None or str(s['skuId']) == str(sku_id))
    outcome = 'new'; confirmed_offers = set()
    for record in records:
        confirmed = successful_items(record)
        for entry in record.get('summary', []):
            offer = entry.get('offerId')
            if entry.get('key') != product['key'] or not offer: continue
            if sku_id and entry.get('skuId') and str(entry['skuId']) != str(sku_id): continue
            if sku_id and not entry.get('skuId') and len(product['skuList']) > 1 and offer not in offers: continue
            offers.add(offer)
            if offer in confirmed or record.get('state') == 'manually_reconciled' and record.get('resolution') == 'exists':
                confirmed_offers.add(offer); outcome = 'exists'
            else:
                rows = [i for i in record.get('result', []) if i.get('offer_id') == offer]
                if len(rows) == 1 and (rows[0].get('errors') or rows[0].get('status') == 'failed'): outcome = 'failed'
                elif record.get('state') in ('submitted','processing'): outcome = 'pending'
                elif record.get('state') in ('sending','unknown'): outcome = 'unknown'
                elif record.get('state') == 'rejected': outcome = 'failed'
    offers -= {None, ''}
    listings = snapshot.get('result', {}).get('items', [])
    mapped = (mapping or {}).get('target')
    present = any(not i.get('archived') and (i.get('offer_id') in offers or mapped and str(i.get('product_id')) == str(mapped)) for i in listings)
    archived = any(i.get('offer_id') in offers and i.get('archived') for i in listings)
    verified = bool(snapshot.get('checkedAt'))
    present = bool(present or not verified and confirmed_offers)
    state = 'exists' if present else ('missing' if verified and (outcome == 'exists' or archived) else outcome)
    return {'state':state, 'label':LABELS[state], 'exists':present}


def annotate(products):
    drafts = ozon.read('book-drafts.json', {})
    records = ozon.read('publish-history.json', [])
    snapshot = ozon.read('ozon-connection.json', {})
    mappings = ozon.mappings()
    for p in products:
        draft = drafts.get(p['key'], {})
        skus = p.get('skuList', [])
        if len(skus) < 2:
            sid = str(skus[0]['skuId']) if skus else None
            mapping = mappings.get(p['key'])
            if sid and ((mapping or {}).get('skuId') or draft.get('fields', {}).get('skuId')):
                mapping = ozon.mapping_for(p['key'], sid, draft, mappings)
            p['ozonStatus'] = sku_status(p,draft,records,snapshot,mapping,sid)
            continue
        statuses = {str(s['skuId']): sku_status(p,draft,records,snapshot,ozon.mapping_for(p['key'],s['skuId'],draft,mappings),str(s['skuId'])) for s in skus}
        count = sum(s['exists'] for s in statuses.values())
        state = 'exists' if count == len(skus) else 'partial' if count else 'new'
        label = 'Ozon’da qisman mavjud' if state == 'partial' else LABELS[state]
        p['ozonStatus'] = {'state':state,'label':f'{label} · {count}/{len(skus)} SKU','exists':count == len(skus),
                           'presentCount':count,'totalCount':len(skus),'skus':statuses}
    return products
