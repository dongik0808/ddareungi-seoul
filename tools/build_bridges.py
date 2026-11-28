"""Named bridge footprints → web/data/bridges.bin (gzip JSON).

Overture road segments on bridges carry the *road* name (동작대로), not the bridge name (동작대교).
The infrastructure theme has the bridge structures themselves (OSM man_made=bridge) with real names,
so the game looks up which footprint the rider is on.

Needs only raw/infra.parquet:  python tools/fetch_overture.py base infrastructure raw/infra.parquet
Record: {"n": name, "l": length m, "r": [[x0,y0,x1,y1,...], ...]}  (local metres, same projection as build.py)
"""
import gzip, json, math, re, os
from pathlib import Path
import numpy as np, pyarrow.parquet as pq, shapely

ROOT = Path(__file__).resolve().parents[1]
LAT0, LON0 = 37.5665, 126.978
phi = math.radians(LAT0)
KY = 111132.92 - 559.82 * math.cos(2 * phi) + 1.175 * math.cos(4 * phi)
KX = 111412.84 * math.cos(phi) - 93.5 * math.cos(3 * phi)
HANGUL = re.compile('[가-힣]')

def proj(c):
    o = np.empty_like(c); o[:, 0] = (c[:, 0] - LON0) * KX; o[:, 1] = (c[:, 1] - LAT0) * KY; return o

def ko_name(names):
    if not names: return ''
    p = names.get('primary') or ''
    if HANGUL.search(p): return p.strip()
    c = names.get('common')
    for k, v in (c.items() if isinstance(c, dict) else (c or [])):
        if k == 'ko' and v: return v.strip()
    return ''

t = pq.read_table(ROOT / 'raw' / 'infra.parquet', columns=['geometry', 'subtype', 'class', 'names'])
geoms = shapely.transform(shapely.from_wkb(t['geometry'].to_numpy(zero_copy_only=False)), proj)
rows = t.drop(['geometry']).to_pylist()
out = []
for g, r in zip(geoms, rows):
    if r['subtype'] != 'bridge' or r['class'] not in ('bridge', 'viaduct') or g is None: continue
    nm = ko_name(r['names'])
    if not nm or len(nm) < 2: continue
    if g.geom_type in ('LineString', 'MultiLineString'):
        L = g.length; g = g.buffer(7, cap_style='flat')
    elif g.geom_type in ('Polygon', 'MultiPolygon'):
        mrr = shapely.minimum_rotated_rectangle(g); c = np.asarray(mrr.exterior.coords)
        L = max(math.dist(c[0], c[1]), math.dist(c[1], c[2])) if len(c) >= 3 else 0
    else:
        continue
    if L < 15: continue
    g = shapely.simplify(g, 1.5, preserve_topology=True)
    ps = [g] if g.geom_type == 'Polygon' else [x for x in getattr(g, 'geoms', []) if x.geom_type == 'Polygon']
    rings = [np.round(np.asarray(p.exterior.coords)[:-1, :2]).astype(int).ravel().tolist() for p in ps if len(p.exterior.coords) >= 4]
    if rings: out.append({'n': nm, 'l': round(L), 'r': rings})
out.sort(key=lambda b: -b['l'])
dst = ROOT / 'web' / 'data' / 'bridges.bin'
with gzip.open(dst, 'wb', 9) as f:
    f.write(json.dumps(out, ensure_ascii=False, separators=(',', ':')).encode())
print('bridges', len(out), 'bytes', os.path.getsize(dst))
