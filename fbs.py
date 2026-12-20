import stores
import runtime
"""FBS dashboard and shared Uzum + Ozon stock balance. No price writes."""
import base64
import json
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone, timedelta
from import_catalog import DATA, config, request, save, uzum_key, uzum_keys
import ozon

BASE = 'https://api-seller.uzum.uz/api/seller-openapi'
STATUSES = ('CREATED','PACKING','PENDING_DELIVERY','DELIVERING','DELIVERED','ACCEPTED_AT_DP',
            'DELIVERED_TO_CUSTOMER_DELIVERY_POINT','COMPLETED','CANCELED','PENDING_CANCELLATION','RETURNED')

def now(): return datetime.now(timezone.utc).isoformat()
def read(name, default):
    path = stores.path(DATA,name)
    return json.loads(path.read_text()) if path.exists() else default

SKU_KEYS = {}  # skuId -> the store key that returned it, used for stock writes

def uzum(path, key=None):
    r = request(BASE + path, {'Authorization':key or config()['UZUM_API_KEY']})
    if r.get('errors') or r.get('error') not in (None, '', 'null') or r.get('payload') is None:
        raise RuntimeError('Uzum FBS javobi xato. Oldingi ma’lumotlar saqlandi.')
    return r['payload']

def stock_source():
    merged={};owners={}
    for key in uzum_keys(config()):
        for s in key_stocks(key):
            if s['skuId'] not in merged:merged[s['skuId']]=s;owners[s['skuId']]=key
    SKU_KEYS.clear();SKU_KEYS.update(owners)
    return list(merged.values())

def key_stocks(key):
    items=[];cursor=0
    for _ in range(1000):
        r=uzum('/v3/fbs/sku/stocks?'+urllib.parse.urlencode({'size':100,'skuIdFrom':cursor}),key)
        batch=r.get('skuAmountList')
        if not isinstance(batch,list):raise RuntimeError('Uzum qoldiq javobi noto‘g‘ri.')
        ids=[s.get('skuId') for s in batch]
        if any(type(i) is not int or i<=cursor for i in ids) or len(set(ids))!=len(ids):
            raise RuntimeError('Uzum SKU sahifalari takrorlandi.')
        items.extend(batch)
        if len(batch)<100:return items
        cursor=max(ids)
    raise RuntimeError('Uzum qoldiq sahifalari chegarasi.')

def warehouses():
    items=[];cursor=''
    for _ in range(100):
        r=ozon.call('/v2/warehouse/list',{'limit':100,'cursor':cursor})
        if not isinstance(r.get('warehouses'),list):raise RuntimeError('Ozon omborlari olinmadi.')
        items.extend(r['warehouses'])
        if not r.get('has_next'):return [{'id':str(w['warehouse_id']),'name':w['name'],'type':w.get('warehouse_type'),'status':w.get('status')} for w in items]
        nxt=r.get('cursor')
        if not nxt or nxt==cursor:raise RuntimeError('Ozon ombor sahifasi takrorlandi.')
        cursor=nxt
    raise RuntimeError('Ozon ombor sahifalari chegarasi.')

def with_empty_rows(items,listings):
    """Ozon returns no row until a quantity was first set at a warehouse; such a listing has 0 there."""
    have={(str(i['warehouse_id']),i['offer_id']) for i in items}
    try:active=[w for w in warehouses() if w.get('status')!='disabled']
    except (RuntimeError,OSError,ValueError):return items
    for w in active:
        for l in listings:
            if l.get('sku') and l.get('offer_id') and (str(w['id']),l['offer_id']) not in have:
                items.append({'free_stock':0,'offer_id':l['offer_id'],'product_id':l.get('product_id'),'present':0,'reserved':0,
                              'sku':l['sku'],'warehouse_id':int(w['id']),'warehouse_name':w['name']})
    return items

def ozon_stocks():
    items=[];cursor=''
    listings=ozon.listings()
    skus=[i['sku'] for i in listings if i.get('sku')]
    if not skus:return []
    if len(skus)>1000:raise RuntimeError('Ozon katalogida 1000 dan ortiq SKU. Qoldiq so‘rovini guruhlash kerak.')
    for _ in range(1000):
        r=ozon.call('/v2/product/info/stocks-by-warehouse/fbs',{'sku':skus,'limit':1000,'cursor':cursor})
        if not isinstance(r.get('products'),list):raise RuntimeError('Ozon qoldiqlari olinmadi.')
        items.extend(r['products'])
        if not r.get('has_next'):return with_empty_rows(items,listings)
        nxt=r.get('cursor')
        if not nxt or nxt==cursor:raise RuntimeError('Ozon qoldiq sahifasi takrorlandi.')
        cursor=nxt
    raise RuntimeError('Ozon qoldiq sahifalari chegarasi.')

