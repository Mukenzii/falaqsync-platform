"""Production WSGI transport for existing application routes. Run one process."""
import io
from contextlib import contextmanager
import json
import logging
import os
import signal
import threading
from email.message import Message
from http import HTTPStatus
from urllib.parse import urlsplit
import server
import runtime
import stores
from storage_lock import workspace_lock

REQUEST_LOCK = threading.RLock()
MAX_BODY = server.bulk.MAX_CSV + 10000
logger = logging.getLogger('nashr')


class Request(server.Handler):
    """Reuse route logic without http.server's HTTP parser or socket transport."""
    def __init__(self, environ, body):
        self.headers = Message()
        for key, value in environ.items():
            if key.startswith('HTTP_'):
                self.headers[key[5:].replace('_', '-')] = value
        for key in ('CONTENT_TYPE', 'CONTENT_LENGTH'):
            if key in environ:
                self.headers[key.replace('_', '-')] = environ[key]
        self.path = environ.get('PATH_INFO', '/')
        if environ.get('QUERY_STRING'):
            self.path += '?' + environ['QUERY_STRING']
        self.client_address = (environ.get('REMOTE_ADDR', ''), 0)
        self.rfile = io.BytesIO(body)
        self.wfile = io.BytesIO()
        self.response_headers = []
        self.status = 500

    def send_response(self, code, message=None):
        self.status = code

    def send_header(self, name, value):
        self.response_headers.append((name, str(value)))

    def end_headers(self):
        pass


def application(environ, start_response):
    request = Request(environ, b'')
    method = environ.get('REQUEST_METHOD', 'GET')
    try:
        origin = runtime.public_origin()
        if not request.allowed():
            request.reply(403, {'error': 'Forbidden host'})
        elif origin and environ.get('wsgi.url_scheme') != 'https':
            request.reply(403, {'error': 'HTTPS required'})
        elif method not in ('GET', 'HEAD', 'POST'):
            request.reply(405, {'error': 'Method not allowed'}, headers={'Allow':'GET, HEAD, POST'})
        elif method in ('GET', 'HEAD') and environ.get('PATH_INFO') == '/healthz':
            request.reply(200, {'status':'ok', 'backgroundSync':runtime.background_enabled(),
                                'stockSyncVerified':runtime.stock_verified(),
                                'stockMirrorEnabled':server.stock_mirror.state().get('enabled', False)})
        else:
            try:
                length = int(environ.get('CONTENT_LENGTH') or '0')
                if length < 0:
                    raise ValueError()
            except ValueError:
                request.reply(400, {'error': 'Invalid content length'})
            else:
                if length > MAX_BODY:
                    request.reply(413, {'error': 'Request too large'})
                else:
                    body = environ['wsgi.input'].read(length)
                    if len(body) != length:
                        request.reply(400, {'error': 'Incomplete request body'})
                    else:
                        request.rfile = io.BytesIO(body)
                        # Serialize all state operations, including auth and catalog reads.
                        # The background worker takes server.LOCK, as do route mutations.
                        with REQUEST_LOCK:
                            if method == 'POST':request.do_POST()
                            else:request.do_GET()
    except Exception as exc:
        # Never log request bodies, query strings, cookies, credentials or API exceptions.
        logger.error('request_failed type=%s', type(exc).__name__)
        request.response_headers = []
        request.wfile = io.BytesIO()
        request.reply(500, {'error':'Ichki xato. Texnik mas’ulga murojaat qiling.'})
    if runtime.public_origin():
        request.response_headers.append(('Strict-Transport-Security', 'max-age=31536000'))
    start_response(f'{request.status} {HTTPStatus(request.status).phrase}', request.response_headers)
    return [b'' if method == 'HEAD' else request.wfile.getvalue()]


def main():
    from waitress import create_server
    runtime.public_origins()  # Reject invalid configuration before opening a listener.
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
    with workspace_lock():
        options = dict(port=server.PORT, threads=4,
                       max_request_body_size=MAX_BODY, max_request_header_size=16384,
                       channel_timeout=60, connection_limit=100, expose_tracebacks=False,
                       clear_untrusted_proxy_headers=True)
        options.update(runtime.transport_options())
        httpd = create_server(application, **options)
        stop = threading.Event()
        def worker():
            tick = 0
            while not stop.wait(300):
                tick += 1
                try:
                    with REQUEST_LOCK, server.LOCK:
                        for store in stores.all_stores():
                            try:
                                with stores.scope(store['id']):
                                    if server.fbs.settings()['enabled'] and runtime.stock_verified():server.fbs.sync()
                                    if tick % 3 == 0:
                                        if store['id']=='default':server.sync_rules.check_uzum()
                                        elif server.sync_rules.price_settings()['enabled']:server.sync_rules.push_prices()
                            except Exception as exc:
                                logger.error('store_background_failed type=%s',type(exc).__name__)
                except Exception as exc:
                    logger.error('background_failed type=%s', type(exc).__name__)
        if runtime.background_enabled():
            threading.Thread(target=worker, daemon=True).start()
        @contextmanager
        def import_lock():
            with REQUEST_LOCK, server.LOCK:
                yield
        def catalog_worker():
            # The shared Uzum catalog is independent of all marketplace write switches.
            while not stop.is_set():
                try:
                    state = server.sync_rules.check_uzum(catalog_only=True, lock=import_lock)
                    if state.get('lastError'):
                        logger.warning('uzum_catalog_refresh_failed')
                except Exception as exc:
                    logger.error('uzum_catalog_failed type=%s', type(exc).__name__)
                stop.wait(300)
        threading.Thread(target=catalog_worker, daemon=True).start()
        def import_worker():
            # Import completion is independent of live stock/price synchronization.
            while not stop.wait(30):
                try:
                    with import_lock():
                        targets = stores.all_stores()
                    for store in targets:
                        with stores.scope(store['id']):
                            server.publishing.refresh_pending(lock=import_lock)
                    server.wildberries.refresh_pending()
                except Exception as exc:
                    logger.error('import_status_failed type=%s', type(exc).__name__)
        threading.Thread(target=import_worker, daemon=True).start()
        def stock_worker():
            while not stop.wait(30):
                try:
                    with import_lock():
                        server.linko.refresh_costs_due()
                        server.linko.run_due()
                        server.stock_mirror.run_due()
                except Exception as exc:
                    logger.error('stock_mirror_failed type=%s', type(exc).__name__)
        threading.Thread(target=stock_worker, daemon=True).start()
        def shutdown(signum, frame):
            stop.set()
            raise KeyboardInterrupt()
        signal.signal(signal.SIGTERM, shutdown)
        signal.signal(signal.SIGINT, shutdown)
        logger.info('server_started background=%s stock_verified=%s',
                    runtime.background_enabled(), runtime.stock_verified())
        try:
            httpd.run()
        except KeyboardInterrupt:
            pass
        finally:
            stop.set()
            # Wait for current state operations before releasing the workspace lock.
            with REQUEST_LOCK:
                httpd.close()
            logger.info('server_stopped')


if __name__ == '__main__':
    main()
