"""개발용: 정문 점을 항공사진 위에 겹쳐 본다(게임 화면에는 안 씀). 먼저 aerial_ref.py 로 같은 이름·중심·반경·줌 사진을 만든다.
  .venv/Scripts/python tools/gate_check.py 이름 위도 경도 반경 줌 정문.json
정문.json 은 .pw/gates.js 출력([kind, x, y, 각도, 이름]). 노랑 테두리 단지 경계, 점 색: 빨강 1 문주 · 주황 2 쪽문 · 하늘 0 옛 단지 · 보라 지하주차장 입구
"""
import json, math, sys
from pathlib import Path
import numpy as np, pyarrow.parquet as pq, shapely
from PIL import Image, ImageDraw
ROOT = Path(__file__).resolve().parents[1]
name, lat, lon, R, Z, gj = sys.argv[1], float(sys.argv[2]), float(sys.argv[3]), float(sys.argv[4]), int(sys.argv[5]), sys.argv[6]
N = 2 ** Z
def px(lo, la):
    r = math.radians(la); return (lo + 180) / 360 * N * 256, (1 - math.log(math.tan(r) + 1 / math.cos(r)) / math.pi) / 2 * N * 256
dlat = R / 111000; dlon = R / (111000 * math.cos(math.radians(lat)))
x0, y0 = px(lon - dlon, lat + dlat)
photo = Image.open(ROOT / 'raw' / 'aerial' / f'{name}.jpg').convert('RGB')
cmp = Image.blend(photo, Image.new('RGB', photo.size, (255, 255, 255)), 0.15); d = ImageDraw.Draw(cmp)
P = lambda c: [(px(a, b)[0] - x0, px(a, b)[1] - y0) for a, b in c]
box = shapely.box(lon - dlon, lat - dlat, lon + dlon, lat + dlat)
t = pq.read_table(ROOT / 'raw' / 'land_use.parquet', columns=['geometry', 'class'])
g = shapely.from_wkb(t['geometry'].to_numpy(zero_copy_only=False)); cl = t['class'].to_pylist()
for k in np.where(shapely.intersects(g, box))[0]:
    if cl[k] != 'residential': continue
    for part in getattr(g[k], 'geoms', [g[k]]):
        if part.geom_type == 'Polygon': d.line(P(part.exterior.coords), fill=(255, 230, 0), width=2)
t = pq.read_table(ROOT / 'raw' / 'segment.parquet', columns=['geometry', 'class', 'subtype'])
g = shapely.from_wkb(t['geometry'].to_numpy(zero_copy_only=False)); cl = t['class'].to_pylist(); sb = t['subtype'].to_pylist()
for k in np.where(shapely.intersects(g, box))[0]:
    if sb[k] != 'road' or cl[k] in ('footway', 'pedestrian', 'steps', 'path', 'cycleway', 'sidewalk', 'crosswalk'): continue
    d.line(P(g[k].coords), fill=(255, 255, 255), width=1)
if Path(gj + '.q.json').exists():  # 시험 규칙의 담장선(초록)
    for w in json.loads(Path(gj + '.q.json').read_text()):
        q = shapely.from_wkt(w)
        for part in getattr(q, 'geoms', [q]):
            for ring in [part.exterior, *part.interiors]:
                d.line(P([(126.978 + x / 88347.0513811904, 37.5665 + y / 110988.26323891376) for x, y in ring.coords]), fill=(0, 255, 90), width=2)
COL = {'1': (255, 30, 30), '2': (255, 140, 0), '0': (0, 200, 255)}
for kind, x, y, ang, nm in json.loads(Path(gj).read_text(encoding='utf-8')):
    lo, la = 126.978 + x / 88347.0513811904, 37.5665 + y / 110988.26323891376
    u, v = px(lo, la); u -= x0; v -= y0
    if not (0 <= u < photo.size[0] and 0 <= v < photo.size[1]): continue
    c = (200, 0, 255) if kind == 21 else COL.get(nm.split('|')[0], (255, 255, 255))
    a = math.radians(ang); dx, dy = math.cos(a) * 14, -math.sin(a) * 14
    d.line([(u - dx, v - dy), (u + dx, v + dy)], fill=c, width=4); d.ellipse([u - 11, v - 11, u + 11, v + 11], outline=c, width=4)
cmp.save(ROOT / 'raw' / 'aerial' / f'{name}_gate.jpg', quality=88); print('ok', name)
