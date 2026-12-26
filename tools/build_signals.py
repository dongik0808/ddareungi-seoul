"""실제 신호등·횡단보도: raw/street/tgis_signal(부착대, OA-15546)·tgis_cross(횡단보도, OA-23081) → web/data/signal/p_{px}_{py}.bin + meta.json (서울만)

  만들기: .venv/Scripts/python tools/build_signals.py   (web/data/p_*.bin 이 먼저 있어야 한다 — 도로 모양이 바뀌면 다시)

실제 자료: 횡단보도 가운데 위치·무늬(일단/이단/대각선)·보행등 유무·교차로 번호, 신호등 기둥 위치·팔 방향과 길이·등 종류(3색·4색·보행등·경보등·버스 전용)·등 수·뒷면 등.
근사: 횡단보도 길이 = 화면 차도 폭, 정지선 = 횡단보도 3.2m 앞(항공사진에서 3~5m), 신호 시간·순서(공개 자료 없음), 어느 쪽 차가 보는 등인지(팔의 오른쪽, 일방통행이면 그 방향).
코드 뜻은 자료 페이지의 '교통안전시설물 테이블 정의서(부착대)'.

형식(gzip, 리틀엔디안): u16 타일 수, 타일마다 i16 tx, i16 ty, u8 덮음(1 전부 2 일부 → 이어서 32바이트 16×16 비트), u16 ×6(교차로, 횡단보도, 정지선, 기둥, 등, 보행등)
  좌표 u16 = 타일 안 0.05m, 각 i16 = 라디안×10000, 높이 i16 = 0.1m(0x7fff 면 땅), 표시 = 1 신호 묶음(0/1) + 2 좌회전 단계 있음
  교차로 u16 x, u16 y(타일 밖이면 음수라 i32 두 개 0.1m), u8 반지름 / 횡단보도 x, y, i16 길 방향, u8 반폭 0.1m, u8 등급, i16 높이, u8 무늬(0 한 줄 1 두 줄 2 대각선)
  정지선 x, y(길 가운데), i16 차 방향, u8 반폭, u8 등급, i16 높이, u16 교차로 번호, u8 표시(+4 일방통행) / 기둥 x, y
  등 u16 기둥, i16 팔 방향, u8 팔 길이 0.1m, u8 종류(1 경보 2 3색 3 4색 5 세로 3색 보조 22 버스), u8 수 | 뒷면 수<<4, i16 차 방향, u16 교차로, u8 표시 / 보행등 u16 기둥, i16 보는 방향, u16 교차로, u8 표시
"""
import collections, gzip, json, math, re, struct, sys, warnings, zipfile
from pathlib import Path
import numpy as np, openpyxl, shapely
from shapely import STRtree
sys.path.insert(0, str(Path(__file__).parent)); warnings.simplefilter('ignore')
from street_geo import *
OUT = DATA / 'signal'
W = np.array([RC[i] <= 9 and not RF[i] & 3 for i in range(len(RC))]); GW = np.nonzero(W)[0]; WT = STRtree(RL[GW])  # 땅 위 차도만
wrap = lambda a: math.atan2(math.sin(a), math.cos(a)); adiff = lambda a, b: abs(wrap(a - b)); axd = lambda a, b: min(adiff(a, b), math.pi - adiff(a, b))
def at(r, s):  # 길 r 의 s 지점: 점, 방향, 높이
    L = RL[r]; n = L.length; q = L.interpolate(s); a, b = L.interpolate(max(0, s - 2)), L.interpolate(min(n, s + 2)); z = None
    if RZ[r] is not None: c = shapely.get_coordinates(L); d = np.r_[0, np.cumsum(np.hypot(*np.diff(c, axis=0).T))]; z = float(np.interp(s, d, RZ[r]))
    return (q.x, q.y), math.atan2(b.y - a.y, b.x - a.x), z
def roads(p, dist): return GW[WT.query(shapely.Point(p), predicate='dwithin', distance=dist)].tolist()

