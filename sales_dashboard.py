"""Read-only seller dashboards. Persist aggregates, never customer/order records."""
import hashlib
import json
import threading
import time
import urllib.parse
import urllib.request
import urllib.error
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from zoneinfo import ZoneInfo
from import_catalog import DATA, config, request, save, uzum_key, ozon_total
import fbs, ozon, stores, stock_mirror, wildberries as wb
import product_costs

TZ = ZoneInfo('Asia/Tashkent')
JOBS = {}
LOCK = threading.RLock()
MARKETS = ('uzum', 'ozon', 'wb')
NOTES = {
 'uzum': 'Uzum moliya hisoboti: buyurtma sanasi bo‘yicha. Savdo — xaridorga berilgan mahsulotlar; tushum — komissiya va qaytarishlardan oldingi sotuv summasi.',
 'ozon': 'FBS va FBO: buyurtma yaratilgan sana va joriy holat bo‘yicha. Savdo — yetkazilgan mahsulotlar. Qaytarishlar qaytish sanasi bo‘yicha alohida hisoblanadi; tushumdan ayirilmaydi.',
 'wb': 'WB operativ hisoboti: buyurtma, sotuv va qaytarishlar o‘z sanasi bo‘yicha. Tushum — xaridor to‘lagan sotuv summasi, qaytarishlar va xarajatlardan oldin. Narx ma’lumoti 24 soatgacha kechikishi mumkin.'}


def now(): return datetime.now(timezone.utc)
def iso(): return now().isoformat()
def integer(value):
    if type(value) is not int or value < 0: raise ValueError('Invalid quantity')
    return value

def money(value):
    try:
        result = Decimal(str(value))
        return result if result.is_finite() and result >= 0 else None
    except InvalidOperation: return None

def day(value, naive_zone=TZ):
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        dt = datetime.fromtimestamp(value / 1000 if value > 1e11 else value, timezone.utc)
    else:
        dt = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
        if dt.tzinfo is None: dt = dt.replace(tzinfo=naive_zone)
    return dt.astimezone(TZ).date().isoformat()

def event(date, key, title, **values):
    return {'day': date, 'key': str(key), 'title': str(title or key), 'order': None,
            'ordered': 0, 'sold': 0, 'cancelled': 0, 'returned': 0, 'revenue': None, 'currency': '', **values}

def window():
    end = now(); start = datetime.combine(end.astimezone(TZ).date()-timedelta(days=89), datetime.min.time(), TZ)
    return start, end

def date_range(period='monthly', date_from=None, date_to=None, days=None):
    today = now().astimezone(TZ).date()
    earliest = today - timedelta(days=89)
    if days is not None:
        if type(days) is not int or days not in (7, 30): raise ValueError('Davr noto‘g‘ri.')
        first, last = today - timedelta(days=days-1), today
        period = 'legacy'
    elif period == 'daily': first = last = today
    elif period == 'weekly': first, last = today-timedelta(days=today.weekday()), today
    elif period == 'monthly': first, last = today.replace(day=1), today
    elif period == 'custom':
        try:
            first, last = date.fromisoformat(date_from), date.fromisoformat(date_to)
            if first.isoformat() != date_from or last.isoformat() != date_to: raise ValueError()
        except (TypeError, ValueError): raise ValueError('Boshlanish va tugash sanasini tanlang.') from None
    else: raise ValueError('Davr noto‘g‘ri.')
    if not earliest <= first <= last <= today:
        raise ValueError('Sanalar oxirgi 90 kun ichida bo‘lishi va boshlanish tugashdan oldin kelishi kerak.')
    return {'period': period, 'from': str(first), 'to': str(last), 'min': str(earliest), 'max': str(today)}


