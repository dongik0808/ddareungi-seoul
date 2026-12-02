"""개발용: 한 지점 주변 Overture 건물·면(land_use)·물·도로 목록과 GIS 높이 — 장소 재구현 때 위치·크기를 잰다.
  .venv/Scripts/python tools/inspect_area.py 위도 경도 [반경m=300] [최소면적=300]
"""
import math, sys
import numpy as np, pyarrow.parquet as pq, shapely
lat, lon = float(sys.argv[1]), float(sys.argv[2]); R = float(sys.argv[3]) if len(sys.argv) > 3 else 300; AMIN = float(sys.argv[4]) if len(sys.argv) > 4 else 300
LAT0, LON0, KX, KY = 37.5665, 126.978, 88347.0513811904, 110988.26323891376
def xy(g): c = shapely.get_coordinates(g); return np.column_stack([(c[:, 0] - LON0) * KX, (c[:, 1] - LAT0) * KY])
cx, cy = (lon - LON0) * KX, (lat - LAT0) * KY
box = shapely.box(lon - R / KX, lat - R / KY, lon + R / KX, lat + R / KY)
for name, cols in (('building', ['geometry', 'names', 'height', 'num_floors', 'class', 'subtype']), ('land_use', ['geometry', 'names', 'class', 'subtype']), ('water', ['geometry', 'names', 'class'])):
    t = pq.read_table(f'raw/{name}.parquet', columns=cols); g = shapely.from_wkb(t['geometry'].to_numpy(zero_copy_only=False))
    k = np.where(shapely.intersects(g, box))[0]; rows = t.take(k).to_pylist(); print(f'== {name} {len(k)}')
    out = []
    for gg, r in zip(g[k], rows):
        if gg.geom_type not in ('Polygon', 'MultiPolygon'): continue
        p = shapely.transform(gg, lambda c: np.column_stack([(c[:, 0] - LON0) * KX, (c[:, 1] - LAT0) * KY]))
        if p.area < AMIN: continue
        rr = shapely.minimum_rotated_rectangle(p); cc = shapely.get_coordinates(rr)[:4]
        e = [math.hypot(*(cc[(i + 1) % 4] - cc[i])) for i in range(4)]; i0 = int(np.argmax(e[:2])); ang = math.degrees(math.atan2(*(cc[i0 + 1] - cc[i0])[::-1]))
        nm = ((r.get('names') or {}).get('primary') or '')
        out.append((p.area, nm, r.get('class'), r.get('subtype'), r.get('height'), r.get('num_floors'), p.centroid.x - cx, p.centroid.y - cy, max(e[:2]), min(e[:2]), ang % 180))
    for o in sorted(out, reverse=True)[:25]:
        print(f'  {o[0]:8.0f}㎡ {o[1][:18]:18s} {str(o[2])[:12]:12s} h={o[4]} fl={o[5]} c=({o[6]:+.0f},{o[7]:+.0f}) {o[8]:.0f}x{o[9]:.0f} ang={o[10]:.0f}')
print('center local', round(cx), round(cy))