# ---- 1. 횡단보도
CW = []; KN = {'일단(화살표없음)': 0, '일단(화살표있음)': 0, '이단(화살표있음)': 1, '이단(화살표없음)': 1, '삼단(화살표있음)': 1, '대각선횡단보도': 2}
R = list(openpyxl.load_workbook(RAW / 'tgis_cross' / 'data.xlsx', read_only=True).worksheets[0].iter_rows(min_row=2, values_only=True)); R = [r for r in R if r[7]]
X, Y = tm('EPSG:5186', [r[7] for r in R], [r[8] for r in R]); lost = collections.Counter(); mv = []
for r, x, y in zip(R, X.tolist(), Y.tolist()):
    c = {'j': r[3], 'k': KN[r[4]], 'ped': r[5] == '유', 'x': x, 'y': y, 'seg': []}; P = shapely.Point(x, y)
    cand = [(P.distance(RL[i]) / RH[i], i) for i in roads((x, y), 14) if P.distance(RL[i]) - RH[i] < 6]
    if not cand: lost['길 없음'] += 1; continue
    _, i = min(cand); s = RL[i].project(P); q, a, z = at(i, s); c['a'] = a; half = 3.6 if c['k'] else 2
    if c['k'] == 2: c['seg'] = [(q[0], q[1], a, RH[i], int(RC[i]), z, i)]; CW.append(c); continue
    # 화면 차도 폭이 실제보다 넓어 교차로 안에 걸리면 길 따라 밖으로(6m 까지)
    s0 = s
    for _ in range(3):
        bad = None
        for j in roads(q, 14):
            if j == i or RC[j] > 6: continue
            sj = RL[j].project(shapely.Point(q)); (qx, qy), aj, _z = at(j, sj); d = math.dist(q, (qx, qy)); need = RH[j] + half + 0.4
            if axd(aj, a) > math.radians(35) and d < need and (not bad or need - d > bad[0]): bad = (need - d, qx, qy)
        if not bad: break
        sg = 1 if (q[0] - bad[1]) * math.cos(a) + (q[1] - bad[2]) * math.sin(a) > 0 else -1; s2 = s + sg * (bad[0] + 0.1)
        if abs(s2 - s0) > 6 or not 0 < s2 < RL[i].length: break
        s = s2; q, a, z = at(i, s)
    mv.append(abs(s - s0)); seg = [(q[0], q[1], a, RH[i], int(RC[i]), z, i)]; nx, ny = -math.sin(a), math.cos(a); ln = shapely.LineString([(q[0] - nx * 34, q[1] - ny * 34), (q[0] + nx * 34, q[1] + ny * 34)])
    if RF[i] & 4:  # 상하행이 따로 그려진 길: 반대 방향 차도까지 이어서
        lane = []
        for j in GW[WT.query(ln, predicate='intersects')].tolist():
            if j == i or not RF[j] & 4 or abs(int(RC[j]) - int(RC[i])) > 1: continue
            g = shapely.intersection(RL[j], ln); g = shapely.get_coordinates(g)
            if not len(g): continue
            sj = RL[j].project(shapely.Point(g[0])); qj, aj, zj = at(j, sj)
            if axd(aj, a) < math.radians(28): lane.append(((g[0][0] - q[0]) * nx + (g[0][1] - q[1]) * ny, j, qj, aj, zj))
        for sgn in (1, -1):
            edge = RH[i]
            for t, j, qj, aj, zj in sorted((l for l in lane if l[0] * sgn > 0), key=lambda l: abs(l[0])):
                if abs(t) - RH[j] - edge > 9: break
                if abs(t) < edge + 0.5: continue
                seg.append((*qj, aj, RH[j], int(RC[j]), zj, j)); edge = abs(t) + RH[j]
    c['seg'] = seg; c['x'], c['y'] = np.mean([g[0] for g in seg]).item(), np.mean([g[1] for g in seg]).item(); c['a'] = a; CW.append(c)
log('횡단보도', len(CW), '/', len(R), dict(lost), '차도 둘 이상', sum(len(c['seg']) > 1 for c in CW), '교차로 밖으로 옮김', sum(m > 0.05 for m in mv), '중앙값', round(float(np.median([m for m in mv if m > 0.05])), 1))