def selection(params):
    # Shared validation for GET and POST; reject bad ranges before queuing a job.
    market = params.get('market', 'uzum')
    if market not in MARKETS: raise ValueError('Marketplace noto‘g‘ri.')
    days = params.get('days')
    if isinstance(days, str):
        if days not in ('7','30'): raise ValueError('Davr noto‘g‘ri.')
        days = int(days)
    args = {'period': params.get('period', 'monthly'), 'date_from': params.get('dateFrom'),
            'date_to': params.get('dateTo'), 'days': days}
    date_range(**args)
    return market, args


def aggregate_events(events):
    """Daily product totals and hashed order membership, without raw order records."""
    groups = {}
    for row in events:
        key = (row['day'], row['key'], row['currency'], row.get('skuTitle'))
        item = groups.setdefault(key, event(row['day'], row['key'], row['title'], currency=row['currency'],
                                            orderTokens=set(), revenueMissingUnits=0, skuTitle=row.get('skuTitle')))
        for field in ('ordered','sold','cancelled','returned'): item[field] += row[field]
        if row['order'] is not None:
            item['orderTokens'].add(hashlib.sha256(str(row['order']).encode()).hexdigest())
        if row['sold']:
            if row['revenue'] is None: item['revenueMissingUnits'] += row['sold']
            else: item['revenue'] = str(Decimal(item['revenue'] or '0') + Decimal(row['revenue']))
    for item in groups.values(): item['orderTokens'] = sorted(item['orderTokens'])
    return list(groups.values())


def read_catalog(): return json.loads((DATA/'catalog.json').read_text())

def uzum_events(start, end, progress=None):
    cfg = config(); groups = defaultdict(list)
    for shop in read_catalog().get('shops', []): groups[uzum_key(cfg, shop['id'])].append(shop['id'])
    if not groups: raise ValueError('No connected shops')
    events, seen = [], set()
    started = time.monotonic()
    for group_index, (key, shops) in enumerate(groups.items(), 1):
        received = 0
        for page in range(1000):
            if time.monotonic()-started > 300: raise TimeoutError('Uzum report timed out')
            if page: time.sleep(0.55)  # Finance API permits two requests per second.
            if progress: progress(stage='orders', received=received, group=group_index, groups=len(groups), page=page+1)
            query = urllib.parse.urlencode({'shopIds': ','.join(map(str, shops)), 'group': 'false', 'size': 500, 'page': page,
                     'dateFrom': int(start.timestamp()*1000), 'dateTo': int(end.timestamp()*1000)})
            response = request(fbs.BASE+'/v1/finance/orders?'+query, {'Authorization': key})
            rows, total = response.get('orderItems'), response.get('totalElements')
            if not isinstance(rows, list) or type(total) is not int or total < 0: raise ValueError('Incomplete Uzum finance response')
            for row in rows:
                identity = (row.get('shopId'), row.get('id'))
                if None in identity or identity in seen: raise ValueError('Duplicate Uzum finance row')
                seen.add(identity)
                qty = integer(row.get('amount'))
                status = row.get('status')
                cancelled = qty if status == 'CANCELED' else integer(row.get('cancelled') or 0)
                sold = max(0, qty-cancelled) if row.get('dateIssued') and status != 'CANCELED' else 0
                returned = integer(row.get('amountReturns') or 0) if status != 'CANCELED' else 0
                price = money(row.get('sellPrice', row.get('sellerPrice')))
                events.append(event(day(row['date']), str(row['shopId'])+':'+str(row['productId']), row.get('productTitle') or row.get('skuTitle'),
                    order=str(row['shopId'])+':'+str(row['orderId']), ordered=qty, sold=sold, cancelled=cancelled, returned=returned,
                    revenue=str(price*sold) if sold and price is not None else None, currency='UZS', skuTitle=row.get('skuTitle')))
            received += len(rows)
            if progress: progress(stage='orders', received=received, total=total, group=group_index, groups=len(groups), page=page+1)
            if received == total: break
            if not rows or received > total: raise ValueError('Incomplete Uzum finance pagination')
        else: raise ValueError('Uzum finance page limit')
    return events