def ozon_orders(since=None):
    end=datetime.now(timezone.utc);start=since or (end-timedelta(days=30)).isoformat()
    result=[];cursor=''
    for _ in range(1000):
        r=ozon.call('/v4/posting/fbs/list',{'dir':'ASC','filter':{'since':start,'to':end.isoformat()},'limit':100,'cursor':cursor})
        batch=r.get('postings')
        if not isinstance(batch,list):raise RuntimeError('Ozon buyurtmalari olinmadi.')
        result.extend(batch)
        if not r.get('has_next'):return result
        nxt=r.get('cursor')
        if not nxt or nxt==cursor:raise RuntimeError('Ozon buyurtma sahifasi takrorlandi.')
        cursor=nxt
    raise RuntimeError('Ozon buyurtma sahifalari chegarasi.')

def uzum_orders(shop,start=None):
    end=int(time.time());start=start or end-30*86400;result=[]
    for status in STATUSES:
        for page in range(1000):
            r=uzum('/v2/fbs/orders?'+urllib.parse.urlencode({'shopIds':shop,'scheme':'FBS','status':status,'dateFrom':start,'dateTo':end,'page':page,'size':50}),uzum_key(config(),shop))
            batch=r.get('orders')
            if not isinstance(batch,list):raise RuntimeError('Uzum buyurtmalari olinmadi.')
            result.extend(batch)
            if len(batch)<50:break
        else:raise RuntimeError('Uzum buyurtma sahifalari chegarasi.')
    return list({str(o['id']):o for o in result}.values())

def settings():return read('fbs-settings.json',{'revision':0,'enabled':False,'mappings':[]})
def ledger():return read('fbs-ledger.json',{'pairs':{},'events':[]})

def refresh(catalog):
    previous=read('fbs-dashboard.json',{});state={'updatedAt':now(),'errors':[], 'source':previous.get('source',[]),
        'warehouses':previous.get('warehouses',[]),'stocks':previous.get('stocks',[]),'orders':previous.get('orders',[]),'fresh':{}}
    for key,fn in [('source',stock_source),('warehouses',warehouses),('stocks',ozon_stocks)]:
        try:state[key]=fn();state['fresh'][key]=True
        except (RuntimeError,OSError,ValueError):state['errors'].append(key+': API ma’lumotlari yangilanmadi.');state['fresh'][key]=False
    orders=[]
    try:
        for o in ozon_orders():orders.append(ozon_order_row(o))
    except (RuntimeError,OSError,ValueError):
        state['errors'].append('Ozon buyurtmalari yangilanmadi.');orders.extend(o for o in previous.get('orders',[]) if o['market']=='ozon')
    for shop in catalog.get('shops',[]):
        try:
            for o in uzum_orders(shop['id']):orders.append(uzum_order_row(o,shop['id']))
        except (RuntimeError,OSError,ValueError):
            state['errors'].append(shop['name']+': FBS buyurtmalari yangilanmadi.');orders.extend(o for o in previous.get('orders',[]) if o.get('shopId')==shop['id'])
    orders.sort(key=lambda o:o.get('createdAt') or '', reverse=True)
    state['orders']=orders;save('fbs-dashboard.json',state)
    return dashboard(catalog)

def ozon_order_row(o):
    return {'market':'ozon','id':o['posting_number'],'status':o['status'],'createdAt':o.get('in_process_at') or o.get('created_at'),
        'deadline':o.get('shipment_date'),'warehouse':str((o.get('delivery_method') or {}).get('warehouse_id') or ''),
        'items':[{'title':p.get('name',''),'sku':str(p.get('sku','')),'offerId':p.get('offer_id',''),'quantity':p.get('quantity',0)} for p in o.get('products',[])]}

