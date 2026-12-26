"""보도 시설물·신호 빌드 공용: 타일 묶음(web/data/p_*.bin)에서 화면이 그리는 차도 선·폭·높이와 건물 바닥을 읽고, 점을 차도 밖으로 밀기·가까운 길 방향 찾기를 준다.
불러오면 바로 읽는다(약 13초). RL 길 선, RH 화면 반폭, RC 등급, RF 표시, RZ 점별 높이(없으면 None), GT/GR 땅 위 길, BT 건물.
"""
import collections, csv, gzip, io, json, math, re, struct, sys, time, zipfile
from pathlib import Path
import numpy as np, openpyxl, pyarrow.parquet as pq, shapely
from pyproj import Transformer
from shapely import STRtree
sys.path.insert(0, str(Path(__file__).parent))
import tile_read

ROOT = Path(__file__).resolve().parents[1]; RAW = ROOT / 'raw' / 'street'; DATA = ROOT / 'web' / 'data'
LAT0, LON0 = 37.5665, 126.978; phi = math.radians(LAT0)
KY = 111132.92 - 559.82 * math.cos(2 * phi) + 1.175 * math.cos(4 * phi); KX = 111412.84 * math.cos(phi) - 93.5 * math.cos(3 * phi)
T0 = time.time()
if hasattr(sys.stdout, 'reconfigure'): sys.stdout.reconfigure(encoding='utf-8')
def log(*a): print(f'[{time.time() - T0:5.0f}s]', *a, flush=True)
def ll(lon, lat): return (np.asarray(lon) - LON0) * KX, (np.asarray(lat) - LAT0) * KY
def tm(code, x, y): return ll(*Transformer.from_crs(code, 4326, always_xy=True).transform(np.asarray(x, float), np.asarray(y, float)))
def num(v):
    try: return float(v)
    except (TypeError, ValueError): return math.nan

# ---- 1. 화면이 그리는 길(타일)과 건물 바닥
RWB = {1: 10.5, 2: 11, 3: 12, 4: 9, 5: 7, 6: 5, 7: 4.5, 8: 4, 9: 3.6}
_b = gzip.decompress((DATA / 'dem.bin').read_bytes()); _h = struct.unpack_from('<I', _b)[0]; DH = json.loads(_b[4:4 + _h]); DA = np.cumsum(np.frombuffer(_b, '<i2', offset=4 + _h).reshape(DH['ny'], DH['nx']).astype(float), 1) / 10
def HT(P): i = np.clip(np.round((P - [DH['x0'], DH['y0']]) / DH['step']).astype(int), 0, [DH['nx'] - 1, DH['ny'] - 1]); return DA[i[:, 1], i[:, 0]]
RP, RO, RC, RF, RZ = [], [0], [], [], []; XY, OFF = [], [0]; rn = nx = 0; TILES = set()
for f in sorted(DATA.glob('p_*.bin')):
    px, py = map(int, f.stem.split('_')[1:]); hdr, b, base = tile_read._pack(px, py); tile_read._cache.clear(); names = hdr['names']
    for key, e in hdr['tiles'].items():
        tx, ty = map(int, key.split('_')); TILES.add((tx, ty)); o = base + e[0]; n = struct.unpack_from('<I', b, o)[0]; o += 4
        for _ in range(n):
            cls, fl, nid, m = struct.unpack_from('<BBIH', b, o); o += 8
            p = np.cumsum(np.frombuffer(b, '<i2', m * 2, o).reshape(-1, 2).astype(float), 0) / 10; o += m * 4; z = np.frombuffer(b, '<i2', m, o) / 10 if fl & 33 else None; o += (m * 2 if fl & 33 else 0) + (m if fl & 64 else 0)
            if cls <= 9 and fl & 2 and m > 1:  # 지하차도: 지붕 없이 파인 구간(땅에서 6.5m 안)은 땅 위 길처럼 비킨다
                q = p + [tx * 1000, ty * 1000]; w = np.zeros(m, bool) if z is None else HT(q) - z < 6.5; i = 0
                while i < m:
                    j = i
                    while j < m and w[j]: j += 1
                    if j - i > 1: RP.append(q[i:j]); rn += j - i; RO.append(rn); RC.append(cls); RF.append(fl); RZ.append(z[i:j] if z is not None else None)
                    i = max(j, i + 1)
            if cls <= 9 and not fl & 2 and m > 1: RP.append(p + [tx * 1000, ty * 1000]); rn += m; RO.append(rn); RC.append(cls); RF.append(fl); RZ.append(z)
        n = struct.unpack_from('<I', b, o)[0]; o += 4
        for _ in range(n):
            h, kb, nid, m = struct.unpack_from('<HBIH', b, o); o += 9; nm = names[nid - 1] if nid else ''
            p = np.cumsum(np.frombuffer(b, '<i2', m * 2, o).reshape(-1, 2).astype(float), 0) / 10; o += m * 4
            if m < 3 or nm[:1] in ('\x01', '\x02') or nm[:2] == 'R|': continue  # 안뜰 구멍·공중 건물·경사로 지붕
            XY.append(p + [tx * 1000, ty * 1000]); nx += m; OFF.append(nx)
