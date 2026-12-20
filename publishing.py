import stores
from contextlib import nullcontext
"""Review-bound Ozon import with durable attempt history and no write retries."""
import hashlib
import json
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from decimal import Decimal
from import_catalog import DATA, config, request, save, uzum_key
import ozon
from book_drafts import book_state, image_urls, MAX_BATCH
from pricing_settings import load as pricing


def digest(value):return hashlib.sha256(json.dumps(value,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
def now():return datetime.now(timezone.utc).isoformat()
def local_fingerprint(catalog):
    return digest({'storeId':stores.current(),'assignments':stores.registry()['assignments'],'selection':catalog['selection'],'drafts':ozon.read('book-drafts.json',{}),
                   'mappings':ozon.mappings(),'pricing':pricing()})


def refresh_source(catalog):
    # Read current seller-entered prices for the selected shops. No stock writes.
    keys=set(catalog['selection']['keys']);shops={p['shopId'] for p in catalog['products'] if p['key'] in keys}
    fresh={};cfg=config()
    for shop in shops:
        page=0;seen=set()
        while True:
            query=urllib.parse.urlencode({'size':100,'page':page,'filter':'ALL','sortBy':'ID','order':'ASC'})
            r=request(f'https://api-seller.uzum.uz/api/seller-openapi/v1/product/shop/{shop}?'+query,{'Authorization':uzum_key(cfg,shop)})
            items=r.get('productList')
            if not isinstance(items,list):raise ValueError('Uzum katalogini yangilab bo‘lmadi.')
            for p in items:
                key=f'{shop}:{p["productId"]}'
                if key in seen:raise ValueError('Uzum sahifalari takrorlandi.')
                seen.add(key)
                if key in keys:fresh[key]=p
            if not items or len(seen)>=r.get('totalProductsAmount',float('inf')):break
            page+=1
            if page>1000:raise ValueError('Uzum sahifalari chegarasi.')
    copy=json.loads(json.dumps(catalog))
    for p in copy['products']:
        if p['key'] in keys:
            if p['key'] not in fresh:raise ValueError('Tanlangan kitob Uzum katalogida topilmadi.')
            p['skuList']=fresh[p['key']].get('skuList',[])
    return copy


def attribute_payload(book, live_attrs, verify=False):
    f=book['fields'];mapping=book['mapping'];entries=mapping['attributes'];result={}
    for a in live_attrs:
        aid=str(a['id']);local=ozon.TEXT_FIELDS.get(aid);entry=entries.get(aid)
        if aid=='8229':continue  # type_id carries this value.
        if local and f.get(local):val={'value':f[local]}
        elif entry:
            if a.get('dictionary_id'):
                if verify:
                    current=ozon.values(f['category'],a['id'],entry['value'])['values']
                    if not any(v['id']==entry['id'] for v in current):
                        raise ValueError(a['name']+' lug‘at qiymatini qayta tanlang.')
                val={'dictionary_value_id':entry['id'],'value':entry['value']}
            else:val={'value':entry['value']}
        else:
            if a.get('is_required'):raise ValueError(a['name']+' to‘ldirilmagan.')
            continue
        if a.get('attribute_complex_id'):raise ValueError(a['name']+' murakkab atributi qo‘llab-quvvatlanmaydi.')
        if not a.get('dictionary_id'):
            value=val['value']
            if a.get('type')=='Integer':
                if not str(value).isascii() or not str(value).isdigit():raise ValueError(a['name']+' butun son bo‘lishi kerak.')
            if a.get('type')=='Decimal':
                try:
                    if not Decimal(str(value)).is_finite():raise ValueError()
                except Exception:raise ValueError(a['name']+' son bo‘lishi kerak.') from None
            if a.get('type')=='Boolean' and value.lower() not in ('true','false'):
                raise ValueError(a['name']+' true yoki false bo‘lishi kerak.')
        result[a['id']]={'id':a['id'],'complex_id':0,'values':[val]}
    return result


def build(catalog, verify=False):
    stores.assert_catalog(catalog)
    if not 1<=len(catalog['selection']['keys'])<=MAX_BATCH:raise ValueError(f'Avval 1–{MAX_BATCH} ta kitobni tanlab saqlang.')
    state=book_state(catalog)
    if state['missingSelected'] or not state['canPublish']:
        raise ValueError('Kitoblar yoki narx sozlamalaridagi kamchiliklarni to‘ldiring.')
    rule=pricing();known=ozon.listings() if verify else ozon.read('ozon-connection.json',{}).get('result',{}).get('items',[])
    offers={i['offer_id']:i for i in known};items=[];summaries=[];used=set()
    for book in state['books']:
        f=book['fields'];mapping=book['mapping'];cid,tid=ozon.ids(f['category'])
        attrs=ozon.schema(f['category'],refresh=verify)
        mapped=attribute_payload(book,attrs,verify)
        offer=f['offerId'];mode=mapping['mode'];previous=None
        if not book['savedAt']:raise ValueError('Barcha qoralamalarni saqlang.')
        if offer in used:raise ValueError('Ozon artikullari takrorlangan.')
        used.add(offer)
        if mode=='create' and offer in offers:raise ValueError(offer+' Ozon’da mavjud. Yangilash rejimini tanlang.')
        item={}
        if mode=='update':
            match=offers.get(offer)
            if not match or str(match['product_id'])!=mapping['target']:raise ValueError('Ozon mahsulot mosligi o‘zgargan. Qayta moslang.')
            old,details=ozon.existing(mapping['target'])
            if (old['description_category_id'],old['type_id'])!=(cid,tid):raise ValueError('Yangilashda Ozon kategoriyasini o‘zgartirish qo‘llab-quvvatlanmaydi.')
            if details.get('currency_code')!=rule['currency']:raise ValueError('Ozon listing valyutasi narx sozlamasiga mos emas.')
            # Preserve unmapped attributes and ancillary media on updates.
            preserved={a['id']:a for a in old.get('attributes',[])};preserved.update(mapped);mapped=preserved
            for key in ('complex_attributes','pdf_list','color_image','barcode'):
                if old.get(key):item[key]=old[key]
            from book_drafts import independent_price
            book['estimatedPrice'] = independent_price(details.get('price'))
            if book['estimatedPrice'] is None: raise ValueError('Mavjud Ozon narxi olinmadi.')
            old_price=str(details.get('old_price') or '0')
            item['old_price']=old_price if Decimal(old_price)>=Decimal(book['estimatedPrice']) else '0'
            previous={'productId':old['id'],'name':old['name'],'price':details.get('price'),
                      'images':[old.get('primary_image')]+old.get('images',[])}
        urls=image_urls(f['images'])
        item.update(name=f['title'],offer_id=offer,description_category_id=cid,type_id=tid,
                    price=book['estimatedPrice'],currency_code=rule['currency'],vat=rule['vat'],
                    width=int(f['width']),height=int(f['height']),depth=int(f['depth']),dimension_unit='mm',
                    weight=int(f['weight']),weight_unit='g',primary_image=urls[0],images=urls[1:],attributes=[mapped[k] for k in sorted(mapped)])
        # Uzum's marketplace barcode is intentionally not reused for a new Ozon listing.
        items.append(item);summaries.append({'key':book['key'],'skuId':f['skuId'],'name':f['title'],'mode':mode,'offerId':offer,
          'uzumPrice':book['selectedSku']['price'],'price':book['estimatedPrice'],'currency':rule['currency'],
          'previous':previous,'category':next(c['label'] for c in ozon.categories() if c['value']==f['category'])})
    return {'items':items},summaries


def history():return ozon.read('publish-history.json',[])


def prepare(catalog):
    stores.assert_catalog(catalog)
    # Stop immediately on incomplete drafts before making external read calls.
    state=book_state(catalog)
    if not 1<=len(state['books'])<=MAX_BATCH:
        raise ValueError(f'Katalogda 1–{MAX_BATCH} ta kitob tanlang.')
    if not state['canPublish']:
        bad=sum(1 for b in state['books'] if b['issues'])
        raise ValueError(f"{bad or len(state['books'])} / {len(state['books'])} ta kitob tayyor emas. Kamchiliklar quyida.")
    fresh=refresh_source(catalog);payload,summary=build(fresh,verify=True)
    # New category requirements discovered by build must still match the local draft.
    fingerprint=local_fingerprint(catalog);token=secrets.token_urlsafe(24)
    review={'storeId':stores.current(),'storeName':stores.get()['name'],'token':token,'fingerprint':fingerprint,'payload':payload,'payloadHash':digest(payload),
            'summary':summary,'createdAt':now(),'expiresAt':time.time()+600,'state':'prepared'}
    save('publish-review.json',review)
    return review


def write_once(payload):
    cfg=config()
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self,*args,**kwargs):return None
    req=urllib.request.Request('https://api-seller.ozon.ru/v3/product/import',data=json.dumps(payload).encode(),
       headers={'Client-Id':cfg['OZON_CLIENT_ID'],'Api-Key':cfg['OZON_API_KEY'],'Content-Type':'application/json'})
    try:
        with urllib.request.build_opener(NoRedirect).open(req,timeout=45) as r:return json.load(r)
    except urllib.error.HTTPError as exc:
        # Only known client rejection statuses are safe to classify as rejected.
        if exc.code in (400,401,403,404,422,429):
            detail = exc.read(8000).decode('utf-8','replace')
            for secret in (cfg.get('OZON_API_KEY',''),cfg.get('OZON_CLIENT_ID','')):
                if secret: detail=detail.replace(secret,'[redacted]')
            raise Rejected(f'Ozon HTTP {exc.code}. So‘rov rad etildi. '+detail[:3000]) from None
        raise RuntimeError('Ozon javobi noaniq. Qayta yuborishdan oldin Ozon kabinetini tekshiring.') from None


class Rejected(Exception):pass


def publish(body,catalog):
    stores.assert_catalog(catalog)
    review=ozon.read('publish-review.json',{})
    if not isinstance(body,dict) or body.get('confirmed') is not True or body.get('token')!=review.get('token'):
        raise ValueError('Avval yakuniy ko‘rinishni tekshirib tasdiqlang.')
    if review.get('state')!='prepared':raise ValueError('Bu tasdiq allaqachon ishlatilgan. Tarixni tekshiring.')
    if time.time()>review.get('expiresAt',0):raise ValueError('Tasdiq muddati tugadi. Yangi ko‘rinish tayyorlang.')
    if local_fingerprint(catalog)!=review['fingerprint']:raise ValueError('Qoralama yoki sozlamalar o‘zgargan. Qayta ko‘rib chiqing.')
    previous=history()
    if any(h.get('state') in ('sending','unknown') for h in previous):
        raise ValueError('Oldingi yuborish natijasi noaniq. Ozon kabinetida tekshirib, tarixdagi holatni hal qiling.')
    current_offers={s['offerId'] for s in review['summary']}
    if any(h.get('state') in ('submitted','processing') and current_offers & {s['offerId'] for s in h['summary']} for h in previous):
        raise ValueError('Bu kitoblar oldingi importda tekshirilmoqda. Avval import holatini tekshiring.')
    if any(h.get('state') == 'imported' and h.get('payloadHash') == review['payloadHash'] for h in previous):
        raise ValueError('Bu o‘zgarmagan guruh oldin import qilingan. Tarixni tekshiring.')
    fresh=refresh_source(catalog);payload,_=build(fresh,verify=True)
    if digest(payload)!=review['payloadHash']:raise ValueError('Uzum narxi yoki Ozon ma’lumoti o‘zgargan. Yangi ko‘rinish tayyorlang.')
    # Persist before the side effect; even a process crash cannot silently replay it.
    record={'storeId':stores.current(),'storeName':stores.get()['name'],'id':secrets.token_hex(12),'createdAt':now(),'state':'sending','summary':review['summary'],
            'payloadHash':review['payloadHash'],'payload':payload,
            'draftRevisions':{s['key']:ozon.read('book-drafts.json',{}).get(s['key'],{}).get('revision') for s in review['summary']}}
    previous.append(record);save('publish-history.json',previous)
    review['state']='used';save('publish-review.json',review)
    try:
        response=write_once(payload);task=response.get('result',{}).get('task_id')
        if not task:raise RuntimeError('Ozon task_id qaytarmadi. Kabinetni tekshiring.')
        record.update(state='submitted',taskId=task,message='Ozon so‘rovni qabul qildi. Import holatini tekshiring.')
    except Rejected as exc:record.update(state='rejected',message=str(exc))
    except Exception:record.update(state='unknown',message='Natija noaniq. Avtomatik qayta yuborilmadi. Ozon kabinetini tekshiring.')
    save('publish-history.json',previous)
    return record


def successful_items(record):
    """Only accept a unique, identified, error-free Ozon result for this batch."""
    summary = record.get('summary', [])
    expected = {s.get('offerId') for s in summary if s.get('offerId')}
    rows = record.get('result', [])
    counts = {}
    for item in rows:
        offer = item.get('offer_id')
        counts[offer] = counts.get(offer, 0) + 1
    return {i['offer_id']: i for i in rows
            if i.get('offer_id') in expected and counts[i['offer_id']] == 1
            and i.get('status') == 'imported' and not i.get('errors')}


def complete_selection(records):
    """Consume each success once; later deliberate selections remain editable.

    History is durable before removing keys. Re-running after interruption is safe.
    Drafts and catalog products are never deleted.
    """
    selection = ozon.read('selection.json', {'keys': []})
    drafts = ozon.read('book-drafts.json', {})
    products = {p['key']: p for p in ozon.read('catalog.json', {}).get('products', [])}
    confirmed_skus = {}
    from book_drafts import defaults, variant_draft, resolved_fields
    for rec in records:
        ok = successful_items(rec)
        for entry in rec.get('summary', []):
            if entry.get('offerId') not in ok and not (rec.get('state') == 'manually_reconciled' and rec.get('resolution') == 'exists'): continue
            key = entry.get('key'); product = products.get(key, {})
            for sku in product.get('skuList', []):
                sid = str(sku['skuId'])
                f, _ = resolved_fields(product, variant_draft(product, drafts.get(key, {}), sid))
                if str(entry.get('skuId') or '') == sid or not entry.get('skuId') and entry.get('offerId') in (f.get('offerId'), defaults(product, sid)['offerId']):
                    confirmed_skus.setdefault(key, set()).add(sid)
    remove = set(); changed = False
    for record in records:
        confirmed = successful_items(record)
        if record.get('state') == 'manually_reconciled' and record.get('resolution') == 'exists':
            confirmed = {s.get('offerId'): {} for s in record.get('summary', []) if s.get('offerId')}
        consumed = set(record.get('completedKeys', []))
        for item in record.get('summary', []):
            key = item.get('key')
            if not key or key in consumed or item.get('offerId') not in confirmed:
                continue
            draft = drafts.get(key, {})
            revision = record.get('draftRevisions', {}).get(key)
            # Do not discard work edited while an asynchronous import was running.
            if (draft.get('fields', {}).get('offerId') == item['offerId']
                    and (revision is None or revision == draft.get('revision'))):
                skus = {str(s['skuId']) for s in products.get(key, {}).get('skuList', [])}
                if len(skus) < 2 or skus <= confirmed_skus.get(key, set()): remove.add(key)
            consumed.add(key); changed = True
        if consumed:
            record['completedKeys'] = sorted(consumed)
    removed = [k for k in selection.get('keys', []) if k in remove]
    if removed:
        save('selection.json', dict(selection, keys=[k for k in selection['keys'] if k not in remove]))
    if changed:
        save('publish-history.json', records)
    return removed


def check_status(record_id, response=None):
    records=history();record=next((h for h in records if h['id']==record_id),None)
    if not record or not record.get('taskId'):raise ValueError('Import vazifasi topilmadi.')
    result=response if response is not None else ozon.call('/v1/product/import/info',{'task_id':record['taskId']})
    items=result.get('result',{}).get('items',[])
    if not isinstance(items,list) or not all(isinstance(i,dict) for i in items):
        raise ValueError('Ozon import holati noto‘g‘ri shaklda qaytdi. Qayta tekshiring.')
    record['result']=items;record['checkedAt']=now()
    expected=[s.get('offerId') for s in record['summary']]
    received=[i.get('offer_id') for i in items]
    identified=(all(expected) and len(set(expected))==len(expected)
                and len(received)==len(expected) and set(received)==set(expected))
    if identified and all(i.get('status') in ('imported','failed') for i in items):
        if any(i.get('errors') or i.get('status')=='failed' for i in items):
            record.update(state='needs_attention',message='Ozon qaytargan xatolarni har bir artikul bo‘yicha tekshiring.')
        else:
            record.update(state='imported',message='Import bajarildi. Kitoblar tanlovdan chiqarildi va katalogda «Ozon’da mavjud» deb belgilandi. Moderatsiya holatini Ozon kabinetida tekshiring.')
    else:
        record.update(state='processing',message='Ozon ayrim mahsulotlarni hali tekshirmoqda. Holatni yana tekshiring.')
    save('publish-history.json',records)
    removed=complete_selection(records)
    return dict(record,removedKeys=removed)


def resolve_unknown(body):
    if body.get('confirmed') is not True or body.get('outcome') not in ('exists','not_sent'):
        raise ValueError('Ozon kabinetida tekshiruv natijasini tanlang.')
    records=history();record=next((h for h in records if h['id']==body.get('id')),None)
    if not record or record['state'] not in ('unknown','sending'):raise ValueError('Noaniq yuborish topilmadi.')
    record['state']='manually_reconciled';record['resolution']=body['outcome'];record['resolvedAt']=now()
    save('publish-history.json',records)
    return dict(record,removedKeys=complete_selection(records))


def refresh_pending(limit=10, lock=nullcontext):
    """Read outcomes after the browser closes; never hold app locks over the network."""
    with lock():
        records = history()
        complete_selection(records)
        pending = [r for r in records if r.get('taskId') and r.get('state') in ('submitted', 'processing')
                   and time.time() - r.get('lastStatusAttempt', 0) >= 60][:limit]
        if pending:
            for record in pending:
                record['lastStatusAttempt'] = time.time()
            save('publish-history.json', records)
    for record in pending:
        try:
            response = ozon.call('/v1/product/import/info', {'task_id': record['taskId']})
            with lock():
                current = next((r for r in history() if r['id'] == record['id']), None)
                # A newer manual check wins over this background request.
                if (current and current.get('state') in ('submitted', 'processing')
                        and current.get('checkedAt') == record.get('checkedAt')):
                    check_status(record['id'], response=response)
        except Exception:
            # Failed reads leave both selection and the duplicate-send guard intact.
            continue
