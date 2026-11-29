"""도로 세로 높이 프로필: 고가도로·나들목 램프·터널·지하차도.

Overture 도로는 평면 선이라, 다리(is_bridge)·층(level_rules)·터널(is_tunnel, 음수 level) 정보로 높이를 만든다.
segment 를 connector·속성 경계에서 잘라 '조각'으로 보고, 조각끼리 연결점(노드)을 공유한다.

- 고가: 다리이거나 level≥1 인 조각 중, 낮은 층의 도로·철도를 실제로 가로지르는 조각과 거기 이어진(같은 고가 덩어리) 조각을
  층당 LV 만큼 띄운다. 개천 다리처럼 아무것도 넘지 않는 다리는 띄우지 않는다(물 위는 build.py deck_profile 이 따로 올림).
- 램프: 고가 끝이 일반 도로 한 갈래로 이어지면(교차로가 아니면) 그 도로를 K 경사로 내려가게 한다. 교차로면 고가 안에서 내려온다.
- 고가 위 높이 = 두 끝 지면을 잇는 직선 + 오프셋(지형 굴곡을 따라 출렁이지 않게), 단 지면보다 너무 낮아지지 않게.
- 터널: 터널 조각이 이어진 '터널 사슬'의 두 입구 높이를 직선으로 잇고, 지면 아래 TUN_CLEAR 보다 얕아지지 않게 판다(입구 쪽은 TUN_K 경사).
- 터널 입구 높이: 원본엔 진입로가 터널로 표시되지 않아 산비탈 지형을 그대로 타고 오르는 경우가 많다(강남순환로 금천 쪽 17%).
  진입로를 APR_MAX 까지 따라가 '그 길이 최대 경사로 올라와 닿을 수 있는 가장 낮은 높이'를 입구로 삼고, 진입로는 그 경사선 아래로 깎는다(땅보다 낮으면 터널 표시 = 깎기·덮개).

compute() 는 높이가 달라지는 segment 마다 (거리 배열, 절대 높이, 지면 대비 오프셋, 터널 여부) 를 돌려준다.
build.py(타일 도로)와 build_route.py(길찾기 그래프)가 같은 결과를 쓴다.
"""
import collections, heapq, math
import numpy as np, shapely, shapely.ops
from shapely.strtree import STRtree

K = 0.06          # 고가 램프 경사
LV = 6.5          # 층 높이(m)
TUN_CLEAR = 7.5   # 터널 지붕 위 흙 두께 포함 깊이(m)
TUN_K = 0.07      # 터널 입구 경사
G_HW, G_RD = 0.05, 0.08  # 터널 진입로 최대 경사(고속·간선 / 그 밖)
APR_MAX = 700.0   # 진입로를 따라 살펴보는 거리(m)
STEP = 5.0        # 프로필 표본 간격(m)
GROUND_NODES = set()


def _attrs(r):
    """segment 의 (기본 다리, 기본 터널, 기본 층, [(a, b, kind, value)])"""
    base_b = base_t = False; base_l = 0; rng = []
    for f in (r.get('road_flags') or r.get('rail_flags') or []):
        vals = f['values']
        for v, kind in (('is_bridge', 'b'), ('is_tunnel', 't')):
            if v in vals:
                if f['between'] is None:
                    if kind == 'b': base_b = True
                    else: base_t = True
                else: rng.append((f['between'][0], f['between'][1], kind, 1))
    for lv in (r.get('level_rules') or []):
        v = lv.get('value')
        if v is None or v == 0: continue
        if lv.get('between') is None: base_l = v
        else: rng.append((lv['between'][0], lv['between'][1], 'l', v))
    return base_b, base_t, base_l, rng


def _at(base_b, base_t, base_l, rng, m):
    b, t, l = base_b, base_t, base_l
    for a, c, kind, v in rng:
        if a <= m <= c:
            if kind == 'b': b = True
            elif kind == 't': t = True
            else: l = v
    return b, t or l < 0, l


