"""길찾기 그래프: Overture 도로 segment 를 connector(교차점) 기준으로 잘라 web/data/route.bin 으로 굽는다.
build.py 끝에서 그 안의 H()·deck_profile()·CLS 를 받아 실행된다(run(ns)).

형식(gzip, 리틀엔디안): uint32 헤더길이 + JSON 헤더(4바이트 정렬로 공백 채움) + 배열들(헤더 'arrays' 순서).
  nx, ny  Int32[nn]   노드 좌표(0.1m)
  ea, eb  Uint32[ne]  간선 양 끝 노드. 일방통행이면 ea→eb 방향만
  elen    Float32[ne] 길이(m)
  gxy     Int16[2*ng] 간선 중간점들, 앞 점에서의 차이(0.1m). 간선 순서대로 이어 붙임
  ez      Int16[nz]   높이 있는 간선(efl&32: 다리·고가·램프·터널)의 점별 높이(0.1m, 양 끝 포함)
  enp     Uint16[ne]  간선 중간점 개수
  ecls    Uint8[ne]   도로 등급(build.py CLS, 1~15)
  efl     Uint8[ne]   1 다리 2 터널·지하 4 일방통행 16 공사중 32 높이 있음
"""
import collections, gzip, json, math, struct
import numpy as np, shapely, shapely.ops


