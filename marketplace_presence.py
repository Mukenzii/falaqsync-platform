"""Read-only, independently reported marketplace presence checks."""
import json
import threading
import time
from datetime import datetime, timezone
import import_catalog
import ozon
import stores
import wildberries as wb
import catalog_status

LOCK = threading.RLock()
FILE = 'marketplace-checks.json'
MIN_INTERVAL = 15


def now():
    return datetime.now(timezone.utc).isoformat()


def reports():
    path = import_catalog.DATA / FILE
    return json.loads(path.read_text()) if path.exists() else {}


def wb_key():
    try: return 'wb:' + wb.account()
    except ValueError: return 'wb:unconfigured'


def run_check(saved, key, name, fn):
    previous = saved.get(key, {})
    if time.time() - previous.get('attemptEpoch', 0) < MIN_INTERVAL:
        return
    report = dict(previous, name=name, attemptEpoch=time.time(), attemptedAt=now())
    try:
        count = fn()
        report.update(ok=True, checkedAt=now(), count=count, error='')
    except Exception:
        # No raw provider messages: these may contain private account data.
        report.update(ok=False, error='Tekshiruv bajarilmadi. Oxirgi natija tasdiqlanmagan; avtomatik qayta tekshiriladi.')
    saved[key] = report


def check():
    with LOCK, wb.LOCK:
        saved = reports()
        for account in stores.all_stores():
            with stores.scope(account['id']):
                run_check(saved, 'ozon:' + account['id'], 'Ozon · ' + account['name'], lambda: len(ozon.listings()))
        def read_wb():
            with wb.operation(): return wb.refresh_presence()
        run_check(saved, wb_key(), 'Wildberries', read_wb)
        import_catalog.save(FILE, saved)
        return snapshot(saved)


def verified_status(status, report, name):
    result = dict(status)
    if not report.get('ok') or time.time() - report.get('attemptEpoch', 0) > 120:
        result.update(state='unverified', label=name + ': holat tasdiqlanmagan', exists=None)
    else:
        result.setdefault('exists', result.get('state') in ('exists', 'created', 'complete'))
    result['checkedAt'] = report.get('checkedAt')
    return result


def snapshot(saved=None):
    saved = reports() if saved is None else saved
    path = import_catalog.DATA / 'catalog.json'
    catalog = json.loads(path.read_text()) if path.exists() else {}
    products = catalog.get('products', [])
    registry = stores.registry()
    checks = []
    for account in stores.all_stores():
        report = saved.get('ozon:' + account['id'], {'name': 'Ozon · ' + account['name']})
        checks.append(report)
        group = [p for p in products if stores.assigned(p['key'], registry) == account['id']]
        with stores.scope(account['id']): catalog_status.annotate(group)
        for p in group: p['ozonStatus'] = verified_status(p['ozonStatus'], report, 'Ozon')
    report = saved.get(wb_key(), {'name': 'Wildberries'})
    checks.append(report)
    with wb.LOCK:
        wb.annotate(products)
    for p in products:
        p['wbStatus'] = verified_status(p.get('wbStatus', {}), report, 'WB')
    return {'catalogImportedAt': catalog.get('importedAt'),
            'checks': [{k:v for k,v in r.items() if k != 'attemptEpoch'} for r in checks],
            'products': [{'key':p['key'], 'ozonStatus':p['ozonStatus'], 'wbStatus':p['wbStatus']} for p in products]}
