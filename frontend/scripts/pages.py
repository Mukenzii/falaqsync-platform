"""Build inert HTML page templates. Only the React bundle boots controllers."""
from pathlib import Path
import re, html, hashlib
root=Path(__file__).resolve().parents[2]
versions={kind:hashlib.sha256((root/f'public/platform.{kind}').read_bytes()).hexdigest()[:12] for kind in ('js','css')}
preloads=''.join(f'<link rel="preload" href="/brand/{p.name}?v={hashlib.sha256(p.read_bytes()).hexdigest()[:12]}" as="font" type="font/ttf" crossorigin>' for p in sorted((root/'public/brand').glob('modern-era-*.ttf')))
for src in (root/'frontend/pages').glob('*.html'):
    raw=src.read_text()
    title=re.search(r'<title>(.*?)</title>',raw,re.S).group(1)
    body=re.search(r'<body[^>]*>(.*)</body>',raw,re.S).group(1)
    scripts=[s for s in re.findall(r'<script[^>]*src="([^"]+)"',raw) if s!='/platform.js']
    out=f'''<!doctype html><html lang="uz"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>{title}</title><meta name="nashr-controllers" content="{html.escape(','.join(scripts))}">{preloads}<link rel="stylesheet" href="/platform.css?v={versions['css']}"><script src="/platform.js?v={versions['js']}" defer></script></head><body><div id="root"></div><template id="page-template">{body}</template><noscript>Platformadan foydalanish uchun JavaScript’ni yoqing.</noscript></body></html>'''
    (root/'public'/src.name).write_text(out)
print('Built',len(list((root/'frontend/pages').glob('*.html'))),'React page entry points:',versions)
