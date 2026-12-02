"""개발용 항공사진 참고 그림 — 게임 화면에는 쓰지 않는다(사용자 결정 2026-12-03).

국토교통부 브이월드 WMTS Satellite 사진 조각을 한 장으로 이어 붙이고(raw/aerial/{이름}.jpg),
우리 데이터(Overture 도로 중심선·건물 바닥)를 겹친 비교 그림(raw/aerial/{이름}_cmp.jpg)을 만든다.
① 우리 도로 모양이 실제와 맞는지 검증 ② 학교 운동장·롯데월드·캠퍼스 같은 장소를 재구현할 때 참고.
키는 .env(.env.txt) 의 VWORLD_KEY (화면에 찍지 않음). 사진 조각은 raw/aerial/tiles/ 에 캐시.
  .venv/Scripts/python tools/aerial_ref.py 이름 위도 경도 [반경m=400] [줌=18]
  예) .venv/Scripts/python tools/aerial_ref.py lotteworld 37.5111 127.0980 350
"""
import math, re, sys, urllib.request
from io import BytesIO
from pathlib import Path
import numpy as np, pyarrow.parquet as pq, shapely
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'raw' / 'aerial'; CACHE = OUT / 'tiles'
env = ''.join(p.read_text(encoding='utf-8', errors='ignore') for p in (ROOT / '.env', ROOT / '.env.txt') if p.exists())
m = re.search(r'VWORLD_KEY\s*=\s*(\S+)', env)
if not m: sys.exit('.env(.env.txt) 에 VWORLD_KEY 가 없습니다.')
KEY = m.group(1).strip().strip('"\'')

name, lat, lon = sys.argv[1], float(sys.argv[2]), float(sys.argv[3])
R = float(sys.argv[4]) if len(sys.argv) > 4 else 400.0
Z = int(sys.argv[5]) if len(sys.argv) > 5 else 18
N = 2 ** Z
def px(lo, la):  # 웹 메르카토르 전역 픽셀(줌 Z)
    r = math.radians(la)
    return (lo + 180) / 360 * N * 256, (1 - math.log(math.tan(r) + 1 / math.cos(r)) / math.pi) / 2 * N * 256
dlat = R / 111000; dlon = R / (111000 * math.cos(math.radians(lat)))
x0, y0 = px(lon - dlon, lat + dlat); x1, y1 = px(lon + dlon, lat - dlat)
tx0, ty0, tx1, ty1 = int(x0 // 256), int(y0 // 256), int(x1 // 256), int(y1 // 256)
if (tx1 - tx0 + 1) * (ty1 - ty0 + 1) > 900: sys.exit('범위가 너무 넓습니다(조각 900장 초과). 반경이나 줌을 줄이세요.')
img = Image.new('RGB', ((tx1 - tx0 + 1) * 256, (ty1 - ty0 + 1) * 256), (40, 40, 40))
got = 0
for tx in range(tx0, tx1 + 1):
    for ty in range(ty0, ty1 + 1):
        f = CACHE / str(Z) / str(ty) / f'{tx}.jpg'
        if not f.exists():
            try:
                b = urllib.request.urlopen(urllib.request.Request(f'https://api.vworld.kr/req/wmts/1.0.0/{KEY}/Satellite/{Z}/{ty}/{tx}.jpeg',
                                                                  headers={'User-Agent': 'ddareungi-seoul-dev/1.0'}), timeout=30).read()
            except Exception as e:
                print('조각 실패', Z, ty, tx, type(e).__name__); continue
            f.parent.mkdir(parents=True, exist_ok=True); f.write_bytes(b)
        img.paste(Image.open(f).convert('RGB'), ((tx - tx0) * 256, (ty - ty0) * 256)); got += 1
OUT.mkdir(parents=True, exist_ok=True)
crop = (int(x0 - tx0 * 256), int(y0 - ty0 * 256), int(x1 - tx0 * 256), int(y1 - ty0 * 256))
photo = img.crop(crop); photo.save(OUT / f'{name}.jpg', quality=90)

# 비교 그림: 사진을 흐리게 깔고 우리 도로 중심선(등급별 색)·건물 바닥(흰 테두리)
cmp = Image.blend(photo, Image.new('RGB', photo.size, (255, 255, 255)), 0.25); d = ImageDraw.Draw(cmp)
box = shapely.box(lon - dlon, lat - dlat, lon + dlon, lat + dlat)
def P(c): return [(px(a, b)[0] - x0, px(a, b)[1] - y0) for a, b in c]
for nm, cols, draw in (('building', ['geometry'], 'b'), ('segment', ['geometry', 'class', 'subtype'], 'r')):
    t = pq.read_table(ROOT / 'raw' / f'{nm}.parquet', columns=cols)
    g = shapely.from_wkb(t['geometry'].to_numpy(zero_copy_only=False)); k = np.where(shapely.intersects(g, box))[0]
    rows = t.take(k).to_pylist()
    for gg, rr in zip(g[k], rows):
        for part in getattr(gg, 'geoms', [gg]):
            if draw == 'b' and part.geom_type == 'Polygon': d.line(P(part.exterior.coords), fill=(255, 255, 255), width=1)
            elif draw == 'r' and part.geom_type == 'LineString':
                c = rr.get('class') or ''
                col = (255, 60, 60) if c in ('motorway', 'trunk', 'primary', 'secondary') else (255, 200, 0) if c in ('tertiary', 'residential', 'unclassified', 'living_street', 'service') else (0, 220, 255)
                if rr.get('subtype') == 'rail': col = (200, 0, 255)
                d.line(P(part.coords), fill=col, width=2)
cmp.save(OUT / f'{name}_cmp.jpg', quality=88)
print(f'{name}: 줌 {Z}, 조각 {got}장, {photo.size[0]}×{photo.size[1]}px, 약 {156543 * math.cos(math.radians(lat)) / N:.2f} m/px →', OUT / f'{name}.jpg', '/', f'{name}_cmp.jpg')
print('비교 그림 색: 빨강 큰길 · 노랑 동네 길 · 하늘색 보도·자전거길 · 보라 철도 · 흰 선 건물 바닥')
