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
import collections, os, heapq, math
import numpy as np, shapely, shapely.ops
from shapely.strtree import STRtree

K = 0.06          # 고가 램프 경사
K_PED = 0.45      # 보행 육교 계단 경사
PED = ('footway', 'path', 'steps', 'pedestrian', 'bridleway')
LV = 6.5          # 층 높이(m)
TUN_CLEAR = 7.5   # 터널 지붕 위 흙 두께 포함 깊이(m)
REQ = 5.5         # 위아래로 가로지르는 두 길의 최소 높이 차(차 높이 4.5m + 상판 1m)
KF = 0.08         # 아래 길을 넘으려고 고가가 교차점 근처에서 쓸 수 있는 경사(도심 고가차도 램프)
GD = 0.06         # 고가가 땅 교차로에서 바로 시작해 높이가 모자라면 아래 길을 이 경사로 판다(실제로도 큰길이 깎은 길로 내려가고 고가차도는 둘레 땅 높이 — 김포대로)
TUN_K = 0.07      # 터널 입구 경사
TUN_G = 0.08      # 터널 안 최대 경사
G_HW, G_RD, G_MINOR = 0.05, 0.08, 0.14  # 터널 진입로 최대 경사(고속·간선 / 주·보조간선 / 그 밖 골목·산길 — 실제로 가팔라서 8% 로 깎으면 산길이 30m 넘게 파였다)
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


# 같은 층(데이터에 위아래 없음) 고가끼리 가로지를 때 위로 가는 길 — 항공사진으로 본 것. (x, y, 위쪽 길: 이름 일부 또는 Overture id 앞자리), 25m 안 교차점에 쓴다
OVER = [
    (3525, -2879, '6023e5fa'),  # 동호대교(가운데 3호선)가 뚝섬로 위 — 둘 다 데이터 2층, 사진에서 철길이 끊기지 않음
]


def over_pick(pt, A, B):
    for x, y, key in OVER:
        if abs(pt.x - x) > 25 or abs(pt.y - y) > 25: continue
        hit = [i for i, r in (A, B) if str(r.get('id') or '').startswith(key) or key in (((r.get('names') or {}).get('primary')) or '')]
        if len(hit) == 1: return hit[0]
    return None


