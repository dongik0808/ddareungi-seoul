"""버스 노선·정류장 → web/data/bus.bin + web/data/bus/c_{cx}_{cy}.bin

입력: raw/bus (tools/fetch_bus.py: 서울 노선별 정류소·정류소 위치·노선 기본정보, 경기 BMS 경유정류소·정류소, 인천 노선별 정류장, 전국 정류장 위치)
      web/data/route.bin (build_route.py 도로 그래프) — 이 그래프 위로 정류장 사이 길을 맞춘다(지도 매칭).
실행: .venv/Scripts/python tools/build_bus.py   (build.py 와 따로, route.bin 만 있으면 된다. 정류장 쌍 길찾기는 raw/bus/pairs.pkl 에 캐시)

지도 매칭: 정류장마다 35m(없으면 80m) 안 버스가 다닐 수 있는 간선(cls ≤ 9, 공사중 제외)의 투영점 후보를 만들고
  (가로변 정류장은 진행 방향 오른쪽에 있어야 한다 — 우측 통행. 중앙차로·일방통행은 양쪽 다 허용),
  노선 정류장 순서대로 후보 사이 최단 경로(도로 길이, 생활·서비스 길 1.6배)를 비터비로 이어 고른다.
  두 정류장 사이 길이 직선의 3.5배 + 1.5km 를 넘으면 그 구간은 끊는다(데이터 오류·지도 밖 우회).

출력 형식(gzip, 리틀엔디안): uint32 헤더길이 + JSON 헤더 + 배열들(헤더 'arrays' 순서, 4바이트 정렬). 형식은 index.html loadBus() 와 같아야 한다.
"""
import collections, gzip, heapq, json, math, os, pathlib, pickle, re, struct, sys, time
import multiprocessing as mp
import numpy as np, scipy.spatial

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'tools'))
import bus_load, region

META = json.loads((ROOT / 'web/data/meta.json').read_text(encoding='utf-8'))
KX, KY, LON0, LAT0 = META['kx'], META['ky'], META['lon0'], META['lat0']
CELL = 2000  # 경로 조각 파일 격자(m)
T0 = time.time()
def log(*a): print(f'[{time.time()-T0:6.1f}s]', *a, flush=True)

# ---------------------------------------------------------------- 도로 그래프
def load_graph():
    b = gzip.decompress((ROOT / 'web/data/route.bin').read_bytes())
    hl = struct.unpack('<I', b[:4])[0]; h = json.loads(b[4:4 + hl]); o = 4 + hl; A = {}
    for k, dt, n in h['arrays']:
        A[k] = np.frombuffer(b, dtype=np.dtype(dt), count=n, offset=o); o += n * np.dtype(dt).itemsize; o += (4 - o % 4) % 4
    return A

G = None  # 작업 프로세스 공유(fork 가 없는 윈도에서는 initializer 로 다시 읽음)
def init_graph():
    global G
    A = load_graph(); ne = len(A['ea']); nn = len(A['nx'])
    X = A['nx'] / 10.0; Y = A['ny'] / 10.0
    goff = np.zeros(ne + 1, np.int64); goff[1:] = np.cumsum(A['enp'])
    zoff = np.full(ne, -1, np.int64); fl32 = (A['efl'] & 32) > 0
    cnt = np.where(fl32, A['enp'].astype(np.int64) + 2, 0); zs = np.concatenate([[0], np.cumsum(cnt)])[:-1]; zoff[fl32] = zs[fl32]
    ok = (A['ecls'] <= 9) & ((A['efl'] & 16) == 0)
    w = A['elen'].astype(np.float64) * np.where(A['ecls'] >= 8, 1.6, 1.0)
    # 방향 인접(노드 → (간선, 정방향?)), CSR
    src, dst, eid, fwd = [], [], [], []
    for d in (0, 1):
        m = ok if d == 0 else ok & ((A['efl'] & 4) == 0)
        e = np.nonzero(m)[0]
        src.append(A['ea'][e] if d == 0 else A['eb'][e]); dst.append(A['eb'][e] if d == 0 else A['ea'][e]); eid.append(e); fwd.append(np.full(len(e), d == 0))
    src = np.concatenate(src).astype(np.int64); dst = np.concatenate(dst).astype(np.int64); eid = np.concatenate(eid); fwd = np.concatenate(fwd)
    order = np.argsort(src, kind='stable'); src, dst, eid, fwd = src[order], dst[order], eid[order], fwd[order]
    start = np.searchsorted(src, np.arange(nn + 1))
    G = dict(A=A, X=X, Y=Y, goff=goff, zoff=zoff, ok=ok, w=w, start=start, dst=dst.tolist(), eid=eid.tolist(), fwd=fwd.tolist(),
             wl=w.tolist(), startl=start.tolist())
    return G

