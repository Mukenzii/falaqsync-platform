import stores
"""Fixed Ozon read endpoints, category-scoped dictionary cache and matching."""
import json
import threading
from datetime import datetime, timezone
from import_catalog import DATA, config, request, save, ozon_total

CACHE_LOCK = threading.Lock()  # dictionary lookups run in parallel server threads

# The meaning of the local editorial fields, mapped only when present in live schema.
TEXT_FIELDS = {'4184':'isbn','4182':'author','4180':'title','4191':'description','4051':'pages','4081':'year'}
ONLY_VALUES = {'4189': ('Узбекский', 'Русский', 'Английский')}  # book language: the only editions Falaq sells
DICT_FIELDS = {'85':'brand','23215':'ikpu','23273':'direction','4189':'language','9356':'binding','8862':'age'}


def read(name, default):
    p=stores.path(DATA,name)
    return json.loads(p.read_text()) if p.exists() else default


def call(path, body):
    cfg=config()
    client,key=cfg.get('OZON_CLIENT_ID'),cfg.get('OZON_API_KEY')
    if not client or not key:raise RuntimeError('Ozon kalitlari kiritilmagan.')
    return request('https://api-seller.ozon.ru'+path, {'Client-Id':client,'Api-Key':key},body)


def categories(refresh=False):
    if refresh or not stores.path(DATA,'ozon-categories.json').exists():
        save('ozon-categories.json',call('/v1/description-category/tree',{'language':'RU'}))
    result=[]
    def walk(nodes, category=None, names=(), blocked=False):
        for n in nodes:
            category_id=n.get('description_category_id') or category
            path=names+(n.get('category_name') or n.get('type_name',''),)
            disabled=blocked or n.get('disabled',False)
            if n.get('type_id')==971445087 and path[0]=='Книги' and not disabled:
                result.append({'value':f'{category_id}:{n["type_id"]}','label':' / '.join(path)})
            walk(n.get('children',[]),category_id,path,disabled)
    walk(read('ozon-categories.json',{}).get('result',[]))
    return result


def ids(category):
    if category not in {c['value'] for c in categories()}:
        raise ValueError('Bosma kitob kategoriyasini tanlang.')
    return [int(x) for x in category.split(':')]


def schema(category, refresh=False):
    cid,tid=ids(category)
    name=f'ozon-schema-{cid}-{tid}.json'
    cached=read(name,None)
    if refresh or cached is None:
        response=call('/v1/description-category/attribute',{'description_category_id':cid,'type_id':tid,'language':'RU'})
        if not isinstance(response.get('result'),list):raise ValueError('Ozon atributlari olinmadi.')
        cached={'attributes':response['result'],'fetchedAt':datetime.now(timezone.utc).isoformat()}
        save(name,cached)
    return cached['attributes']


def values(category, attribute, query='', cursor=0):
    cid,tid=ids(category)
    attr=next((a for a in schema(category) if a['id']==attribute and a.get('dictionary_id')),None)
    if not attr:raise ValueError('Ozon lug‘ati topilmadi.')
    if not isinstance(query,str) or len(query)>200:raise ValueError('Qidiruv matni noto‘g‘ri.')
    body={'description_category_id':cid,'type_id':tid,'attribute_id':attribute,'limit':100}
    if len(query.strip())>=2:
        body['value']=query.strip();path='/v1/description-category/attribute/values/search'
    else:
        if query.strip():raise ValueError('Kamida 2 ta belgi yozing.')
        if type(cursor) is not int or cursor<0:raise ValueError('Sahifa noto‘g‘ri.')
        body.update(language='RU',last_value_id=cursor);path='/v1/description-category/attribute/values'
    response=call(path,body)
    result=response.get('result',[])
    if not isinstance(result,list):raise ValueError('Lug‘at javobi noto‘g‘ri.')
    with CACHE_LOCK:
        cache=read('ozon-dictionary-cache.json',{})
        bucket=cache.setdefault(category,{}).setdefault(str(attribute),{})
        for item in result:
            bucket[str(item['id'])]={'id':item['id'],'value':item['value']}
        save('ozon-dictionary-cache.json',cache)
    return {'values':[{'id':v['id'],'value':v['value']} for v in result],
            'hasNext':bool(response.get('has_next')),'cursor':result[-1]['id'] if result else cursor}