def compute(load, H, log):
    geoms, rows = load('segment', ['id', 'names', 'geometry', 'subtype', 'class', 'connectors', 'road_flags', 'rail_flags', 'level_rules'])
    HW = np.array([(r['class'] in ('motorway', 'trunk')) for r in rows])
    GR = np.where(HW, G_HW, np.array([G_RD if r['class'] in ('primary', 'secondary') else G_MINOR for r in rows]))
    # 고가 램프 경사: 보행 육교(footway·path·steps·pedestrian)는 계단이라 K_PED. 차도 경사(6%)로 두면 30m 육교가 앞뒤 100m 경사로를 단 좁은 고가가 됐다(서울대 정문 관악산나들길 육교)
    KS = np.array([K_PED if r['class'] in PED else K for r in rows])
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
    def is_cand(j): return (P_br[j] or P_lev[j] > 0) and not P_tun[j]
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
    XS = []     # (위 조각, 아래 조각, 교차점) — 아래 REQ 확보용
    SAME = {}   # 같은 층 고가끼리 가로지름(데이터에 위아래가 없음) → 아래에서 위를 고른다
    for ci, lv in zip(cand, cand_lev):
        gi = pgeom(ci)
        if gi.length < 4: continue
        ends = (shapely.Point(gi.coords[0]), shapely.Point(gi.coords[-1]))
        # 끝 근처 교차는 이어진 길이 닿은 것일 수 있어 뺀다. 예전엔 6m 고정이라 아래 길 위만 다리로 그린 짧은 램프(12m)는 아무것도 안 넘는다고 보고 안 띄웠다
        emin = min(2.0, max(1.5, 0.3 * gi.length))  # 다리 끝 2~6m 에서 지나는 길(교대 옆 하천길 — 성내천로)도 교차로 본다
        for k in tree.query(gi, predicate='intersects'):
            s = seg_ids[k]
            if s == P_seg[ci]: continue
            inter = gi.intersection(geoms[s])
            pts = [inter] if inter.geom_type == 'Point' else [p for p in getattr(inter, 'geoms', []) if p.geom_type == 'Point']
            for pt in pts:
                if min(pt.distance(ends[0]), pt.distance(ends[1])) < emin: continue
                f = geoms[s].project(pt) / seg_len[s]
                for j in pieces_of[s]:
                    if P_a[j] <= f <= P_b[j]:
                        lj = -1 if P_tun[j] else (max(1, P_lev[j]) if (P_br[j] or P_lev[j] > 0) else 0)
                        if 0 <= lj < lv: crosses[ci] = True; XS.append((ci, j, pt))
                        elif lj == lv and is_cand(j):
                            gj = pgeom(j)
                            if min(pt.distance(shapely.Point(gj.coords[0])), pt.distance(shapely.Point(gj.coords[-1]))) >= 1.5: SAME.setdefault((min(ci, j), max(ci, j)), pt)
                        break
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
    # 같은 층끼리: 손으로 본 표(OVER, 항공사진) → 없으면 교차점이 조각 끝에서 더 먼 쪽(더 높이 오를 수 있는 쪽)이 위
    nover = 0; lev0 = P_lev.copy()
    for (a_, b_), pt in SAME.items():
        da = min(pt.distance(shapely.Point(pgeom(a_).coords[k])) for k in (0, -1)); db = min(pt.distance(shapely.Point(pgeom(b_).coords[k])) for k in (0, -1))
        u = over_pick(pt, (a_, rows[P_seg[a_]]), (b_, rows[P_seg[b_]]))
        if u is None: u = a_ if da >= db else b_
        else: nover += 1
        o_ = b_ if u == a_ else a_
        if find(o_) in hot: P_lev[u] = max(P_lev[u], max(1, lev0[u]) + 1)  # 아래쪽이 이미 뜬 고가면 위쪽은 한 층 위, 아니면(아래가 땅 높이) 제 층 그대로 뜬다
        crosses[u] = True; XS.append((u, o_, pt))
    log('road_z same-level crossings', len(SAME), 'from table', nover)
    if os.environ.get('RZ_DBG'):  # 개발용: RZ_DBG=x,y 둘레 40m 조각·교차 판정
        dx, dy = map(float, os.environ['RZ_DBG'].split(',')); P0 = shapely.Point(dx, dy)
        for i in range(n):
            if seg_len.get(P_seg[i]) is None or geoms[P_seg[i]].distance(P0) > 40: continue
            gi = pgeom(i); r = rows[P_seg[i]]
            log('  DBG piece', i, r['id'][:8], r['class'], ((r.get('names') or {}).get('primary') or '')[:10], 'L', round(gi.length, 1), 'd', round(gi.distance(P0), 1),
                'br', bool(P_br[i]), 'tun', bool(P_tun[i]), 'lev', int(P_lev[i]), 'cand', bool(is_c[i]), 'cross', bool(crosses[i]), 'hot', find(i) in hot,
                'XS', [(j, round(pt.x), round(pt.y)) for u, j, pt in XS if u == i][:4], 'SAME', [k for k in SAME if i in k][:4])
    hot = set(find(i) for i in cand if crosses[i])
    T = np.zeros(n)
    for i in cand:
        if find(i) in hot: T[i] = LV * max(1, P_lev[i])
    # 같은 층 위쪽으로 고른 조각은 한 층 위(P_lev+1). 이어진 같은 덩어리 조각은 원래 층이라 노드 높이가 평균·램프 경사로 이어진다
    log('road_z elevated pieces', int((T > 0).sum()), 'of candidates', len(cand), 'crossing', int(crosses.sum()))

    # ---- 노드 오프셋 + 램프 전파
    O = np.zeros(NN)
    def lav(v):  # 고가 1갈래 + 땅 1갈래 노드: 이어지는 땅 위 길이 다음 갈림 전까지 경사 K 로 내려올 수 있는 높이
        es = inc[v]; i = next(j for j in es if T[j] == 0); w = v; Lav = 0.0; kk = KS[P_seg[i]]
        while Lav < 1000:
            Lav += P_L[i]; w = P_nb[i] if P_na[i] == w else P_na[i]
            nx = [j for j in inc[w] if j != i]
            if len(nx) != 1 or T[nx[0]] > 0 or P_tun[nx[0]]: break
            i = nx[0]
        return kk * Lav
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
            O[v] = min(pos[0], lav(v))
    # 고가 조각 양 끝 높이 차이는 램프 경사(K)로 오를 수 있는 만큼만. 낮은 끝에서부터 퍼뜨려 높은 쪽을 깎는다
    # (땅 교차로에서 시작하는 43m 고가 조각 반대쪽이 15m 로 잡혀 13m 절벽이 났다 — 반포대로, 제2경인 끝 10m 단차)
    hq = [(O[v], v) for v in range(NN) if any(T[i] > 0 for i in inc[v])]; heapq.heapify(hq)
    while hq:
        o, v = heapq.heappop(hq)
        if o > O[v] + 1e-9: continue
        for i in inc[v]:
            if T[i] <= 0: continue
            w = P_nb[i] if P_na[i] == v else P_na[i]; lim = O[v] + KS[P_seg[i]] * P_L[i]
            if lim < O[w] - 1e-6: O[w] = lim; heapq.heappush(hq, (lim, w))
    # 고가가 아래 길(땅 위 길 또는 낮은 층 고가)을 넘는 점에서 REQ 이상: 그 점까지 램프 경사로 오를 수 있게 양 끝 높이에 하한을 둔다(끝이 고가끼리거나 땅 위 길 한 갈래로만 이어질 때 —
    # 교차로에 닿는 끝은 교차로를 띄울 수 없어 그대로). 조각 안에서는 FL 로 교차점 둘레를 KF 경사까지 올리고, 그래도 모자라면 아래 땅 위 길을 판다(DIP)
    def ramp_down():  # 고가 끝 높이를 이어지는 땅 위 길로 경사 K 로 내려보낸다(갈래 없는 길만)
        q = collections.deque(v for v in range(NN) if O[v] > 0)
        while q:
            v = q.popleft()
            for i in inc[v]:
                if T[i] > 0 or P_tun[i]: continue
                w = P_nb[i] if P_na[i] == v else P_na[i]
                rem = O[v] - KS[P_seg[i]] * P_L[i]
                es = inc[w]
                if rem > 0.3 and len(es) == 2 and all(T[j] == 0 and not P_tun[j] for j in es) and rem > O[w] + 0.05:
                    O[w] = rem; q.append(w)
    def off_at(j, pt):  # 조각 j 의 교차점 높이(땅 대비) — 프로필 식과 같게(FL 없이)
        gj = geoms[P_seg[j]]; sj = gj.project(pt) - P_a[j] * seg_len[P_seg[j]]; Lj = P_L[j]; oa, ob = O[P_na[j]], O[P_nb[j]]; Kj = KS[P_seg[j]]
        if T[j] > 0: return min(max(T[j], oa - Kj * sj, ob - Kj * (Lj - sj)), oa + Kj * sj, ob + Kj * (Lj - sj)), sj
        return max(0.0, oa - Kj * sj, ob - Kj * (Lj - sj)), sj
    EH = {}
    def base(i, sl):  # 고가 조각 높이의 기준선(양 끝 땅 높이를 이은 선, 프로필 식과 같게)
        if i not in EH:
            gi = pgeom(i); EH[i] = (float(H(*gi.coords[0])), float(H(*gi.coords[-1])), max(gi.length, 1e-6))
        ha, hb, Li = EH[i]; return ha + (hb - ha) * min(max(sl / Li, 0), 1)
    def need_at(i, j, pt, sl0):  # 위 조각 i 가 교차점에서 가져야 할 높이(자기 기준선 대비). 두 길의 기준선이 달라 예전엔 '2층' 램프가 강변북로와 같은 높이였다(서빙고)
        oj, sj = off_at(j, pt); hp = float(H(pt.x, pt.y))
        zj = max(base(j, sj) + oj, hp + min(oj, 4.5)) if T[j] > 0 else hp + oj
        return zj + REQ - base(i, sl0), sj
    # 아래 길 높이는 램프로 내려오는 중일 수 있어(데이터상 땅인 고가 진입부 — 삼정고가차도 밑 경인고속도로 램프 19m) 하한·램프 전파를 몇 번 되풀이한다
    # 높이 상한: 땅 교차로에 닿은 고가 끝은 지금 높이 그대로, 땅 한 갈래로 이어지는 끝은 다음 갈림 전에 내려올 수 있는 만큼(lav), 고가끼리 노드는 끝없음.
    # 상한은 고가 조각을 따라 경사 K 로 번진다 → 하한을 상한 안에서만 올리면 어느 조각에서도 절벽이 안 생긴다
    # (예전엔 끝을 그냥 올려 5m 뒤 교차로에서 4m 절벽 → 뒷정리가 고가를 끌어내려 김포대로 위를 2m 로 지났다)
    CAP = np.full(NN, np.inf)
    for v in range(NN):
        es = inc[v]
        if not es or not any(T[i] > 0 for i in es) or all(T[i] > 0 for i in es): continue
        CAP[v] = max(O[v], lav(v)) if ground_cont(v) else O[v]
    hq = [(CAP[v], v) for v in range(NN) if CAP[v] < np.inf]; heapq.heapify(hq)
    while hq:
        c, v = heapq.heappop(hq)
        if c > CAP[v] + 1e-9: continue
        for i in inc[v]:
            if T[i] <= 0: continue
            w = P_nb[i] if P_na[i] == v else P_na[i]; lim = c + KS[P_seg[i]] * P_L[i]
            if lim < CAP[w] - 1e-6: CAP[w] = lim; heapq.heappush(hq, (lim, w))
    def raise_(v, val):  # v 를 val(상한 안)까지 올리고 고가 조각을 따라 '높이 - K·길이' 로 이웃도 올린다
        val = min(val, CAP[v])
        if val <= O[v] + 0.05: return 0
        O[v] = val; hq = [(-val, v)]; k = 1
        while hq:
            c, u = heapq.heappop(hq); c = -c
            if c < O[u] - 1e-9: continue
            for i in inc[u]:
                if T[i] <= 0: continue
                w = P_nb[i] if P_na[i] == u else P_na[i]; lo = min(c - KS[P_seg[i]] * P_L[i], CAP[w])
                if lo > O[w] + 0.05: O[w] = lo; heapq.heappush(hq, (-lo, w)); k += 1
        return k
    nfloor = 0; XS2 = []
    XS_ok = [(i, j, pt) for i, j, pt in XS if T[i] > 0 and not P_tun[j] and rows[P_seg[j]]['class'] not in PED]
    for it_ in range(3):
        ramp_down(); ch = 0
        for i, j, pt in XS_ok:
            gi = pgeom(i); Li = gi.length; sl0 = gi.project(pt); kk = KS[P_seg[i]]
            need = need_at(i, j, pt, sl0)[0]
            for v, nd in ((P_na[i], need - kk * sl0), (P_nb[i], need - kk * (Li - sl0))):
                k_ = raise_(v, nd); nfloor += k_; ch += k_
        if not ch: break
    ramp_down()
    FL = collections.defaultdict(list); DIP = collections.defaultdict(list); DOPEN = collections.defaultdict(set); ndip = 0; dq = []
    CEIL = collections.defaultdict(list); nceil = 0
    for i, j, pt in XS_ok:
        gi = pgeom(i); Li = gi.length; sl0 = gi.project(pt); need, sj = need_at(i, j, pt, sl0)
        FL[i].append((sl0, need))
        avail = min(O[P_na[i]] + KF * sl0, O[P_nb[i]] + KF * (Li - sl0), need)
        if need - avail > 0.3 and T[j] <= 0:
            dq.append((j, sj, need - avail)); ndip += 1
        elif need - avail > 0.3:  # 아래도 고가면 판 대신 아래 고가를 교차점 둘레만 낮춘다(양재대로 2층 밑 램프 — 위가 교차로에서 막 올라오는 중)
            CEIL[j].append((sj, off_at(j, pt)[0] - (need - avail))); nceil += 1
    LOWC = ('residential', 'service', 'living_street', 'unclassified')
    def gdf(j): return 0.12 if rows[P_seg[j]]['class'] in LOWC else GD  # 동네 길은 12% 까지(서울 골목 실제 경사), 큰길은 GD
    # 판 깊이는 갈래 없는(차수 2) 이어진 땅 위 조각으로도 넘긴다 — 도심 길은 교차로마다 짧게 잘려 한 조각 안에서는 다 못 내려갔다(퇴계로 61m)
    while dq:
        j, sc, d = dq.pop(); DIP[j].append((sc, d)); Lj = P_L[j]
        for e, v, dist in ((0, P_na[j], sc), (1, P_nb[j], Lj - sc)):
            if d - gdf(j) * dist <= 0.3 or e in DOPEN[j]: continue
            es = inc[v]
            if len(es) != 2: continue
            k = es[0] if es[1] == j else es[1]
            if k == j or T[k] > 0 or P_tun[k] or O[v] > 0: continue
            DOPEN[j].add(e); DOPEN[k].add(0 if P_na[k] == v else 1)
            dq.append((k, -dist if P_na[k] == v else P_L[k] + dist, d))
    log('road_z elevated clearance floors', nfloor, 'underpass dips', ndip, 'lowered under', nceil)
    if os.environ.get('RZ_DBG'):
        dx, dy = map(float, os.environ['RZ_DBG'].split(',')); P0 = shapely.Point(dx, dy)
        for i in range(n):
            if geoms[P_seg[i]].distance(P0) > 30: continue
            gi = pgeom(i)
            if gi.distance(P0) > 30: continue
            r = rows[P_seg[i]]
            log('  DBG2', i, r['id'][:8], r['class'], ((r.get('names') or {}).get('primary') or '')[:8], 'L', round(gi.length), 'd', round(gi.distance(P0), 1), 'T', T[i], 'lev', int(P_lev[i]),
                'O', round(O[P_na[i]], 1), round(O[P_nb[i]], 1), 'deg', len(inc[P_na[i]]), len(inc[P_nb[i]]), 'FL', [(round(a), round(b, 1)) for a, b in FL.get(i, ())][:4], 'DIP', [(round(a), round(b, 1)) for a, b in DIP.get(i, ())][:4],
                'XS', [(j, round(pt.x), round(pt.y)) for u, j, pt in XS if u == i and pt.distance(P0) < 30][:3], 'under', [(u, round(pt.x), round(pt.y)) for u, j, pt in XS if j == i and pt.distance(P0) < 30][:3])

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
                # 다음 조각은 터널 조각만(터널 위 산길이 중간 점에 붙어 있으면 예전엔 그 산길로 빠져 사슬이 끊기고 터널 바닥이 땅까지 45m 튀었다)
                nxt = [j for j in inc[v] if j != i and j in tset]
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
    ZP, APR = {}, collections.defaultdict(list)  # 입구 노드 → 높이, 진입로 조각 → [(조각 시작 끝의 높이 상한, 정방향, 경사)]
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
            if i0 in tset or T[i0] > 0: continue  # 고가로 이어지는 입구는 고가가 알아서 내려온다(깎지 않음)
            # 진입로 따라가기: 갈림길에서도 같은 등급(고속·간선 여부)이고 50° 안으로 이어지는 길은 계속 따라간다
            path, seen, stack = [], set(), [(v, i0, 0.0)]
            while stack:
                w, i, d = stack.pop()
                if i in seen or d >= APR_MAX: continue
                seen.add(i); fwd = P_na[i] == w; g = GR[P_seg[i]]
                path.append((i, d, fwd, g))
                w2 = P_nb[i] if fwd else P_na[i]; din = -dir_at(i, w2)
                for j in inc[w2]:
                    if j == i or j in tset or j in seen or T[j] > 0 or HW[P_seg[j]] != HW[P_seg[i0]]: continue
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
        if zp < hv - 1.0: ZP[v] = zp
    # 입구 근처를 땅 위 길이 가로지르면 그 아래 REQ 이상 깊어야 한다. 예전엔 입구에서야 7% 로 내려가기 시작해 바로 위 길과 0~2m 로 겹쳤다(지하차도 1,800곳).
    # 실제 지하차도는 입구 앞 진입로부터 파 내려간다 → 입구 높이 상한을 '가로지르는 길 - REQ' 로(아래 진입로 깎기가 경사로를 만든다)
    nreq = 0
    for i, (d0, Lc, z0, z1, fwd, p0, p1, sa, sb) in TZ.items():
        if z0 is None or sa < 0: continue
        gi = pgeom(i); Li = gi.length
        for k in tree.query(gi, predicate='crosses'):
            s2 = seg_ids[k]
            if s2 == P_seg[i]: continue
            inter = gi.intersection(geoms[s2])
            for pt in ([inter] if inter.geom_type == 'Point' else [p for p in getattr(inter, 'geoms', []) if p.geom_type == 'Point']):
                f = geoms[s2].project(pt) / seg_len[s2]
                j = next((j for j in pieces_of[s2] if P_a[j] <= f <= P_b[j]), None)
                if j is None or P_tun[j] or T[j] > 0 or rows[P_seg[j]]['class'] in PED: continue
                sl = gi.project(pt); sc = d0 + (sl if fwd else Li - sl); zr = float(H(pt.x, pt.y)) - REQ
                for v, isp, dd in ((sa, p0, sc), (sb, p1, Lc - sc)):
                    if isp and v in portals and dd < TUN_CLEAR / TUN_K and zr < ZP.get(v, float(H(*nxy(v)))) - 0.05: ZP[v] = zr; nreq += 1
    log('road_z tunnel portals lowered for crossings', nreq)
    # 입구 높이 상한(cap)을 한꺼번에 퍼뜨린다. 땅 위 길로는 '상한 + 경사×거리'(그 선이 땅보다 높아지면 멈춤, 입구에서 APR_MAX×1.5 까지),
    # 터널 사슬로는 '반대쪽 끝 + 경사×사슬 길이'. 예전엔 입구마다 따로 정해서
    #  ① 28m 짜리 짧은 터널 양 끝이 50m·79m 로 달라 안이 105% 경사가 됐고(제3경인 고가)
    #  ② 한 터널의 진입로 깎기가 옆길을 타고 다른 터널 입구까지 번져 그 입구와 27m 어긋났다(북악로)
    ends = collections.defaultdict(list)  # 사슬 끝 노드 → [(반대쪽 끝, 사슬 길이, 경사)]
    seen_ch = set()
    for i, (d0, Lc, z0, z1, fwd, p0, p1, sa, sb) in TZ.items():
        if z0 is None or sa < 0 or (sa, sb, Lc) in seen_ch: continue
        seen_ch.add((sa, sb, Lc)); g = G_HW if HW[P_seg[i]] else G_RD
        ends[sa].append((sb, Lc, g)); ends[sb].append((sa, Lc, g))
    cap = dict(ZP); hq = [(z, v, 0.0) for v, z in cap.items()]; heapq.heapify(hq)
    while hq:
        c, w, dw = heapq.heappop(hq)
        if c > cap.get(w, 1e18) + 1e-9: continue
        if w in portals or not is_internal(w):  # 터널 속 점(산길이 잘못 붙은 곳)에서는 땅 위로 번지지 않는다
            for i in inc[w]:
                if i in tset or T[i] > 0: continue
                fwd = P_na[i] == w; g = GR[P_seg[i]]
                APR[i].append((c, fwd, g))
                w2 = P_nb[i] if fwd else P_na[i]; c2 = c + g * P_L[i]; d2 = dw + P_L[i]
                if d2 <= 3000 and c2 < float(H(*nxy(w2))) + 0.5 and c2 < cap.get(w2, 1e18):  # 땅과 만날 때까지(끝에서 절벽이 생기지 않게)
                    cap[w2] = c2; heapq.heappush(hq, (c2, w2, d2))
        for w2, Lc, g in ends.get(w, ()):  # 터널 사슬 건너편 끝
            if w2 not in portals: continue
            c2 = c + g * Lc
            if c2 < float(H(*nxy(w2))) - 1.0 and c2 < cap.get(w2, 1e18):
                cap[w2] = c2; heapq.heappush(hq, (c2, w2, 0.0))
    for v in portals:
        if v in cap: ZP[v] = cap[v]
    for i, (d0, Lc, z0, z1, fwd, p0, p1, sa, sb) in list(TZ.items()):  # 낮아진 입구를 사슬 양 끝에 반영
        if z0 is None: continue
        if p0 and sa in ZP: z0 = ZP[sa]
        if p1 and sb in ZP: z1 = ZP[sb]
        # 막다른 끝(지하주차장 진입로 등)은 '땅 - 7.5m' 로 억지로 내리지 않고 입구에서 7% 로만 내려간다(22m 진입로가 36% 로 꺾이던 것)
        if not p1 and len(inc[sb]) == 1 and p0: z1 = max(z1, z0 - TUN_K * Lc)
        if not p0 and len(inc[sa]) == 1 and p1: z0 = max(z0, z1 - TUN_K * Lc)
        TZ[i] = (d0, Lc, z0, z1, fwd, p0, p1, sa, sb)
    log('road_z tunnel portals', len(portals), 'lowered', len(ZP), 'approach pieces', len(APR))
    # 터널끼리 가로지르면 아래쪽을 REQ 더 깊게: 데이터 층이 더 깊은 쪽(-2 < -1), 같으면 긴 사슬(대심도 지하도로)이 아래.
    # 예전엔 모두 '땅 - 7.5m' 라 신월여의·서부간선 지하도로가 같은 깊이로 엇갈렸다
    def tz_at(i, pt):
        d0, Lc, z0, z1, fwd, p0, p1, _, _ = TZ[i]; gi = pgeom(i); sl = gi.project(pt); sc = d0 + (sl if fwd else gi.length - sl); hp = float(H(pt.x, pt.y))
        c0 = TUN_K * sc if p0 else TUN_CLEAR; c1 = TUN_K * (Lc - sc) if p1 else TUN_CLEAR; zz = hp - min(TUN_CLEAR, c0, c1)
        if z0 is not None: zz = min(zz, z0 + (z1 - z0) * min(max(sc / max(Lc, 1e-6), 0), 1))
        return zz, sl
    TCAP = collections.defaultdict(list); tl = [i for i in TZ if rows[P_seg[i]]['subtype'] == 'road' and rows[P_seg[i]]['class'] not in PED]  # 철도 터널은 화면에 없다
    ttree = STRtree([pgeom(i) for i in tl])
    for i in tl:
        gi = pgeom(i)
        for k in ttree.query(gi, predicate='crosses'):
            j = tl[k]
            if j <= i or P_seg[j] == P_seg[i]: continue
            inter = gi.intersection(pgeom(j))
            for pt in ([inter] if inter.geom_type == 'Point' else [p for p in getattr(inter, 'geoms', []) if p.geom_type == 'Point']):
                zi, si = tz_at(i, pt); zj, sj = tz_at(j, pt)
                if abs(zi - zj) >= REQ: continue
                lo, up = (i, j) if (P_lev[i], -TZ[i][1]) < (P_lev[j], -TZ[j][1]) else (j, i)
                TCAP[lo].append((si, zj - REQ) if lo == i else (sj, zi - REQ))
    log('road_z tunnel-tunnel crossings', sum(len(v) for v in TCAP.values()))

    # ---- segment 별 표본
    out = {}
    touched = set(P_seg[i] for i in range(n) if T[i] > 0 or P_tun[i] or O[P_na[i]] > 0 or O[P_nb[i]] > 0 or i in APR or i in DIP); nsm = 0
    for s in touched:
        g = geoms[s]; L = seg_len[s]
        ds = np.unique(np.concatenate([np.arange(0, L, STEP), [L], [P_a[i] * L for i in pieces_of[s]]]))
        pts = np.array([[p.x, p.y] for p in (g.interpolate(d) for d in ds)])
        hg = H(pts[:, 0], pts[:, 1]).astype(float)
        z = hg.copy(); off = np.zeros(len(ds)); tflag = np.zeros(len(ds), bool); treal = np.zeros(len(ds), bool)
        for i in pieces_of[s]:
            a, b = P_a[i] * L, P_b[i] * L
            m = (ds >= a - 1e-6) & (ds <= b + 1e-6)
            sl = ds[m] - a; Li = max(b - a, 1e-6)
            if P_tun[i]:
                d0, Lc, z0, z1, fwd, p0, p1, _, _ = TZ[i]
                sc = d0 + (sl if fwd else (Li - sl))
                if z0 is None: z0 = hg[m][0]; z1 = hg[m][-1]
                zl = z0 + (z1 - z0) * np.clip(sc / max(Lc, 1e-6), 0, 1)
                dead1 = not p1 and len(inc[TZ[i][8]]) == 1; dead0 = not p0 and len(inc[TZ[i][7]]) == 1
                c0 = TUN_K * sc if (p0 or dead0) else TUN_CLEAR; c1 = TUN_K * (Lc - sc) if (p1 or dead1) else TUN_CLEAR
                clear = np.minimum(TUN_CLEAR, np.minimum(c0, c1))
                z[m] = np.minimum(zl, hg[m] - clear)
                for slc, zc in TCAP.get(i, ()):  # 다른 터널 밑으로(입구에서 TUN_G 로 내려갈 수 있는 만큼까지만)
                    fl_ = np.maximum(z0 - TUN_G * sc if p0 else -1e9, z1 - TUN_G * (Lc - sc) if p1 else -1e9)
                    z[m] = np.minimum(z[m], np.maximum(zc + TUN_G * np.abs(sl - slc), fl_))
                off[m] = z[m] - hg[m]; tflag[m] = True; treal[m] = True
                continue
            oa, ob = O[P_na[i]], O[P_nb[i]]; Kp = KS[s]
            if T[i] > 0:
                # 끝의 높이(oa·ob)에서 자기 층 높이(T)까지 경사 K 로 오르내린다(끝이 T 보다 높아도 이어지게)
                o = np.minimum(np.maximum(T[i], np.maximum(oa - Kp * sl, ob - Kp * (Li - sl))), np.minimum(oa + Kp * sl, ob + Kp * (Li - sl)))
                for sc, need in FL.get(i, ()):  # 아래 길을 넘는 점 둘레(끝 높이에서 KF 경사로 닿는 만큼)
                    o = np.maximum(o, np.minimum(need - KF * np.abs(sl - sc), np.minimum(oa + KF * sl, ob + KF * (Li - sl))))
                for sc, cz in CEIL.get(i, ()):  # 위 고가 밑을 지나는 점 둘레를 낮춤(양 끝 높이는 그대로, KF 경사)
                    o = np.minimum(o, np.maximum(np.maximum(cz + KF * np.abs(sl - sc), 0), np.maximum(oa - KF * sl, ob - KF * (Li - sl))))
                ha, hb = hg[m][0], hg[m][-1]
                z[m] = np.maximum(ha + (hb - ha) * sl / Li + o, hg[m] + np.minimum(o, 4.5))
            elif oa > 0 or ob > 0:
                o = np.maximum(0, np.maximum(oa - Kp * sl, ob - Kp * (Li - sl)))
                z[m] = hg[m] + o
            elif i not in APR and i not in DIP:
                continue
            if i in DIP:  # 고가 밑을 지나는데 고가가 못 오르면 땅을 판다(양 끝은 땅 높이 그대로, GD 경사). 땅보다 낮으면 깎은 길(터널 표시)
                dep = np.zeros(len(sl))
                gd = gdf(i)
                for sc, dd in DIP[i]: dep = np.maximum(dep, dd - gd * np.abs(sl - sc))
                if 0 not in DOPEN[i]: dep = np.minimum(dep, gd * sl)
                if 1 not in DOPEN[i]: dep = np.minimum(dep, gd * (Li - sl))
                z[m] = z[m] - dep; tflag[m] |= z[m] < hg[m] - 0.5  # 내려오는 램프면 그 램프 높이에서 판다
            if i in APR:  # 터널 진입로: 입구에서 최대 경사선 위로는 못 올라간다. 땅보다 낮으면 깎은 길(터널 표시)
                for c0_, fwd, g in APR[i]:
                    z[m] = np.minimum(z[m], c0_ + g * (sl if fwd else Li - sl))
                tflag[m] |= z[m] < hg[m] - 0.5
            off[m] = z[m] - hg[m]
        if treal.any():
            bnd = np.isin(np.round(ds, 3), np.round([P_a[i] * L for i in pieces_of[s]] + [P_b[i] * L for i in pieces_of[s]], 3))
        if treal.any():  # 터널 안 경사는 8% 까지: '땅 - 7.5m' 를 따라가다 가파른 산비탈에서 50~80% 로 꺾이던 것(정밀 지형에서 두드러짐)
            k = 0
            while k < len(ds):
                if not treal[k]: k += 1; continue
                e = k
                while e + 1 < len(ds) and treal[e + 1]: e += 1
                # 땅 높이에 닿은 점(입구)과 조각 경계(다른 segment 와 만나는 터널 교차점)는 묶는다 → 교차점 높이가 segment 마다 달라지지 않게
                z0r = z[k:e + 1].copy(); A = np.where((z0r >= hg[k:e + 1] - 0.3) | bnd[k:e + 1], z0r, -1e9)
                for j in range(k + 1, e + 1):
                    z[j] = min(z[j], z[j - 1] + TUN_G * (ds[j] - ds[j - 1])); A[j - k] = max(A[j - k], A[j - k - 1] - TUN_G * (ds[j] - ds[j - 1]))
                for j in range(e - 1, k - 1, -1):
                    z[j] = min(z[j], z[j + 1] + TUN_G * (ds[j + 1] - ds[j])); A[j - k] = max(A[j - k], A[j - k + 1] - TUN_G * (ds[j + 1] - ds[j]))
                z[k:e + 1] = np.minimum(np.maximum(z[k:e + 1], A), np.maximum(hg[k:e + 1], z0r))  # 입구에서 경사 8% 로 내려가는 선 아래로는 안 깎는다
                k = e + 1
            off = z - hg
        if len(ds) > 2:
            zs_ = _limit_grade(ds, z)
            if zs_ is not None: z = zs_; off = z - hg; nsm += 1
        out[s] = (ds, z, off, tflag)
    log('road_z profiles', len(out), 'tunnel pieces', len(tun), 'cliffs smoothed', nsm)
    # 땅 위(다리·고가·터널 아닌) 길이 붙는 연결점 좌표(0.5m 격자). build.py deck_profile 이 이 점에서 상판을 길 높이에 묶는다
    global GROUND_NODES
    GROUND_NODES = set()
    for v in range(NN):
        if any(not P_br[i] and not P_tun[i] and T[i] == 0 and P_lev[i] == 0 for i in inc[v]):
            x, y = nxy(v); GROUND_NODES.add((round(x * 2), round(y * 2)))
    log('road_z ground junctions', len(GROUND_NODES))
    compute.debug = dict(ZP=ZP, APR=APR, portals=portals, nxy=nxy, inc=inc, tset=tset, TZ=TZ, P_L=P_L, P_seg=P_seg, P_na=P_na, P_nb=P_nb, HW=HW, T=T, O=O, P_a=P_a, P_b=P_b, P_br=P_br, P_lev=P_lev)
    return out


