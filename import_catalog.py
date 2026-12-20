"""Read-only marketplace connection checks and complete Uzum catalog snapshot."""
import json
import os
import shlex
import time
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATA = Path(os.environ.get('NASHR_DATA_DIR', str(ROOT / 'data'))).expanduser().resolve()


def save(name, value):
    """Atomic, durable JSON replacement; a failed write preserves the old file."""
    if Path(name).name != name:
        raise ValueError('Invalid data filename')
    import stores
    name = stores.file_name(name)
    DATA.mkdir(parents=True, exist_ok=True, mode=0o700)
    payload = json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False)
    fd, temporary = tempfile.mkstemp(prefix='.' + name + '-', dir=DATA)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, DATA / name)
        directory = os.open(DATA, os.O_RDONLY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def config():
    result = {}
    path = Path(os.environ.get('NASHR_ENV_FILE', str(ROOT / '.env.local')))
    for line in (path.read_text().splitlines() if path.exists() else []):
        if not line.strip() or line.lstrip().startswith('#'):
            continue
        key, value = line.split('=', 1)
        parts = shlex.split(value)
        result[key.strip()] = parts[0] if parts else ''
    for key, value in os.environ.items():
        if key in ('UZUM_API_KEY', 'OZON_API_KEY', 'OZON_CLIENT_ID', 'WB_API_TOKEN', 'LINKO_API_TOKEN') or key.startswith('UZUM_API_KEY_'):
            result[key] = value
    import stores
    return stores.apply_credentials(result)


def uzum_key(cfg, shop=None):
    """Uzum keys belong to a store: UZUM_API_KEY_<shopId> wins, UZUM_API_KEY is the fallback."""
    return (cfg.get(f'UZUM_API_KEY_{shop}') if shop is not None else '') or cfg['UZUM_API_KEY']


def uzum_keys(cfg):
    keys = [cfg['UZUM_API_KEY']] + [v for k, v in cfg.items() if k.startswith('UZUM_API_KEY_') and v]
    return list(dict.fromkeys(keys))


def request(url, headers, body=None):
    # No redirects: never forward credentials to an unexpected host.
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *args, **kwargs):
            return None
    opener = urllib.request.build_opener(NoRedirect)
    for attempt in range(4):
        req = urllib.request.Request(url, headers={**headers, 'Content-Type': 'application/json',
                                    'User-Agent': 'BookCatalogLocal/0.1'},
                                    data=json.dumps(body).encode() if body is not None else None)
        try:
            with opener.open(req, timeout=40) as response:
                return json.load(response)
        except urllib.error.HTTPError as exc:
            if exc.code in (429, 500, 502, 503, 504) and attempt < 3:
                time.sleep(min(15, 2 ** (attempt + 1)))
                continue
            raise RuntimeError(f'API HTTP {exc.code}; credentials and response body omitted') from None
    raise RuntimeError('API request failed')


def ozon_total(page):
    """Ozon's Dec 7 2026 contract; legacy fallback only when the new key is absent."""
    if not isinstance(page, dict): raise ValueError('Ozon javobi noto‘g‘ri.')
    value = page['total_items'] if 'total_items' in page else page.get('total')
    if type(value) is not int or value < 0: raise ValueError('Ozon mahsulotlar soni noto‘g‘ri.')
    return value


def check_ozon(cfg):
    ozon = {'ok': False}
    try:
        ozon_result = request('https://api-seller.ozon.ru/v3/product/list',
                             {'Client-Id': cfg['OZON_CLIENT_ID'], 'Api-Key': cfg['OZON_API_KEY']},
                             {'filter': {}, 'limit': 100})
        if not isinstance(ozon_result.get('result', {}).get('items'), list):
            raise RuntimeError('Unexpected Ozon response')
        total = ozon_total(ozon_result['result'])
        ozon_result['result']['total'] = total  # Internal cache/UI compatibility, not an API field dependency.
        save('ozon-connection.json', ozon_result)
        ozon = {'ok': True, 'total': total,
                'items': ozon_result['result']['items']}
    except (RuntimeError, OSError, ValueError):
        ozon = {'ok': False, 'error': 'Ozon ulanishini tekshirib bo‘lmadi.'}
    return ozon