def edge_pts(e):
    A = G['A']; a, b = A['ea'][e], A['eb'][e]
    g0, g1 = G['goff'][e], G['goff'][e + 1]
    d = A['gxy'][2 * g0:2 * g1].reshape(-1, 2).astype(np.float64) / 10.0
    mid = np.cumsum(d, axis=0) + [G['X'][a], G['Y'][a]]
    P = np.vstack([[G['X'][a], G['Y'][a]], mid, [G['X'][b], G['Y'][b]]])
    z = None
    if G['zoff'][e] >= 0:
        z = A['ez'][G['zoff'][e]:G['zoff'][e] + len(P)].astype(np.float64) / 10.0
    return P, z

# ---------------------------------------------------------------- 정류장 후보
def stop_cands(stops_xy, kinds):
    """정류장마다 [(간선, 정방향?, a 에서 거리, 수직거리, 투영 x, y, 방향각)]"""
    A = G['A']; ok = np.nonzero(G['ok'])[0]
    segA, segB, segE, segD, segS = [], [], [], [], []
    for e in ok:
        P, _ = edge_pts(e)
        L = np.hypot(*np.diff(P, axis=0).T); c = np.concatenate([[0], np.cumsum(L)])
        sc = A['elen'][e] / c[-1] if c[-1] > 0 else 1
        segA.append(P[:-1]); segB.append(P[1:]); segE.append(np.full(len(L), e)); segD.append(c[:-1] * sc); segS.append(np.full(len(L), sc))
    segA = np.vstack(segA); segB = np.vstack(segB); segE = np.concatenate(segE); segD = np.concatenate(segD); segS = np.concatenate(segS)
    mid = (segA + segB) / 2; half = np.hypot(*(segB - segA).T) / 2
    tree = scipy.spatial.cKDTree(mid); hmax = half.max()
    log('stop cand segments', len(segA), 'max half', round(hmax))
    out = []
    for (x, y), k in zip(stops_xy, kinds):
        res = []
        for R in (35, 80):
            idx = tree.query_ball_point((x, y), R + min(hmax, 400))
            best = {}
            for i in idx:
                ax, ay = segA[i]; bx, by = segB[i]; dx, dy = bx - ax, by - ay; L2 = dx * dx + dy * dy
                t = 0 if L2 == 0 else max(0, min(1, ((x - ax) * dx + (y - ay) * dy) / L2))
                px, py = ax + dx * t, ay + dy * t; dist = math.hypot(x - px, y - py)
                if dist > R: continue
                e = int(segE[i]); side = (dx * (y - ay) - dy * (x - ax))  # >0 왼쪽(a→b 기준)
                s = segD[i] + t * math.sqrt(L2) * segS[i]
                ang = math.atan2(dy, dx); fl = int(A['efl'][e])
                pen = (20 if fl & 2 else 0) + (10 if (fl & 32) and not (fl & 1) else 0)  # 터널·고가 램프 위 정류장은 드물다
                for f in (True, False):
                    if not f and (fl & 4): continue
                    right = (side < 0) if f else (side > 0)
                    if not right and k != 'c' and dist > 2.0:
                        if not (fl & 4): continue
                        sc_ = dist + pen + 15  # 일방통행 왼쪽(갈라진 큰길의 반대편 차로) — 벌점
                    else: sc_ = dist + pen
                    key = (e, f)
                    if key not in best or best[key][3] > sc_:
                        best[key] = (e, f, float(s), sc_, px, py, ang if f else ang + math.pi)
            res = sorted(best.values(), key=lambda c: c[3])[:4]
            if res: break
        out.append(res)
    return out

