"""수도권 지하철 역·노선·출구 → web/data/subway.bin (gzip JSON). 계획·출처는 docs/transit_plan.md 3·4단계.

입력(raw/, git 제외):
  osm_rail.json   (tools/fetch_osm_rail.py)   노선 relation(방향·계통별, PTv2) + 정차 위치 노드 + 선로 way 모양(터널·다리·layer)
  osm_subway.json (tools/fetch_osm_subway.py) 승강장 면, 출입구, 승강기, 지하상가, 광장
  subway/seoul_depth.csv   서울교통공사 역사심도정보(OA-13305): 1~8호선 정거장 깊이(고가는 음수=높이)·층수·승강장 형식
  subway/seoul_runtime.csv 서울교통공사 역간거리 및 소요시간(OA-12034)
  building.parquet         Overture 건물(출구가 건물 안이면 건물 일체형)

규칙(데이터가 없을 때 쓰는 추정은 전부 est 표시 → 화면에 '추정'):
  · 문 열림 방향: 그 방향 정차 위치(그 열차가 서는 선로)에서 가장 가까운 나란한 OSM 승강장 면이 진행 방향 왼쪽/오른쪽 어디인지.
    승강장 면이 없으면 형식(섬식=두 선로 사이, 상대식=바깥)과 두 방향 정차 위치의 좌우로, 그것도 없으면 노선 통행 방향 기본값(코레일 계열 좌측통행).
  · 승강장 형식: 서울교통공사 표 → OSM 승강장 면 배치(선로 사이 하나 = 섬식, 바깥 둘 = 상대식) → 두 선로 간격(8m 넘으면 섬식).
  · 깊이: 서울교통공사 표 → 선로 layer(-1 10m, 한 층마다 +6m) → 노선 기본값. 고가·지상은 다리·지상 선로로.
  · 배차: 노선별 출퇴근·낮·밤 간격 추정(시간표 파일이 공개돼 있지 않음 — 서울 열린데이터 시간표 API 키가 생기면 교체).
  · 역 사이 소요: 서울교통공사 표(1~8호선), 나머지는 선로 길이 ÷ 노선 평균 주행 속도 + 정차 30초.
"""
import csv, gzip, io, json, math, os, re, sys, collections
from pathlib import Path
import numpy as np
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
import rail_lines
RAW, OUT = ROOT / 'raw', ROOT / 'web' / 'data'
LON0, LAT0, KX, KY = 126.978, 37.5665, 88347.0513811904, 110988.26323891376
P = lambda lon, lat: ((lon - LON0) * KX, (lat - LAT0) * KY)
from region import W, S, E, N
BX0, BY0 = P(W, S); BX1, BY1 = P(E, N)

def code_of(t):
    c = rail_lines.line_code(t)
    nm = t.get('name') or ''
    if not c and t.get('route') == 'subway' and (t.get('ref') or '') == '1' and '수도권 전철 1호선' in nm: c = '1'  # 경인선 계통(이름에 '인천')
    if not c and (t.get('ref') == '경강' or '경강선' in nm): c = 'KK'
    return c

# 노선별 기본값: 칸 수, 칸 길이 m, 평균 주행 속도 m/s, 배차(출퇴근·낮·밤 분), 좌측통행(코레일 계열), 기본 깊이 m
LINE = {
    '1': (10, 20, 14, (4, 8, 12), True, 12), '2': (10, 20, 11.5, (2.5, 5, 8), False, 15), '3': (10, 20, 11.5, (3.5, 6, 9), False, 18),
    '4': (10, 20, 11.5, (3, 6, 9), False, 18), '5': (8, 20, 11.5, (3, 6, 9), False, 20), '6': (8, 20, 11, (4, 7, 10), False, 22),
    '7': (8, 20, 11.5, (3, 6, 9), False, 22), '8': (6, 20, 11, (4, 7, 10), False, 20), '9': (6, 20, 12, (3.5, 6, 10), False, 22),
    'GJ': (8, 20, 14, (8, 15, 20), True, 12), 'SB': (6, 20, 13, (4, 8, 12), True, 18), 'SS': (6, 20, 16, (4, 6, 10), False, 30),
    'AR': (6, 20, 17, (6, 12, 15), False, 20), 'GA': (8, 20, 28, (10, 15, 20), False, 45), 'GC': (8, 20, 15, (10, 20, 25), True, 0),
    'WS': (4, 20, 15, (10, 15, 20), False, 15), 'UI': (2, 13, 9.5, (3, 5, 8), False, 18), 'SL': (3, 13, 9.5, (3, 5, 8), False, 20),
    'GG': (2, 13, 10, (3, 5, 8), False, 18), 'I1': (8, 18, 10.5, (4, 7, 10), False, 15), 'I2': (2, 18, 10, (4, 6, 10), False, 18),
    'EV': (1, 13, 10, (4, 6, 10), False, -8), 'KK': (4, 20, 15, (8, 15, 20), True, 15),
}
EXP_HW = (15, 20, 30)  # 급행 계통 배차 추정(분)

