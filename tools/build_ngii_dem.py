"""국토지리정보원 1:5,000 수치지형도 Ver2.0(SHP)의 등고선·표고점 → raw/ngii_pts.npz

raw/dem5/*.zip (국토정보플랫폼 '수치지도' 다운로드, 도엽마다 zip 하나. 같이 오는 xml·xlsx 는 무시)을 raw/dem5_x/{도엽}/ 에 풀고,
N3L_F0010000(등고선, 필드[1] = 등고수치)과 N3P_F0020000(표고점, 필드[0] = 수치)을 모아 경위도 점(경도, 위도, 높이)으로 저장한다.
등고선은 5m 간격으로 점을 촘촘히 한다. 좌표계는 EPSG:5186(EUC-KR 속성). build.py 가 이 점들로 지형을 다시 만들어 기존 지형에 섞는다.
도엽 경계(각 도엽 점들의 볼록 껍질)도 함께 저장해 '이 데이터가 있는 곳'을 안다.
  python tools/build_ngii_dem.py
"""
import os, sys, zipfile
from pathlib import Path
import numpy as np, pyogrio, shapely
from pyproj import Transformer

ROOT = Path(__file__).resolve().parents[1]
SRC, X = ROOT / 'raw' / 'dem5', ROOT / 'raw' / 'dem5_x'
OUT = ROOT / 'raw' / 'ngii_pts.npz'
to_ll = Transformer.from_crs('EPSG:5186', 'EPSG:4326', always_xy=True)
sys.path.insert(0, str(ROOT / 'tools'))
from region import W, S, E, N
MAP = shapely.box(W - 0.01, S - 0.01, E + 0.01, N + 0.01)  # 지도 범위 밖 도엽(넓힐 때를 대비해 받아 둔 것)은 건너뛴다

SHEETS = set()  # 지금 raw/dem5 에 있는 zip 의 도엽만 쓴다(지운 도엽의 옛 압축 해제본은 무시)
for z in sorted(SRC.glob('*.zip')):
    parts = z.name.split('_')
    sheet = next((p for p in parts if p.isdigit() and len(p) >= 8), z.stem)
    SHEETS.add(sheet)
    d = X / sheet
    if d.exists() and any(d.glob('*.shp')): continue
    d.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(z) as zf:
        for i in zf.infolist():
            n = os.path.basename(i.filename)
            if n and '..' not in i.filename and n.split('.')[-1].lower() in ('shp', 'shx', 'dbf', 'prj', 'cpg'):
                (d / n).write_bytes(zf.read(i))

xs, ys, zs, hulls = [], [], [], []
for d in sorted(p for p in X.iterdir() if p.is_dir() and p.name in SHEETS):
    sx, sy = [], []; n_z = 0
    for lay, kind in (('N3L_F0010000', 'c'), ('N3P_F0020000', 'p')):
        f = d / f'{lay}.shp'
        if not f.exists(): continue
        meta, _, geom, fields = pyogrio.raw.read(f, encoding='cp949')
        if geom is None or not len(geom): continue
        g = shapely.from_wkb(geom)
        val = np.asarray(fields[1] if kind == 'c' else fields[0], float)
        if kind == 'c':
            g = shapely.segmentize(g, 5.0)
            for gg, v in zip(g, val):
                if gg is None or not np.isfinite(v): continue
                c = shapely.get_coordinates(gg)
                sx.append(c[:, 0]); sy.append(c[:, 1]); zs.append(np.full(len(c), v)); n_z += 1
        else:
            c = shapely.get_coordinates(g); ok = np.isfinite(val) & (val > -50) & (val < 1000)
            sx.append(c[ok, 0]); sy.append(c[ok, 1]); zs.append(val[ok]); n_z += 1
    if not sx: continue
    sx = np.concatenate(sx); sy = np.concatenate(sy)
    hull = shapely.convex_hull(shapely.multipoints(np.column_stack([sx, sy])))
    lo, la = to_ll.transform(*np.asarray(hull.exterior.coords).T)
    if not shapely.Polygon(np.column_stack([lo, la])).intersects(MAP):
        zs = zs[:len(zs) - n_z]; continue
    xs.append(sx); ys.append(sy)
    hulls.append(np.column_stack([lo, la]))
    print(d.name, 'points', len(sx), flush=True)
x = np.concatenate(xs); y = np.concatenate(ys); z = np.concatenate(zs)
# 해발 0m 아래는 서울·경기에 자연 지형이 없다: 측량 당시 공사장 터파기(삼성동 GBC, 마곡 등)라 지형에 구멍을 낸다
k = z >= 0; x, y, z = x[k], y[k], z[k]
lon, lat = to_ll.transform(x, y)
np.savez_compressed(OUT, lon=lon, lat=lat, z=z.astype(np.float32), hulls=np.array(hulls, dtype=object))
print('saved', OUT, len(z), 'points', len(hulls), 'sheets in map,', len(SHEETS) - len(hulls), 'outside',  'z', round(float(z.min()), 1), '~', round(float(z.max()), 1))
