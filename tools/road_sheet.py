"""개발용: road_audit.json 의 남은 겹침 지점을 항공사진 모음 한 장으로(.pw/shots/sheet_이름.jpg) — 위아래 판단용. python tools/road_sheet.py 이름 kind(up,up 또는 any) [최대=16] [반경=45]"""
import json, math, sys, subprocess, collections
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont
nm, kind = sys.argv[1], (None if sys.argv[2] == 'any' else tuple(sorted(sys.argv[2].split(',')))); MX = int(sys.argv[3]) if len(sys.argv) > 3 else 16; R = float(sys.argv[4]) if len(sys.argv) > 4 else 45
A_ = sys.argv[:]; sys.argv = ['x']; g = {'__file__': 'tools/road_audit.py'}
exec(open('tools/road_audit.py', encoding='utf-8').read().split("roads = []")[0], g); H = g['H']
A = json.load(open('raw/road_audit.json', encoding='utf-8'))
real = [d for d in A['cross'] if d['ang'] >= 25 and not all(abs(o) < 0.7 for o in d['off'])]
def kd(r, o):
    if r[2] & 2: return 'tun' if o < -2 else 'cut'
    if o > 2: return 'up'
    if o < -2: return 'down'
    return 'flat' + ('B' if r[2] & 1 else '')
sel = []
for d in sorted(real, key=lambda d: abs(d['x']) + abs(d['y'])):
    if kind and tuple(sorted(kd(r, o) for r, o in zip(d['roads'], d['off']))) != kind: continue
    if kind is None and (d['dz'] >= 2 or any(r[2] & 16 for r in d['roads'])): continue
    if any(math.hypot(d['x'] - e['x'], d['y'] - e['y']) < 60 for e in sel): continue
    sel.append(d)
    if len(sel) >= MX: break
ims = []
try: F = ImageFont.truetype('C:/Windows/Fonts/malgun.ttf', 15)
except Exception: F = None
for k, d in enumerate(sel):
    lat, lon = d['ll']; tag = f'{nm}{k}'
    subprocess.run([sys.executable, 'tools/aerial_ref.py', tag, str(lat), str(lon), str(R), '19'], capture_output=True, env={**__import__('os').environ, 'PYTHONIOENCODING': 'utf-8'})
    im = Image.open(f'raw/aerial/{tag}.jpg').resize((400, 400)); dr = ImageDraw.Draw(im)
    dr.ellipse((195, 195, 205, 205), outline=(255, 0, 0), width=2)
    t = f"#{k} ({d['x']},{d['y']}) dz{d['dz']}\nA {d['roads'][0][0][:8]} c{d['roads'][0][1]} off{d['off'][0]}\nB {d['roads'][1][0][:8]} c{d['roads'][1][1]} off{d['off'][1]}"
    dr.rectangle((0, 0, 400, 56), fill=(0, 0, 0)); dr.multiline_text((4, 2), t, fill=(255, 255, 0), font=F)
    ims.append(im)
W = 4; Hh = (len(ims) + W - 1) // W; c = Image.new('RGB', (400 * W, 400 * Hh))
for k, im in enumerate(ims): c.paste(im, ((k % W) * 400, (k // W) * 400))
c.save(f'.pw/shots/sheet_{nm}.jpg', quality=82); print(len(ims), 'saved')