def ozon_postings(start, end, scheme):
    cursor, seen, events = '', set(), []
    path = '/v4/posting/fbs/list' if scheme == 'fbs' else '/v3/posting/fbo/list'
    for _ in range(1000):
        response = ozon.call(path, {'filter': {'since': start.isoformat(), 'to': end.isoformat()}, 'limit': 100, 'cursor': cursor,
                                   'sort_dir': 'asc', 'with': {'financial_data': True}})
        rows = response.get('postings')
        if not isinstance(rows, list) or type(response.get('has_next')) is not bool: raise ValueError('Incomplete Ozon order response')
        for row in rows:
            posting = row.get('posting_number')
            if not posting or posting in seen: raise ValueError('Duplicate Ozon posting')
            seen.add(posting)
            date = day(row.get('created_at') or row.get('in_process_at'))
            status = row.get('status')
            for product in row.get('products', []):
                qty = integer(product.get('quantity')); price = money(product.get('price'))
                sold = qty if status == 'delivered' else 0
                currency = product.get('currency_code') or stores.get()['currency']
                events.append(event(date, product.get('offer_id') or product['sku'], product.get('name'),
                    order=str(row.get('order_id') or row.get('order_number') or posting), ordered=qty, sold=sold,
                    cancelled=qty if status in ('cancelled','canceled') else 0,
                    revenue=str(price*sold) if sold and price is not None else None, currency=currency))
        if not response['has_next']: return events
        nxt = response.get('cursor')
        if not rows or not nxt or nxt == cursor: raise ValueError('Incomplete Ozon order pagination')
        cursor = nxt
    raise ValueError('Ozon order page limit')


def ozon_returns(start, end):
    last, seen, events = 0, set(), []
    for _ in range(1000):
        response = ozon.call('/v1/returns/list', {'filter': {'logistic_return_date': {'time_from': start.isoformat(), 'time_to': end.isoformat()}}, 'limit': 500, 'last_id': last})
        rows = response.get('returns')
        if not isinstance(rows, list) or type(response.get('has_next')) is not bool: raise ValueError('Incomplete Ozon returns response')
        for row in rows:
            identity = row.get('id')
            if not identity or identity in seen: raise ValueError('Duplicate Ozon return')
            seen.add(identity); product = row['product']
            date = day(row['logistic']['return_date'])
            events.append(event(date, product.get('offer_id') or product['sku'], product.get('name'), returned=integer(product['quantity'])))
        if not response['has_next']: return events
        if not rows or rows[-1]['id'] == last: raise ValueError('Incomplete Ozon return pagination')
        last = rows[-1]['id']
    raise ValueError('Ozon return page limit')


def wb_report(kind, start):
    cursor, seen, result = start.astimezone(ZoneInfo('Europe/Moscow')).replace(tzinfo=None).isoformat(), set(), {}
    for _ in range(100):
        path = '/api/v1/supplier/'+kind+'?'+urllib.parse.urlencode({'dateFrom':cursor, 'flag':0})
        req = urllib.request.Request('https://statistics-api.wildberries.ru'+path, headers={'Authorization':wb.token()})
        with urllib.request.build_opener(wb.NoRedirect).open(req, timeout=30) as response:
            payload = response.read(64*1024*1024+1)
            if len(payload)>64*1024*1024: raise ValueError('WB report too large')
            rows = json.loads(payload)
        if not isinstance(rows, list): raise ValueError('Invalid WB report')
        if not rows: return list(result.values())
        for row in rows:
            identity = row.get('srid') if kind == 'orders' else row.get('saleID')
            if not identity: raise ValueError('WB report identity absent')
            result[identity] = row
        nxt = rows[-1].get('lastChangeDate')
        if not nxt or nxt == cursor or nxt in seen: raise ValueError('Incomplete WB report pagination')
        seen.add(cursor); cursor = nxt
        time.sleep(60)  # This is a background worker, never the HTTP request thread.
    raise ValueError('WB report page limit')


