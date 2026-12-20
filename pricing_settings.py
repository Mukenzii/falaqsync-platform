import stores
"""Validated, versioned pricing settings. Secrets stay in .env.local."""
import json
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP, ROUND_CEILING
from import_catalog import DATA, save

VAT = '0'  # Falaq Nashr is not a VAT payer: every Ozon item goes out without VAT.


def load():
    path = stores.path(DATA,'pricing.json')
    old = json.loads(path.read_text()) if path.exists() else {}
    value = {k: old.get(k, v) for k, v in {
        'revision': 0, 'currency': stores.get()['currency'],
        'confirmed': False, 'manualPublishEnabled': False}.items()}
    value['vat'] = VAT
    return value


def decimal(value, label, low, high):
    try:
        if not isinstance(value, str) or len(value) > 30:
            raise ValueError()
        number = Decimal(value)
        if not number.is_finite() or not low <= number <= high:
            raise ValueError()
        return number
    except (InvalidOperation, ValueError):
        raise ValueError(label + ' noto‘g‘ri.') from None


def update(body):
    old = load()
    if not isinstance(body, dict) or type(body.get('revision')) is not int or body['revision'] != old['revision']:
        raise RuntimeError('Narx sozlamalari o‘zgargan. Sahifani yangilang.')
    body = {k: v for k, v in body.items() if k != 'vat'}
    required = {'revision','currency','confirmed','manualPublishEnabled'}
    if set(body) != required:
        raise ValueError('Yuborish sozlamalari to‘liq emas.')
    if body['currency'] not in ('UZS','RUB','USD','EUR','CNY','KZT','BYN'):
        raise ValueError('Valyutani tanlang.')
    if type(body['confirmed']) is not bool or type(body['manualPublishEnabled']) is not bool:
        raise ValueError('Tasdiqlash qiymati noto‘g‘ri.')
    value = dict(body, vat=VAT, revision=old['revision']+1)
    save('pricing.json',value)
    return value


def calculate(price, rule):
    try:
        raw = Decimal(str(price))*Decimal(rule['rate'])*Decimal(rule['multiplier'])+Decimal(rule['addend'])
        step = Decimal(rule.get('roundingStep','0.01'))
        if not raw.is_finite() or not step.is_finite() or raw <= 0 or step <= 0:
            return None
        final = (raw/step).quantize(Decimal('1'),rounding=ROUND_CEILING if rule.get('roundingMode')=='up' else ROUND_HALF_UP)*step
        if final <= 0 or final > Decimal('1000000000'):
            return None
        return str(final.quantize(Decimal('.01'),rounding=ROUND_HALF_UP))
    except (InvalidOperation,ValueError,TypeError,KeyError):
        return None