def uzum_order_row(o,shop):
    return {'market':'uzum','id':str(o['id']),'shopId':shop,'status':o['status'],'createdAt':o.get('dateCreated'),
        'deadline':o.get('deliverUntil'),'items':[{'title':p.get('productTitle') or p.get('title') or p.get('skuTitle',''),'sku':str(p.get('skuId','')),'quantity':p.get('amount',p.get('quantity',1))} for p in o.get('orderItems',[])]}

def dashboard(catalog):
    s=read('fbs-dashboard.json',{'orders':[],'source':[],'stocks':[],'warehouses':[],'errors':[]})
    import stock_mirror
    s['mirror']=stock_mirror.public_state()
    import linko
    s['linko']=linko.public_state()
    s['settings']=settings();s['history']=read('fbs-history.json',[])[-30:]
    led=ledger();s['balances']={k:v['balance'] for k,v in led['pairs'].items()};s['ledgerEvents']=led['events'][-50:]
    s['catalogSkus']=[{'sku':str(k['skuId']),'title':p['title'],'shop':p['shopName']} for p in catalog['products'] for k in p['skuList']]
    s['unavailableShops']=[p['name'] for p in catalog.get('unavailableShops',[])]
    return s

def event(led,sku,kind,qty,ref=''):
    led['events'].append({'at':now(),'sku':sku,'kind':kind,'qty':qty,'ref':ref,'balance':led['pairs'][sku]['balance']})
    del led['events'][:-500]

def configure(body,catalog):
    import stock_mirror, linko
    if body.get('enabled') and linko.state().get('enabled'):
        raise ValueError('Linko ombor sinxronlash yoqilgan. Ikkinchi yozuvchini yoqib bo‘lmaydi.')
    if body.get('enabled') and stock_mirror.state().get('enabled'):
        raise ValueError('Uzum → Ozon va WB sinxronlash yoqilgan. Ikkinchi qoldiq yozuvchisini yoqib bo‘lmaydi.')
    if body.get('enabled') and not runtime.stock_verified():
        raise ValueError('Jonli FBS tekshiruvi tasdiqlanmagan. Texnik mas’ulga murojaat qiling.')
    stores.assert_skus([m.get('sku') for m in body.get('mappings',[])],catalog)
    old=settings();snap=read('fbs-dashboard.json',{})
    if type(body.get('revision')) is not int or body['revision']!=old['revision']:raise RuntimeError('FBS sozlamalari o‘zgargan. Yangilang.')
    if type(body.get('enabled')) is not bool or not isinstance(body.get('mappings'),list):raise ValueError('FBS sozlamalari noto‘g‘ri.')
    if len(body['mappings'])>100:raise ValueError('Ko‘pi bilan 100 ta SKU moslang.')
    valid={str(s['skuId']) for p in catalog['products'] for s in p['skuList']};source={str(s['skuId']) for s in snap.get('source',[])}
    targets={(str(s['warehouse_id']),str(s['offer_id'])) for s in snap.get('stocks',[])};used=set();rows=[]
    for m in body['mappings']:
        sku=m.get('sku');target=(m.get('warehouse'),m.get('offerId'))
        if sku not in valid or sku not in source or target not in targets or target in used or any(x['sku']==sku for x in rows):raise ValueError('Uzum SKU va Ozon omboridagi mahsulotni bir martadan moslang.')
        balance=m.get('balance')
        if type(balance) is not int or not 0<=balance<=100000:raise ValueError('Har bir moslik uchun umumiy qoldiqni 0 yoki undan katta butun son bilan kiriting.')
        used.add(target);rows.append({'sku':sku,'warehouse':target[0],'offerId':target[1],'balance':balance})
    if body['enabled'] and not rows:raise ValueError('Avval kamida bitta SKU mosligini saqlang.')
    led=ledger();keep={}
    for r in rows:
        pair=led['pairs'].get(r['sku'])
        if pair is None or pair.get('offerId')!=r['offerId'] or pair.get('warehouse')!=r['warehouse']:
            # New pair: only orders created from now on change the shared balance.
            keep[r['sku']]={'balance':r['balance'],'offerId':r['offerId'],'warehouse':r['warehouse'],'startedAt':now(),'counted':{},'lastUzum':None}
            led['pairs'][r['sku']]=keep[r['sku']];event(led,r['sku'],'start',r['balance'])
        else:
            keep[r['sku']]=pair
            if pair['balance']!=r['balance']:
                diff=r['balance']-pair['balance'];pair['balance']=r['balance'];event(led,r['sku'],'operator',diff)
    led['pairs']=keep;save('fbs-ledger.json',led)
    value={'revision':old['revision']+1,'enabled':body['enabled'],'mappings':[{k:r[k] for k in ('sku','warehouse','offerId')} for r in rows]}
    save('fbs-settings.json',value);return dashboard(catalog)