# ---- 2. 신호등 부착대
z = zipfile.ZipFile(RAW / 'tgis_signal' / 'data.zip'); f = z.read('A057_L.dbf'); N, hl, rl = struct.unpack('<IHH', f[4:12]); F = {}; o = 1
for i in range(32, hl - 1, 32):
    if f[i] == 13: break
    F[f[i:i + 11].split(b'\0')[0].decode()] = (o, f[i + 16]); o += f[i + 16]
num1 = lambda v: float(re.findall(r'-?\d+\.?\d*', v)[-1]); A = []; ink = collections.Counter()
for i in range(N):
    r = f[hl + i * rl:hl + (i + 1) * rl]; g = lambda k: r[F[k][0]:F[k][0] + F[k][1]].decode('cp949', 'replace').strip()
    if g('EVE_CDE') in ('2', '3') or g('FRM_CDE') == '3': continue
    try: A.append((g('A062_MGRNU') or g('MGRNU'), int(g('SNLP_KND_C')), num1(g('field_31')), num1(g('field_32')), num1(g('field_33')), num1(g('field_34')), float(g('field_35')), int(g('field_36') or 1), int(g('field_37') or 0)))
    except (ValueError, IndexError): ink['읽지 못함'] += 1
x0, y0 = tm('EPSG:5186', [a[2] for a in A], [a[3] for a in A]); x1, y1 = tm('EPSG:5186', [a[4] for a in A], [a[5] for a in A]); P0 = np.stack([x0, y0], 1); P1 = np.stack([x1, y1], 1); conv = math.radians(0.0)
Q, ok = push(P0, 0.45); moved = np.hypot(*(Q - P0).T); ib = inside_bld(Q); good = ok & ~ib & (moved < 6)
log('부착대', len(A), dict(ink), '밀어낸 것', int((moved > .01).sum()), '중앙값', round(float(np.median(moved[moved > .01])), 1), '못 쓰는 자리', int((~good).sum()))
VEH = {1: 1, 2: 2, 3: 3, 5: 5, 6: 5, 10: 5, 22: 22, 12: 1, 13: 1, 16: 1, 18: 1, 19: 1, 20: 1}
H_, PD = [], []; agree = collections.Counter(); face = collections.Counter()
for i, a in enumerate(A):
    if not good[i]: continue
    if a[1] in (7,): PD.append((i, a)); continue
    k = VEH.get(a[1])
    if not k: face['안 쓰는 종류'] += 1; continue
    arm = math.atan2(*(P1[i] - P0[i])[::-1]) if math.dist(P0[i], P1[i]) > 0.5 else math.radians(a[6]); d = arm - math.pi / 2; tip = P1[i]; best = None
    for j in roads(tip, 12):
        pt = shapely.Point(tip); e = pt.distance(RL[j]) - RH[j]; (qx, qy), aj, _z = at(j, RL[j].project(pt))
        if e < 5 and axd(aj, d) < math.radians(38) and (best is None or e < best[0]): best = (e, j, aj)
    if best:
        _, j, aj = best
        if RF[j] & 4: agree[adiff(aj, d) < math.pi / 2] += 1; d2 = aj
        else: d2 = aj if adiff(aj, d) < math.pi / 2 else wrap(aj + math.pi)
        d = d2; face['길에 맞춤'] += 1
    else: face['팔 직각'] += 1
    v = tip - Q[i]; ln = math.hypot(*v)
    if k == 5 or ln < 1.2: arm2, ln = d + math.pi / 2, 0.0 if k == 5 or ln < 0.3 else 1.2
    else: arm2 = math.atan2(v[1], v[0])
    H_.append({'i': i, 'p': a[0], 'q': Q[i], 'tip': tip, 'arm': arm2, 'len': min(ln, 16), 'k': k, 'n': max(1, min(a[7], 4)), 'b': min(a[8], 4), 'd': wrap(d), 'r': best[1] if best else None})
log('차량등', len(H_), dict(collections.Counter(h['k'] for h in H_)), dict(face), '일방통행 길에서 팔 오른쪽 규칙과 같은 방향', dict(agree), '보행등', len(PD))