def wb_events(rows, kind):
    events = []
    for row in rows:
        date = day(row['date'], ZoneInfo('Europe/Moscow'))
        base = dict(date=date, key=row['nmId'], title=row.get('supplierArticle') or row['nmId'])
        if kind == 'orders':
            events.append(event(**base, order=row['srid'], ordered=1, cancelled=int(bool(row.get('isCancel')))))
        else:
            sale_id = str(row['saleID'])
            if not sale_id.startswith(('S','R')): raise ValueError('Unknown WB sale type')
            sold = int(sale_id.startswith('S')); price = money(row.get('finishedPrice'))
            events.append(event(**base, sold=sold, returned=1-sold, revenue=str(price) if sold and price is not None else None, currency='RUB'))
    return events


def inventory(market):
    catalog = read_catalog()
    if market == 'uzum':
        titles = {str(s['skuId']):p['title'] for p in catalog['products'] for s in p.get('skuList', [])}
        return [{'key':sku, 'title':titles.get(sku,sku), 'quantity':row['amount']} for sku,row in stock_mirror.source().items()]
    if market == 'ozon':
        from book_drafts import defaults
        titles = {defaults(p,s['skuId'])['offerId']:p['title'] for p in catalog['products'] for s in p.get('skuList', [])}
        result, cursor, seen = [], '', set()
        for _ in range(1000):
            response=ozon.call('/v4/product/info/stocks', {'filter':{'visibility':'ALL'}, 'limit':1000, 'cursor':cursor})
            rows=response.get('items'); total=ozon_total(response)
            if not isinstance(rows,list): raise ValueError('Invalid Ozon stocks')
            for row in rows:
                key=row['offer_id']
                if key in seen: raise ValueError('Duplicate Ozon stock')
                seen.add(key)
                available=sum(max(0,integer(s['present'])-integer(s['reserved'])) for s in row['stocks'] if s['type']=='fbs')
                result.append({'key':key,'title':titles.get(key,key),'quantity':available})
            if len(result)==total: return result
            nxt=response.get('cursor')
            if len(result)>total or not rows or not nxt or nxt==cursor: raise ValueError('Incomplete Ozon stocks')
            cursor=nxt
        raise ValueError('Ozon stock page limit')
    with wb.LOCK, wb.operation():
        cards=wb.list_cards(); warehouses=wb.api('marketplace','/api/v3/warehouses')
        ids=[z['chrtID'] for c in cards for z in c.get('sizes',[]) if z.get('chrtID')]
        amounts=defaultdict(int); observed=set()
        active=[w for w in warehouses if w.get('deliveryType')==1 and not w.get('isDeleting')]
        if not active: raise ValueError('WB FBS warehouse missing')
        for warehouse in active:
            values=stock_mirror.wb_stock({'warehouse':str(warehouse['id'])},ids)
            for key,value in values.items():amounts[key]+=value['quantity'];observed.add(key)
        return [{'key':str(c['nmID']), 'title':c.get('title') or c['vendorCode'],
                 'quantity':sum(amounts[z['chrtID']] for z in c.get('sizes',[])) if c.get('sizes') and all(z.get('chrtID') in observed for z in c['sizes']) else None} for c in cards]