def write_stocks(items):
    c=config()
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self,*a,**k):return None
    req=urllib.request.Request('https://api-seller.ozon.ru/v2/products/stocks',data=json.dumps({'stocks':items}).encode(),
        headers={'Client-Id':c['OZON_CLIENT_ID'],'Api-Key':c['OZON_API_KEY'],'Content-Type':'application/json'})
    with urllib.request.build_opener(NoRedirect).open(req,timeout=30) as r:return json.load(r)

def write_uzum_stocks(items):
    c=config();groups={}
    for i in items:groups.setdefault(SKU_KEYS.get(i['skuId']) or c['UZUM_API_KEY'],[]).append(i)
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self,*a,**k):return None
    result={'payload':{'skuAmountList':[]},'errors':[]}
    for key,batch in groups.items():
        req=urllib.request.Request(BASE+'/v2/fbs/sku/stocks',data=json.dumps({'skuAmountList':batch}).encode(),
            headers={'Authorization':key,'Content-Type':'application/json'})
        with urllib.request.build_opener(NoRedirect).open(req,timeout=30) as r:part=json.load(r)
        result['errors'].extend(part.get('errors') or [])
        rows=(part.get('payload') or {}).get('skuAmountList')
        if not isinstance(rows,list):result['payload']['skuAmountList']=None;break
        result['payload']['skuAmountList'].extend(rows)
    return result

def mapped_shops(skus):
    cat=read('catalog.json',{'products':[]})
    return sorted({p['shopId'] for p in cat['products'] for s in p.get('skuList',[]) if str(s.get('skuId')) in skus})

def epoch(value):
    if isinstance(value,(int,float)):return int(value/1000 if value>1e11 else value)
    if isinstance(value,str) and value.isdigit():return epoch(int(value))
    try:return int(datetime.fromisoformat(value.replace('Z','+00:00')).timestamp())
    except (AttributeError,ValueError):return None

UZUM_CANCELLED=('CANCELED',)
OZON_CANCELLED=('cancelled','canceled')

