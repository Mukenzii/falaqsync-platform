"""Ozon account routing, admin book assignments and isolated account state."""
import json
import re
import secrets
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone

_CURRENT = ContextVar('ozon_store', default='default')
REGISTRY = 'ozon-store-registry.json'


def current():return _CURRENT.get()


def registry():
    import import_catalog
    path=import_catalog.DATA/REGISTRY
    return json.loads(path.read_text()) if path.exists() else {'revision':0,'stores':[], 'assignments':{}}


def all_stores():
    return [{'id':'default','name':'Falaq Nashr','currency':'UZS','legacy':True}] + registry()['stores']


def get(store_id=None):
    store_id=current() if store_id is None else store_id
    if not isinstance(store_id,str) or not re.fullmatch(r'default|[a-f0-9]{16}',store_id):
        raise ValueError('Ozon do‘koni noto‘g‘ri.')
    item=next((s for s in all_stores() if s['id']==store_id),None)
    if item is None:raise ValueError('Ozon do‘koni topilmadi.')
    return item


@contextmanager
def scope(store_id):
    get(store_id)
    token=_CURRENT.set(store_id)
    try:yield
    finally:_CURRENT.reset(token)


def file_name(name):
    scoped=(name.startswith(('ozon-','fbs-','publish-','price-')) or name in ('pricing.json','selection.json')) and name!=REGISTRY
    return f'store-{current()}-{name}' if scoped and current()!='default' else name


def path(base,name):return base/file_name(name)


def apply_credentials(base):
    if current()=='default':return base
    store=get()
    return {**base,'OZON_CLIENT_ID':store['clientId'],'OZON_API_KEY':store['apiKey']}


def assigned(key,state=None):
    return (registry() if state is None else state)['assignments'].get(key,'default')


def assert_catalog(catalog):
    state=registry()
    if any(assigned(key,state)!=current() for key in catalog['selection']['keys']):
        raise ValueError('Tanlovda boshqa Ozon do‘koniga biriktirilgan kitob bor. Katalogni yangilang.')


def assert_skus(skus,catalog):
    state=registry()
    allowed={str(s['skuId']) for p in catalog.get('products',[]) if assigned(p.get('key',''),state)==current() for s in p.get('skuList',[])}
    if not set(skus)<=allowed:
        raise ValueError('SKU boshqa Ozon do‘koniga biriktirilgan yoki katalogda yo‘q.')


def public_state(actor,catalog):
    state=registry()
    rows=[{'id':s['id'],'name':s['name'],'currency':s['currency']} for s in all_stores()]
    for row in rows:row['bookCount']=sum(assigned(p['key'],state)==row['id'] for p in catalog.get('products',[]))
    result={'stores':rows,'currentStore':current(),'revision':state['revision'],'canManage':bool(actor and actor['role']=='admin')}
    if result['canManage']:
        result['books']=[{'key':p['key'],'title':p['title'],'sourceShop':p.get('shopName',''),'storeId':assigned(p['key'],state)} for p in catalog.get('products',[])]
    return result


def admin(actor):
    if not actor or actor.get('role')!='admin':raise PermissionError('Faqat administrator do‘kon va kitob yo‘nalishini o‘zgartiradi.')