def listings():
    result=[];last='';seen=set();identities=set()
    for _ in range(1000):
        response=call('/v3/product/list',{'filter':{'visibility':'ALL'},'limit':1000,'last_id':last})
        page=response.get('result')
        if not isinstance(page,dict) or not isinstance(page.get('items'),list):
            raise ValueError('Ozon katalog javobi to‘liq emas.')
        rows=page['items'];total=ozon_total(page)
        for row in rows:
            if not isinstance(row,dict) or not row.get('offer_id') or not row.get('product_id') or row['product_id'] in identities:
                raise ValueError('Ozon katalog satrlari noto‘g‘ri yoki takrorlangan.')
            identities.add(row['product_id'])
        result.extend(rows);next_id=page.get('last_id','')
        if len(result)==total:break
        if len(result)>total or not rows or not next_id or next_id in seen:
            raise ValueError('Ozon katalogi to‘liq olinmadi.')
        seen.add(next_id);last=next_id
    else:raise ValueError('Ozon katalogi sahifa chegarasidan oshdi.')
    save('ozon-connection.json',{'checkedAt':datetime.now(timezone.utc).isoformat(),'result':{'items':result,'total_items':len(result),'total':len(result)}})
    return result


def existing(product_id):
    result=call('/v4/product/info/attributes',{'filter':{'product_id':[str(product_id)],'visibility':'ALL'},'limit':10}).get('result',[])
    item=next((i for i in result if str(i['id'])==str(product_id)),None)
    if not item:raise ValueError('Ozon mahsuloti topilmadi.')
    info=call('/v3/product/info/list',{'product_id':[str(product_id)]}).get('items',[])
    details=next((i for i in info if str(i['id'])==str(product_id)),None)
    if not details:raise ValueError('Ozon narxi olinmadi.')
    return item,details


def mappings():return read('ozon-mappings.json',{})


def bind_mapping(key, sku_id):
    """Bind legacy mappings before changing the active SKU."""
    stored = mappings()
    if sku_id and stored.get(key) and not stored[key].get('skuId'):
        stored[key]['skuId'] = str(sku_id)
        save('ozon-mappings.json', stored)


def mapping_for(key, sku_id, draft=None, stored=None):
    stored = mappings() if stored is None else stored
    old = stored.get(key, {})
    bound = str(old.get('skuId') or (draft or {}).get('fields', {}).get('skuId') or '')
    if not old or bound == str(sku_id or ''):
        return old or None
    selected = old.get('variants', {}).get(str(sku_id), {})
    return dict(selected, revision=old.get('revision', 0))


def matching_issues(fields, mapping):
    category=fields.get('category','')
    if not category:return [{'field':'category','message':'Ozon kategoriyasini moslang.'}]
    try:attrs=schema(category)
    except (ValueError,RuntimeError,OSError):return [{'field':'category','message':'Ozon kategoriyasi atributlarini yuklang.'}]
    if not mapping or mapping.get('category')!=category:
        return [{'field':'dictionary','message':'«Ozon mosligi» sahifasida «Moslikni saqlash» tugmasini bosing.'}]
    issues=[]
    for a in attrs:
        aid=str(a['id']);val=mapping.get('attributes',{}).get(aid)
        local=TEXT_FIELDS.get(aid)
        supplied=bool(fields.get(local,'')) if local else bool(val)
        if a['id']==8229:supplied=True
        if a.get('is_required') and not supplied:
            issues.append({'field':'dictionary','message':a['name']+' — Ozon qiymati tanlanmagan.'})
        if aid in DICT_FIELDS and fields.get(DICT_FIELDS[aid]) and (not val or fields[DICT_FIELDS[aid]] != val.get('value')):
            issues.append({'field':'dictionary','message':a['name']+' matni Ozon lug‘atiga moslanmagan.'})
        if supplied and a.get('attribute_complex_id') and a.get('is_required'):
            issues.append({'field':'dictionary','message':a['name']+' murakkab atributi hali qo‘llab-quvvatlanmaydi.'})
    return issues