# ---------------------------------------------------------------- 정류장 쌍 경로(작업 프로세스)
def _dij(srcs, targets, limit):
    """srcs: {node: 초기비용}, targets: set(node) → (거리, 이전(노드→(이전노드, 간선, 정방향)))"""
    start, dst, eid, fwd, wl = G['startl'], G['dst'], G['eid'], G['fwd'], G['wl']
    dist = dict(srcs); prev = {}; pq = [(c, n) for n, c in srcs.items()]; heapq.heapify(pq); left = set(targets); done = set()
    while pq and left:
        c, n = heapq.heappop(pq)
        if n in done: continue
        done.add(n); left.discard(n)
        if c > limit: break
        for j in range(start[n], start[n + 1]):
            m = dst[j]; nc = c + wl[eid[j]]
            if nc < dist.get(m, 1e18):
                dist[m] = nc; prev[m] = (n, eid[j], fwd[j]); heapq.heappush(pq, (nc, m))
    return dist, prev

def pair_job(args):
    """한 정류장 쌍(a 후보들 → b 후보들) 비용 행렬과 경로(간선 목록)"""
    ca, cb, straight = args
    A = G['A']; elen = A['elen']; limit = straight * 3.5 + 1500
    res = {}
    for i, (ea, fa, sa, *_r) in enumerate(ca):
        rem = (elen[ea] - sa) if fa else sa           # 후보에서 간선 끝까지
        head = int(A['eb'][ea] if fa else A['ea'][ea])
        wa = G['wl'][ea] / max(1e-6, elen[ea])
        tg = {}
        for j, (eb, fb, sb, *_q) in enumerate(cb):
            if eb == ea and fb == fa and ((sb >= sa) if fa else (sb <= sa)):
                res[(i, j)] = (abs(sb - sa) * wa, abs(sb - sa), [])
                continue
            tail = int(A['ea'][eb] if fb else A['eb'][eb]); tg.setdefault(tail, []).append(j)
        if not tg: continue
        dist, prev = _dij({head: rem * wa}, set(tg), limit)
        for tail, js in tg.items():
            if tail not in dist: continue
            path = []; n = tail
            while n != head:
                pn, e, f = prev[n]; path.append((e, f)); n = pn
            path.reverse()
            for j in js:
                eb, fb, sb = cb[j][0], cb[j][1], cb[j][2]
                into = sb if fb else elen[eb] - sb
                wb = G['wl'][eb] / max(1e-6, elen[eb])
                c = dist[tail] + into * wb
                L = rem + sum(float(elen[e]) for e, _ in path) + into
                if c <= limit and ((i, j) not in res or res[(i, j)][0] > c): res[(i, j)] = (c, L, path)
    return res

def _init_worker():
    init_graph()

