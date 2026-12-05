"""개발용: 빌드된 타일(web/data)의 길 높이 모순을 지도 전체에서 센다 — 화면이 그리는 높이 그대로(z 가 있으면 z, 없으면 지형 H).
  .venv/Scripts/python tools/road_audit.py [출력=raw/road_audit.json]
① step  : 한 점(0.1m 격자)에 모인 차 길 끝들의 높이 차 > 1m (차가 점프·길이 계단)
② cross : 평면에서 가로지르는데 이어지지 않은 차 길 둘의 높이 차 < 4.5m (위 길이 너무 낮아 아래 길과 겹침). 둘 다 땅(z 없음)이면 뺌
③ spike : z 가 있는 길 안에서 30m 안 점 사이 '지형 대비 높이(z - H)' 가 1.5m 넘게 바뀌고 경사 > 15% (언덕을 따라가는 건 빼고, 길만 튀는 곳)
④ gap   : 아무 데도 안 이어진 차 길 끝(cls ≤ 7)에서 0.3~5m 안에 다른 길 끝 — 이어져야 할 길이 끊김
"""
import gzip, json, math, struct, sys, collections
from pathlib import Path
import numpy as np, shapely
from shapely.strtree import STRtree

ROOT = Path(__file__).resolve().parents[1]; DATA = ROOT / 'web' / 'data'
OUT = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / 'raw' / 'road_audit.json'
TS = 1000
META = json.loads((DATA / 'meta.json').read_bytes().decode('utf-8', 'replace'))
b = gzip.decompress((DATA / 'dem.bin').read_bytes()); hl = struct.unpack_from('<I', b, 0)[0]; DH = json.loads(b[4:4 + hl])
DA = np.cumsum(np.frombuffer(b, '<i2', DH['nx'] * DH['ny'], 4 + hl).reshape(DH['ny'], DH['nx']).astype(np.float64), axis=1) / 10


def H(x, y):  # index.html H() 와 같은 삼각형 보간
    gx = min(max((x - DH['x0']) / DH['step'], 0), DH['nx'] - 1.0001); gy = min(max((y - DH['y0']) / DH['step'], 0), DH['ny'] - 1.0001)
    ix, iy = int(gx), int(gy); fx, fy = gx - ix, gy - iy
    h00, h10, h01, h11 = DA[iy, ix], DA[iy, ix + 1], DA[iy + 1, ix], DA[iy + 1, ix + 1]
    return h00 + (h10 - h00) * fx + (h11 - h10) * fy if fx >= fy else h00 + (h11 - h01) * fx + (h01 - h00) * fy


def ll(x, y): return round(y / META['ky'] + META['lat0'], 6), round(x / META['kx'] + META['lon0'], 6)


roads = []  # (cls, fl, name, pts, z or None)
for f in sorted(DATA.glob('p_*.bin')):
    bb = gzip.decompress(f.read_bytes()); hl = struct.unpack_from('<I', bb, 0)[0]; hdr = json.loads(bb[4:4 + hl]); base = 4 + hl; N = hdr['names']
    for key, e in hdr['tiles'].items():
        tx, ty = map(int, key.split('_')); o = base + e[0]
        n = struct.unpack_from('<I', bb, o)[0]; o += 4
        for _ in range(n):
            cls, fl, nid, np_ = struct.unpack_from('<BBIH', bb, o); o += 8
            d = np.frombuffer(bb, '<i2', np_ * 2, o).reshape(-1, 2).astype(float); o += np_ * 4
            pts = np.cumsum(d, axis=0) / 10 + [tx * TS, ty * TS]; z = None
            if fl & 33: z = np.frombuffer(bb, '<i2', np_, o) / 10; o += np_ * 2
            if fl & 64: o += np_
            if cls <= 9 and np_ >= 2: roads.append((cls, fl, N[nid - 1] if nid else '', pts, z))
print('car roads', len(roads))


def zend(r, k):
    return float(r[4][k]) if r[4] is not None else H(*r[3][k])


# ① step + 끝 연결 수
ends = collections.defaultdict(list)
for i, r in enumerate(roads):
    for k in (0, -1):
        x, y = r[3][k]; ends[(round(x * 10), round(y * 10))].append((i, k))
step = []
for key, L in ends.items():
    if len(L) < 2: continue
    zs = [(zend(roads[i], k), i) for i, k in L]
    lo, hi = min(zs), max(zs)
    if hi[0] - lo[0] > 1.0:
        x, y = key[0] / 10, key[1] / 10
        step.append(dict(dz=round(hi[0] - lo[0], 1), x=round(x), y=round(y), ll=ll(x, y),
                         roads=[[roads[i][2], roads[i][0], roads[i][1], round(z, 1), roads[i][4] is not None] for z, i in sorted(zs)]))
step.sort(key=lambda d: -d['dz'])
# 선분 단위 높이(교차 검사용)
def zat(r, seg, f):
    if r[4] is not None: return float(r[4][seg] + (r[4][seg + 1] - r[4][seg]) * f)
    p = r[3][seg] + (r[3][seg + 1] - r[3][seg]) * f; return H(*p)