def save_matching(body,catalog):
    if not isinstance(body,dict) or body.get('key') not in catalog['selection']['keys']:
        raise ValueError('Tanlangan kitob topilmadi.')
    key=body['key'];category=body.get('category');attrs=schema(category)
    mode=body.get('mode');target=body.get('target','')
    if mode not in ('create','update'):raise ValueError('Yaratish yoki yangilashni tanlang.')
    if mode=='update':
        known=read('ozon-connection.json',{}).get('result',{}).get('items',[])
        if not any(str(i['product_id'])==target for i in known):raise ValueError('Ozon mahsulotini tanlang.')
    else:target=''
    entries=body.get('attributes')
    if not isinstance(entries,dict) or len(entries)>200:raise ValueError('Atributlar noto‘g‘ri.')
    cached=read('ozon-dictionary-cache.json',{}).get(category,{})
    byid={str(a['id']):a for a in attrs};clean={}
    for aid,value in entries.items():
        if aid not in byid or aid in TEXT_FIELDS or aid=='8229':raise ValueError('Atribut qo‘llab-quvvatlanmaydi.')
        a=byid[aid]
        if a.get('attribute_complex_id'):raise ValueError('Murakkab atribut qo‘llab-quvvatlanmaydi.')
        if a.get('dictionary_id'):
            if type(value) is not int or str(value) not in cached.get(aid,{}):raise ValueError('Lug‘atdan qiymatni tanlang.')
            clean[aid]=cached[aid][str(value)]
            if aid in ONLY_VALUES and clean[aid]['value'] not in ONLY_VALUES[aid]:raise ValueError(a['name']+': faqat '+', '.join(ONLY_VALUES[aid])+'.')
        else:
            if not isinstance(value,str) or len(value)>10000:raise ValueError('Atribut matni noto‘g‘ri.')
            if value.strip():clean[aid]={'value':value.strip()}
    stored=mappings();old=stored.get(key,{})
    if type(body.get('revision')) is not int or body['revision']!=old.get('revision',0):raise RuntimeError('Moslik boshqa oynada o‘zgargan. Yangilang.')
    # Keep editorial category and dictionary text consistent, preserving other fields.
    from book_drafts import read_drafts,resolved_fields,preserve_variants
    drafts=read_drafts();draft=drafts.get(key,{})
    if body.get('draftRevision')!=draft.get('revision',0):raise RuntimeError('Qoralama o‘zgargan. Sahifani yangilang.')
    p=next(p for p in catalog['products'] if p['key']==key)
    fields,auto=resolved_fields(p,draft);fields['category']=category
    for aid,field in DICT_FIELDS.items():
        fields[field]=clean.get(aid,{}).get('value','')
    if mode=='update':fields['offerId']=next(i['offer_id'] for i in known if str(i['product_id'])==target)
    if not fields.get('skuId'): raise ValueError('Avval kitob SKU sini tanlang va qoralamani saqlang.')
    variants = dict(old.get('variants', {}))
    old_sid = str(old.get('skuId') or draft.get('fields', {}).get('skuId') or '')
    if old_sid and old:
        variants[old_sid] = {k:v for k,v in old.items() if k != 'variants'}
    stored[key]={'category':category,'mode':mode,'target':target,'attributes':clean,'revision':old.get('revision',0)+1,'skuId':fields['skuId']}
    if variants: stored[key]['variants'] = variants
    drafts[key]=preserve_variants(p,draft,{'fields':fields,'sourceFields':auto,'revision':draft.get('revision',0)+1,'savedAt':datetime.now(timezone.utc).isoformat()})
    save('book-drafts.json',drafts);save('ozon-mappings.json',stored)
    return stored[key]