def norm(nm): return rail_lines.norm(nm)
def alts(nm): return rail_lines.alts(nm)
def log(*a): print(*a, flush=True)

# ---------------------------------------------------------------- 서울교통공사 표
def read_csv(p):
    b = open(p, 'rb').read()
    for enc in ('utf-8-sig', 'cp949'):
        try: return list(csv.DictReader(io.StringIO(b.decode(enc))))
        except UnicodeDecodeError: pass
DEPTH = {}
for r in read_csv(RAW / 'subway' / 'seoul_depth.csv'):
    for a in alts(r['역명']): DEPTH[(r['호선'], a)] = r
RUNT = {}  # (호선, 이름a, 이름b) → 초(양방향)
rows = read_csv(RAW / 'subway' / 'seoul_runtime.csv')
for i in range(1, len(rows)):
    a, b = rows[i - 1], rows[i]
    if a['호선'] != b['호선']: continue
    m, s = b['소요시간'].split(':'); sec = int(m) * 60 + int(s)
    for x in alts(a['역명']):
        for y in alts(b['역명']): RUNT[(b['호선'], x, y)] = RUNT[(b['호선'], y, x)] = sec
log('seoul depth', len(DEPTH), 'runtime pairs', len(RUNT) // 2)

# ---------------------------------------------------------------- OSM 노선
d = json.load(open(RAW / 'osm_rail.json', encoding='utf-8'))
NODES = {e['id']: e for e in d['elements'] if e['type'] == 'node'}
WAYS = {e['id']: e for e in d['elements'] if e['type'] == 'way' and e.get('geometry')}
RELS = [e for e in d['elements'] if e['type'] == 'relation' and code_of(e.get('tags') or {})]

def wflag(t):
    t = t or {}; lay = t.get('layer') or t.get('level') or '0'
    try: lay = float(str(lay).split(';')[0])
    except ValueError: lay = 0
    if t.get('tunnel') in ('yes', 'building_passage', 'covered') or lay < 0: return 2, lay
    if t.get('bridge') in ('yes', 'viaduct') or lay > 0: return 1, lay
    return 0, lay

def chain(rel):
    """relation 의 선로 way 를 순서대로 이어 한 줄(점, 점마다 다음 구간 flag·layer)."""
    segs = []
    for m in rel['members']:
        if m['type'] != 'way' or (m.get('role') or '') not in ('', 'route', 'forward', 'backward'): continue
        w = WAYS.get(m['ref'])
        if not w: continue
        segs.append(([P(g['lon'], g['lat']) for g in w['geometry']], wflag(w.get('tags'))))
    if not segs: return None
    pts, fl = [], []
    for i, (g, f) in enumerate(segs):
        if not pts:
            if len(segs) > 1:  # 첫 way 방향: 다음 way 에 가까운 끝이 뒤로
                n0, n1 = segs[1][0][0], segs[1][0][-1]
                dS = min(math.dist(g[0], n0), math.dist(g[0], n1)); dE = min(math.dist(g[-1], n0), math.dist(g[-1], n1))
                if dS < dE: g = g[::-1]
            pts += g; fl += [f] * len(g); continue
        if math.dist(pts[-1], g[-1]) < math.dist(pts[-1], g[0]): g = g[::-1]
        if math.dist(pts[-1], g[0]) < 0.5: g = g[1:]
        pts += g; fl += [f] * len(g)
    return np.array(pts), fl

def project(pts, cum, q, s_min):
    """점 q 를 선 위로(구간 시작 거리 s_min-30 이후만) → (s, 거리, 구간 번호)"""
    best = None
    for i in range(len(pts) - 1):
        if cum[i + 1] < s_min - 30: continue
        a, b = pts[i], pts[i + 1]; ab = b - a; L2 = float(ab @ ab) or 1e-9
        f = max(0.0, min(1.0, float((q - a) @ ab) / L2)); c = a + ab * f; dd = float(np.hypot(*(q - c)))
        if best is None or dd < best[1] - 1e-6: best = (cum[i] + f * math.sqrt(L2), dd, i)
    return best

stations = []  # {n, alts, pos: [(x, y)], codes}
def station_for(nm, x, y):
    al = alts(nm)
    best = None
    for i, s in enumerate(stations):
        if al & s['alts']:
            dd = math.hypot(s['x'] - x, s['y'] - y)
            if dd < 800 and (best is None or dd < best[0]): best = (dd, i)
    if best: return best[1]
    stations.append({'n': norm(nm) or nm, 'alts': set(al), 'x': x, 'y': y, 'pos': []})
    return len(stations) - 1

rels = []
for r in RELS:
    t = r['tags']; c = code_of(t)
    ch = chain(r)
    if ch is None: continue
    pts, fl = ch
    cum = np.concatenate([[0], np.cumsum(np.hypot(*np.diff(pts, axis=0).T))])
    stops, s_prev = [], -1e9
    for m in r['members']:
        if m['type'] != 'node' or not m['role'].startswith('stop'): continue
        n = NODES.get(m['ref'])
        if not n: continue
        nt = n.get('tags') or {}; nm = nt.get('name') or nt.get('name:ko') or ''
        if not nm: continue
        q = np.array(P(n['lon'], n['lat']))
        pr = project(pts, cum, q, s_prev)
        if pr is None or pr[1] > 60: continue
        if stops and pr[0] <= s_prev + 1: continue
        s_prev = pr[0]
        si = station_for(nm, float(q[0]), float(q[1]))
        stops.append({'st': si, 's': pr[0], 'q': q, 'seg': pr[2], 'node': n['id']})
    if len(stops) < 2: continue
    # 범위 안 구간만: 지도 밖 정차역이 앞뒤로 이어지면 잘라낸다(범위 밖 2km 여유)
    inb = [BX0 - 2000 <= s['q'][0] <= BX1 + 2000 and BY0 - 2000 <= s['q'][1] <= BY1 + 2000 for s in stops]
    if not any(inb): continue
    k0 = inb.index(True); k1 = len(inb) - 1 - inb[::-1].index(True)
    stops = stops[k0:k1 + 1]
    if len(stops) < 2: continue
    nm = t.get('name') or ''
    rels.append({'c': c, 'name': nm, 'exp': bool(re.search(r'급행|특급|직통', nm)) or t.get('service') == 'express',
                 'pts': pts, 'fl': fl, 'cum': cum, 'stops': stops, 'from': t.get('from'), 'to': t.get('to'), 'id': r['id']})
    for s in stops: stations[s['st']]['pos'].append((c, s['q'], rels[-1], s))
log('relations', len(rels), 'stations', len(stations))

# ---------------------------------------------------------------- OSM 역 주변 자료
sd = json.load(open(RAW / 'osm_subway.json', encoding='utf-8'))['elements']
def geom_xy(e):
    if e['type'] == 'way' and e.get('geometry'): return np.array([P(g['lon'], g['lat']) for g in e['geometry'] if g])
    if e['type'] == 'relation':  # 멀티폴리곤 바깥 고리: 여러 way 로 나뉜 것을 끝점끼리 이어 가장 큰 고리 하나
        segs = [[P(g['lon'], g['lat']) for g in m['geometry'] if g] for m in e.get('members', []) if m.get('role') in ('outer', '') and m.get('geometry')]
        rings = []
        while segs:
            ring = segs.pop(0)
            for _ in range(len(segs) + 1):
                if np.hypot(*np.subtract(ring[0], ring[-1])) < 0.5: break
                for i, sg in enumerate(segs):
                    if np.hypot(*np.subtract(sg[0], ring[-1])) < 0.5: ring += sg[1:]; segs.pop(i); break
                    if np.hypot(*np.subtract(sg[-1], ring[-1])) < 0.5: ring += sg[-2::-1]; segs.pop(i); break
                else: break
            rings.append(ring)
        if rings:
            r = max(rings, key=lambda q: abs(sum(q[i][0] * q[i - 1][1] - q[i - 1][0] * q[i][1] for i in range(len(q)))))
            return np.array(r)
    return None
def level_of(t):
    for k in ('level', 'layer'):
        v = t.get(k)
        if v:
            try: return float(re.split('[;,]', str(v))[0])
            except ValueError: pass
    return None
PLAT, ENTR, ELEV, MALL, SQUARE = [], [], [], [], []
for e in sd:
    t = e.get('tags') or {}
    if e['type'] == 'node':
        if t.get('railway') in ('subway_entrance', 'train_station_entrance') or (('entrance' in t) and ('subway' in t or 'railway' in t)):
            ENTR.append((np.array(P(e['lon'], e['lat'])), t))
        elif t.get('highway') == 'elevator': ELEV.append(np.array(P(e['lon'], e['lat'])))
        continue
    g = geom_xy(e)
    if g is None or len(g) < 3: continue
    if t.get('railway') == 'platform' or t.get('public_transport') == 'platform': PLAT.append((g, t))
    elif t.get('shop') == 'mall' or re.search('지하상가|지하쇼핑|지하도상가', t.get('name') or ''):
        lv = level_of(t); nm = t.get('name') or ''
        if (lv is not None and lv < 0) or re.search('지하', nm) or t.get('location') == 'underground': MALL.append((g, nm))
    elif t.get('place') == 'square' or (t.get('highway') == 'pedestrian' and t.get('area') == 'yes'): SQUARE.append(g)
log('platforms', len(PLAT), 'entrances', len(ENTR), 'elevators', len(ELEV), 'underground malls', len(MALL), [m[1] for m in MALL][:20], 'squares', len(SQUARE))

import shapely
from shapely.geometry import Polygon, Point
def poly(g):
    try:
        p = Polygon(g)
        return p if p.is_valid else p.buffer(0)
    except Exception: return None
PLAT_P = [(poly(g), t) for g, t in PLAT]; PLAT_P = [(p, t) for p, t in PLAT_P if p is not None and not p.is_empty]
MALL_P = [(poly(g), nm) for g, nm in MALL]; MALL_P = [(p, nm) for p, nm in MALL_P if p is not None and not p.is_empty and p.area > 300]
SQ_P = [p for p in (poly(g) for g in SQUARE) if p is not None and not p.is_empty and p.area > 400]
plat_tree = shapely.STRtree([p for p, _ in PLAT_P]); mall_tree = shapely.STRtree([p for p, _ in MALL_P]) if MALL_P else None
sq_tree = shapely.STRtree(SQ_P)

def rect_of(p):
    """승강장 면 → (가운데 x, y, 긴 축 각도, 길이, 폭)"""
    r = p.minimum_rotated_rectangle; c = list(r.exterior.coords)[:4]
    e1 = (c[1][0] - c[0][0], c[1][1] - c[0][1]); e2 = (c[2][0] - c[1][0], c[2][1] - c[1][1])
    l1, l2 = math.hypot(*e1), math.hypot(*e2)
    if l1 < l2: e1, l1, l2 = e2, l2, l1
    return r.centroid.x, r.centroid.y, math.atan2(e1[1], e1[0]), l1, l2

def tangent(rel, seg):
    pts = rel['pts']; i = min(seg, len(pts) - 2); a, b = pts[max(0, i - 1)], pts[min(len(pts) - 1, i + 2)]
    v = b - a; l = float(np.hypot(*v)) or 1; return v / l

# ---------------------------------------------------------------- 역·노선별 승강장
OUT_ST = []
for si, s in enumerate(stations):
    if not s['pos']: continue
    xs = np.array([q for _, q, _, _ in s['pos']]); s['x'], s['y'] = float(xs[:, 0].mean()), float(xs[:, 1].mean())
    L = {}
    for c in sorted({c for c, _, _, _ in s['pos']}, key=lambda c: rail_lines.ORDER.index(c) if c in rail_lines.ORDER else 99):
        ps = [(q, rel, st) for cc, q, rel, st in s['pos'] if cc == c]
        cen = np.mean([q for q, _, _ in ps], axis=0)
        # 축 방향: 각 정차의 진행 방향을 0~π 로 접어 평균
        angs = [math.atan2(*tangent(rel, st['seg'])[::-1]) % math.pi for _, rel, st in ps]
        cx_, sx_ = np.mean([math.cos(2 * a) for a in angs]), np.mean([math.sin(2 * a) for a in angs]); ang = math.atan2(sx_, cx_) / 2
        ax, nx = np.array([math.cos(ang), math.sin(ang)]), np.array([-math.sin(ang), math.cos(ang)])
        offs = sorted({round(float((q - cen) @ nx) * 2) / 2 for q, _, _ in ps})
        tr = []  # 선로 가로 위치(1.5m 안은 하나)
        for o in offs:
            if not tr or o - tr[-1] > 1.5: tr.append(o)
        # 나란한 승강장 면(축 25° 안, 정차 위치 60m 안)
        cand = []
        for k in plat_tree.query(Point(cen).buffer(160)):
            p, t = PLAT_P[k]
            if p.area < 60: continue
            pcx, pcy, pa, pl, pw = rect_of(p)
            da = abs((pa - ang + math.pi / 2) % math.pi - math.pi / 2)
            v = np.array([pcx, pcy]) - cen; along, lat = float(v @ ax), float(v @ nx)
            if da < math.radians(25) and abs(along) < pl / 2 + 40 and abs(lat) < 25 and pw < 20:
                cand.append({'x': pcx, 'y': pcy, 'lat': lat, 'along': along, 'len': pl, 'w': pw})
        cars, carL, v, hw, lefthand, d0 = LINE.get(c, (6, 20, 12, (5, 8, 12), False, 15))
        plen = cars * carL + 10
        typ, typ_est = None, True
        dr = DEPTH.get((c, norm(s['n']))) or next((DEPTH.get((c, a)) for a in s['alts'] if DEPTH.get((c, a))), None)
        if dr:
            typ = {'섬식': 'island', '섬식(복합)': 'island', '상대식': 'side', '단선': 'single'}.get(dr['형식']); typ_est = typ is None
        if typ is None and cand:
            lats = sorted(x['lat'] for x in cand)
            if len(tr) >= 2 and any(min(tr) + 1 < l < max(tr) - 1 for l in lats): typ = 'island'
            elif len(tr) >= 2 and any(l < min(tr) - 1 for l in lats) and any(l > max(tr) + 1 for l in lats): typ = 'side'
            elif len(cand) == 1 and len(tr) < 2: typ = 'island' if cand[0]['w'] > 7 else 'side'
        if typ is None: typ = 'island' if len(tr) >= 2 and tr[-1] - tr[0] > 8 else 'side'
        if cand:
            plen = max(plen * 0.7, min(max(x['len'] for x in cand), plen * 1.4))
        # 깊이(승강장 바닥이 땅보다 몇 m 아래, 음수 = 고가)
        dep, dep_est, floors = None, True, None
        if dr:
            try: dep = float(dr['정거장깊이']); dep_est = False; floors = dr['층수']
            except ValueError: pass
        if dep is None:
            fls = [rel['fl'][min(st['seg'], len(rel['fl']) - 1)] for _, rel, st in ps]
            f, lay = max(fls, key=lambda x: (x[0] == 2, abs(x[1])))
            if f == 2: dep = 10 + 6 * max(0, abs(lay) - 1) if lay < 0 else d0 if d0 > 0 else 15
            elif f == 1: dep = -10
            else: dep = 0
            if c == 'GA' and f == 2: dep = max(dep, 40)
            if c == 'SS' and f == 2: dep = max(dep, 25)
        if floors is None: floors = ('B%d' % max(1, min(8, round(dep / 6 + 0.5)))) if dep > 3 else ('고가' if dep < -3 else '지상')
        L[c] = {'cx': round(float(cen[0]), 1), 'cy': round(float(cen[1]), 1), 'a': round(ang, 4), 'len': round(plen), 'typ': typ, 'te': int(typ_est),
                'dep': round(dep, 1), 'de': int(dep_est), 'fl': floors, 'tr': tr, 'pf': [[round(x['lat'], 1), round(x['along'], 1), round(x['w'], 1), round(x['len'])] for x in cand][:4],
                'lh': int(lefthand)}
    OUT_ST.append({'i': si, 'n': s['n'], 'x': round(s['x'], 1), 'y': round(s['y'], 1), 'L': L, 'ex': []})
SIDX = {s['i']: k for k, s in enumerate(OUT_ST)}
log('stations out', len(OUT_ST), 'types', collections.Counter((c, v['typ'], v['te']) for s in OUT_ST for c, v in s['L'].items() if c in '12'))

# ---------------------------------------------------------------- 통행 방향(우측/좌측) 데이터로: 같은 역 반대 방향 정차 위치가 진행 방향 왼쪽이면 우측통행
votes = collections.defaultdict(lambda: [0, 0])
for rel in rels:
    for st in rel['stops']:
        s = stations[st['st']]; tv = tangent(rel, st['seg']); nl = np.array([-tv[1], tv[0]])
        for c, q, r2, st2 in s['pos']:
            if c != rel['c'] or r2 is rel or st2['node'] == st['node']: continue
            t2 = tangent(r2, st2['seg'])
            if float(t2 @ tv) > -0.7: continue  # 반대 방향만
            o = float((q - st['q']) @ nl)
            if 2.5 < abs(o) < 30: votes[(rel['c'], st['st'])][0 if o > 0 else 1] += 1
HAND = {}  # (코드, 역) → 좌측통행?
for k, (r_, l_) in votes.items():
    if r_ != l_: HAND[k] = l_ > r_
by_code = collections.defaultdict(lambda: [0, 0])
for (c, _), lh in HAND.items(): by_code[c][int(lh)] += 1
log('handedness votes (right, left)', dict(by_code))

# ---------------------------------------------------------------- 문 열림 방향
door_src = collections.Counter()
for rel in rels:
    rel['door'] = []
    for st in rel['stops']:
        o = OUT_ST[SIDX[st['st']]]; Lc = o['L'][rel['c']]
        tv = tangent(rel, st['seg']); nl = np.array([-tv[1], tv[0]]); q = st['q']
        side, est = None, 1
        ang = Lc['a']; ax, nx = np.array([math.cos(ang), math.sin(ang)]), np.array([-math.sin(ang), math.cos(ang)])
        cen = np.array([Lc['cx'], Lc['cy']])
        if Lc['pf']:
            my = float((q - cen) @ nx)
            pf = min(Lc['pf'], key=lambda x: abs(x[0] - my))
            if abs(pf[0] - my) < 14:
                pp = cen + nx * pf[0] + ax * pf[1]; side = 'L' if float((pp - q) @ nl) > 0 else 'R'; est = 0; door_src['platform'] += 1
        if side is None and len(Lc['tr']) >= 2 and Lc['typ'] in ('island', 'side'):
            my = float((q - cen) @ nx); mid = (Lc['tr'][0] + Lc['tr'][-1]) / 2
            if abs(my - mid) > 1:
                toward_mid = 'L' if float((cen + nx * (mid - my) - cen) @ nl) > 0 else 'R'
                side = toward_mid if Lc['typ'] == 'island' else ('R' if toward_mid == 'L' else 'L'); door_src['type+tracks'] += 1
                est = Lc['te']
        if side is None:
            lh = HAND.get((rel['c'], st['st']), LINE.get(rel['c'], (0, 0, 0, 0, False))[4])
            if Lc['typ'] == 'island': side = 'R' if lh else 'L'
            else: side = 'L' if lh else 'R'
            door_src['rule'] += 1
        rel['door'].append(side + ('' if not est else '?'))
log('door side source', dict(door_src))

# ---------------------------------------------------------------- 운행: 소요 시간·배차
def runtime(rel, k):
    a, b = rel['stops'][k - 1], rel['stops'][k]
    if rel['c'] in '12345678' and len(rel['c']) == 1 and not rel['exp']:
        na, nb = stations[a['st']]['alts'], stations[b['st']]['alts']
        for x in na:
            for y in nb:
                v = RUNT.get((rel['c'], x, y))
                if v: return v + 30, 0  # 표는 주행 시간만 — 정차 30초를 더한다(2호선 한 바퀴 65분 → 약 90분)
    v = LINE.get(rel['c'], (0, 0, 12))[2]
    return (b['s'] - a['s']) / v + 30, 1
groups = collections.defaultdict(list)
for rel in rels:
    rel['t'] = [0]; est = 0
    for k in range(1, len(rel['stops'])):
        dt, e = runtime(rel, k); rel['t'].append(rel['t'][-1] + dt); est |= e
    rel['te'] = est
    groups[rel['c']].append(rel)
for c, G in groups.items():
    mx = max(len(r['stops']) for r in G)
    main = [r for r in G if not r['exp'] and len(r['stops']) >= 0.6 * mx]; br = [r for r in G if not r['exp'] and r not in main]; ex = [r for r in G if r['exp']]
    hw = LINE.get(c, (0, 0, 0, (5, 8, 12)))[3]
    for grp, base in ((main, hw), (br, tuple(max(10, h * 2) for h in hw)), (ex, EXP_HW)):
        k = max(1, len(grp) / 2)
        for r in grp: r['hw'] = [round(max(b, b * k), 1) for b in base]

# ---------------------------------------------------------------- 출구
import pyarrow.parquet as pq
ex_xy = np.array([q for q, _ in ENTR]) if ENTR else np.zeros((0, 2))
tb = pq.read_table(RAW / 'building.parquet', columns=['bbox', 'geometry', 'names', 'height'])
bb = tb['bbox'].combine_chunks()
bx0 = (bb.field('xmin').to_numpy() - LON0) * KX; bx1 = (bb.field('xmax').to_numpy() - LON0) * KX
by0 = (bb.field('ymin').to_numpy() - LAT0) * KY; by1 = (bb.field('ymax').to_numpy() - LAT0) * KY
near = np.zeros(len(bx0), bool)
if len(ex_xy):
    g = collections.defaultdict(list)
    for i, (x, y) in enumerate(ex_xy): g[(int(x // 200), int(y // 200))].append(i)
    cx = ((bx0 + bx1) / 2 // 200).astype(int); cy = ((by0 + by1) / 2 // 200).astype(int)
    keys = set(g)
    for i in range(len(bx0)):
        if (bx1[i] - bx0[i]) > 600: continue
        for ddx in (-1, 0, 1):
            if any((cx[i] + ddx, cy[i] + ddy) in keys for ddy in (-1, 0, 1)): near[i] = True; break
idx = np.nonzero(near)[0]
geoms = shapely.from_wkb(tb['geometry'].take(idx).to_numpy(zero_copy_only=False))
geoms = shapely.transform(geoms, lambda a: np.column_stack([(a[:, 0] - LON0) * KX, (a[:, 1] - LAT0) * KY]))
names = tb['names'].take(idx).to_pylist(); hts = tb['height'].take(idx).to_pylist()
btree = shapely.STRtree(geoms)
log('buildings near exits', len(idx))

exit_types = collections.Counter()
MALL_OUT = []; MALL_ID = {}
for q, t in ENTR:
    desc = t.get('description:ko') or t.get('description') or t.get('name') or ''
    m = re.match(r'\s*(.+?역)\s*(\d+(?:-\d+)?)\s*번?\s*출', desc)
    ref = (t.get('ref') or (m.group(2) if m else '')).strip()
    stname = m.group(1) if m else ''
    best = None
    for k, s in enumerate(OUT_ST):
        dd = math.hypot(s['x'] - q[0], s['y'] - q[1])
        if dd > 700: continue
        ok = stname and (alts(stname) & stations[s['i']]['alts'])
        sc = dd - (500 if ok else 0)
        if (ok or dd < 300) and (best is None or sc < best[0]): best = (sc, k)
    if best is None: continue
    s = OUT_ST[best[1]]
    pt = Point(q)
    typ, extra = 'street', ''
    hit = [k for k in btree.query(pt.buffer(0.8)) if geoms[k].distance(pt) < 0.8]
    if hit:
        k = max(hit, key=lambda k: geoms[k].area)
        nm = (names[k] or {}).get('primary') or ''
        typ, extra = 'bld', nm
    if mall_tree is not None:
        for k in mall_tree.query(pt.buffer(30)):
            if MALL_P[k][0].distance(pt) < 30:
                if k not in MALL_ID:
                    MALL_ID[k] = len(MALL_OUT); p = MALL_P[k][0]
                    pp = p if p.geom_type == 'Polygon' else max(p.geoms, key=lambda g: g.area)
                    MALL_OUT.append({'n': MALL_P[k][1], 'p': [round(v, 1) for xy in pp.simplify(1.5).exterior.coords for v in xy]})
                typ, extra = 'mall', MALL_ID[k]; break
    if typ == 'street' and re.search('지하상가|지하쇼핑', desc): typ = 'mall'
    if typ == 'street':
        for k in sq_tree.query(pt):
            if SQ_P[k].contains(pt): typ = 'plaza'; break
    elev = int(t.get('wheelchair') == 'yes' or t.get('elevator') == 'yes' or (len(ELEV) and min(math.hypot(*(e - q)) for e in ELEV) < 6))
    exit_types[typ] += 1
    s['ex'].append([ref, round(float(q[0]), 1), round(float(q[1]), 1), typ, extra, elev])
for s in OUT_ST: s['ex'].sort(key=lambda e: [int(x) if x.isdigit() else 0 for x in re.split(r'\D', e[0] or '0')])
log('exit types', dict(exit_types), 'malls used', [m['n'] for m in MALL_OUT])

# ---------------------------------------------------------------- 쓰기
def simp(pts, fl):
    """구간 flag 가 같은 덩어리마다 1m 단순화"""
    out, ofl = [], []
    i = 0
    while i < len(pts):
        j = i
        while j + 1 < len(pts) and fl[j + 1][0] == fl[i][0]: j += 1
        seg = pts[i:j + 2] if j + 1 < len(pts) else pts[i:j + 1]
        if len(seg) >= 2:
            ls = shapely.LineString(seg).simplify(1.0); cs = list(ls.coords)
        else: cs = [tuple(seg[0])]
        if out and math.dist(out[-1], cs[0]) < 0.05: cs = cs[1:]
        out += cs; ofl += [fl[i][0]] * len(cs)
        i = j + 1
    return out, ofl
R_OUT = []
for rel in rels:
    pts, ofl = simp(rel['pts'], rel['fl'])
    p = np.array(pts); cum = np.concatenate([[0], np.cumsum(np.hypot(*np.diff(p, axis=0).T))])
    # 단순화한 선 위로 정차 거리 다시
    ss = []; sp = -1e9
    for st in rel['stops']:
        pr = project(p, cum, st['q'], sp); sp = pr[0]; ss.append(round(pr[0], 1))
    R_OUT.append({'c': rel['c'], 'n': rel['name'], 'f': rel['from'] or stations[rel['stops'][0]['st']]['n'], 'to': rel['to'] or stations[rel['stops'][-1]['st']]['n'],
                  'x': int(rel['exp']), 'hw': rel['hw'], 'te': rel['te'], 'st': [SIDX[s['st']] for s in rel['stops']], 's': ss,
                  't': [round(v) for v in rel['t']], 'dr': rel['door'], 'p': [int(round(v * 2)) for xy in pts for v in xy], 'pf': ofl})
import subway_tt  # 실제 시간표(raw/subway_tt) — 있으면 계통마다 열차별 정차 시각
if (RAW / 'subway_tt' / 'tt').exists(): subway_tt.attach(R_OUT, [stations[s['i']]['alts'] for s in OUT_ST], log)
subway_tt.attach_exits(R_OUT, OUT_ST, [stations[s['i']]['alts'] for s in OUT_ST], log)  # 빠른하차 → 승강장 계단 위치
out = {'v': 1, 'made': __import__('datetime').date.today().isoformat(),
       'src': '노선·역·출구 OpenStreetMap 기여자 · 깊이·형식·역간 소요 서울교통공사(서울 열린데이터광장) · 열차 시간표 서울교통공사_열차시간표(공공데이터포털) · 건물 Overture Maps',
       'line': {c: {'cars': v[0], 'carL': v[1], 'hw': v[3], 'lh': int(v[4])} for c, v in LINE.items()},
       'st': [{k: v for k, v in s.items() if k != 'i'} for s in OUT_ST], 'rel': R_OUT, 'mall': MALL_OUT}
OUT.mkdir(parents=True, exist_ok=True)
with gzip.open(OUT / 'subway.bin', 'wb', 9) as f: f.write(json.dumps(out, ensure_ascii=False, separators=(',', ':')).encode('utf-8'))
log('wrote subway.bin', os.path.getsize(OUT / 'subway.bin'), 'stations', len(OUT_ST), 'rels', len(R_OUT), 'exits', sum(len(s['ex']) for s in OUT_ST))
