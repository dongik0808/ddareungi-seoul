"""운동장·코트(Overture land_use pitch/track) 표면을 항공사진 평균 색으로 판별 → raw/pitch_surface.json {id: [표면, R, G, B]}

표면 0 흙(마사토) · 1 초록(인조잔디·잔디) · 2 빨강(우레탄 트랙·클레이) · 3 포장(하드 코트·아스팔트, 파랑·회색).
OSM surface 태그가 있는 건 10% 뿐이라 나머지는 국토교통부 브이월드 항공사진(WMTS Satellite, 줌 17 ≈ 1m/px) 영역 안 픽셀 평균으로 정한다.
사진은 개발용 캐시(raw/aerial/tiles)에만 두고 결과는 분류값만 쓴다(게임 화면에 사진을 쓰지 않음). 키: .env(.env.txt) VWORLD_KEY.
  .venv/Scripts/python tools/pitch_surface.py
"""
import concurrent.futures as cf, json, math, re, sys, urllib.request
from pathlib import Path
import numpy as np, pyarrow.parquet as pq, shapely
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / 'raw' / 'aerial' / 'tiles'; OUT = ROOT / 'raw' / 'pitch_surface.json'
env = ''.join(p.read_text(encoding='utf-8', errors='ignore') for p in (ROOT / '.env', ROOT / '.env.txt') if p.exists())
m = re.search(r'VWORLD_KEY\s*=\s*(\S+)', env)
if not m: sys.exit('.env(.env.txt) 에 VWORLD_KEY 가 없습니다.')
KEY = m.group(1).strip().strip('"\'')
Z = 17; N = 2 ** Z
def px(lo, la):
    r = math.radians(la)
    return (lo + 180) / 360 * N * 256, (1 - math.log(math.tan(r) + 1 / math.cos(r)) / math.pi) / 2 * N * 256

def tile(tx, ty):
    f = CACHE / str(Z) / str(ty) / f'{tx}.jpg'
    if not f.exists():
        for a in range(3):
            try:
                b = urllib.request.urlopen(urllib.request.Request(f'https://api.vworld.kr/req/wmts/1.0.0/{KEY}/Satellite/{Z}/{ty}/{tx}.jpeg',
                                                                  headers={'User-Agent': 'ddareungi-seoul-dev/1.0'}), timeout=30).read()
                f.parent.mkdir(parents=True, exist_ok=True); f.write_bytes(b); break
            except Exception:
                if a == 2: return None
    return f