# ② cross — 땅이 아닌(z 있는) 길을 기준으로 가로지르는 차 길
geoms = [shapely.LineString(r[3]) for r in roads]; tree = STRtree(geoms)
cross = []; seen = set()
for i, r in enumerate(roads):
    if r[4] is None: continue
    for j in tree.query(geoms[i], predicate='crosses'):
        j = int(j)
        if j == i or (min(i, j), max(i, j)) in seen: continue
        seen.add((min(i, j), max(i, j)))
        ip = geoms[i].intersection(geoms[j])
        for q in getattr(ip, 'geoms', [ip]):
            if q.geom_type != 'Point': continue
            # 두 길 모두에서 끝점과 1m 넘게 떨어진 곳(진짜 교차가 아니라 이어진 점은 ①에서)
            if min(math.dist(q.coords[0], roads[i][3][0]), math.dist(q.coords[0], roads[i][3][-1]), math.dist(q.coords[0], roads[j][3][0]), math.dist(q.coords[0], roads[j][3][-1])) < 1.0: continue
            zz = []
            for k in (i, j):
                g = geoms[k]; s = g.project(q); c = roads[k][3]; cum = np.concatenate([[0], np.cumsum(np.hypot(*np.diff(c, axis=0).T))])
                sg = int(min(np.searchsorted(cum, s, side='right') - 1, len(c) - 2)); f = (s - cum[sg]) / max(1e-6, cum[sg + 1] - cum[sg])
                zz.append(zat(roads[k], sg, f))
            dz = abs(zz[0] - zz[1])
            if dz < 4.5:
                x, y = q.coords[0]
                def _dir(k):
                    g = geoms[k]; s = g.project(q); a_ = g.interpolate(max(0, s - 3)); b_ = g.interpolate(min(g.length, s + 3)); return math.atan2(b_.y - a_.y, b_.x - a_.x)
                ang = abs((_dir(i) - _dir(j) + math.pi / 2) % math.pi - math.pi / 2)  # 0 나란히 ~ 90° 직각
                hx = H(x, y)
                cross.append(dict(dz=round(dz, 1), ang=round(math.degrees(ang)), x=round(x), y=round(y), ll=ll(x, y), off=[round(zz[0] - hx, 1), round(zz[1] - hx, 1)],
                                  roads=[[roads[k][2], roads[k][0], roads[k][1], round(z, 1), roads[k][4] is not None] for k, z in ((i, zz[0]), (j, zz[1]))]))
cross.sort(key=lambda d: d['dz'])
# ③ spike
spike = []
for r in roads:
    if r[4] is None: continue
    c, z = r[3], r[4]
    for k in range(len(c) - 1):
        L = math.dist(c[k], c[k + 1]); dz = abs(z[k + 1] - z[k]); doff = abs((z[k + 1] - H(*c[k + 1])) - (z[k] - H(*c[k])))
        if L < 30 and doff > 1.5 and dz / max(L, 0.5) > 0.15:
            x, y = c[k]; spike.append(dict(g=round(dz / max(L, 0.5), 2), dz=round(dz, 1), L=round(L, 1), x=round(x), y=round(y), ll=ll(x, y), road=[r[2], r[0], r[1]]))
spike.sort(key=lambda d: -d['dz'])
# ④ gap
dang = [(key, L[0]) for key, L in ends.items() if len(L) == 1]
dxy = np.array([[k[0] / 10, k[1] / 10] for k, _ in dang]); dtree = STRtree(shapely.points(dxy))
gap = []; gseen = set()
for a, (key, (i, k)) in enumerate(dang):
    if roads[i][0] > 7: continue
    for bidx in dtree.query(shapely.Point(dxy[a]).buffer(5.0)):
        bidx = int(bidx)
        if bidx == a or (min(a, bidx), max(a, bidx)) in gseen: continue
        j, kk = dang[bidx][1]; dd = math.dist(dxy[a], dxy[bidx])
        if 0.3 <= dd <= 5.0 and j != i:
            gseen.add((min(a, bidx), max(a, bidx))); x, y = dxy[a]
            gap.append(dict(d=round(dd, 1), dz=round(abs(zend(roads[i], k) - zend(roads[j], kk)), 1), x=round(x), y=round(y), ll=ll(x, y), roads=[[roads[i][2], roads[i][0], roads[i][1]], [roads[j][2], roads[j][0], roads[j][1]]]))
gap.sort(key=lambda d: -d['d'])
res = dict(step=step, cross=cross, spike=spike, gap=gap)
OUT.write_text(json.dumps(res, ensure_ascii=False, indent=0), encoding='utf-8')
# 진짜 겹침: 25° 넘게 가로지르고, 교차점에서 둘 다 땅 높이(±0.7m)인 '이어지지 않은 평면 교차'(데이터에 교차점만 빠진 곳)는 뺀다
real = [d for d in cross if d['ang'] >= 25 and not all(abs(o) < 0.7 for o in d['off'])]
res['cross_real'] = len(real); OUT.write_text(json.dumps(res, ensure_ascii=False, indent=0), encoding='utf-8')
print('step >1m', len(step), '| >3m', sum(d['dz'] > 3 for d in step), '| cross <4.5m', len(cross), '| real(25°+)', len(real), '| real <2m', sum(d['dz'] < 2 for d in real),
      '| spike', len(spike), '| gap', len(gap), '→', OUT)