def connect(actor,body,catalog):
    admin(actor)
    import import_catalog
    state=registry()
    if type(body.get('revision')) is not int or body['revision']!=state['revision']:raise RuntimeError('Do‘konlar o‘zgargan. Sahifani yangilang.')
    name=body.get('name','');client=body.get('clientId','');key=body.get('apiKey','');currency=body.get('currency','UZS')
    if not isinstance(name,str) or not 1<=len(name.strip())<=80 or any(ord(c)<32 or c in '<>' for c in name):raise ValueError('Do‘kon nomini kiriting (80 belgigacha).')
    if not isinstance(client,str) or not re.fullmatch(r'[0-9]{1,30}',client):raise ValueError('Client ID raqamlardan iborat bo‘lsin.')
    if not isinstance(key,str) or not 10<=len(key)<=500 or any(c.isspace() for c in key):raise ValueError('API kalitini tekshiring.')
    if currency not in ('UZS','RUB','USD','EUR','CNY','KZT','BYN'):raise ValueError('Do‘kon valyutasini tanlang.')
    with scope('default'):base=import_catalog.config()
    if client==base.get('OZON_CLIENT_ID') or any(s['clientId']==client for s in state['stores']):raise ValueError('Bu Ozon hisobi allaqachon ulangan.')
    if any(s['name'].casefold()==name.strip().casefold() for s in all_stores()):raise ValueError('Bu do‘kon nomi allaqachon ishlatilgan.')
    if len(state['stores'])>=19:raise ValueError('Ko‘pi bilan 20 ta Ozon do‘koni ulanadi.')
    try:
        result=import_catalog.request('https://api-seller.ozon.ru/v3/product/list',{'Client-Id':client,'Api-Key':key},{'filter':{},'limit':1})
        if not isinstance(result.get('result',{}).get('items'),list):raise ValueError()
    except Exception:
        raise ValueError('Ozon ulanishi tasdiqlanmadi. Client ID, kalit va ruxsatlarni tekshiring.') from None
    item={'id':secrets.token_hex(8),'name':name.strip(),'clientId':client,'apiKey':key,'currency':currency,'connectedAt':datetime.now(timezone.utc).isoformat()}
    state['stores'].append(item);state['revision']+=1
    import_catalog.save(REGISTRY,state)
    return public_state(actor,catalog)


def assign(actor,body,catalog):
    admin(actor)
    import import_catalog
    state=registry();changes=body.get('assignments')
    if type(body.get('revision')) is not int or body['revision']!=state['revision']:raise RuntimeError('Biriktirish boshqa oynada o‘zgargan. Yangilang.')
    if not isinstance(changes,dict) or not changes or len(changes)>10000:raise ValueError('Kitoblarni tanlang.')
    products={p['key']:p for p in catalog.get('products',[])}
    known={s['id'] for s in all_stores()}
    for key,destination in changes.items():
        if key not in products or not isinstance(destination,str) or destination not in known:raise ValueError('Kitob yoki Ozon do‘koni noto‘g‘ri.')
        previous=assigned(key,state)
        if previous==destination:continue
        # An assignment is a routing change, never an implicit transfer of a live listing.
        with scope(previous):
            import ozon,fbs
            mapping=ozon.mappings().get(key,{})
            if mapping.get('mode')=='update' or any(key==x.get('key') for h in ozon.read('publish-history.json',[]) for x in h.get('summary',[])):
                raise ValueError('Yuborilgan yoki mavjud Ozon listingiga moslangan kitobni bu yerda ko‘chirib bo‘lmaydi. Avval listingni alohida tekshiring.')
            skus={str(s['skuId']) for s in products[key].get('skuList',[])}
            if any(m['sku'] in skus for m in fbs.settings()['mappings']):
                raise ValueError('Kitobning FBS mosligi bor. Qoldiqni solishtirib, FBS mosligini olib tashlagach qayta biriktiring.')
    # A price in one currency must never silently become a price in another.
    import book_drafts
    drafts=book_drafts.read_drafts();changed_prices=False
    for key,destination in changes.items():
        previous=assigned(key,state)
        if get(previous)['currency']!=get(destination)['currency'] and drafts.get(key,{}).get('fields',{}).get('startingPrice'):
            draft=drafts[key];draft['fields']['startingPrice']='';draft['revision']=draft.get('revision',0)+1
            draft['savedAt']=datetime.now(timezone.utc).isoformat();changed_prices=True
    if changed_prices:import_catalog.save('book-drafts.json',drafts)
    state['assignments'].update(changes);state['revision']+=1
    import_catalog.save(REGISTRY,state)
    return public_state(actor,catalog)
