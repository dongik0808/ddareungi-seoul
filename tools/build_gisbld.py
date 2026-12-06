"""브이월드 GIS건물통합정보(AL_D010, 시도별 월간 전체본 SHP) → raw/gis_building.parquet

raw/gis_building/AL_D010_{시도}_{YYYYMMDD}/*.shp 를 모두 읽어 지도 범위(tools/region.py) 안 건물만 남기고,
좌표를 EPSG:5186 → 경위도로 바꿔 build.py 가 Overture 건물과 맞출 수 있게 저장한다.
경기처럼 2GB 를 넘어 '(2)', '(3)' 으로 나뉜 파일도 같이 읽는다. 시도마다 가장 최근 날짜 폴더만 쓴다.

컬럼(국가중점데이터 컬럼정의서): A2 필지 고유번호(PNU: 법정동코드10+산1+본번4+부번4), A4 법정동 주소, A9 용도명, A11 구조명, A13 사용승인일, A16 높이(m), A24 건물명, A25 동명, A26 지상층수, A27 지하층수.
  python tools/build_gisbld.py
"""
import re, sys, time
from pathlib import Path
import numpy as np, pyarrow as pa, pyarrow.parquet as pq, pyogrio, shapely
from pyproj import Transformer
sys.path.insert(0, str(Path(__file__).resolve().parent))
from region import W, S, E, N

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / 'raw' / 'gis_building'
OUT = ROOT / 'raw' / 'gis_building.parquet'
T0 = time.time()
def log(*a): print(f'[{time.time() - T0:6.1f}s]', *a, flush=True)

to_ll = Transformer.from_crs('EPSG:5186', 'EPSG:4326', always_xy=True)
to_tm = Transformer.from_crs('EPSG:4326', 'EPSG:5186', always_xy=True)
xs, ys = to_tm.transform([W, E, W, E], [S, S, N, N])
BBOX = (min(xs), min(ys), max(xs), max(ys))

latest = {}
for d in SRC.glob('AL_D010_*_*'):
    m = re.match(r'AL_D010_(\d+)_(\d{8})$', d.name)
    if m and d.is_dir() and m.group(2) > latest.get(m.group(1), ('',))[0]: latest[m.group(1)] = (m.group(2), d)
if not latest: sys.exit(f'{SRC} 에 AL_D010_시도_날짜 폴더가 없습니다.')

cols = ['A2', 'A4', 'A9', 'A11', 'A13', 'A16', 'A24', 'A25', 'A26', 'A27']
parts = []
for sido, (day, d) in sorted(latest.items()):
    for shp in sorted(d.glob('*.shp')):
        meta, _, geom, fields = pyogrio.raw.read(shp, encoding='cp949', columns=cols, bbox=BBOX)
        if geom is None or not len(geom): log(sido, day, shp.name, 0); continue
        g = shapely.from_wkb(geom)
        ok = ~shapely.is_missing(g)
        g = g[ok]; fields = [f[ok] for f in fields]
        g = shapely.transform(g, lambda c: np.column_stack(to_ll.transform(c[:, 0], c[:, 1])))
        F = dict(zip(meta['fields'], fields))
        yr = np.array([int(s[:4]) if isinstance(s, str) and s[:4].isdigit() else 0 for s in F['A13']], np.int16)
        parts.append(pa.table({
            'geometry': pa.array(shapely.to_wkb(g), pa.binary()), 'use': F['A9'].astype(str), 'year': yr,
            'height': np.nan_to_num(F['A16'].astype(np.float32)), 'name': F['A24'].astype(str), 'dong': F['A25'].astype(str),
            'floors': np.nan_to_num(F['A26'].astype(float)).astype(np.int16), 'basement': np.nan_to_num(F['A27'].astype(float)).astype(np.int16),
            'pnu': F['A2'].astype(str), 'ldong': np.array([str(a).split(' ')[-1] for a in F['A4']]),  # 필지 고유번호·법정동(실거래가 지번 매칭용)
            'strct': F['A11'].astype(str)}))  # 구조명(일반목구조·철근콘크리트구조…) — 한옥 살림집 판별
        log(sido, day, shp.name, len(g))
tbl = pa.concat_tables(parts)
pq.write_table(tbl, OUT, compression='zstd')
fl = tbl['floors'].to_numpy(); h = tbl['height'].to_numpy()
log('saved', OUT, tbl.num_rows, 'floors>0', f'{(fl > 0).mean():.0%}', 'height>0', f'{(h > 0).mean():.0%}', 'MB', round(OUT.stat().st_size / 1e6))