def compute(load, H, log):
    geoms, rows = load('segment', ['geometry', 'subtype', 'class', 'connectors', 'road_flags', 'rail_flags', 'level_rules'])
    HW = np.array([(r['class'] in ('motorway', 'trunk')) for r in rows])
    # ---- 조각 만들기
    P_seg, P_a, P_b, P_L, P_lev, P_br, P_tun, P_na, P_nb = [], [], [], [], [], [], [], [], []
    seg_len = {}
    node_id = {}
    def nid(key):
        i = node_id.get(key)
        if i is None: i = node_id[key] = len(node_id)
        return i
    interesting = []  # 다리·고가·터널 조각이 있는 segment
    for si, (g, r) in enumerate(zip(geoms, rows)):
        if g is None or g.geom_type != 'LineString': continue
        if r['subtype'] not in ('road', 'rail'): continue
        L = g.length
        if L <= 0: continue
        bb, bt, bl, rng = _attrs(r)
        cons = {round(c['at'], 9): c['connector_id'] for c in (r['connectors'] or [])}
        cuts = sorted(set([0.0, 1.0] + list(cons) + [x for a, c, _, _ in rng for x in (a, c)]))
        cuts = [c for c in cuts if 0 <= c <= 1]
        seg_len[si] = L
        any_special = False
        for a, b in zip(cuts[:-1], cuts[1:]):
            if b - a < 1e-7: continue
            br, tun, lev = _at(bb, bt, bl, rng, (a + b) / 2)
            if br or tun or lev: any_special = True
            P_seg.append(si); P_a.append(a); P_b.append(b); P_L.append((b - a) * L)
            P_lev.append(lev); P_br.append(br); P_tun.append(tun)
            P_na.append(nid(cons.get(round(a, 9), (si, round(a, 9)))))
            P_nb.append(nid(cons.get(round(b, 9), (si, round(b, 9)))))
        if any_special: interesting.append(si)
    n = len(P_seg); NN = len(node_id)
    P_lev = np.array(P_lev); P_br = np.array(P_br); P_tun = np.array(P_tun); P_L = np.array(P_L)
    P_na = np.array(P_na); P_nb = np.array(P_nb); P_seg = np.array(P_seg); P_a = np.array(P_a); P_b = np.array(P_b)
    log('road_z pieces', n, 'nodes', NN, 'segments with bridge/level/tunnel', len(interesting))
    inc = [[] for _ in range(NN)]
    for i in range(n):
        inc[P_na[i]].append(i); inc[P_nb[i]].append(i)

    # ---- 고가 후보와 '가로지르기' 판정
    cand = np.where((P_br | (P_lev > 0)) & ~P_tun)[0]
    cand_lev = np.maximum(1, P_lev[cand])
    piece_geom = {}
    def pgeom(i):
        gg = piece_geom.get(i)
        if gg is None:
            gg = piece_geom[i] = shapely.ops.substring(geoms[P_seg[i]], P_a[i], P_b[i], normalized=True)
        return gg
    # 건너는 대상: 지면 층(0) 이상인 모든 조각(터널 제외). 성능을 위해 segment 단위 나무에 넣고 교차점의 조각을 찾는다
    seg_ids = sorted(seg_len)
    tree = STRtree([geoms[s] for s in seg_ids])
    pieces_of = collections.defaultdict(list)
    for i in range(n): pieces_of[P_seg[i]].append(i)
    crosses = np.zeros(n, bool)
    for ci, lv in zip(cand, cand_lev):
        gi = pgeom(ci)
        if gi.length < 4: continue
        ends = (shapely.Point(gi.coords[0]), shapely.Point(gi.coords[-1]))
        for k in tree.query(gi, predicate='intersects'):
            s = seg_ids[k]
            if s == P_seg[ci]: continue
            inter = gi.intersection(geoms[s])
            pts = [inter] if inter.geom_type == 'Point' else [p for p in getattr(inter, 'geoms', []) if p.geom_type == 'Point']
            for pt in pts:
                if min(pt.distance(ends[0]), pt.distance(ends[1])) < 6: continue
                f = geoms[s].project(pt) / seg_len[s]
                for j in pieces_of[s]:
                    if P_a[j] <= f <= P_b[j]:
                        lj = -1 if P_tun[j] else (max(1, P_lev[j]) if (P_br[j] or P_lev[j] > 0) else 0)
                        if 0 <= lj < lv: crosses[ci] = True
                        break
                if crosses[ci]: break
            if crosses[ci]: break
    # 같은 고가 덩어리(후보끼리 이어짐) 중 하나라도 가로지르면 덩어리 전체를 띄운다
    par = list(range(n))
    def find(i):
        while par[i] != i: par[i] = par[par[i]]; i = par[i]
        return i
    is_c = np.zeros(n, bool); is_c[cand] = True
    for v in range(NN):
        cs = [i for i in inc[v] if is_c[i]]
        for i in cs[1:]: par[find(i)] = find(cs[0])
    hot = set(find(i) for i in cand if crosses[i])
    T = np.zeros(n)
    for i in cand:
        if find(i) in hot: T[i] = LV * max(1, P_lev[i])
    log('road_z elevated pieces', int((T > 0).sum()), 'of candidates', len(cand), 'crossing', int(crosses.sum()))

    # ---- 노드 오프셋 + 램프 전파
    O = np.zeros(NN)
    def ground_cont(v):  # 고가 1갈래 + 일반 도로 1갈래로만 이어진 노드
        es = inc[v]
        return len(es) == 2 and sum(T[i] > 0 for i in es) == 1 and not any(P_tun[i] for i in es)
    for v in range(NN):
        es = inc[v]
        if not es: continue
        pos = [T[i] for i in es if T[i] > 0]
        if not pos: continue
        if len(pos) == len(es): O[v] = float(np.mean(pos))
        elif ground_cont(v):
            # 이어지는 땅 위 길이 다음 교차로 전에 다 내려올 수 있는 높이까지만(모자라면 고가 쪽이 미리 내려온다).
            # 예전엔 고가 높이(층×6.5m)를 그대로 넘겨 48m 뒤 교차로에서 23m 단차가 났다(안양천)
            i = next(j for j in es if T[j] == 0); w = v; Lav = 0.0
            while Lav < 1000:
                Lav += P_L[i]; w = P_nb[i] if P_na[i] == w else P_na[i]
                nx = [j for j in inc[w] if j != i]
                if len(nx) != 1 or T[nx[0]] > 0 or P_tun[nx[0]]: break
                i = nx[0]
            O[v] = min(pos[0], K * Lav)
    q = collections.deque(v for v in range(NN) if O[v] > 0)
    while q:
        v = q.popleft()
        for i in inc[v]:
            if T[i] > 0 or P_tun[i]: continue
            w = P_nb[i] if P_na[i] == v else P_na[i]
            rem = O[v] - K * P_L[i]
            es = inc[w]
            if rem > 0.3 and len(es) == 2 and all(T[j] == 0 and not P_tun[j] for j in es) and rem > O[w] + 0.05:
                O[w] = rem; q.append(w)

    # ---- 터널 사슬
    TZ = {}  # 조각 → (사슬 시작 거리 d0, 사슬 길이 Lc, z0, z1, 방향 정, 시작이 입구, 끝이 입구)
    tun = np.where(P_tun)[0]
    tset = set(tun.tolist())
    def tdeg(v): return sum(1 for i in inc[v] if i in tset)
    # 터널 조각 둘을 잇는 점은 다른 길이 붙어 있어도 터널 안으로 본다(산 위 길이 터널 중간 connector 에 잘못 붙은 경우가 있음)
    def is_internal(v): return tdeg(v) == 2
    node_xy = {}
    def nxy(v):
        if v not in node_xy:
            i = inc[v][0]; gg = geoms[P_seg[i]]; f = P_a[i] if P_na[i] == v else P_b[i]
            p = gg.interpolate(f, normalized=True); node_xy[v] = (p.x, p.y)
        return node_xy[v]
    done = set()
    for start in range(NN):
        if not inc[start] or tdeg(start) == 0 or is_internal(start): continue
        for i0 in inc[start]:
            if i0 not in tset or i0 in done: continue
            chain = []; v = start; i = i0
            while True:
                done.add(i); fwd = P_na[i] == v; chain.append((i, fwd))
                v = P_nb[i] if fwd else P_na[i]
                if not is_internal(v): break
                nxt = [j for j in inc[v] if j != i]
                if not nxt or nxt[0] in done: break
                i = nxt[0]
            Lc = sum(P_L[i] for i, _ in chain)
            portal0 = any(j not in tset for j in inc[start]); portal1 = any(j not in tset for j in inc[v])
            z0 = float(H(*nxy(start))) - (0 if portal0 else TUN_CLEAR)
            z1 = float(H(*nxy(v))) - (0 if portal1 else TUN_CLEAR)
            d = 0.0
            for i, fwd in chain:
                TZ[i] = (d, Lc, z0, z1, fwd, portal0, portal1, start, v); d += P_L[i]
    for i in tun:  # 고리 등 사슬에 안 잡힌 것
        if i not in TZ: TZ[i] = (0.0, P_L[i], None, None, True, True, True, -1, -1)

    # ---- 터널 입구 높이 낮추기 + 진입로 깎기
    ZP, APR = {}, collections.defaultdict(list)  # 입구 노드 → 높이, 진입로 조각 → [(입구, 시작 거리, 정방향, 경사)]
    portals = set()
    for i, (d0, Lc, z0, z1, fwd, p0, p1, na_, nb_) in TZ.items():
        if z0 is None: continue
        a, b = (P_na[i], P_nb[i])
        for v in (a, b):
            if not is_internal(v) and any(j not in tset for j in inc[v]): portals.add(v)
    def dir_at(i, v):  # 조각 i 가 노드 v 에서 나가는 방향(단위 벡터)
        c = np.asarray(pgeom(i).coords)[:, :2]
        if len(c) < 2: return np.zeros(2)
        dv = (c[1] - c[0]) if P_na[i] == v else (c[-2] - c[-1])
        l = math.hypot(*dv); return dv / l if l > 0 else np.zeros(2)
    for v in portals:
        zp = float(H(*nxy(v)))
        paths = []
        for i0 in inc[v]:
            if i0 in tset: continue
            # 진입로 따라가기: 갈림길에서도 같은 등급(고속·간선 여부)이고 50° 안으로 이어지는 길은 계속 따라간다
            path, seen, stack = [], set(), [(v, i0, 0.0)]
            while stack:
                w, i, d = stack.pop()
                if i in seen or d >= APR_MAX: continue
                seen.add(i); fwd = P_na[i] == w; g = G_HW if HW[P_seg[i]] else G_RD
                path.append((i, d, fwd, g))
                w2 = P_nb[i] if fwd else P_na[i]; din = -dir_at(i, w2)
                for j in inc[w2]:
                    if j == i or j in tset or j in seen or HW[P_seg[j]] != HW[P_seg[i0]]: continue
                    if float(np.dot(dir_at(j, w2), din)) < 0.64: continue
                    stack.append((w2, j, d + P_L[i]))
            for i, d0, fwd, g in path:
                gi = pgeom(i); Li = gi.length
                ss = np.append(np.arange(0, Li, 10.0), Li)
                pp = np.array([[q.x, q.y] for q in (gi.interpolate(x) for x in ss)])
                dist = d0 + (ss if fwd else Li - ss)
                zp = min(zp, float(np.min(H(pp[:, 0], pp[:, 1]) + g * dist)))
            paths.append(path)
        hv = float(H(*nxy(v)))
        if zp < hv - 1.0:
            ZP[v] = zp
            # 입구에서 이어진 땅 위 길 전부(갈림길 포함)를 거리순으로 퍼져 나가며 '입구 높이 + 경사×거리' 위로 못 올라가게 한다.
            # 그 선이 땅보다 높아지는 곳(더 깎을 필요 없는 곳)에서 멈춘다 → 교차로마다 높이가 이어진다
            best = {v: 0.0}; hq = [(0.0, v)]
            while hq:
                d, w = heapq.heappop(hq)
                if d > best.get(w, 1e18) or d > APR_MAX * 1.5: continue
                for i in inc[w]:
                    if i in tset: continue
                    fwd = P_na[i] == w; g = G_HW if HW[P_seg[i]] else G_RD
                    APR[i].append((v, d, fwd, g))
                    w2 = P_nb[i] if fwd else P_na[i]; d2 = d + P_L[i]
                    if zp + g * d2 < float(H(*nxy(w2))) + 0.5 and d2 < best.get(w2, 1e18):
                        best[w2] = d2; heapq.heappush(hq, (d2, w2))
    for i, (d0, Lc, z0, z1, fwd, p0, p1, sa, sb) in list(TZ.items()):  # 낮아진 입구를 사슬 양 끝에 반영
        if z0 is None: continue
        if p0 and sa in ZP: z0 = ZP[sa]
        if p1 and sb in ZP: z1 = ZP[sb]
        TZ[i] = (d0, Lc, z0, z1, fwd, p0, p1, sa, sb)
    log('road_z tunnel portals', len(portals), 'lowered', len(ZP), 'approach pieces', len(APR))

    # ---- segment 별 표본
    out = {}
    touched = set(P_seg[i] for i in range(n) if T[i] > 0 or P_tun[i] or O[P_na[i]] > 0 or O[P_nb[i]] > 0 or i in APR)
    for s in touched:
        g = geoms[s]; L = seg_len[s]
        ds = np.unique(np.concatenate([np.arange(0, L, STEP), [L], [P_a[i] * L for i in pieces_of[s]]]))
        pts = np.array([[p.x, p.y] for p in (g.interpolate(d) for d in ds)])
        hg = H(pts[:, 0], pts[:, 1]).astype(float)
        z = hg.copy(); off = np.zeros(len(ds)); tflag = np.zeros(len(ds), bool)
        for i in pieces_of[s]:
            a, b = P_a[i] * L, P_b[i] * L
            m = (ds >= a - 1e-6) & (ds <= b + 1e-6)
            sl = ds[m] - a; Li = max(b - a, 1e-6)
            if P_tun[i]:
                d0, Lc, z0, z1, fwd, p0, p1, _, _ = TZ[i]
                sc = d0 + (sl if fwd else (Li - sl))
                if z0 is None: z0 = hg[m][0]; z1 = hg[m][-1]
                zl = z0 + (z1 - z0) * np.clip(sc / max(Lc, 1e-6), 0, 1)
                c0 = TUN_K * sc if p0 else TUN_CLEAR; c1 = TUN_K * (Lc - sc) if p1 else TUN_CLEAR
                clear = np.minimum(TUN_CLEAR, np.minimum(c0, c1))
                z[m] = np.minimum(zl, hg[m] - clear); off[m] = z[m] - hg[m]; tflag[m] = True
                continue
            oa, ob = O[P_na[i]], O[P_nb[i]]
            if T[i] > 0:
                o = np.minimum(T[i], np.minimum(oa + K * sl, ob + K * (Li - sl)))
                ha, hb = hg[m][0], hg[m][-1]
                z[m] = np.maximum(ha + (hb - ha) * sl / Li + o, hg[m] + np.minimum(o, 4.5))
            elif oa > 0 or ob > 0:
                o = np.maximum(0, np.maximum(oa - K * sl, ob - K * (Li - sl)))
                z[m] = hg[m] + o
            elif i not in APR:
                continue
            if i in APR:  # 터널 진입로: 입구에서 최대 경사선 위로는 못 올라간다. 땅보다 낮으면 깎은 길(터널 표시)
                for v, d0, fwd, g in APR[i]:
                    z[m] = np.minimum(z[m], ZP[v] + g * (d0 + (sl if fwd else Li - sl)))
                tflag[m] |= z[m] < hg[m] - 0.5
            off[m] = z[m] - hg[m]
        out[s] = (ds, z, off, tflag)
    log('road_z profiles', len(out), 'tunnel pieces', len(tun))
    # 땅 위(다리·고가·터널 아닌) 길이 붙는 연결점 좌표(0.5m 격자). build.py deck_profile 이 이 점에서 상판을 길 높이에 묶는다
    global GROUND_NODES
    GROUND_NODES = set()
    for v in range(NN):
        if any(not P_br[i] and not P_tun[i] and T[i] == 0 and P_lev[i] == 0 for i in inc[v]):
            x, y = nxy(v); GROUND_NODES.add((round(x * 2), round(y * 2)))
    log('road_z ground junctions', len(GROUND_NODES))
    compute.debug = dict(ZP=ZP, APR=APR, portals=portals, nxy=nxy, inc=inc, tset=tset, TZ=TZ, P_L=P_L, P_seg=P_seg, P_na=P_na, P_nb=P_nb, HW=HW, T=T)
    return out


def piece_z(prof, seg_L, a, pts, step=15.0):
    """segment 프로필에서 조각(시작 비율 a, 점 pts)의 점별 높이. 점을 step 간격으로 촘촘히 해서 돌려준다 → (pts, z, off, tunnel 여부)"""
    ds, z, off, tf = prof
    out = [pts[0]]
    for p, q in zip(pts[:-1], pts[1:]):
        L = math.hypot(*(q - p)); k = max(1, int(math.ceil(L / step)))
        for j in range(1, k + 1): out.append(p + (q - p) * j / k)
    P = np.array(out)
    d = a * seg_L + np.concatenate([[0], np.cumsum(np.hypot(*np.diff(P, axis=0).T))])
    return P, np.interp(d, ds, z), np.interp(d, ds, off), np.interp(d, ds, tf.astype(float)) > 0.5