# ---- 3. 교차로 묶음: 자료의 교차로 번호 + 가까운 차량등
S = [c for c in CW if c['ped'] and c['k'] != 2]; J = collections.defaultdict(lambda: {'cw': [], 'h': [], 'dia': 0})
for c in S: J[c['j']]['cw'].append(c)
for c in CW:
    if c['k'] == 2 and c['j'] in J: J[c['j']]['dia'] = 1
ST_ = STRtree(shapely.points([(c['x'], c['y']) for c in S])); MOV = [h for h in H_ if h['k'] != 1]
q = ST_.query_nearest(shapely.points([h['tip'] for h in MOV]), all_matches=False, max_distance=45, return_distance=False); has = dict(zip(q[0].tolist(), q[1].tolist())); rest = []
for i, h in enumerate(MOV): (J[S[has[i]]['j']]['h'] if i in has else rest).append(h)
used = [False] * len(rest); RT = STRtree(shapely.points([h['tip'] for h in rest])); nn = 0
for i, h in enumerate(rest):
    if used[i]: continue
    g = [j for j in RT.query(shapely.Point(h['tip']), predicate='dwithin', distance=38).tolist() if not used[j]]
    for j in g: used[j] = True
    J[f'x{nn}']['h'] = [rest[j] for j in g]; nn += 1
# 화면 도로 그래프의 갈림점(차도 끝점 셋 이상)
E = collections.defaultdict(list)
for i in GW.tolist():
    c = shapely.get_coordinates(RL[i])
    for p, b in ((c[0], c[1]), (c[-1], c[-2])): E[(round(p[0], 1), round(p[1], 1))].append((i, math.atan2(b[1] - p[1], b[0] - p[0])))
ND = [(p, e) for p, e in E.items() if len([1 for i, _ in e if RC[i] <= 6]) >= 3]; NT = STRtree(shapely.points([p for p, _ in ND]))
STOP, CTL = [], []; how = collections.Counter(); ids = {}
for jid, j in J.items():
    cs = j['cw']; dirs = [h['d'] for h in j['h']]
    if not cs and len(dirs) < 2: how['등 하나뿐'] += 1; continue
    pts = [(c['x'], c['y']) for c in cs] or [tuple(h['tip']) for h in j['h']]; hull = shapely.MultiPoint(pts).convex_hull.buffer(6 if len(cs) > 2 else 16 if cs else 8); nd = [ND[i] for i in NT.query(hull, predicate='intersects').tolist()]
    cx, cy = np.mean([p for p, _ in nd], 0).tolist() if nd and (len(cs) > 1 or not cs) else np.mean(pts, 0).tolist()
    big = max(cs, key=lambda c: sum(g[3] for g in c['seg'])) if cs else None; ax = big['a'] if big else dirs[0]
    ids[jid] = n = len(CTL); left = int(any(h['k'] == 3 for h in j['h']) and len(j['cw']) + len(j['h']) > 2); mine = []
    fl = lambda a: (0 if abs(math.cos(a - ax)) > 0.7071 else 1) | left * 2
    if len({fl(a) & 1 for a in [c['a'] for c in cs] + dirs}) < 2: left = 0
    for c in cs:
        for gx, gy, a, hw, cl, zz, i in c['seg']:
            for d in ((a,) if RF[i] & 4 else (a, a + math.pi)):
                inb = (cx - c['x']) * math.cos(d) + (cy - c['y']) * math.sin(d)
                if len(cs) == 1 and (not nd or abs(inb) < 6): go = not dirs or any(adiff(d, e) < 0.7 for e in dirs) or not nd
                else: go = inb > 0
                if not go: continue
                back = (3.4 if c['k'] else 2) + 3.2; mine.append((gx - math.cos(d) * back, gy - math.sin(d) * back, wrap(d), hw, cl, zz, n, fl(d) | (4 if RF[i] & 4 else 0)))
    m0 = len(mine)
    for h in j['h']:  # 횡단보도 자료가 없는 접근로: 등이 보는 길에서 교차로 앞
        if any(adiff(h['d'], m[2]) < 0.95 for m in mine) or h['r'] is None: continue
        hw = max([RH[i] for p, e in nd for i, a in e if axd(a, h['d']) > 0.6] or [0])
        if not hw: how['가로지르는 길 없음'] += 1; continue
        t = (cx - math.cos(h['d']) * (hw + 4.5), cy - math.sin(h['d']) * (hw + 4.5)); best = None
        for i in roads(t, 12):
            pt = shapely.Point(t); qq, a, zz = at(i, RL[i].project(pt)); e = pt.distance(RL[i])
            if axd(a, h['d']) < 0.35 and (not RF[i] & 4 or adiff(a, h['d']) < 1) and (best is None or e < best[0]): best = (e, i, qq, a if adiff(a, h['d']) < 1.57 else wrap(a + math.pi), zz)
        if best: _, i, qq, a, zz = best; mine.append((*qq, a, RH[i], int(RC[i]), zz, n, fl(a) | (4 if RF[i] & 4 else 0)))
    how['횡단보도 정지선'] += m0; how['등만 있는 정지선'] += len(mine) - m0; how['교차로' if nd else '길 중간'] += 1; STOP += mine
    CTL.append((cx, cy, min(60, max([math.dist((cx, cy), p) for p in pts]) + 2) if nd else 0, left, ax)); j['n'] = n; j['fl'] = fl