def _limit_grade(ds, z, g=0.10, thresh=0.25):
    """구간 프로필 안의 절벽(경사 thresh 초과) 펴기. 같은 구간에서 고가 조각과 터널 진입로 조각이 맞붙으면 경계 표본을 나중 조각이 덮어써
    고가 끝 12m 안에서 15m 가 떨어졌다(서해안·제2경인 램프). 경사 g 로 오를 수 있는 위 한계(up)·내려갈 수 있는 아래 한계(lo) 가운데로 3번 당긴다.
    절벽이 없으면 None"""
    dd = np.diff(ds)
    if not (np.abs(np.diff(z)) > thresh * np.maximum(dd, 0.5)).any() or len(ds) > 1500: return None
    z = z.copy(); D = np.abs(ds[:, None] - ds[None, :])
    for _ in range(3):
        up = (z[None, :] + g * D).min(axis=1); lo = (z[None, :] - g * D).max(axis=1)
        z = (np.minimum(z, up) + np.maximum(z, lo)) / 2
    return z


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


def _unify_pass(items, H, back, do_detach):
    """마지막 높이 맞추기(타일 길·길찾기 간선 공용). 모든 보정(deck_profile·PAIR_FIX 등)이 끝난 뒤 한 점에 모인 길 끝 높이가 다르면 차가 점프한다.
    items: [pts(N×2), z(N) 또는 None(= 지형 H), fl, cls, ka, kb] 리스트(제자리에서 고침). ka·kb 는 양 끝 노드 키.
    ① 터널·고가 한가운데(같은 높이로 이어지는 z 길 둘 이상이 땅에서 3m 넘게 떨어짐)에 붙은 땅 위 길(z 없음)은 끝을 back m 물려 떼어 낸다
       — 원본에서 산길·옆 차로가 터널 중간 connector 에 붙어 있어 36m 단차가 났다(두밀로·아차산로 지하차도). 뗀 끝은 키가 바뀐다(ka/kb = None → 호출 쪽이 새 키)
    ② 그 밖에 높이가 다른 끝은 한 높이로: 땅 위 길이 있으면 땅(H), 없으면 가운데 값. 바뀐 양은 경사(차도 6%·터널 8%·보행 20%)로 길을 따라 줄여 가며,
       갈래 없이(차수 2) 이어지는 다음 조각으로도 넘긴다.  돌려주는 값: (뗀 끝 수, 맞춘 끝 수)"""
    ends = collections.defaultdict(list)
    for i, it in enumerate(items):
        if it[3] >= 20 or len(it[0]) < 2: continue
        if it[4] is not None: ends[it[4]].append((i, 0))
        if it[5] is not None: ends[it[5]].append((i, 1))
    def zend(i, e):
        it = items[i]; k = 0 if e == 0 else -1
        return float(it[1][k]) if it[1] is not None else float(H(*it[0][k]))
    def is_ground(i, e):
        it = items[i]
        if it[1] is None: return True
        k = 0 if e == 0 else -1
        return (it[2] & 3) == 0 and abs(float(it[1][k]) - float(H(*it[0][k]))) < 0.5
    deltas, detach = [], []
    for key, L in ends.items():
        if len(L) < 2: continue
        it0 = items[L[0][0]]; x, y = it0[0][0 if L[0][1] == 0 else -1]; h = float(H(x, y))
        G = [(i, e) for i, e in L if is_ground(i, e)]; S = [(i, e, zend(i, e)) for i, e in L if not is_ground(i, e)]
        if not S: continue
        deep = [s for s in S if abs(s[2] - h) > 3]
        if do_detach and G and len(deep) >= 2 and max(s[2] for s in deep) - min(s[2] for s in deep) < 2.0:
            detach += G; S = deep; G = []
        zs = sorted(s[2] for s in S); m = len(zs)
        target = h if G else (zs[m // 2] if m % 2 else (zs[m // 2 - 1] + zs[m // 2]) / 2)
        for i, e, z in S:
            if abs(z - target) > 0.3: deltas.append((i, e, target - z))
    # 바뀐 양을 길 따라 줄여 가며 더한다
    nmove = 0
    for i, e, d in deltas:
        hops = 0
        while abs(d) > 0.05 and hops < 40:
            it = items[i]
            if it[1] is None: break
            g = 0.2 if it[3] >= 10 else 0.08 if (it[2] & 2) else 0.06
            P = it[0]; s = np.concatenate([[0], np.cumsum(np.hypot(*np.diff(P, axis=0).T))]); Lk = s[-1]
            if e == 1: s = Lk - s
            Lt = abs(d) / g
            z = np.asarray(it[1], dtype=float).copy(); z += d * np.clip(1 - s / Lt, 0, 1); it[1] = z; nmove += hops == 0
            if Lk >= Lt: break
            d = d * (1 - Lk / Lt)  # 이 조각 반대쪽 끝에 남은 양 → 갈래 없이 이어지면 다음 조각으로
            k2 = it[5] if e == 0 else it[4]; nx = [(j, f) for j, f in ends.get(k2, []) if j != i]
            if len(nx) != 1: break
            i, e = nx[0]; hops += 1
    for i, e in detach:
        it = items[i]; P = it[0]
        seg = np.hypot(*np.diff(P, axis=0).T); Lk = seg.sum()
        if Lk < 0.3: continue
        back = min(back, Lk * 0.3)  # 타일 경계에서 잘린 짧은 조각도 뗀다
        ls = shapely.LineString(P); q = ls.interpolate(back if e == 0 else Lk - back)
        if e == 0:
            k = int(np.searchsorted(np.cumsum(seg), back)); it[0] = np.vstack([[q.x, q.y], P[k + 1:]])
            if it[1] is not None: it[1] = np.concatenate([[np.interp(back, np.concatenate([[0], np.cumsum(seg)]), it[1])], np.asarray(it[1])[k + 1:]])
            it[4] = None
        else:
            cs = np.concatenate([[0], np.cumsum(seg)]); k = int(np.searchsorted(cs, Lk - back)) - 1
            it[0] = np.vstack([P[:k + 1], [[q.x, q.y]]])
            if it[1] is not None: it[1] = np.concatenate([np.asarray(it[1])[:k + 1], [np.interp(Lk - back, cs, it[1])]])
            it[5] = None
    return len(detach), nmove


def unify_nodes(items, H, log=print, back=0.8):
    """마지막 높이 맞추기(타일 길·길찾기 간선 공용) — 설명은 _unify_pass. 짧은 조각에서 양 끝 맞춤이 겹치면 한 번에 안 맞아 4번까지 되풀이한다"""
    nd, nm = _unify_pass(items, H, back, True); tot = nm
    for _ in range(3):
        _, nm = _unify_pass(items, H, back, False); tot += nm
        if not nm: break
    log('unify_nodes detached', nd, 'moved ends', tot, 'left after last pass', nm)
    return nd, tot