def sync():
    """Shared FBS balance: every new order on either marketplace lowers it; the result is written to both."""
    import stock_mirror
    if stock_mirror.state().get('enabled'):return {'status':'disabled','message':'Uzum → Ozon va WB har 2 soatda yangilanadi.'}
    cfg=settings()
    if not cfg['enabled']:return {'status':'disabled'}
    if not runtime.stock_verified():
        return {'status':'disabled','message':'Jonli FBS tekshiruvi tasdiqlanmagan; qoldiq yozilmadi.'}
    log=read('fbs-history.json',[]);attempt={'at':now(),'status':'checking','items':[],'uzum':[],'events':[]}
    led=ledger()
    try:
        stores.assert_skus([m['sku'] for m in cfg['mappings']],read('catalog.json',{'products':[]}))
        if log and log[-1].get('status')=='sending':raise ValueError('Oldingi yuborish natijasi noma’lum. Qoldiqlarni tekshirib qayta yoqing.')
        pairs=led['pairs']
        if any(m['sku'] not in pairs for m in cfg['mappings']):raise ValueError('Umumiy qoldiq kiritilmagan moslik bor. FBS sozlamalarini saqlang.')
        source={str(s['skuId']):s for s in stock_source()}
        stocks={(str(s['warehouse_id']),s['offer_id']):s for s in ozon_stocks()}
        since=min(pairs[m['sku']]['startedAt'] for m in cfg['mappings'])
        ozon_list=[ozon_order_row(o) for o in ozon_orders(since)]
        start=max(epoch(since),int(time.time())-30*86400)
        uzum_list=[uzum_order_row(o,shop) for shop in mapped_shops({m['sku'] for m in cfg['mappings']}) for o in uzum_orders(shop,start)]
        uzum_writes=[];ozon_writes=[];oversold=[]
        for m in cfg['mappings']:
            pair=pairs[m['sku']];s=source.get(m['sku']);t=stocks.get((m['warehouse'],m['offerId']))
            if s is None or t is None or type(s.get('amount')) is not int or s['amount']<0 or type(t.get('present')) is not int or type(t.get('reserved')) is not int:
                raise ValueError('SKU qoldig‘i yo‘q yoki noto‘g‘ri. Sinxronlash to‘xtatildi.')
            new_uzum=cancel_uzum=0
            for o in uzum_list+ozon_list:
                if o['market']=='ozon' and o.get('warehouse') and o['warehouse']!=m['warehouse']:continue
                created=epoch(o.get('createdAt'))
                if created is not None and created<epoch(pair['startedAt']):continue
                qty=sum(int(i.get('quantity') or 0) for i in o['items'] if (i['sku']==m['sku'] if o['market']=='uzum' else i.get('offerId')==m['offerId']))
                if qty<=0:continue
                key=o['market']+':'+o['id'];cancelled=o['status'] in (UZUM_CANCELLED if o['market']=='uzum' else OZON_CANCELLED)
                if not cancelled and key not in pair['counted']:
                    pair['counted'][key]=qty;pair['balance']-=qty;event(led,m['sku'],o['market']+'_order',-qty,o['id'])
                    if o['market']=='uzum':new_uzum+=qty
                elif cancelled and pair['counted'].get(key,0)>0:
                    back=pair['counted'][key];pair['counted'][key]=0;pair['balance']+=back;event(led,m['sku'],o['market']+'_cancel',back,o['id'])
                    if o['market']=='uzum':cancel_uzum+=back
            last=pair.get('lastUzum')
            if last is not None and s['amount']!=last:
                # Uzum may or may not adjust its own count for its orders; both are consistent.
                if s['amount'] in {last-new_uzum,last+cancel_uzum,last-new_uzum+cancel_uzum}:pass
                elif new_uzum or cancel_uzum:raise ValueError('Uzum qoldig‘i buyurtmalar bilan bir vaqtda qo‘lda o‘zgargan. Umumiy qoldiqni tekshirib saqlang.')
                else:
                    diff=s['amount']-last;pair['balance']+=diff;event(led,m['sku'],'uzum_manual',diff)
            if pair['balance']<0:oversold.append(m['sku'])
            target=max(pair['balance'],0)
            if target>0 and not s.get('fbsLinked'):raise ValueError('Uzum SKU FBS bilan bog‘lanmagan.')
            # First run only confirms the count on Uzum when the SKU is on FBS; a 0 on a non-FBS SKU needs no write.
            if s['amount']!=target or (last is None and s.get('fbsLinked')):
                if not s.get('barcode'):raise ValueError('Uzum SKU shtrix-kodi yo‘q.')
                uzum_writes.append({'skuId':int(m['sku']),'barcode':str(s['barcode']),'amount':target,'fbsLinked':bool(s.get('fbsLinked')),'dbsLinked':bool(s.get('dbsLinked'))})
            # Ozon expects units on hand: reserved units still count until shipped.
            present=target+t['reserved']
            if t['present']!=present:ozon_writes.append({'offer_id':m['offerId'],'warehouse_id':int(m['warehouse']),'stock':present})
            pair['_target']=target
        attempt['uzum']=uzum_writes;attempt['items']=ozon_writes;attempt['events']=led['events'][-20:]
        # Observed orders are facts: keep them even if a later write fails.
        clean={k:{x:y for x,y in v.items() if x!='_target'} for k,v in pairs.items()};save('fbs-ledger.json',{**led,'pairs':clean})
        if not uzum_writes and not ozon_writes:attempt['status']='unchanged'
        else:
            attempt['status']='sending';log.append(attempt);save('fbs-history.json',log[-200:])
            for k in pairs:clean[k]['lastUzum']=None
            save('fbs-ledger.json',{**led,'pairs':clean})
            if uzum_writes:
                r=write_uzum_stocks(uzum_writes)
                rows=(r.get('payload') or {}).get('skuAmountList')
                expected={str(i['skuId']) for i in uzum_writes}
                if (r.get('errors') or not isinstance(rows,list) or len(rows)!=len(expected)
                        or any(not isinstance(x,dict) or x.get('errors') for x in rows)
                        or {str(x.get('skuId')) for x in rows}!=expected
                        or any(type(x.get('amount')) is not int or x['amount']!=i['amount']
                               for i in uzum_writes for x in rows if str(x.get('skuId'))==str(i['skuId']))):
                    raise ValueError('Uzum qoldiq yozuvini tasdiqlamadi. Tekshirib qayta yoqing.')
            if ozon_writes:
                results=write_stocks(ozon_writes).get('result')
                if (not isinstance(results,list) or len(results)!=len(ozon_writes)
                        or any(not isinstance(r,dict) or r.get('updated') is not True or r.get('errors') for r in results)
                        or {r.get('offer_id') for r in results}!={i['offer_id'] for i in ozon_writes}
                        or any(str(r.get('warehouse_id',i['warehouse_id']))!=str(i['warehouse_id'])
                               for i in ozon_writes for r in results if r.get('offer_id')==i['offer_id'])):
                    raise ValueError('Ozon qoldiq yozuvlarining barchasini tasdiqlamadi. Tekshirib qayta yoqing.')
            attempt['status']='sent'
        for k,v in pairs.items():clean[k]['lastUzum']=v['_target']
        save('fbs-ledger.json',{**led,'pairs':clean})
        if oversold:
            attempt['message']='Ortiqcha sotuv: umumiy qoldiq manfiy. Ikkala marketplace’da 0 qo‘yildi; qoldiqni tekshirib qayta yoqing.'
            cfg['enabled']=False;cfg['revision']+=1;save('fbs-settings.json',cfg)
    except Exception:
        # No raw exception text: credentials or API bodies must never reach the UI.
        import sys
        exc=sys.exc_info()[1];attempt['status']='paused';attempt['message']=str(exc) if isinstance(exc,ValueError) else 'API so‘rovi bajarilmadi yoki natijasi noma’lum. Qoldiqlarni tekshirib qayta yoqing.'
        cfg['enabled']=False;cfg['revision']+=1;save('fbs-settings.json',cfg)
    if not log or log[-1] is not attempt:log.append(attempt)
    save('fbs-history.json',log[-200:]);return attempt