def run(ns):
    load, CLS, H, deck_profile, log, OUT = ns['load'], ns['CLS'], ns['H'], ns['deck_profile'], ns['log'], ns['OUT']
    ROADZ, piece_z = ns['ROADZ'], ns['road_z'].piece_z
    PFX = ns.get('PAIR_FIX', np.zeros((0, 3)))
    if len(PFX):
        import scipy.spatial
        _kd = scipy.spatial.cKDTree(PFX[:, :2])
    def pair_dz(P):
        dist, j = _kd.query(np.asarray(P)[:, :2], distance_upper_bound=4)
        out = np.zeros(len(P)); m = np.isfinite(dist); out[m] = PFX[j[m], 2]; return out
    geoms, rows = load('segment', ['geometry', 'subtype', 'class', 'connectors', 'road_flags', 'access_restrictions', 'level_rules'])
    node_of, nodes = {}, []
    edges = []  # [a, b, cls, fl, pts(np Nx2)]

    def nid(cid, x, y):
        i = node_of.get(cid)
        if i is None:
            i = node_of[cid] = len(nodes); nodes.append((x, y))
        return i

    for si, (g, r) in enumerate(zip(geoms, rows)):
        if g is None or g.geom_type != 'LineString' or r['subtype'] != 'road': continue
        prof = ROADZ.get(si)
        cls = CLS.get(r['class'] or 'unknown', 7)
        cons = sorted((c['at'], c['connector_id']) for c in (r['connectors'] or []))
        if len(cons) < 2: continue
        one = 0
        for a in (r['access_restrictions'] or []):
            w = a.get('when') or {}
            if a.get('access_type') == 'denied' and w.get('heading') in ('backward', 'forward') and not w.get('mode') and not w.get('vehicle') and not w.get('using') and not w.get('recognized'):
                one = 1 if w['heading'] == 'backward' else -1
        base, ranges = 0, []
        for f in (r['road_flags'] or []):
            bit = 0
            for v in f['values']:
                bit |= {'is_bridge': 1, 'is_tunnel': 2, 'is_under_construction': 16}.get(v, 0)
            if not bit: continue
            if f['between'] is None: base |= bit
            else: ranges.append((f['between'][0], f['between'][1], bit))
        for lv in (r.get('level_rules') or []):
            v = lv.get('value')
            if v is None or v >= 0: continue
            if lv.get('between') is None: base |= 2
            else: ranges.append((lv['between'][0], lv['between'][1], 2))
        L = g.length
        if L <= 0: continue
        for (a0, c0), (a1, c1) in zip(cons[:-1], cons[1:]):
            if a1 - a0 < 1e-9 or c0 == c1: continue
            sub = shapely.ops.substring(g, a0 * L, a1 * L)
            if sub.geom_type != 'LineString': continue
            m = (a0 + a1) / 2; fl = base
            for ra, rb, bit in ranges:
                if ra <= m <= rb: fl |= bit
            raw = np.asarray(sub.coords)[:, :2]
            if len(raw) < 2: continue
            zc = None  # 고가·램프·터널·다리면 점별 높이(road_z), flag 32
            if prof is not None:
                P2, zz, off, tf = piece_z(prof, L, a0, raw)
                if (fl & 1) and not tf.any(): zz = deck_profile(P2, zz)
                if (fl & 1) and len(PFX): zz = zz + pair_dz(P2)  # 한강 다리 상하행 높이 맞춤(build.py PAIR_FIX)
                if tf.any() or (fl & 1) or np.abs(off).max() > 0.3:
                    raw, zc = P2, zz; fl |= 32
                    if tf.any(): fl |= 2
            elif fl & 1:
                dd = np.concatenate([[0], np.cumsum(np.hypot(*np.diff(raw, axis=0).T))]); Lb = dd[-1] or 1
                h0, h1 = float(H(*raw[0])), float(H(*raw[-1]))
                zc = deck_profile(raw, h0 + (h1 - h0) * dd / Lb); fl |= 32
            if zc is None:
                raw = np.asarray(shapely.simplify(sub, 0.7).coords)[:, :2]  # 끝점은 그대로, 중간점만 줄인다
            pts = np.column_stack([raw, zc if zc is not None else np.full(len(raw), np.nan)])
            ia, ib = nid(c0, *pts[0, :2]), nid(c1, *pts[-1, :2])
            if one == -1: ia, ib, pts = ib, ia, pts[::-1]
            if one: fl |= 4
            edges.append([ia, ib, cls, fl, pts])
    del geoms, rows
    log('route raw nodes', len(nodes), 'edges', len(edges))
    # 길 끝 높이 마지막 맞추기(build.py 타일과 같은 규칙, road_z.unify_nodes) — 뗀 끝은 새 노드
    _items = [[e[4][:, :2], (None if np.isnan(e[4][:, 2]).all() else e[4][:, 2].astype(float)), e[3], e[2], e[0], e[1]] for e in edges]
    ns['road_z'].unify_nodes(_items, H, log)
    for e, it in zip(edges, _items):
        for k, col in ((4, 0), (5, 1)):
            if it[k] is None:
                x, y = it[0][0] if col == 0 else it[0][-1]; it[k] = len(nodes); nodes.append((x, y))
        e[0], e[1] = it[4], it[5]
        e[4] = np.column_stack([it[0], it[1] if it[1] is not None else np.full(len(it[0]), np.nan)])
    del _items

    # 가지 없는 중간 연결점(차수 2, 양쪽 간선 속성 같고 일방통행 방향이 이어짐)은 합친다
    inc = collections.defaultdict(list)
    for ei, e in enumerate(edges):
        inc[e[0]].append(ei); inc[e[1]].append(ei)
    def mergeable(n):
        es = inc[n]
        if len(es) != 2 or es[0] == es[1]: return False
        e1, e2 = edges[es[0]], edges[es[1]]
        if e1[2] != e2[2] or e1[3] != e2[3] or e1[0] == e1[1] or e2[0] == e2[1]: return False
        if e1[3] & 4: return (e1[1] == n and e2[0] == n) or (e2[1] == n and e1[0] == n)
        return True
    keep = np.array([not mergeable(n) for n in range(len(nodes))])
    done = np.zeros(len(edges), bool)
    out = []
    def walk(start, ei):
        # start(keep 노드)에서 ei 를 따라 다음 keep 노드까지 이어 붙인다
        e = edges[ei]; cur = start; pts = []; rev = False
        while True:
            done[ei] = True
            fwd = e[0] == cur
            seg = e[4] if fwd else e[4][::-1]
            if e[3] & 4 and not fwd: rev = True
            pts.append(seg if not pts else seg[1:])
            cur = e[1] if fwd else e[0]
            if keep[cur] or cur == start: break
            nxt = [x for x in inc[cur] if x != ei]
            if not nxt or done[nxt[0]]: break
            ei = nxt[0]; e = edges[ei]
        P = np.concatenate(pts)
        a, b = start, cur
        if rev: a, b, P = b, a, P[::-1]
        out.append([a, b, edges[ei][2], edges[ei][3], P])
    for n in range(len(nodes)):
        if not keep[n]: continue
        for ei in inc[n]:
            if not done[ei]: walk(n, ei)
    for ei in range(len(edges)):  # 전부 중간점인 고리
        if not done[ei]:
            keep[edges[ei][0]] = True; walk(edges[ei][0], ei)
    used = sorted({e[0] for e in out} | {e[1] for e in out})
    remap = {n: i for i, n in enumerate(used)}
    log('route merged nodes', len(used), 'edges', len(out))

    nx = np.array([round(nodes[n][0] * 10) for n in used], '<i4'); ny = np.array([round(nodes[n][1] * 10) for n in used], '<i4')
    ea, eb, elen, enp, ecls, efl, gxy, ez = [], [], [], [], [], [], [], []
    for a, b, cls, fl, P in out:
        q = np.round(P[:, :2] * 10).astype(np.int64)
        q[0] = (nx[remap[a]], ny[remap[a]]); q[-1] = (nx[remap[b]], ny[remap[b]])
        mid = []
        for i in range(1, len(q) - 1):
            d = q[i] - (q[mid[-1]] if mid else q[0])
            if abs(d[0]) > 32000 or abs(d[1]) > 32000: continue
            mid.append(i)
        mid = mid[:65533]
        prev = q[0]
        for i in mid:
            gxy.extend((int(q[i][0] - prev[0]), int(q[i][1] - prev[1]))); prev = q[i]
        if fl & 32:
            zz = P[[0] + mid + [len(P) - 1], 2]
            zz = np.where(np.isnan(zz), H(P[[0] + mid + [len(P) - 1], 0], P[[0] + mid + [len(P) - 1], 1]), zz)
            ez.extend(int(round(z * 10)) for z in zz)
        ea.append(remap[a]); eb.append(remap[b]); enp.append(len(mid)); ecls.append(cls); efl.append(fl)
        elen.append(float(np.hypot(*np.diff(P[:, :2], axis=0).T).sum()))
    arrs = [('nx', nx), ('ny', ny), ('ea', np.array(ea, '<u4')), ('eb', np.array(eb, '<u4')), ('elen', np.array(elen, '<f4')),
            ('gxy', np.array(gxy, '<i2')), ('ez', np.array(ez, '<i2')), ('enp', np.array(enp, '<u2')), ('ecls', np.array(ecls, 'u1')), ('efl', np.array(efl, 'u1'))]
    hdr = {'nn': len(used), 'ne': len(out), 'arrays': [[k, str(v.dtype.str), len(v)] for k, v in arrs]}
    hb = json.dumps(hdr).encode()
    hb += b' ' * ((-len(hb) - 4) % 4)
    body = b''.join(struct.pack('<I', len(hb)) + hb for _ in [0])
    for k, v in arrs:
        body += v.tobytes() + b'\0' * ((-len(v.tobytes())) % 4)
    with gzip.open(f'{OUT}/route.bin', 'wb', 9) as f:
        f.write(body)
    import os
    log('route.bin', os.path.getsize(f'{OUT}/route.bin'), 'bytes raw', len(body))