def summarize(events, days, end, availability):
    last=end.astimezone(TZ).date(); first=last-timedelta(days=days-1)
    daily={str(first+timedelta(days=i)):{'day':str(first+timedelta(days=i)),'ordered':0,'sold':0,'cancelled':0,'returned':0,'revenue':{},'revenueMissingUnits':0} for i in range(days)}
    counts=dict(ordered=0,sold=0,cancelled=0,returned=0); orders=set(); revenue=defaultdict(Decimal); books={}; missing=0
    for row in events:
        if row['day'] not in daily: continue
        if row['order'] is not None:orders.add(row['order'])
        orders.update(row.get('orderTokens', []))
        book=books.setdefault(row['key'],{'key':row['key'],'title':row['title'],'ordered':0,'sold':0,'cancelled':0,'returned':0})
        for key in counts:
            counts[key]+=row[key];daily[row['day']][key]+=row[key];book[key]+=row[key]
        if row['sold']:
            absent = row.get('revenueMissingUnits', row['sold'] if row['revenue'] is None else 0)
            missing += absent; daily[row['day']]['revenueMissingUnits'] += absent
            if row['revenue'] is not None:
                revenue[row['currency']] += Decimal(row['revenue'])
                dr = daily[row['day']]['revenue']
                dr[row['currency']] = str(Decimal(dr.get(row['currency'], '0')) + Decimal(row['revenue']))
    counts['orders']=len(orders)
    for key in ('orders','ordered','cancelled'):
        if not availability.get('orders'):counts[key]=None
    if not availability.get('sales'):counts['sold']=None
    if not availability.get('returns'):counts['returned']=None
    for row in list(daily.values())+list(books.values()):
        for key,source_name in [('ordered','orders'),('cancelled','orders'),('sold','sales'),('returned','returns')]:
            if not availability.get(source_name):row[key]=None
    if not availability.get('sales'):
        for row in daily.values(): row['revenue'] = None
    return {'from':str(first),'to':str(last),'metrics':counts,'revenue':{k:str(v) for k,v in revenue.items()} if availability.get('sales') else None,
            'revenueMissingUnits':missing,'daily':list(daily.values()),'books':sorted(books.values(),key=lambda r:(-(r['sold'] or 0),-(r['ordered'] or 0),r['title']))[:100]}


def fetch(market, progress=None):
    start,end=window();events=[];errors=[];available={}
    def collect(name,fn):
        try:result=fn();available[name]=True;return result
        except (OSError,ValueError,RuntimeError,KeyError,TypeError) as exc:
            available[name]=False
            code=exc.code if isinstance(exc,urllib.error.HTTPError) else next((c for c in (401,403,429,500,502,503,504) if str(exc).startswith('API HTTP '+str(c)+';')),None)
            labels={'orders':'Buyurtmalar','sales':'Sotuvlar','returns':'Qaytarishlar','stock':'Qoldiqlar','fbs':'Ozon FBS','fbo':'Ozon FBO'}
            errors.append(labels.get(name,name)+': '+('API ruxsati yoki tokenni tekshiring.' if code in (401,403) else 'API so‘rovlar chegarasi tugadi. Keyinroq qayta urinib ko‘ring.' if code == 429 else 'API javobini kutish vaqti tugadi. Qayta urinib ko‘ring.' if isinstance(exc,TimeoutError) else 'Ma’lumot to‘liq olinmadi. Keyinroq yangilang.'))
            return []
    if market=='uzum':
        events=collect('orders',lambda:uzum_events(start,end,progress));available.update(sales=available['orders'],returns=available['orders'])
    elif market=='ozon':
        events=collect('fbs',lambda:ozon_postings(start,end,'fbs'))+collect('fbo',lambda:ozon_postings(start,end,'fbo'))
        available['orders']=available['sales']=available['fbs'] and available['fbo']
        events+=collect('returns',lambda:ozon_returns(start,end))
    else:
        events=collect('orders',lambda:wb_events(wb_report('orders',start),'orders'))+collect('sales',lambda:wb_events(wb_report('sales',start),'sales'))
        available['returns']=available['sales']
    if progress: progress(stage='stock')
    stock=collect('stock',lambda:inventory(market))
    titles={r['key']:r['title'] for r in stock}
    for row in events:
        if row['key'] in titles:row['title']=titles[row['key']]
    return {'market':market,'updatedAt':iso(),'epoch':time.time(),'version':2,'coverageFrom':start.date().isoformat(), 'coverageTo':end.astimezone(TZ).date().isoformat(),
            'aggregates':aggregate_events(events),
            'stock':stock if available['stock'] else None,'availability':available,'errors':errors,'note':NOTES[market]}