# ---------------------------------------------------------------- 경로 점
def seg_points(ca, cb, path):
    """후보 ca → cb 를 path(간선, 정방향) 로 이은 점들 [(x, y, z|nan)]"""
    A = G['A']; elen = A['elen']; pts = []
    def piece(e, f, d0, d1):  # 간선 e 위(a 기준 거리) d0→d1 구간, f: 진행 방향
        P, z = edge_pts(e); L = np.concatenate([[0], np.cumsum(np.hypot(*np.diff(P, axis=0).T))])
        if L[-1] > 0: L = L * (elen[e] / L[-1])
        zz = z if z is not None else np.full(len(P), np.nan)
        def at(d):
            i = int(np.clip(np.searchsorted(L, d), 1, len(L) - 1)); f_ = 0 if L[i] == L[i - 1] else (d - L[i - 1]) / (L[i] - L[i - 1]); f_ = min(1, max(0, f_))
            return (P[i - 1, 0] + (P[i, 0] - P[i - 1, 0]) * f_, P[i - 1, 1] + (P[i, 1] - P[i - 1, 1]) * f_, zz[i - 1] + (zz[i] - zz[i - 1]) * f_)
        out = [at(d0)]
        idx = range(len(L)) if d1 >= d0 else range(len(L) - 1, -1, -1)
        for i in idx:
            if min(d0, d1) < L[i] < max(d0, d1): out.append((P[i, 0], P[i, 1], zz[i]))
        out.append(at(d1)); return out
    ea, fa, sa = ca[0], ca[1], ca[2]; eb, fb, sb = cb[0], cb[1], cb[2]
    if not path and ea == eb and fa == fb:
        pts += piece(ea, fa, sa, sb)
    else:
        pts += piece(ea, fa, sa, elen[ea] if fa else 0)
        for e, f in path: pts += piece(e, f, 0 if f else elen[e], elen[e] if f else 0)
        pts += piece(eb, fb, 0 if fb else elen[eb], sb)
    o = [pts[0]]
    for p in pts[1:]:
        if abs(p[0] - o[-1][0]) > 0.05 or abs(p[1] - o[-1][1]) > 0.05: o.append(p)
    return o

def simplify(P, tol=0.4):
    """Douglas-Peucker (x, y), z 는 따라감"""
    P = np.asarray(P, np.float64)
    if len(P) < 3: return P
    keep = np.zeros(len(P), bool); keep[0] = keep[-1] = True; st = [(0, len(P) - 1)]
    while st:
        a, b = st.pop(); ax, ay = P[a, :2]; bx, by = P[b, :2]; dx, dy = bx - ax, by - ay; L = math.hypot(dx, dy) or 1e-9
        seg = P[a + 1:b]
        if not len(seg): continue
        d = np.abs((seg[:, 0] - ax) * dy - (seg[:, 1] - ay) * dx) / L
        zd = np.nan_to_num(np.abs(seg[:, 2] - (P[a, 2] + (P[b, 2] - P[a, 2]) * np.arange(1, b - a) / (b - a))), nan=0)
        k = int(np.argmax(d + zd))
        if d[k] > tol or zd[k] > 0.3: keep[a + 1 + k] = True; st += [(a, a + 1 + k), (a + 1 + k, b)]
    return P[keep]

# ---------------------------------------------------------------- 메인
TYPES = ['trunk', 'branch', 'wide', 'circ', 'night', 'town', 'seat', 'express', 'gg', 'other', 'tour', 'airport']
# 배차 간격(분)·첫차·막차 추정값: 서울은 노선 기본정보, 경기는 GBIS 실제 값. 인천·GBIS 없는 경기만 유형별 추정(화면에 '추정' 표시)
EST = {'trunk': (12, '05:00', '23:00'), 'branch': (12, '05:00', '23:00'), 'wide': (20, '05:00', '23:00'), 'circ': (10, '06:00', '23:00'),
       'night': (40, '23:30', '03:30'), 'town': (12, '06:00', '23:00'), 'seat': (15, '05:00', '23:00'), 'express': (15, '05:00', '23:00'),
       'gg': (15, '05:00', '23:00'), 'other': (20, '06:00', '22:00'), 'tour': (30, '09:00', '18:00'), 'airport': (30, '05:00', '22:00')}
SKIP = re.compile(r'한강버스|공항테스트')

def _gi(g, k):
    v = str(g.get(k) or '').strip(); return int(v) if v.isdigit() else 0

