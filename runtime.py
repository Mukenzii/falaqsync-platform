"""Explicit deployment controls. No credentials or marketplace data are read here."""
import os
import ipaddress
from urllib.parse import urlsplit


def public_origin():
    value = os.environ.get('NASHR_PUBLIC_ORIGIN', '').rstrip('/')
    if not value:
        return ''
    parsed = urlsplit(value)
    if (parsed.scheme != 'https' or not parsed.hostname or parsed.username or
            parsed.password or parsed.path or parsed.query or parsed.fragment):
        raise ValueError('NASHR_PUBLIC_ORIGIN must be an HTTPS origin without a path')
    return value



def public_origins():
    primary = public_origin()
    extra = os.environ.get('NASHR_ADDITIONAL_ORIGINS', '').split()
    if extra and not primary:
        raise ValueError('Additional origins require a primary HTTPS origin')
    for value in extra:
        parsed = urlsplit(value)
        if (parsed.scheme != 'https' or not parsed.hostname or parsed.username or parsed.password
                or parsed.path or parsed.query or parsed.fragment or '*' in value):
            raise ValueError('Additional origins must be exact HTTPS origins without paths')
    return tuple(dict.fromkeys(([primary] if primary else []) + extra))


def stock_verified():
    return os.environ.get('NASHR_STOCK_SYNC_VERIFIED') == '1'


def background_enabled():
    return os.environ.get('NASHR_BACKGROUND_SYNC') == '1'


def private_address(variable, default='127.0.0.1'):
    value = os.environ.get(variable, default)
    address = ipaddress.ip_address(value)
    if not (address.is_private or address.is_loopback) or address.is_unspecified or address.is_multicast:
        raise ValueError(f'{variable} must be an explicit private or loopback address')
    return str(address)


def transport_options():
    options = {'host': private_address('NASHR_BIND_HOST')}
    if public_origin():
        options.update(trusted_proxy=private_address('NASHR_TRUSTED_PROXY'), trusted_proxy_count=1,
                       trusted_proxy_headers={'x-forwarded-proto', 'x-forwarded-for'})
    return options