t = pq.read_table(ROOT / 'raw' / 'land_use.parquet', columns=['id', 'geometry', 'class', 'source_tags'])
cls = t['class'].to_pylist(); keep = [i for i, c in enumerate(cls) if c in ('pitch', 'track')]
ids = t['id'].to_pylist(); geoms = shapely.from_wkb(t['geometry'].to_numpy(zero_copy_only=False))
tags = t['source_tags'].to_pylist()
need = set(); polys = []
for i in keep:
    g = geoms[i]
    if g is None or g.geom_type not in ('Polygon', 'MultiPolygon') or g.area <= 0: continue
    x0, y1 = px(g.bounds[0], g.bounds[1]); x1, y0 = px(g.bounds[2], g.bounds[3])
    tl = [(tx, ty) for tx in range(int(x0 // 256), int(x1 // 256) + 1) for ty in range(int(y0 // 256), int(y1 // 256) + 1)]
    if len(tl) > 12: continue  # 아주 큰 영역(경기장 단지)은 건너뜀
    need.update(tl); polys.append((i, g, tl))
# 경기장 건물(class stadium·grandstand 또는 이름 …경기장·야구장·운동장·스타디움·위즈파크…)의 그라운드(안쪽 고리 1500㎡↑): land_use 운동장 면이 없는 곳(수원kt위즈파크)도
# 표면을 칠하도록 키 'S:{건물 id}:{고리 번호}' 로 같이 판별(build.py STAD_GROUNDS)
STADIUM_NM = re.compile(r'(경기장|야구장|운동장|스타디움|위즈파크|랜더스필드|볼파크)$', re.I)
bt = pq.read_table(ROOT / 'raw' / 'building.parquet', columns=['id', 'geometry', 'class', 'names'])
for bid, wkb, bc, bn in zip(bt['id'].to_pylist(), bt['geometry'].to_pylist(), bt['class'].to_pylist(), bt['names'].to_pylist()):
    nm = (bn or {}).get('primary') or ''
    if not (bc in ('stadium', 'grandstand') or STADIUM_NM.search(nm.strip())): continue
    g = shapely.from_wkb(wkb)
    if g is None or g.geom_type != 'Polygon': continue
    for k_, q in enumerate(g.interiors):
        hp = shapely.Polygon(q)
        if hp.area * 111000 * 88000 < 1500: continue
        x0, y1 = px(hp.bounds[0], hp.bounds[1]); x1, y0 = px(hp.bounds[2], hp.bounds[3])
        tl = [(tx, ty) for tx in range(int(x0 // 256), int(x1 // 256) + 1) for ty in range(int(y0 // 256), int(y1 // 256) + 1)]
        if len(tl) <= 12: need.update(tl); polys.append((f'S:{bid}:{k_}', hp, tl))
del bt
print('영역', len(polys), '사진 조각', len(need), '(캐시 있는 것 제외하고 받음)', flush=True)
with cf.ThreadPoolExecutor(4) as ex:
    got = dict(zip(need, ex.map(lambda k: tile(*k), need)))
OSM_SURF = {'sand': 0, 'dirt': 0, 'ground': 0, 'earth': 0, 'compacted': 0, 'unpaved': 0, 'artificial_turf': 1, 'grass': 1, 'grass_paver': 1,
            'tartan': 2, 'clay': 2, 'paved': 3, 'asphalt': 3, 'concrete': 3, 'acrylic': 3}
def classify(r, g, b):  # 색상·채도로: 무채색(채도 9% 미만) 포장, 초록 계열(색상 70~180°, 채도 15%↑) 잔디, 붉은 계열(색상 36° 미만) 우레탄·클레이, 나머지 누런 계열 흙
    import colorsys
    h, sat, v = colorsys.rgb_to_hsv(r / 255, g / 255, b / 255); h *= 360
    if sat < 0.09: return 3
    if 70 <= h <= 180 and sat >= 0.15: return 1
    if h < 36 or h > 330: return 2 if sat >= 0.2 else 3
    if 180 < h <= 330: return 3  # 파란·보라 계열(하드 코트)
    return 0
out, n_osm = {}, 0
for i, g, tl in polys:
    key = i if isinstance(i, str) else ids[i]
    st = None if isinstance(i, str) else dict(tags[i] or []).get('surface')
    if st in OSM_SURF: out[key] = [OSM_SURF[st], -1, -1, -1]; n_osm += 1; continue
    x0, y0 = min(tx for tx, _ in tl), min(ty for _, ty in tl)
    W = (max(tx for tx, _ in tl) - x0 + 1) * 256; Hh = (max(ty for _, ty in tl) - y0 + 1) * 256
    im = Image.new('RGB', (W, Hh)); ok = True
    for tx, ty in tl:
        f = got.get((tx, ty))
        if not f: ok = False; break
        im.paste(Image.open(f).convert('RGB'), ((tx - x0) * 256, (ty - y0) * 256))
    if not ok: continue
    mk = Image.new('L', (W, Hh)); d = ImageDraw.Draw(mk)
    inner = g.buffer(-0.00001)  # 가장자리(선·펜스·그늘) 1m 쯤 빼고
    for p in getattr(inner if not inner.is_empty else g, 'geoms', [inner if not inner.is_empty else g]):
        if p.geom_type != 'Polygon': continue
        d.polygon([(px(a, b_)[0] - x0 * 256, px(a, b_)[1] - y0 * 256) for a, b_ in p.exterior.coords], fill=255)
    a = np.asarray(im, dtype=np.float32); mm = np.asarray(mk) > 0
    if mm.sum() < 20: continue
    r, gg, b = (float(np.median(a[..., c][mm])) for c in range(3))
    out[key] = [classify(r, gg, b), round(r), round(gg), round(b)]
OUT.write_text(json.dumps(out), encoding='utf-8')
from collections import Counter
print('저장', OUT, len(out), '곳 (OSM 태그', n_osm, ') 표면별', dict(Counter(v[0] for v in out.values())))