log('신호 묶음', len(CTL), dict(how))
# ---- 4. 등·보행등을 묶음에
HD, PH = [], []; poles, pi = [], {}
def pole(i, key):
    if key not in pi: pi[key] = len(poles); poles.append(Q[i])
    return pi[key]
hj = {id(h): j for j in J.values() if 'n' in j for h in j['h']}
for h in H_:
    j = hj.get(id(h))
    if h['k'] != 1 and not j: how['묶음 없는 등'] += 1; continue
    HD.append((pole(h['i'], h['p']), h['arm'], h['len'], h['k'], h['n'], h['b'], h['d'], j['n'] if j else 0, (j['fl'](h['d']) & 1 | CTL[j['n']][3] * 2) if j else 0))
rel = collections.Counter(); SX = STRtree([shapely.LineString([(g[0] - math.sin(g[2]) * g[3], g[1] + math.cos(g[2]) * g[3]), (g[0] + math.sin(g[2]) * g[3], g[1] - math.cos(g[2]) * g[3])]) for c in S for g in c['seg']]); own = [c for c in S for _ in c['seg']]; sgs = [g for c in S for g in c['seg']]
for i, a in PD:
    # 보행등은 건너편에서 보이게 횡단보도를 따라 길 쪽을 본다. 모퉁이 기둥은 자료의 각도로 어느 횡단보도인지 고른다
    c = [(shapely.Point(Q[i]).distance(SX.geometries[k]), k) for k in SX.query(shapely.Point(Q[i]), predicate='dwithin', distance=13).tolist()]
    if not c: rel['횡단보도 없음'] += 1; continue
    th = math.radians(a[6]); best = None
    for dd, k in c:
        g = sgs[k]; f = wrap(g[2] + math.pi / 2); s = 1 if (g[0] - Q[i][0]) * math.cos(f) + (g[1] - Q[i][1]) * math.sin(f) > 0 else -1; f = wrap(f if s > 0 else f + math.pi); sc = dd + 6 * axd(th, g[2])
        if best is None or sc < best[0]: best = (sc, k, f, wrap(th - f))
    rel[int(round(math.degrees(best[3]) / 45)) * 45 % 360] += 1; j = J[own[best[1]]['j']]
    if 'n' in j: PH.append((pole(i, a[0]), best[2], j['n'], j['fl'](sgs[best[1]][2]) & 1 | CTL[j['n']][3] * 2))
log('등', len(HD), '보행등', len(PH), '자료 각도 - 건너편 방향', dict(rel.most_common(6)), '기둥', len(poles), {k: how[k] for k in ('묶음 없는 등', '가로지르는 길 없음')})