def account_key(market):
    if market=='ozon':identity=stores.current()+':'+config()['OZON_CLIENT_ID']
    elif market=='wb':identity=wb.account()
    else:identity='|'.join(sorted(k+':'+v for k,v in config().items() if k.startswith('UZUM_API_KEY')))
    return market+'-'+hashlib.sha256(identity.encode()).hexdigest()[:24]

def filename(key):return 'sales-dashboard-'+key+'.json'
def cached(key):
    path=DATA/filename(key)
    return json.loads(path.read_text()) if path.exists() else {}

def refresh(market,force=False):
    if market not in MARKETS:raise ValueError('Marketplace noto‘g‘ri.')
    key=account_key(market);store=stores.current();ttl=10800 if market=='wb' else (900 if force else 3600)
    with LOCK:
        prior=cached(key);job=JOBS.get(key,{})
        # Schema upgrades can refresh immediately except when WB's API cooldown still applies.
        cache_epoch = prior.get('epoch',0) if prior.get('version') == 2 or market == 'wb' else 0
        if job.get('running') or time.time()-max(cache_epoch,job.get('attempt',0))<ttl:return
        JOBS[key]={'running':True,'attempt':time.time(),'progress':{'stage':'connecting'}}
        def progress(**values):
            with LOCK:
                if values.get('stage') != JOBS[key]['progress'].get('stage'): JOBS[key]['progress']={}
                JOBS[key]['progress'].update(values)
        def work():
            try:
                with stores.scope(store):
                    result=fetch(market,progress)
                    if account_key(market)!=key:raise RuntimeError('Account changed')
                    if not result.get('availability',{}).get('sales') and prior.get('availability',{}).get('sales'):
                        with LOCK: JOBS[key]['error']=' '.join(result.get('errors',[])) or 'Hisobot yangilanmadi. Oldingi natija saqlandi.'
                    else:
                        save(filename(key),result)
            except Exception:
                with LOCK:JOBS[key]['error']='Hisobot yangilanmadi. Oldingi natija saqlandi.'
            finally:
                with LOCK:JOBS[key]['running']=False
        threading.Thread(target=work,name='sales-'+market,daemon=True).start()

def report_data(key):
    data = cached(key)
    legacy = data.get('views', {}).get('30', {})
    if data.get('version') != 2 and legacy and all(legacy.get('metrics', {}).get(k) == 0 for k in ('orders','ordered','sold','cancelled','returned')):
        data = {**data, 'version':2, 'coverageFrom':legacy['from'], 'coverageTo':legacy['to'], 'aggregates':[]}
    return data


def book_rows(market, data):
    """Marketplace product identities, including books with no sales in the period."""
    titles = {}
    if market == 'uzum':
        try:
            for p in read_catalog().get('products', []):
                titles[str(p['shopId'])+':'+str(p['productId'])] = p['title']
        except (OSError, ValueError, KeyError): pass
    else:
        titles.update({str(r['key']):r['title'] for r in data.get('stock') or []})
    grouped = defaultdict(list)
    for row in data.get('aggregates', []):
        titles.setdefault(row['key'], row['title'])
        grouped[row['key']].append(row)
    return titles, grouped


def interval_summary(rows, first, last, data):
    availability = dict(data.get('availability', {}))
    covered = data.get('version') == 2 and data.get('coverageFrom','9999') <= str(first) and data.get('coverageTo','') >= str(last)
    if not covered: availability = {}
    return summarize(rows, (last-first).days+1, datetime.combine(last, datetime.min.time(), TZ), availability)


def weekly_book(rows, data):
    today = now().astimezone(TZ).date(); monday = today-timedelta(days=today.weekday())
    prior = monday-timedelta(days=7); prior_end = today-timedelta(days=7)
    current = interval_summary(rows,monday,today,data)
    previous = interval_summary(rows,prior,prior_end,data)
    full = interval_summary(rows,prior,monday-timedelta(days=1),data)
    a,b = current['metrics']['sold'],previous['metrics']['sold']
    delta = None if a is None or b is None else a-b
    percent = None if delta is None or b == 0 else float((Decimal(delta)*100/Decimal(b)).quantize(Decimal('0.1')))
    trend = 'unavailable' if delta is None else ('new' if b==0 and a>0 else ('up' if delta>0 else 'down' if delta<0 else 'flat'))
    return {'from':str(monday),'to':str(today),'previousFrom':str(prior),'previousTo':str(prior_end),
            'previousFullTo':str(monday-timedelta(days=1)), 'current':a, 'previous':b,
            'previousFull':full['metrics']['sold'],'delta':delta,'percent':percent,'trend':trend,
            'daily':current['daily'],'previousDaily':previous['daily']}