RC, RF = np.array(RC), np.array(RF); RL = shapely.linestrings(np.concatenate(RP), indices=np.repeat(np.arange(len(RC)), np.diff(RO)))
RH = np.array([RWB[c] * (0.72 if f & 4 and c <= 5 else 1.6 if c <= 2 else 1) / 2 for c, f in zip(RC, RF)])
XY = np.concatenate(XY); OFF = np.array(OFF); k = np.arange(len(OFF) - 1); src = np.empty(len(XY) + len(k), int); src[:] = -1; o2 = OFF + np.arange(len(OFF)); src[o2[1:] - 1] = OFF[:-1]; src[src < 0] = np.arange(len(XY))
BG = shapely.polygons(shapely.linearrings(XY[src], indices=np.repeat(k, np.diff(o2)))); shapely.prepare(BG); BT = STRtree(BG)
GR = np.nonzero(RF & 1 == 0)[0]; GT = STRtree(RL[GR]); AT = STRtree(RL)  # GT 땅 위 길만, AT 다리 포함
del RP, XY; log('길', len(RC), '건물', len(BG), '타일', len(TILES))

def inside_bld(P): h = np.zeros(len(P), bool); a, _ = BT.query(shapely.points(P), predicate='within'); h[a] = True; return h
def push(P, margin):
    """차도 안(가장자리 + margin 까지)에 있는 점을 밖으로. (새 좌표, 쓸 수 있나)"""
    P = P.copy(); act = np.arange(len(P)); bad = np.zeros(len(P), bool)
    for it in range(4):
        g = shapely.points(P[act]); a, r = GT.query(g, predicate='dwithin', distance=9 + margin); r = GR[r]
        d = shapely.distance(g[a], RL[r]) - RH[r]; o = np.lexsort((d, a)); a, r, d = a[o], r[o], d[o]; f = np.r_[True, a[1:] != a[:-1]] if len(a) else np.zeros(0, bool); a, r, d = a[f], r[f], d[f]
        lim = margin if it == 0 else 0.25  # 처음엔 여유까지, 다시 볼 땐 차도 안에 들어온 것만
        m = d < (0 if it == 0 else lim) - 1e-6; a, r = a[m], r[m]
        if not len(a): act = act[:0]; break
        q = shapely.get_coordinates(shapely.line_interpolate_point(RL[r], shapely.line_locate_point(RL[r], g[a]))); v = P[act[a]] - q; L = np.hypot(*v.T); z = L < 0.05
        if z.any(): v[z] = [1, 0]; L[z] = 1
        P[act[a]] = q + v / L[:, None] * (RH[r] + margin)[:, None]; act = act[a]
    bad[act] = True
    return P, ~bad
def heading(P, tree=GT, idx=GR):
    """가장 가까운 길에서: 그 쪽 차가 가는 방향(라디안), 가장자리까지 거리, 길 번호, 길 위 점"""
    r = idx[tree.query_nearest(shapely.points(P), all_matches=False, return_distance=False)[1]]; g = shapely.points(P); s = shapely.line_locate_point(RL[r], g); L = shapely.length(RL[r])
    a = shapely.get_coordinates(shapely.line_interpolate_point(RL[r], np.maximum(0, s - 2))); b = shapely.get_coordinates(shapely.line_interpolate_point(RL[r], np.minimum(L, s + 2))); q = shapely.get_coordinates(shapely.line_interpolate_point(RL[r], s))
    d = b - a; left = d[:, 0] * (P[:, 1] - q[:, 1]) - d[:, 1] * (P[:, 0] - q[:, 0]) > 0; flip = left & (RF[r] & 4 == 0); d[flip] *= -1
    return np.arctan2(d[:, 1], d[:, 0]), np.hypot(*(P - q).T) - RH[r], r, q
def thin(P, rad):  # 겹치는 점 하나만(앞의 것 우선)
    g = shapely.points(P); a, b = STRtree(g).query(g, predicate='dwithin', distance=rad); m = b < a; keep = np.ones(len(P), bool)
    near = collections.defaultdict(list)
    for i, j in zip(a[m].tolist(), b[m].tolist()): near[i].append(j)
    for i in sorted(near):
        if any(keep[j] for j in near[i]): keep[i] = False
    return keep