def label(body):
    market=body.get('market');oid=str(body.get('id',''))
    if not any(o['market']==market and o['id']==oid for o in read('fbs-dashboard.json',{}).get('orders',[])):
        raise ValueError('Buyurtmani avval FBS sahifasida yangilang.')
    if market=='uzum':
        shop=next((o.get('shopId') for o in read('fbs-dashboard.json',{}).get('orders',[]) if o['market']=='uzum' and o['id']==oid),None)
        r=uzum('/v1/fbs/order/'+urllib.parse.quote(oid,safe='')+'/labels/print?size=LARGE',uzum_key(config(),shop))
        documents=r.get('document')
        if isinstance(documents,str):documents=[documents]
        if not isinstance(documents,list) or not documents:raise ValueError('Uzum yorlig‘i tayyor emas.')
        for d in documents:
            if not isinstance(d,str) or not base64.b64decode(d,validate=True).startswith(b'%PDF'):raise ValueError('Yorliq PDF shaklida emas.')
        return {'documents':documents}
    if market!='ozon':raise ValueError('Marketplace noto‘g‘ri.')
    tasks=read('fbs-label-tasks.json',{});task=tasks.get(oid)
    if not task:
        r=ozon.call('/v3/posting/fbs/package-label/create',{'posting_number':[oid]})
        result=r.get('result',r)
        task=([result['task_id']] if result.get('task_id') else
              [t['task_id'] for t in result.get('tasks',[]) if t.get('task_id')])
        if not task:raise ValueError('Ozon yorliq vazifasi olinmadi.')
        tasks[oid]=task;save('fbs-label-tasks.json',tasks)
    if not isinstance(task,list):task=[task]
    urls=[]
    for task_id in task:
        r=ozon.call('/v2/posting/fbs/package-label/get',{'task_id':task_id});result=r.get('result',r)
        if result.get('status')=='error' or result.get('unprinted_postings'):
            tasks.pop(oid,None);save('fbs-label-tasks.json',tasks);raise ValueError('Ozon yorliqni to‘liq tayyorlamadi. Buyurtma holatini tekshiring.')
        url=result.get('file_url')
        if not url:return {'pending':True}
        parsed=urllib.parse.urlsplit(url)
        if parsed.scheme!='https' or not parsed.hostname or parsed.username or parsed.password:raise ValueError('Yorliq havolasi noto‘g‘ri.')
        urls.append(url)
    return {'urls':urls}