# ---- 5. 쓰기
adm = json.load(open(next((ROOT / 'raw' / 'admdong').glob('*.geojson')), encoding='utf-8')); SE = shapely.union_all([shapely.make_valid(shapely.geometry.shape(f['geometry'])) for f in adm['features'] if f['properties'].get('sidonm') == '서울특별시'])
SE = shapely.transform(SE, lambda c: np.stack(ll(c[:, 0], c[:, 1]), 1)); shapely.prepare(SE)
T = collections.defaultdict(lambda: [[] for _ in range(6)]); tk = lambda x, y: (math.floor(x / 1000), math.floor(y / 1000))
for n, c in enumerate(CTL):
    if c[2]:
        for tx in range(math.floor((c[0] - c[2]) / 1000), math.floor((c[0] + c[2]) / 1000) + 1):
            for ty in range(math.floor((c[1] - c[2]) / 1000), math.floor((c[1] + c[2]) / 1000) + 1): T[(tx, ty)][0].append(c)
for c in CW:
    for g in c['seg']: T[tk(*g[:2])][1].append((g, c['k']))
for s in STOP: T[tk(*s[:2])][2].append(s)
lp = {}
for n, p in enumerate(poles): t = T[tk(*p)]; lp[n] = (t, len(t[3])); t[3].append(p)
for h in HD: t, i = lp[h[0]]; t[4].append((i, *h[1:]))
for h in PH: t, i = lp[h[0]]; t[5].append((i, *h[1:]))
xy = lambda p, t: struct.pack('<HH', *[max(0, min(19999, round((v - 1000 * o) * 20))) for v, o in zip(p[:2], t)]); an = lambda a: struct.pack('<h', round(wrap(a) * 1e4)); zz = lambda v: struct.pack('<h', 0x7fff if v is None else round(v * 10))
packs = collections.defaultdict(list)
for t in TILES:
    box = shapely.box(t[0] * 1000, t[1] * 1000, t[0] * 1000 + 1000, t[1] * 1000 + 1000)
    if SE.contains(box): cov = b'\x01'
    elif SE.intersects(box):
        g = shapely.points([(t[0] * 1000 + (i + .5) * 62.5, t[1] * 1000 + (j + .5) * 62.5) for j in range(16) for i in range(16)]); cov = b'\x02' + np.packbits(shapely.contains(SE, g), bitorder='little').tobytes()
    else: continue
    packs[(t[0] // 8, t[1] // 8)].append((t, cov))
OUT.mkdir(exist_ok=True); [f.unlink() for f in OUT.glob('p_*.bin')]; tot = 0
for (px, py), tl in packs.items():
    b = bytearray(struct.pack('<H', len(tl)))
    for t, cov in tl:
        d = T.get(t) or [[]] * 6; b += struct.pack('<hh', *t) + cov + struct.pack('<6H', *map(len, d))
        for c in d[0]: b += struct.pack('<iiB', round(c[0] * 10), round(c[1] * 10), round(c[2]))
        for g, k in d[1]: b += xy(g, t) + an(g[2]) + struct.pack('<BB', round(g[3] * 10), g[4]) + zz(g[5]) + struct.pack('<B', k)
        for s in d[2]: b += xy(s, t) + an(s[2]) + struct.pack('<BB', round(s[3] * 10), s[4]) + zz(s[5]) + struct.pack('<HB', s[6], s[7])
        for p in d[3]: b += xy(p, t)
        for h in d[4]: b += struct.pack('<H', h[0]) + an(h[1]) + struct.pack('<BBB', round(h[2] * 10), h[3], h[4] | h[5] << 4) + an(h[6]) + struct.pack('<HB', h[7], h[8])
        for h in d[5]: b += struct.pack('<H', h[0]) + an(h[1]) + struct.pack('<HB', h[2], h[3])
    z = gzip.compress(bytes(b), 9, mtime=0); (OUT / f'p_{px}_{py}.bin').write_bytes(z); tot += len(z)
(OUT / 'meta.json').write_text(json.dumps({'packs': [f'{a}_{b}' for a, b in packs]}, separators=(',', ':')), encoding='utf-8', newline='\n')
log('묶음', len(packs), f'{tot / 1e6:.2f}MB', '정지선', len(STOP), '타일당 최대 등', max(len(v[4]) for v in T.values()), '보행등', max(len(v[5]) for v in T.values()))