def build_snapshot(log=print, *, uzum_only=False):
    cfg = config()
    required = ('UZUM_API_KEY',) if uzum_only else ('UZUM_API_KEY', 'OZON_CLIENT_ID', 'OZON_API_KEY')
    for key in required:
        if not cfg.get(key):
            raise RuntimeError(f'{key} is missing')
    base = 'https://api-seller.uzum.uz/api/seller-openapi'
    headers = {'Authorization': cfg['UZUM_API_KEY']}
    shops = request(base + '/v1/shops', headers)
    if not isinstance(shops, list):
        raise RuntimeError('Unexpected shops response')
    wanted = [s.strip() for s in cfg.get('UZUM_SHOP_IDS', '').split(',') if s.strip()]
    if wanted:
        known = {str(s['id']) for s in shops}
        missing = [s for s in wanted if s not in known]
        if missing:
            if uzum_only:
                raise RuntimeError('Missing configured Uzum shops; previous snapshot preserved')
            log('UZUM_SHOP_IDS: not returned by /v1/shops: ' + ', '.join(missing))
        shops = [s for s in shops if str(s['id']) in wanted]
    ozon = {} if uzum_only else check_ozon(cfg)
    if not shops:
        raise RuntimeError('Uzum returned no configured shops; previous snapshot preserved')
    products, summaries, unavailable = [], [], []
    for shop in shops:
        page, found, seen, expected = 0, [], set(), None
        while True:
            query = urllib.parse.urlencode({'size': 100, 'page': page, 'filter': 'ALL',
                                           'sortBy': 'ID', 'order': 'ASC'})
            try:
                response = request(base + f'/v1/product/shop/{int(shop["id"])}?' + query, {'Authorization': uzum_key(cfg, shop['id'])})
            except RuntimeError as exc:
                if 'HTTP 403' not in str(exc):
                    raise
                unavailable.append({**shop, 'reason': 'HTTP 403 — katalogga ruxsat yo‘q'})
                found = None
                log(f'{shop["name"]}: catalog access denied (HTTP 403)')
                break
            items = response.get('productList')
            if not isinstance(items, list):
                raise RuntimeError('Unexpected product response; previous snapshot preserved')
            total = response.get('totalProductsAmount')
            if expected is not None and expected != total:
                raise RuntimeError('Catalog count changed during import; retry')
            expected = total
            for product in items:
                skus = product.get('skuList')
                if (not isinstance(skus, list) or any(not sku.get('skuId') for sku in skus)
                        or len({str(sku['skuId']) for sku in skus}) != len(skus)):
                    raise RuntimeError('Invalid Uzum SKU list; previous snapshot preserved')
                identity = str(product['productId'])
                if identity in seen:
                    raise RuntimeError('Duplicate product across pages; retry the import')
                seen.add(identity)
                found.append({**product, 'shopId': shop['id'], 'shopName': shop['name'],
                              'key': str(shop['id']) + ':' + identity})
            if expected is not None and len(found) >= expected:
                break
            if not items:
                break
            page += 1
            if page > 10000:
                raise RuntimeError('Pagination safety limit exceeded')
            time.sleep(0.4)
        if found is None:
            continue
        if expected is not None and len(found) != expected:
            raise RuntimeError('Catalog count changed during import; retry')
        summaries.append({**shop, 'count': len(found)})
        products.extend(found)
        log(f'{shop["name"]}: {len(found)} products')
    snapshot = {'importedAt': datetime.now(timezone.utc).isoformat(),
                'uzum': {'ok': True}, 'ozon': ozon, 'unavailableShops': unavailable, 'shops': summaries, 'products': products,
                'totalProducts': len(products),
                'totalSkus': sum(len(p.get('skuList', [])) for p in products)}
    return snapshot


def main():
    snapshot = build_snapshot()
    save('catalog.json', snapshot)
    ozon = snapshot['ozon']
    print(f'Imported {snapshot["totalProducts"]} products, {snapshot["totalSkus"]} SKUs; Ozon connected: {ozon["ok"]}')


if __name__ == '__main__':
    try:
        from storage_lock import workspace_lock
        with workspace_lock():
            main()
    except Exception as exc:
        # Do not emit HTTP bodies, request headers or configuration values.
        print(str(exc) if isinstance(exc, RuntimeError) else type(exc).__name__)
        raise SystemExit(1)