def books_analytics(market, data, selected, book=None):
    titles, grouped = book_rows(market, data)
    if book is not None and book not in titles: raise ValueError('Kitob topilmadi.')
    first,last = date.fromisoformat(selected['from']),date.fromisoformat(selected['to'])
    result=[]
    for key in ([book] if book is not None else titles):
        view=interval_summary(grouped[key],first,last,data)
        item={'key':key,'title':titles[key],'metrics':view['metrics'],'week':weekly_book(grouped[key],data)}
        if book is not None:
            item['view']=view
            if market == 'uzum' and view['metrics']['sold'] is not None:
                view['costEstimate'] = product_costs.estimate(grouped[key], selected['from'], selected['to'])
            return item
        # Only tiny weekly trend series in the list. Full period graphs load on demand.
        item['week']['daily']=[{'day':r['day'],'sold':r['sold']} for r in item['week']['daily']]
        item['week']['previousDaily']=[{'day':r['day'],'sold':r['sold']} for r in item['week']['previousDaily']]
        result.append(item)
    return sorted(result,key=lambda r:(-(r['week']['current'] or 0),r['title']))


def public_book(market, book, **args):
    if market not in MARKETS or not isinstance(book,str) or not book: raise ValueError('Kitob noto‘g‘ri.')
    selected=date_range(**args)
    with LOCK:
        data=report_data(account_key(market))
        return {'market':market,'selection':selected,'updatedAt':data.get('updatedAt'),
                'book':books_analytics(market,data,selected,book)}


def public_state(market,days=None,period='monthly',date_from=None,date_to=None):
    if market not in MARKETS: raise ValueError('Marketplace noto‘g‘ri.')
    selected = date_range(period, date_from, date_to, days)
    key=account_key(market)
    with LOCK:
        data=report_data(key);job=JOBS.get(key,{})
        view = None
        covered_from=max(selected['from'], data.get('coverageFrom','9999'))
        covered_to=min(selected['to'], data.get('coverageTo',''))
        partial = covered_from != selected['from'] or covered_to != selected['to']
        if data.get('version') == 2 and covered_from <= covered_to:
            end = datetime.combine(date.fromisoformat(covered_to), datetime.min.time(), TZ)
            length = (date.fromisoformat(covered_to)-date.fromisoformat(covered_from)).days+1
            view = summarize(data['aggregates'], length, end, data['availability'])
            if market == 'uzum' and view['metrics']['sold'] is not None:
                view['costEstimate'] = product_costs.estimate(data['aggregates'], covered_from, covered_to)
        return {'market':market,'selection':selected,'currency':stores.get()['currency'] if market=='ozon' else ('UZS' if market=='uzum' else 'RUB'),'running':bool(job.get('running')),'error':job.get('error'),
                'updatedAt':data.get('updatedAt'),'view':view,'partial':partial,'coverageTo':data.get('coverageTo'),
                'progress':dict(job.get('progress',{})) if job.get('running') else None,
                'elapsedSeconds':max(0,int(time.time()-job.get('attempt',time.time()))) if job.get('running') else 0,'bookAnalytics':books_analytics(market,data,selected),
                'stock':data.get('stock'),'errors':data.get('errors',[]),'note':NOTES[market],
                'refreshAfter':datetime.fromtimestamp(max(data.get('epoch',0),job.get('attempt',0))+(10800 if market=='wb' else 900),timezone.utc).isoformat()}
