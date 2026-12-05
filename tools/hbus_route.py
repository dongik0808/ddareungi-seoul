"""한강버스 운항 노선(Overture segment subtype=water '한강버스 (급행)' — 마곡~잠실 한 줄)과 그 위 선착장(chainage)을 meta.json 'hbus' 로.
  build.py 가 meta 를 쓸 때 부른다. 단독 실행하면 지금 web/data/meta.json 에만 끼워 넣는다(빌드 없이 확인용).
선착장 = infra ferry_terminal 면(300~3,000m², 이름은 자기 이름 또는 150m 안 '한강버스' 이름) 중 노선에서 600m 안 — 비켜 있으면 들렀다 가는 길을 끼운다. index.html 은 배를 노선 따라 움직이고 선착장마다 멈춘다.
"""
import json, math
from pathlib import Path
import numpy as np, pyarrow.dataset as ds, shapely, shapely.ops

ROOT = Path(__file__).resolve().parents[1]
KX, KY, LON0, LAT0 = 88347.0513811904, 110988.26323891376, 126.978, 37.5665
P = lambda g: shapely.transform(g, lambda c: np.column_stack([(c[:, 0] - LON0) * KX, (c[:, 1] - LAT0) * KY]))


def route():
    f = ds.field
    seg = ds.dataset(ROOT / 'raw' / 'segment.parquet').to_table(columns=['geometry', 'names'], filter=(f('subtype') == 'water')).to_pylist()
    L = [P(shapely.from_wkb(r['geometry'])) for r in seg if ((r['names'] or {}).get('primary') or '').startswith('한강버스 (급행)')]
    if not L: return None
    line = max(L, key=lambda g: g.length)
    if line.coords[0][0] > line.coords[-1][0]: line = shapely.reverse(line)  # 서(마곡) → 동(잠실)
    line = shapely.simplify(line, 2)
    inf = ds.dataset(ROOT / 'raw' / 'infra.parquet').to_table(columns=['geometry', 'class', 'names'], filter=(f('class') == 'ferry_terminal')).to_pylist()
    G = [(P(shapely.from_wkb(r['geometry'])), (r['names'] or {}).get('primary') or '') for r in inf]
    named = [(g.centroid, n) for g, n in G if '한강버스' in n]
    stops = []
    for g, n in G:  # 노선에서 600m 안 선착장(망원·옥수·뚝섬은 급행 노선에서 250~530m 비켜 있다 → 배가 들렀다 간다)
        if g.geom_type != 'Polygon' or not (300 < g.area < 3000): continue
        c = g.centroid
        if line.distance(c) > 600: continue
        n = n or next((m for q, m in named if q.distance(c) < 150), '')
        if not n: continue
        s = line.project(c)
        if any(abs(s - t[0]) < 300 for t in stops): continue
        stops.append((s, n.replace('한강버스', '').strip(), c))
    stops.sort(key=lambda t: t[0])
    # 들르는 길: 선착장 앞(가운데에서 노선 쪽으로 18m) 점을 넣고 그 앞뒤 D 만큼의 노선을 건너뛴다
    pts, last = [], 0.0
    docks = []
    for s, n, c in stops:
        q = line.interpolate(s); d = c.distance(q); ux, uy = ((q.x - c.x) / d, (q.y - c.y) / d) if d > 1 else (0, 0)
        dk = (c.x + ux * 18, c.y + uy * 18); D = max(120.0, 1.6 * d) if d > 40 else 0
        a0, a1 = max(last, s - D), min(line.length, s + D)
        if a0 > last: pts += list(shapely.ops.substring(line, last, a0).coords)
        pts.append(dk); docks.append((n, dk)); last = a1
    if last < line.length: pts += list(shapely.ops.substring(line, last, line.length).coords)
    path = shapely.LineString(pts)
    st = [dict(s=round(path.project(shapely.Point(dk)), 1), n=n, x=round(dk[0], 1), y=round(dk[1], 1)) for n, dk in docks]
    return dict(p=[round(v, 1) for xy in path.coords for v in xy[:2]], len=round(path.length, 1), stops=st)

if __name__ == '__main__':
    r = route(); mp = ROOT / 'web' / 'data' / 'meta.json'
    m = json.loads(mp.read_text(encoding='utf-8')); m['hbus'] = r
    mp.write_text(json.dumps(m, ensure_ascii=False), encoding='utf-8')
    print('len', r and r['len'], 'stops', r and [(t['n'], t['s']) for t in r['stops']])
