"""간판 로고판: tools/shop_logos.txt + raw/logos → web/gfx/logos.webp + logos.json ({간판 글씨: [x, y, w, h, 바탕색]}).
바탕색 위에 미리 얹어(투명 없음) 판과 이어지게 한다. python tools/make_shop_logos.py (Pillow 필요)"""
import json
from pathlib import Path
from PIL import Image, ImageChops
ROOT = Path(__file__).resolve().parents[1]; H, WMAX, PAD, SW = 100, 498, 6, 1532
hexrgb = lambda h: tuple(int(h[i:i + 2], 16) for i in (1, 3, 5)); cells = []
for l in (ROOT / 'tools/shop_logos.txt').read_text(encoding='utf-8').splitlines():
    if not l.strip() or l[0] == '#': continue
    name, f, bg, tint, crop = (l.split('|') + [''])[:5]; im = Image.open(ROOT / 'raw/logos' / f).convert('RGBA')
    if crop: c = [float(v) for v in crop.split()]; im = im.crop((int(im.width * c[0]), int(im.height * c[1]), int(im.width * c[2]), int(im.height * c[3])))
    if bg == '*':
        p = im.getpixel((2, 2))[:3]; bg = '#%02x%02x%02x' % p; box = ImageChops.difference(im.convert('RGB'), Image.new('RGB', im.size, p)).convert('L').point(lambda v: 255 if v > 24 else 0).getbbox()
    else: box = im.getchannel('A').point(lambda v: 255 if v > 24 else 0).getbbox()
    im = im.crop(box); k = min(H / im.height, WMAX / im.width); sz = (max(1, round(im.width * k)), max(1, round(im.height * k)))
    if tint: a = im.getchannel('A'); im = Image.new('RGBA', im.size, hexrgb(tint) + (0,)); im.putalpha(a)
    pm = Image.new('RGBA', im.size, hexrgb(bg) + (255,)); pm.alpha_composite(im); im = pm.convert('RGB').resize(sz, Image.LANCZOS)
    c = Image.new('RGB', (sz[0] + PAD * 2, sz[1] + PAD * 2), hexrgb(bg)); c.paste(im, (PAD, PAD)); cells.append((name, bg, c))
cells.sort(key=lambda c: (-c[2].height, -c[2].width)); x = y = rh = 0; pos = []
for n, bg, c in cells:
    if x + c.width > SW: x = 0; y += rh; rh = 0
    pos.append((x, y)); x += c.width; rh = max(rh, c.height)
S = Image.new('RGB', (SW, (y + rh + 3) // 4 * 4), (128, 128, 128)); J = {}
for (n, bg, c), (x, y) in zip(cells, pos): S.paste(c, (x, y)); J[n] = [x + PAD - 2, y + PAD - 2, c.width - 2 * PAD + 4, c.height - 2 * PAD + 4, bg]
S.save(ROOT / 'web/gfx/logos.webp', lossless=True, method=6); (ROOT / 'web/gfx/logos.json').write_text(json.dumps({'w': S.width, 'h': S.height, 'logos': J}, ensure_ascii=False, separators=(',', ':')), encoding='utf-8', newline='\n')
print(len(J), S.size, (ROOT / 'web/gfx/logos.webp').stat().st_size // 1024, 'KB')
