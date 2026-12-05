"""개발용: 한 점 둘레 Overture 도로 원본(다리·터널·층 구간)과 빌드된 높이를 함께 본다 — 겹침 원인 조사용.
  .venv/Scripts/python tools/road_probe.py x y [반경 m=60]
"""
import sys, json
from pathlib import Path
import numpy as np, pyarrow.dataset as ds, shapely
ROOT = Path(__file__).resolve().parents[1]; sys.path.insert(0, str(ROOT / 'tools'))
X, Y = float(sys.argv[1]), float(sys.argv[2]); R = float(sys.argv[3]) if len(sys.argv) > 3 else 60.0
KX, KY = 88347.0513811904, 110988.26323891376
lon0, lat0 = X / KX + 126.978, Y / KY + 37.5665; d = R / KY * 1.6
f = ds.field
t = ds.dataset(ROOT / 'raw' / 'segment.parquet').to_table(columns=['id', 'geometry', 'subtype', 'class', 'names', 'road_flags', 'level_rules'],
    filter=(f('bbox', 'xmin') < lon0 + d) & (f('bbox', 'xmax') > lon0 - d) & (f('bbox', 'ymin') < lat0 + d) & (f('bbox', 'ymax') > lat0 - d)).to_pylist()
P = shapely.Point(X, Y)
for r in t:
    if r['subtype'] != 'road': continue
    g = shapely.from_wkb(r['geometry']); g = shapely.transform(g, lambda c: np.column_stack([(c[:, 0] - 126.978) * KX, (c[:, 1] - 37.5665) * KY]))
    if g.distance(P) > R: continue
    nm = ((r.get('names') or {}).get('primary') or '')[:14]
    fl = [(f['values'], f['between']) for f in (r['road_flags'] or [])]
    lv = [(l['value'], l['between']) for l in (r['level_rules'] or [])]
    sP = g.project(P); c0, c1 = g.coords[0], g.coords[-1]
    print(f"{r['id'][:10]} {r['class']:<10} {nm:<14} d={g.distance(P):5.1f} L={g.length:6.1f} at={sP / max(g.length, 1e-6):.2f}({sP:.0f}m) ends=({c0[0]:.0f},{c0[1]:.0f})-({c1[0]:.0f},{c1[1]:.0f}) flags={fl} level={lv}")
