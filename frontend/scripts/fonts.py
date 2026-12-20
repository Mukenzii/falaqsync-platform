"""Fingerprint bundled fonts; HTML preload and CSS must use identical URLs."""
from pathlib import Path
import hashlib,re
root=Path(__file__).resolve().parents[2]
p=root/'frontend/src/index.css'
css=p.read_text()
for font in sorted((root/'public/brand').glob('modern-era-*.ttf')):
    version=hashlib.sha256(font.read_bytes()).hexdigest()[:12]
    css=re.sub(r'/brand/'+re.escape(font.name)+r'(?:\?v=[a-f0-9]+)?',f'/brand/{font.name}?v={version}',css)
p.write_text(css)
