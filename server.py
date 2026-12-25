"""Marketplace application routes; production transport is in production.py."""
import json
import hashlib
import threading
import runtime
import stores
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit, parse_qs
from import_catalog import ROOT, DATA, save
from book_drafts import book_state, update_draft
import linko, product_costs
import ozon, pricing_settings, publishing, fbs, auth, sync_rules, bulk, wildberries, marketplace_presence, stock_mirror, sales_dashboard
from book_drafts import MAX_BATCH

LOCK = threading.Lock()
PORT = int(__import__('os').environ.get('PORT', '8765'))


def raw_catalog():
    """The saved Uzum snapshot; empty until the first successful import creates it."""
    path = DATA / 'catalog.json'
    return json.loads(path.read_text()) if path.exists() else {'products': [], 'shops': []}


def catalog():
    value = raw_catalog()
    # Explicit projection: only expose catalog fields needed by the viewer.
    value['products'] = [
        {k: p.get(k) for k in ('key', 'productId', 'shopId', 'shopName', 'title', 'category',
                               'image', 'previewImg', 'status', 'quantityFbs', 'quantityActive')}
        | {'skuList': [{k: s.get(k) for k in ('skuId', 'skuTitle', 'article', 'barcode', 'price',
                                             'quantityFbs', 'quantityActive', 'skuDimension', 'ikpu')}
                       for s in p.get('skuList', [])]}
        for p in value['products']]
    stock_mirror.project(value['products'])
    product_costs.project(value['products'])
    value['stockCheckedAt'] = stock_mirror.state().get('sourceAt')
    value['sourceTotalProducts']=len(value['products'])
    registry=stores.registry()
    value['products']=[p for p in value['products'] if stores.assigned(p['key'],registry)==stores.current()]
    from catalog_status import annotate
    annotate(value['products'])
    with wildberries.LOCK: wildberries.annotate(value['products'])
    value['totalProducts']=len(value['products'])
    value['totalSkus']=sum(len(p['skuList']) for p in value['products'])
    counts={}
    for p in value['products']:counts[p['shopId']]=counts.get(p['shopId'],0)+1
    value['shops']=[dict(s,count=counts.get(s['id'],0)) for s in value.get('shops',[])]
    connection=ozon.read('ozon-connection.json',{}).get('result')
    value['ozon']={'ok':True,'total':connection.get('total')} if connection else {}
    value['ozonStore']={'id':stores.current(),'name':stores.get()['name']}
    selection = stores.path(DATA,'selection.json')
    value['selection'] = json.loads(selection.read_text()) if selection.exists() else {'keys': []}
    valid={p['key'] for p in value['products']}
    value['selection']['keys']=[k for k in value['selection']['keys'] if k in valid]
    return value


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def allowed(self):
        origin = runtime.public_origin()
        hosts = tuple(urlsplit(o).netloc for o in runtime.public_origins()) if origin else (f'127.0.0.1:{PORT}', f'localhost:{PORT}')
        return self.headers.get('Host') in hosts

    def reply(self, code, body, content_type='application/json; charset=utf-8', headers=None):
        if not isinstance(body, bytes):
            body = json.dumps(body, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(body)))
        # Only content-versioned, public UI assets may be cached. Login HTML,
        # authenticated pages and all API responses always remain no-store.
        asset_path=urlsplit(self.path).path
        cacheable=asset_path in ('/platform.js','/platform.css',
            '/brand/modern-era-regular.ttf','/brand/modern-era-medium.ttf','/brand/modern-era-bold.ttf')
        version=parse_qs(urlsplit(self.path).query).get('v',[''])[0]
        immutable=code==200 and cacheable and version==hashlib.sha256(body).hexdigest()[:12]
        self.send_header('Cache-Control', 'public, max-age=31536000, immutable' if immutable else 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.send_header('Content-Security-Policy', "default-src 'self'; img-src 'self' https:; style-src 'self'; script-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
        for name,value in (headers or {}).items(): self.send_header(name,value)
        self.end_headers()
        self.wfile.write(body)

    def dispatch_store(self,method):
        selected=self.headers.get('X-Ozon-Store') or parse_qs(urlsplit(self.path).query).get('store',['default'])[0]
        try:
            with stores.scope(selected):return method()
        except ValueError as exc:return self.reply(400,{'error':str(exc)})

    def do_GET(self):
        return self.dispatch_store(self.handle_GET)

    def do_POST(self):
        return self.dispatch_store(self.handle_POST)

    def handle_GET(self):
        if not self.allowed():
            return self.reply(403, {'error': 'Forbidden host'})
        path = urlsplit(self.path).path
        if path == '/api/auth/state':
            with auth.LOCK:
                return self.reply(200, {'user':auth.current(self.headers.get('Cookie')), 'setup':not auth.store()['users']})
        public_routes={'/login':('auth.html','text/html; charset=utf-8'),
            '/platform.js':('platform.js','text/javascript; charset=utf-8'), '/platform.css':('platform.css','text/css; charset=utf-8'), '/auth.js':('auth.js','text/javascript; charset=utf-8'),'/auth.css':('auth.css','text/css; charset=utf-8'),'/style.css':('style.css','text/css; charset=utf-8')}
        for asset,mime in [('falaq-logo.png','image/png'),('modern-era-regular.ttf','font/ttf'),('modern-era-medium.ttf','font/ttf'),('modern-era-bold.ttf','font/ttf')]:
            public_routes['/brand/'+asset]=('brand/'+asset,mime)
        if path in public_routes:
            name,mime=public_routes[path]
            return self.reply(200,(ROOT/'public'/name).read_bytes(),mime)
        actor=auth.current(self.headers.get('Cookie'))
        if not actor:
            if path.startswith('/api/'):return self.reply(401,{'error':'Avval tizimga kiring.'})
            return self.reply(303,b'',headers={'Location':'/login'})
        if path == '/api/stores':
            with LOCK:
                raw=raw_catalog()
                return self.reply(200,stores.public_state(actor,raw))
        if path == '/stores' and actor['role']!='admin':return self.reply(403,{'error':'Faqat administrator uchun.'})
        if path == '/api/auth/users':
            try:return self.reply(200,{'users':auth.users(actor)})
            except PermissionError as exc:return self.reply(403,{'error':str(exc)})
        if path == '/users' and actor['role']!='admin':return self.reply(403,{'error':'Faqat administrator uchun.'})
        if path == '/api/wb':
            try:
                with wildberries.LOCK: return self.reply(200, wildberries.public_state())
            except (OSError, ValueError, RuntimeError): return self.reply(503, {'error':'WB ma’lumotlarini yuklab bo‘lmadi.'})
        if path in ('/api/sales','/api/sales/book'):
            try:
                query={key:values[0] for key,values in parse_qs(urlsplit(self.path).query).items()}
                market,args=sales_dashboard.selection(query)
                if path == '/api/sales/book':
                    return self.reply(200,sales_dashboard.public_book(market,query.get('book'),**args))
                sales_dashboard.refresh(market)
                return self.reply(200,sales_dashboard.public_state(market,**args))
            except (ValueError,RuntimeError,OSError):return self.reply(400,{'error':'Hisobot sozlamalari yoki ulanishini tekshiring.'})
        routes = {'/linko':('linko.html','text/html; charset=utf-8'), '/linko.js':('linko.js','text/javascript; charset=utf-8'), '/presence.js':('presence.js','text/javascript; charset=utf-8'), '/wildberries':('wildberries.html','text/html; charset=utf-8'),
                  '/wb-guide':('wb-guide.html','text/html; charset=utf-8'),
                  '/wildberries.js':('wildberries.js','text/javascript; charset=utf-8'),
                  '/wildberries.css':('wildberries.css','text/css; charset=utf-8'),
                  '/stores':('stores.html','text/html; charset=utf-8'),
                  '/stores.js':('stores.js','text/javascript; charset=utf-8'),
                  '/stores.css':('stores.css','text/css; charset=utf-8'),
                  '/store-context.js':('store-context.js','text/javascript; charset=utf-8'),
                  '/users': ('users.html','text/html; charset=utf-8'),
                  '/account.js': ('account.js','text/javascript; charset=utf-8'),
                  '/fbs': ('fbs.html', 'text/html; charset=utf-8'),
                  '/fbs.js': ('fbs.js', 'text/javascript; charset=utf-8'),
                  '/sync': ('sync.html', 'text/html; charset=utf-8'),
                  '/sync.js': ('sync.js', 'text/javascript; charset=utf-8'),
                  '/': ('index.html', 'text/html; charset=utf-8'),
                  '/settings': ('settings.html', 'text/html; charset=utf-8'),
                  '/matching': ('matching.html', 'text/html; charset=utf-8'),
                  '/workflow.js': ('workflow.js', 'text/javascript; charset=utf-8'),
                  '/workflow.css': ('workflow.css', 'text/css; charset=utf-8'),
                  '/publish.js': ('publish.js', 'text/javascript; charset=utf-8'),
                  '/books': ('books.html', 'text/html; charset=utf-8'),
                  '/preview': ('preview.html', 'text/html; charset=utf-8'),
                  '/books.js': ('books.js', 'text/javascript; charset=utf-8'),
                  '/books.css': ('books.css', 'text/css; charset=utf-8'),
                  '/app.js': ('app.js', 'text/javascript; charset=utf-8'),
                  '/style.css': ('style.css', 'text/css; charset=utf-8')}
        routes.update({f'/sales/{market}':('sales.html','text/html; charset=utf-8') for market in sales_dashboard.MARKETS})
        routes.update({'/platform.css':('platform.css','text/css; charset=utf-8'),'/platform.js':('platform.js','text/javascript; charset=utf-8'),'/sales-data.js':('sales-data.js','text/javascript; charset=utf-8'), '/sales.js':('sales.js','text/javascript; charset=utf-8'),'/sales.css':('sales.css','text/css; charset=utf-8')})
        if path == '/api/linko':
            with LOCK: return self.reply(200,linko.public_state())
        if path in ('/api/pricing','/api/matching','/api/history','/api/fbs','/api/sync'):
            try:
                with LOCK:
                    if path == '/api/fbs': result = fbs.dashboard(catalog())
                    elif path == '/api/sync': result = sync_rules.overview()
                    elif path == '/api/pricing': result = pricing_settings.load()
                    elif path == '/api/history': result = publishing.history()
                    else:
                        category = parse_qs(urlsplit(self.path).query).get('category', [''])[0]
                        result = {'categories': ozon.categories(), 'mappings': ozon.mappings(),
                                  'attributes': ozon.schema(category) if category else [],
                                  'listings': ozon.read('ozon-connection.json', {}).get('result', {}).get('items', [])}
                return self.reply(200, result)
            except (OSError, ValueError, RuntimeError):
                return self.reply(502, {'error': 'Ozon ma’lumotini yuklab bo‘lmadi. Ulanishni tekshirib qayta urinib ko‘ring.'})
        if path == '/api/books/export.csv':
            try:
                with LOCK:
                    data = bulk.export_csv(catalog())
                return self.reply(200, data, 'text/csv; charset=utf-8', {'Content-Disposition': 'attachment; filename="kitoblar-ozon.csv"'})
            except (OSError, ValueError, RuntimeError):
                return self.reply(503, {'error': 'CSV tayyorlab bo‘lmadi. Katalogni tekshiring.'})
        if path == '/api/books':
            try:
                with LOCK:
                    return self.reply(200, book_state(catalog()))
            except (OSError, ValueError, RuntimeError):
                return self.reply(503, {'error': 'Kitoblarni yuklab bo‘lmadi. Katalogni tekshiring.'})
        if path == '/api/catalog':
            try:
                return self.reply(200, catalog())
            except (OSError, ValueError, RuntimeError):
                return self.reply(503, {'error': 'Katalog hali yuklanmagan. Importni ishga tushiring.'})
        if path in routes:
            name, mime = routes[path]
            return self.reply(200, (ROOT / 'public' / name).read_bytes(), mime)
        self.reply(404, {'error': 'Topilmadi'})

    def handle_POST(self):
        origin = self.headers.get('Origin')
        origins = runtime.public_origins() if runtime.public_origin() else (f'http://127.0.0.1:{PORT}', f'http://localhost:{PORT}')
        if (not self.allowed() or origin not in origins
                or urlsplit(origin).netloc != self.headers.get('Host')
                or self.headers.get('X-Local-Request') != 'catalog'
                or self.headers.get('Content-Type') != 'application/json'):
            return self.reply(403, {'error': 'So‘rovga ruxsat berilmadi.'})
        actor=auth.current(self.headers.get('Cookie'))
        if self.path in ('/api/auth/login','/api/auth/logout','/api/auth/approve','/api/auth/users/create','/api/auth/users/delete'):
            try:
                length=int(self.headers.get('Content-Length','0'))
                if not 0<length<=4096:raise ValueError('So‘rov hajmi noto‘g‘ri.')
                body=json.loads(self.rfile.read(length))
                if not isinstance(body,dict):raise ValueError('So‘rov noto‘g‘ri.')
                if self.path == '/api/auth/login':result,token=auth.login(body,self.client_address[0])
                elif self.path == '/api/auth/approve':return self.reply(200,auth.approve(actor,body))
                elif self.path == '/api/auth/users/create':return self.reply(200,auth.create_user(actor,body))
                elif self.path == '/api/auth/users/delete':return self.reply(200,auth.delete_user(actor,body))
                else:
                    auth.logout(self.headers.get('Cookie'))
                    return self.reply(200,{'ok':True},headers={'Set-Cookie':auth.cookie(clear=True)})
                return self.reply(200,result,headers={'Set-Cookie':auth.cookie(token)} if token else {})
            except PermissionError as exc:return self.reply(403,{'error':str(exc)})
            except RuntimeError as exc:return self.reply(429,{'error':str(exc)})
            except ValueError as exc:return self.reply(400,{'error':str(exc)})
            except OSError:return self.reply(500,{'error':'Hisobni saqlab bo‘lmadi.'})
        if not actor:return self.reply(401,{'error':'Avval tizimga kiring.'})
        if self.path in ('/api/linko/refresh','/api/linko/settings','/api/linko/sync','/api/linko/costs'):
            try:
                stores.admin(actor)
                length=int(self.headers.get('Content-Length','0'))
                if not 0 < length <= 100000: raise ValueError('So‘rov hajmi noto‘g‘ri.')
                body=json.loads(self.rfile.read(length))
                if not isinstance(body,dict): raise ValueError('So‘rov noto‘g‘ri.')
                with LOCK:
                    if self.path.endswith('/costs'): product_costs.configure(body); result=linko.public_state()
                    elif self.path.endswith('/settings'): result=linko.configure(body)
                    elif self.path.endswith('/sync'): result=linko.run_due(force=True)
                    else: linko.refresh();result=linko.public_state()
                return self.reply(200,result)
            except PermissionError as exc:return self.reply(403,{'error':str(exc)})
            except ValueError as exc:return self.reply(400,{'error':str(exc)})
            except (OSError,RuntimeError):return self.reply(502,{'error':'Linko ulanishi tekshirilmadi. Token va tarmoqni tekshiring.'})
        if self.path in ('/api/stores/connect','/api/stores/assign'):
            try:
                stores.admin(actor)
                length=int(self.headers.get('Content-Length','0'))
                if not 0<length<=100000:raise ValueError('So‘rov hajmi noto‘g‘ri.')
                body=json.loads(self.rfile.read(length))
                if not isinstance(body,dict):raise ValueError('So‘rov noto‘g‘ri.')
                with LOCK:
                    raw=raw_catalog()
                    fn=stores.connect if self.path.endswith('/connect') else stores.assign
                    return self.reply(200,fn(actor,body,raw))
            except PermissionError as exc:return self.reply(403,{'error':str(exc)})
            except ValueError as exc:return self.reply(400,{'error':str(exc)})
            except RuntimeError as exc:return self.reply(409,{'error':str(exc)})
            except OSError:return self.reply(500,{'error':'Do‘kon sozlamalari saqlanmadi.'})
        if self.path == '/api/marketplaces/check':
            try:
                length = int(self.headers.get('Content-Length', '0'))
                if not 0 < length <= 1000: raise ValueError('So‘rov hajmi noto‘g‘ri.')
                if not isinstance(json.loads(self.rfile.read(length)), dict): raise ValueError('So‘rov noto‘g‘ri.')
                with LOCK: result = marketplace_presence.check()
                return self.reply(200, result)
            except ValueError: return self.reply(400, {'error':'So‘rov noto‘g‘ri.'})
            except (OSError, RuntimeError): return self.reply(503, {'error':'Marketplace holati tekshirilmadi.'})
        wb_actions = {'/api/wb/refresh': lambda body: wildberries.refresh(include_schema=True),
                      '/api/wb/from-ozon': wildberries.from_ozon, '/api/wb/draft': wildberries.save_draft, '/api/wb/select': wildberries.select,
                      '/api/wb/prepare': wildberries.prepare, '/api/wb/publish': wildberries.publish,
                      '/api/wb/finish': wildberries.finish, '/api/wb/restore-review': wildberries.prepare_restore,
                      '/api/wb/restore': wildberries.restore}
        if self.path in wb_actions:
            try:
                length = int(self.headers.get('Content-Length', '0'))
                if not 0 < length <= 100000: raise ValueError('So‘rov hajmi noto‘g‘ri.')
                body = json.loads(self.rfile.read(length))
                if not isinstance(body, dict): raise ValueError('So‘rov noto‘g‘ri.')
                with wildberries.LOCK, wildberries.operation(): result = wb_actions[self.path](body)
                return self.reply(200, result)
            except ValueError as exc: return self.reply(400, {'error':str(exc)})
            except RuntimeError as exc: return self.reply(409, {'error':str(exc)})
            except OSError: return self.reply(502, {'error':'WB so‘rovi yoki saqlash bajarilmadi. Holatni yangilang.'})
        workflow_paths = ('/api/sales/refresh','/api/books/import','/api/books/formula-prices','/api/matching/bulk','/api/selection/ready-only','/api/sync/settings','/api/sync/preview','/api/sync/prices','/api/sync/uzum-check','/api/fbs/refresh','/api/fbs/settings','/api/fbs/sync','/api/fbs/label','/api/pricing','/api/matching','/api/dictionary','/api/ozon-refresh','/api/prepare','/api/publish','/api/import-status','/api/resolve-import')
        if self.path in workflow_paths:
            try:
                length = int(self.headers.get('Content-Length', '0'))
                limit = bulk.MAX_CSV + 10000 if self.path == '/api/books/import' else 100000
                if not 0 < length <= limit: raise ValueError('So‘rov hajmi noto‘g‘ri.')
                body = json.loads(self.rfile.read(length))
                if not isinstance(body, dict): raise ValueError('So‘rov noto‘g‘ri.')
                with LOCK:
                    if self.path == '/api/sales/refresh':
                        market,args=sales_dashboard.selection(body)
                        sales_dashboard.refresh(market,force=True);result=sales_dashboard.public_state(market,**args)
                    elif self.path == '/api/books/import': result = bulk.import_csv(body, catalog())
                    elif self.path == '/api/books/formula-prices': result = bulk.formula_prices(body, catalog())
                    elif self.path == '/api/matching/bulk': result = bulk.copy_matching(body, catalog())
                    elif self.path == '/api/selection/ready-only': result = bulk.keep_ready(catalog())
                    elif self.path == '/api/sync/settings': result = sync_rules.update_price_settings(body)
                    elif self.path == '/api/sync/preview': result = sync_rules.plan_prices()
                    elif self.path == '/api/sync/prices': result = sync_rules.push_prices()
                    elif self.path == '/api/sync/uzum-check': result = sync_rules.check_uzum()
                    elif self.path == '/api/fbs/refresh': result = fbs.refresh(catalog())
                    elif self.path == '/api/fbs/settings': result = fbs.configure(body,catalog())
                    elif self.path == '/api/fbs/sync': result = fbs.sync()
                    elif self.path == '/api/fbs/label': result = fbs.label(body)
                    elif self.path == '/api/pricing': result = pricing_settings.update(body)
                    elif self.path == '/api/matching': result = ozon.save_matching(body, catalog())
                    elif self.path == '/api/dictionary': result = ozon.values(body.get('category'), body.get('attribute'), body.get('query',''), body.get('cursor',0))
                    elif self.path == '/api/ozon-refresh': result = {'categories':ozon.categories(True),'listings':ozon.listings()}
                    elif self.path == '/api/prepare': result = publishing.prepare(catalog())
                    elif self.path == '/api/publish': result = publishing.publish(body, catalog())
                    elif self.path == '/api/import-status': result = publishing.check_status(body.get('id'))
                    else: result = publishing.resolve_unknown(body)
                return self.reply(200,result)
            except ValueError as exc: return self.reply(400, {'error':str(exc)})
            except RuntimeError as exc: return self.reply(409, {'error':str(exc)})
            except (OSError, KeyError, TypeError): return self.reply(502, {'error':'So‘rov bajarilmadi. Ulanish va maydonlarni tekshiring.'})
        if self.path == '/api/book-draft':
            try:
                length = int(self.headers.get('Content-Length', '0'))
                if not 0 < length <= 100000:
                    raise ValueError('So‘rov hajmi noto‘g‘ri.')
                body = json.loads(self.rfile.read(length))
                with LOCK:
                    result = update_draft(body, catalog())
                return self.reply(200, result)
            except RuntimeError as exc:
                return self.reply(409, {'error': str(exc)})
            except (ValueError, TypeError):
                return self.reply(400, {'error': 'Qoralama saqlanmadi. Maydonlar va tanlovni tekshiring.'})
            except OSError:
                return self.reply(500, {'error': 'Faylni saqlab bo‘lmadi. Qayta urinib ko‘ring.'})
        if self.path != '/api/selection':
            return self.reply(404, {'error': 'Topilmadi'})
        try:
            length = int(self.headers.get('Content-Length', '0'))
            if not 0 < length <= 16000:
                raise ValueError()
            body = json.loads(self.rfile.read(length))
            if not isinstance(body, dict):
                raise ValueError()
            keys = body.get('keys')
            if not isinstance(keys, list) or not all(isinstance(k, str) for k in keys):
                raise ValueError()
            if len(set(keys)) != len(keys) or not 1 <= len(keys) <= MAX_BATCH:
                return self.reply(400, {'error': f'1 dan {MAX_BATCH} tagacha kitob tanlang.'})
            with LOCK:
                valid = {p['key'] for p in catalog()['products']}
                if not set(keys) <= valid:
                    raise ValueError()
                save('selection.json', {'keys': keys})
            self.reply(200, {'keys': keys})
        except (ValueError, TypeError, OSError):
            self.reply(400, {'error': 'Tanlovni saqlab bo‘lmadi. Sahifani yangilab urinib ko‘ring.'})


UZUM_CHECK_EVERY = 3  # x 5 minutes


def fbs_worker():
    import time
    tick = 0
    while True:
        time.sleep(300)
        tick += 1
        with LOCK:
            try:
                if fbs.settings()['enabled']: fbs.sync()
            except Exception:
                pass  # sync records and pauses API failures; never print secrets.
            if tick % UZUM_CHECK_EVERY == 0:
                try:
                    # Picks up title/price edits made in the Uzum cabinet; applies the price formula when enabled.
                    sync_rules.check_uzum()
                except Exception:
                    pass


if __name__ == '__main__':
    from production import main
    main()
