"""Use original Uzum images for WB; validate public CDN images without modifying them."""
import re
import struct
import urllib.parse
import urllib.request

MAX_BYTES = 32 * 1024 * 1024


def original_url(url):
    parts = urllib.parse.urlsplit(url)
    if parts.scheme == 'https' and parts.hostname == 'images.uzum.uz' and not parts.username and not parts.password and parts.port in (None, 443):
        path = re.sub(r'/t_product_\d+(?:_high)?\.(?:jpg|jpeg|webp)$', '/original.jpg', parts.path)
        return urllib.parse.urlunsplit(parts._replace(path=path))
    return url


def dimensions(data):
    if data[:8] == b'\x89PNG\r\n\x1a\n' and len(data) >= 24:
        return struct.unpack('>II', data[16:24])
    if data[:4] == b'RIFF' and data[8:12] == b'WEBP':
        offset = 12
        while offset + 8 <= len(data):
            kind = data[offset:offset+4];size = int.from_bytes(data[offset+4:offset+8], 'little')
            chunk = data[offset+8:offset+8+size]
            if kind == b'VP8X' and len(chunk) >= 10:
                return int.from_bytes(chunk[4:7], 'little')+1, int.from_bytes(chunk[7:10], 'little')+1
            if kind == b'VP8 ' and len(chunk) >= 10 and chunk[3:6] == b'\x9d\x01\x2a':
                return int.from_bytes(chunk[6:8], 'little') & 16383, int.from_bytes(chunk[8:10], 'little') & 16383
            if kind == b'VP8L' and len(chunk) >= 5 and chunk[0] == 47:
                bits = int.from_bytes(chunk[1:5], 'little')
                return (bits & 16383)+1, ((bits >> 14) & 16383)+1
            offset += 8 + size + (size % 2)
    if data[:2] == b'\xff\xd8':
        offset = 2
        while offset + 4 <= len(data):
            if data[offset] != 255: break
            while offset < len(data) and data[offset] == 255: offset += 1
            if offset >= len(data): break
            marker = data[offset];offset += 1
            if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7: continue
            if marker in (0xD9, 0xDA): break
            length = int.from_bytes(data[offset:offset+2], 'big')
            if length < 2 or offset + length > len(data): break
            if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF) and length >= 7:
                return int.from_bytes(data[offset+5:offset+7], 'big'), int.from_bytes(data[offset+3:offset+5], 'big')
            offset += length
    raise ValueError('Uzum rasmi o‘lchami aniqlanmadi. Rasm havolasini tekshiring.')


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs): return None


def checked_images(urls):
    result = [original_url(url) for url in urls]
    for url in result:
        parts = urllib.parse.urlsplit(url)
        # Fetch only the fixed public image CDN. Never fetch arbitrary admin URLs on the server.
        if parts.scheme != 'https' or parts.hostname != 'images.uzum.uz' or parts.username or parts.password or parts.port not in (None, 443): continue
        try:
            request = urllib.request.Request(url, headers={'Accept': 'image/webp,image/png,image/jpeg', 'User-Agent': 'Nashr/1.0'})
            with urllib.request.build_opener(NoRedirect).open(request, timeout=20) as response:
                data = response.read(MAX_BYTES + 1)
        except OSError: raise ValueError('Uzum original rasmi ochilmadi. Rasm yuborilmadi.') from None
        if len(data) > MAX_BYTES: raise ValueError('Rasm 32 MB dan katta. Rasm yuborilmadi.')
        width, height = dimensions(data)
        if width < 700 or height < 900:
            raise ValueError(f'WB rasmi kamida 700 × 900 bo‘lishi kerak. Original: {width} × {height}.')
    return result