def densify(P, step=3000.0):
    """한 직선이 3km 를 넘으면(고속도로 광역버스 등) 중간점을 끼운다 — 칸 파일의 0.1m int16 델타가 넘치지 않게."""
    if len(P) < 2: return P
    out = [P[0]]
    for a, b in zip(P[:-1], P[1:]):
        L = float(np.hypot(*(b[:2] - a[:2]))); n = int(L // step)
        for i in range(1, n + 1):
            t = i / (n + 1); q = a + (b - a) * t
            if np.isnan(a[2]) or np.isnan(b[2]): q[2] = np.nan
            out.append(q)
        out.append(b)
    return np.array(out)

def gb_hw(g):
    """GBIS 평일 평시 배차(분). 평시가 비면 출퇴근 배차."""
    return _gi(g, 'nPeekAlloc') or _gi(g, 'peekAlloc')

def gb_hp(g):
    """GBIS 평일 출퇴근 배차(분). 평시와 같거나 없으면 0(클라이언트가 07~09·17~19시 출발에만 쓴다)."""
    p = _gi(g, 'peekAlloc'); return p if p and p != gb_hw(g) else 0

def hm(s):
    try: h, m = str(s).split(':')[:2]; return int(h) * 60 + int(m)
    except Exception: return -1

def main():
    routes, stops = bus_load.load()
    log('loaded routes', len(routes), 'stops', len(stops))
    info = {}
    for r in bus_load._xlsx(bus_load.D / 'seoul_route_info.xlsx'):
        n = str(r['노선번호'] or '').strip()
        for k in {n, n.lstrip('0') or n}: info[k] = r
    inb = lambda s: s is not None and region.W - 0.01 <= s['lon'] <= region.E + 0.01 and region.S - 0.01 <= s['lat'] <= region.N + 0.01
    keep = []
    for r in routes:
        if SKIP.search(r['name']): continue
        seq = [s for s in r['seq'] if inb(stops.get(s))]
        if len(seq) >= 2: keep.append(r)
    used = sorted({s for r in keep for s in r['seq'] if inb(stops.get(s))})
    sidx = {s: i for i, s in enumerate(used)}
    xy = np.array([((stops[s]['lon'] - LON0) * KX, (stops[s]['lat'] - LAT0) * KY) for s in used])
    kinds = [stops[s]['kind'] for s in used]
    log('routes in region', len(keep), 'stops', len(used))
    init_graph(); log('graph ready')
    cands = stop_cands(xy, kinds); log('cands; none for', sum(1 for c in cands if not c))
    # 노선 → 지도 안 연속 구간들(정류장 인덱스 열)
    runs = []; RUNPOS = {}
    for r in keep:
        cur = []; pos = []
        for q, s in enumerate(r['seq']):
            if inb(stops.get(s)) and cands[sidx[s]]:
                if not cur or cur[-1] != sidx[s]: cur.append(sidx[s]); pos.append(q)  # 같은 정류장이 연달아 두 번(회차 표기)이면 하나로
            else:
                if len(cur) >= 2: runs.append((r, cur)); RUNPOS[len(runs) - 1] = pos
                cur = []; pos = []
        if len(cur) >= 2: runs.append((r, cur)); RUNPOS[len(runs) - 1] = pos
    pairs = sorted({(a, b) for _, c in runs for a, b in zip(c, c[1:]) if a != b})
    log('runs', len(runs), 'unique pairs', len(pairs))
    cache_p = ROOT / 'raw/bus/pairs.pkl'
    cache = pickle.loads(cache_p.read_bytes()) if cache_p.exists() else {}
    key = lambda a, b: (used[a], used[b], tuple((c[0], c[1], round(c[2], 1)) for c in cands[a]), tuple((c[0], c[1], round(c[2], 1)) for c in cands[b]))
    todo = [p for p in pairs if key(*p) not in cache]
    log('pairs to route', len(todo))
    if todo:
        jobs = [(cands[a], cands[b], float(np.hypot(*(xy[a] - xy[b])))) for a, b in todo]
        with mp.Pool(6, initializer=_init_worker) as pool:
            for i, res in enumerate(pool.imap(pair_job, jobs, chunksize=64)):
                cache[key(*todo[i])] = res
                if i % 5000 == 0: log('  routed', i, '/', len(todo))
        cache_p.write_bytes(pickle.dumps(cache))
    PR = {p: cache[key(*p)] for p in pairs}
    # 비터비: 노선 구간마다 후보 선택
    segs = {}  # (a, ci, b, cj) → seg id
    seg_list = []
    out_routes = []
    nbreak = 0
    chk = []  # 경기 BMS 정류장 사이 거리(실측 누적거리 차)와 맞춘 길 길이 비교
    for ridx, (r, run) in enumerate(runs):
        n = len(run); INF = 1e18
        bdl = [None] * n  # 경기: 앞 정류장에서 BMS 실측 거리 — 길 길이가 크게 다르면 벌점(엉뚱한 차로·우회 후보를 거른다)
        if r['dist'] and ridx in RUNPOS:
            ps = RUNPOS[ridx]; bdl = [None] + [r['dist'][ps[k]] - r['dist'][ps[k - 1]] if r['dist'][ps[k]] - r['dist'][ps[k - 1]] > 50 else None for k in range(1, n)]
        cost = [dict() for _ in range(n)]; back = [dict() for _ in range(n)]
        for i in range(len(cands[run[0]])): cost[0][i] = cands[run[0]][i][3] * 2
        pieces = []; st = 0
        k = 1
        while k < n:
            a, b = run[k - 1], run[k]
            M = PR.get((a, b), {}) if a != b else {(i, i): (0, 0, []) for i in range(len(cands[a]))}
            for j in range(len(cands[b])):
                best = (INF, None)
                for i, c0 in cost[k - 1].items():
                    m = M.get((i, j))
                    if m is None: continue
                    v = c0 + m[0] + cands[b][j][3] * 2
                    if bdl[k]: v += 1.5 * max(0.0, abs(m[1] - bdl[k]) - 0.15 * bdl[k])
                    if v < best[0]: best = (v, i)
                if best[1] is not None: cost[k][j] = best[0]; back[k][j] = best[1]
            if not cost[k]:  # 끊김: 앞 구간 마감, 여기서 새로 시작
                nbreak += 1
                if k - 1 > st: pieces.append((st, k - 1, cost, back))
                cost = [dict() for _ in range(n)]; back = [dict() for _ in range(n)]
                for j in range(len(cands[b])): cost[k][j] = cands[b][j][3] * 2
                st = k
            k += 1
        if n - 1 > st: pieces.append((st, n - 1, cost, back))
        for st, en, cost, back in pieces:
            j = min(cost[en], key=cost[en].get); ch = [0] * (en - st + 1); ch[-1] = j
            for k in range(en, st, -1): j = back[k][j]; ch[k - 1 - st] = j
            ids = []; seglen = []
            for k in range(st, en):
                a, b = run[k], run[k + 1]; ci, cj = ch[k - st], ch[k + 1 - st]
                kk = (a, ci, b, cj)
                if kk not in segs:
                    m = (PR.get((a, b), {}) if a != b else {(ci, ci): (0, 0, [])}).get((ci, cj))
                    segs[kk] = len(seg_list); seg_list.append((a, b, cands[a][ci], cands[b][cj], m[2] if m else [], m[1] if m else 0))
                ids.append(segs[kk])
                if r['dist'] and ridx in RUNPOS:
                    q0, q1 = RUNPOS[ridx][k], RUNPOS[ridx][k + 1]; bd = r['dist'][q1] - r['dist'][q0]
                    if bd > 50: chk.append((seg_list[segs[kk]][5], bd))
            out_routes.append(dict(r=r, stops=[run[k] for k in range(st, en + 1)], cand=ch, segs=ids))
    if chk:
        R_ = np.array([a / b for a, b in chk]); log('GG BMS 거리 대조', len(R_), '중앙값', round(float(np.median(R_)), 3), '±15% 안', round(float(np.mean(np.abs(R_ - 1) < 0.15)), 3), '±30% 안', round(float(np.mean(np.abs(R_ - 1) < 0.3)), 3), '2배 넘음', round(float(np.mean(R_ > 2)), 4))
    log('route pieces', len(out_routes), 'segments', len(seg_list), 'breaks', nbreak)
    write(out_routes, seg_list, used, stops, xy, cands, info)

def write(out_routes, seg_list, used, stops, xy, cands, info):
    OUT = ROOT / 'web/data'; (OUT / 'bus').mkdir(exist_ok=True)
    for f in (OUT / 'bus').glob('c_*.bin'): f.unlink()
    # 경로 조각: 시작 정류장 칸
    cells = collections.defaultdict(list); seg_cell = np.zeros(len(seg_list), np.int32); seg_len = np.zeros(len(seg_list), np.float32)
    seg_pts = []
    for si, (a, b, ca, cb, path, L) in enumerate(seg_list):
        P = densify(simplify(seg_points(ca, cb, path))); seg_pts.append(P)
        seg_len[si] = float(np.hypot(*np.diff(P[:, :2], axis=0).T).sum()) if len(P) > 1 else 0
        cx, cy = int(math.floor(P[0, 0] / CELL)), int(math.floor(P[0, 1] / CELL))
        cells[(cx, cy)].append(si)
    cell_keys = sorted(cells); cell_id = {k: i for i, k in enumerate(cell_keys)}
    for k in cell_keys:
        for si in cells[k]: seg_cell[si] = cell_id[k]
    npts = 0
    for (cx, cy), lst in cells.items():
        ids, cnt, xs, zs = [], [], [], []
        for si in lst:
            P = seg_pts[si]; ids.append(si); cnt.append(len(P))
            q = np.round(P[:, :2] * 10).astype(np.int64); d = np.diff(q, axis=0)
            # 0.1m 간격 int16 델타 — densify 가 3km 마다 점을 끼워 넘치지 않는다
            assert np.abs(d).max(initial=0) < 32000, 'long straight'
            xs.append(np.concatenate([[q[0, 0] - cx * CELL * 10, q[0, 1] - cy * CELL * 10], d.ravel()]).astype(np.int32))
            z = P[:, 2]; zs.append(np.where(np.isnan(z), -32768, np.round(z * 10)).astype(np.int16))
            npts += len(P)
        hdr = dict(cx=cx, cy=cy, cell=CELL, n=len(ids))
        arrs = [('id', np.array(ids, np.uint32)), ('np', np.array(cnt, np.uint16)), ('xy', np.concatenate(xs).astype(np.int32)), ('z', np.concatenate(zs))]
        pack(OUT / 'bus' / f'c_{cx}_{cy}.bin', hdr, arrs)
    # 정류장
    names = []; nidx = {}
    def sid(s):
        if s not in nidx: nidx[s] = len(names); names.append(s)
        return nidx[s]
    KIND = {'': 0, 'c': 1, 'b': 2, 'v': 3, 'x': 4}
    sx = np.round(xy * 10).astype(np.int32)
    sh = np.zeros(len(used), np.int16); sn = np.zeros(len(used), np.uint32); sk = np.zeros(len(used), np.uint8); sa = []
    for i, s in enumerate(used):
        st = stops[s]; sn[i] = sid(st['name']); sk[i] = KIND.get(st['kind'], 0); sa.append(st['ars'] or '')
        sh[i] = int(round(math.degrees(cands[i][0][6]) * 10)) if cands[i] else 0
    # 노선
    R = []; rs_stop, rs_seg, roff = [], [], [0]
    tcount = collections.Counter()
    for o in out_routes:
        r = o['r']; n = r['name']; inf = info.get(n) if r['region'] == 'S' else None
        typ = r['type']
        if inf and inf.get('유형'):
            typ = {'간선': 'trunk', '지선': 'branch', '광역': 'wide', '순환': 'circ', '마을': 'town', '공항': 'airport', '관광': 'tour'}.get(inf['유형'], typ)
            if n.startswith('N'): typ = 'night'
        est = EST.get(typ, EST['other'])
        if inf and inf.get('배차간격'):
            hw, f0, f1, real = int(inf['배차간격']), hm(inf['첫차시간']), hm(inf['막차시간']), 1
            if f0 < 0: f0 = hm(est[1])
            if f1 < 0: f1 = hm(est[2])
        elif r.get('gbis') and gb_hw(r['gbis']):
            g = r['gbis']; hw, f0, f1, real = gb_hw(g), hm(g.get('upFirstTime')), hm(g.get('upLastTime')), 1
            if f0 < 0: f0 = hm(est[1])
            if f1 < 0: f1 = hm(est[2])
        else:
            hw, f0, f1, real = est[0], hm(est[1]), hm(est[2]), 0
        tcount[typ] += 1
        first = stops.get(r['seq'][0], {}).get('name', ''); last = ''
        if r['region'] == 'S' and inf: first, last = inf['기점명'] or first, inf['종점명'] or ''
        if r['region'] == 'G' and r.get('first'): first, last = r['first'], r.get('last') or ''
        R.append([n, TYPES.index(typ) if typ in TYPES else TYPES.index('other'), r['region'], hw, f0, f1, real, sid(first), sid(last or ''), r['id'],
                  int(inf['운행시간']) if inf and inf.get('운행시간') else 0, gb_hp(r['gbis']) if real and r.get('gbis') else 0])
        rs_stop += o['stops']; rs_seg += o['segs'] + [0xFFFFFFFF]; roff.append(len(rs_stop))
    log('route types', dict(tcount))
    hdr = dict(v=1, types=TYPES, cell=CELL, cells=[[cx, cy] for cx, cy in sorted(cells)], names=names, ars=sa,
               routes=R, src=['서울 열린데이터광장 OA-1095·OA-15067·OA-15066', '공공데이터포털 경기도_버스노선 조회(GBIS, 2026-12) — 없으면 경기데이터드림 BMS(2023-09)', '공공데이터포털 인천 버스노선별 정류장 현황·국토교통부 전국 버스정류장 위치정보'])
    arrs = [('sx', sx[:, 0].copy()), ('sy', sx[:, 1].copy()), ('sh', sh), ('sn', sn), ('sk', sk),
            ('roff', np.array(roff, np.uint32)), ('rstop', np.array(rs_stop, np.uint16 if len(used) < 65536 else np.uint32)),
            ('rseg', np.array(rs_seg, np.uint32)), ('segcell', seg_cell.astype(np.uint16)), ('seglen', seg_len)]
    pack(OUT / 'bus.bin', hdr, arrs)
    log('wrote bus.bin', (OUT / 'bus.bin').stat().st_size, 'cells', len(cells), 'pts', npts,
        'cell bytes', sum(f.stat().st_size for f in (OUT / 'bus').glob('c_*.bin')))

def pack(path, hdr, arrs):
    hdr = dict(hdr); hdr['arrays'] = [[k, a.dtype.str, len(a)] for k, a in arrs]
    hj = json.dumps(hdr, ensure_ascii=False, separators=(',', ':')).encode()
    hj += b' ' * ((4 - (4 + len(hj)) % 4) % 4)
    body = bytearray(struct.pack('<I', len(hj)) + hj)
    for _, a in arrs:
        body += a.tobytes(); body += b'\0' * ((4 - len(body) % 4) % 4)
    path.write_bytes(gzip.compress(bytes(body), 9, mtime=0))

if __name__ == '__main__':
    main()
