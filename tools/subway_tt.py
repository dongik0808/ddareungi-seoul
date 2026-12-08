"""실제 열차 시간표(raw/subway_tt, tools/fetch_subway_tt.py)를 build_subway 의 운행 계통(rel)에 붙인다.

열차(노선·방향·요일·열차번호)마다 정차역 이름 순서를 계통 정차역 순서에 맞춰(앞으로만, 같은 노선 계통 중 가장 많이 맞는 것)
pattern = [a, 정차 k=a..b 의 도착 오프셋(초, 통과 -1)] 과 trip = [기준 시각 D(=a 도착, 하루 초, 자정 넘으면 +86400), pattern, 급행(지나치는 역이 있음)] 을 만든다.
유효 기간(vldBgngDt~vldEndDt)이 기준일을 품는 행만, 임시 시간표(Y)는 안 쓴다. 도착 시각이 비고 출발만 있는 중간 역은 통과로 본다.
순환선(첫 역 = 끝 역)은 계통 끝을 넘으면 처음부터 이어 붙인다(다른 trip 으로 나눔).
"""
import collections, datetime, gzip, json, pathlib, re
import rail_lines

ROOT = pathlib.Path(__file__).resolve().parent.parent
TT = ROOT / 'raw' / 'subway_tt' / 'tt'
CODE = {'1호선': '1', '2호선': '2', '3호선': '3', '4호선': '4', '5호선': '5', '6호선': '6', '7호선': '7', '8호선': '8', '9호선': '9',
        'GTX-A': 'GA', '경강선': 'KK', '경의선': 'GJ', '경춘선': 'GC', '공항철도': 'AR', '김포도시철도': 'GG', '서해선': 'WS', '수인분당선': 'SB',
        '신림선': 'SL', '신분당선': 'SS', '용인경전철': 'EV', '우이신설경전철': 'UI', '인천2호선': 'I2', '인천선': 'I1'}
# 시간표 역 이름 ↔ OSM 역 이름이 다른 곳(정규화 뒤)
ALIAS = {'서울역': '서울', '총신대입구': '이수', '쌍용': '쌍용', '신촌(경의중앙선)': '신촌'}


def sec(s):
    if not s: return None
    h, m, x = (int(v) for v in s.split(':'))
    t = h * 3600 + m * 60 + x
    return t + 86400 if h < 3 else t  # 새벽 0~2시 = 전날 운행의 연장


def names(nm):
    a = rail_lines.alts(nm)
    return a | {ALIAS[x] for x in a if x in ALIAS}


def load(today=None):
    """→ {(code, 'w'|'e'): [trip...]}, trip = dict(no, exp, stops=[(이름들, 도착초|None, 출발초)])"""
    now = (today or datetime.datetime.now()).strftime('%Y-%m-%d %H:%M:%S')
    out = collections.defaultdict(list); n_rows = 0
    for p in sorted(TT.glob('*_N.json.gz')):
        rows = json.loads(gzip.decompress(p.read_bytes()))
        rows = [r for r in rows if r['vldBgngDt'] <= now and (r['vldEndDt'] is None or r['vldEndDt'] > now)]
        if not rows: continue
        code = CODE.get(rows[0]['lineNm'])
        if not code: continue
        wk = 'w' if rows[0]['wkndSe'] == '평일' else 'e'
        by = collections.defaultdict(list)
        for r in rows: by[(r['trainno'], r['vldBgngDt'])].append(r)
        latest = {}
        for (no, v) in by:  # 같은 열차번호의 판이 둘이면 늦게 시작한 판
            if no not in latest or v > latest[no]: latest[no] = v
        for no, v in latest.items():
            rs = by[(no, v)]
            st = [(names(r['stnNm']), sec(r['trainArvlTm']), sec(r['trainDptreTm'])) for r in rs]
            # 도착이 출발보다 늦거나 10분 넘게 이른 행(인천2호선 검암 '24:01'·'23:49' 도착 같은 오류)은 출발 시각으로
            st = [(nm, dep if (arr is not None and dep is not None and not (0 <= dep - arr <= 600)) else arr, dep) for nm, arr, dep in st if arr is not None or dep is not None]
            st.sort(key=lambda s: s[1] if s[1] is not None else s[2])
            if len(st) < 2: continue
            out[(code, wk)].append(dict(no=no, exp=any(r['etrnYn'] == 'Y' for r in rs), stops=st)); n_rows += len(st)
    return out, n_rows


def attach(rels, st_alts, log=print, today=None):
    """rels: build_subway 출력 계통 목록(c, st[역 번호]), st_alts: 역 번호 → 이름 후보 집합. 각 계통에 'tt': {'w': [pats, trips], 'e': [...]} 를 붙인다."""
    trips, n_rows = load(today)
    log('timetable rows', n_rows, 'trips', sum(len(v) for v in trips.values()))
    idx = []  # 계통마다 {이름: [k...]}
    for r in rels:
        m = collections.defaultdict(list)
        for k, si in enumerate(r['st']):
            for a in st_alts[si] | {ALIAS[x] for x in st_alts[si] if x in ALIAS}: m[a].append(k)
        idx.append(m)
    by_code = collections.defaultdict(list)
    for i, r in enumerate(rels): by_code[r['c']].append(i)
    stat = collections.Counter()
    acc = [{'w': ({}, []), 'e': ({}, [])} for _ in rels]

    def match(i, stops):
        """앞으로만 맞추기 → [(k, 도착, 출발, 정차?)] 조각들(순환선은 끝을 넘으면 새 조각)"""
        r, m = rels[i], idx[i]; n = len(r['st']); loop = r['st'][0] == r['st'][-1]
        segs, cur, last = [], [], -1
        for nm, arr, dep in stops:
            ks = sorted({k for a in nm for k in m.get(a, ())})
            nxt = [k for k in ks if k > last]
            if not nxt and loop and ks and cur:  # 순환선 이음매: 끝 역(= 첫 역)에서 다시 0 번부터
                segs.append(cur); prev = cur[-1]
                cur = [(0,) + prev[1:]] if prev[0] == n - 1 else []
                last = 0 if cur else -1; nxt = [k for k in ks if k > last]
            if not nxt: continue
            k = nxt[0]; cur.append((k, arr, dep, arr is not None)); last = k
        if cur: segs.append(cur)
        return segs

    for (code, wk), L in trips.items():
        cand = by_code.get(code, [])
        if not cand: stat['no rel ' + code] += len(L); continue
        known = set().union(*[set(idx[i]) for i in cand])
        for tr in L:
            want = sum(1 for nm, *_ in tr['stops'] if nm & known)
            if want < 2: stat['outside'] += 1; continue
            best = None
            for i in cand:
                segs = match(i, tr['stops']); got = sum(len(s) for s in segs)
                span = sum(s[-1][0] - s[0][0] for s in segs)
                key = (got, -span, -int(rels[i].get('x', 0)) if not tr['exp'] else int(rels[i].get('x', 0)))
                if best is None or key > best[0]: best = (key, i, segs)
            (got, *_), i, segs = best
            if got < max(2, 0.8 * want): stat['weak ' + code + wk] += 1; continue
            stat['ok'] += 1
            pats, tl = acc[i][wk]
            for sg in segs:
                if len(sg) < 2: continue
                a, b = sg[0][0], sg[-1][0]
                t0 = sg[0][1] if sg[0][1] is not None else sg[0][2]
                offs = [-1] * (b - a + 1)
                for k, arr, dep, stop in sg:
                    tt = arr if arr is not None else dep
                    if stop or k in (a, b): offs[k - a] = int(round(tt - t0))
                key = (a, tuple(offs))
                if key not in pats: pats[key] = len(pats)
                # 급행 = 구간 안에 서지 않는 역이 있는 열차(etrnYn 은 모든 역에 서는 열차에도 Y 가 붙어 있다 — 9호선 C9007)
                tl.append((int(t0), pats[key], int(-1 in offs[1:-1])))
    n_tr = 0
    for r, A in zip(rels, acc):
        tt = {}
        for wk, (pats, tl) in A.items():
            if not tl: continue
            tl.sort(); n_tr += len(tl)
            P = [None] * len(pats)
            for (a, offs), j in pats.items(): P[j] = [a] + list(offs)
            tt[wk] = [P, [v for t in tl for v in t]]
        if tt: r['tt'] = tt
    have = {r['c'] for r in rels if 'tt' in r}
    for r in rels:  # 시간표가 있는 노선의 나머지 OSM 계통(구간·급행 변형)은 열차를 따로 만들지 않는다 — 실제 열차는 다른 계통에 붙었다
        if r['c'] in have and 'tt' not in r: r['tt'] = {}
    log('timetable match', dict(stat), 'rels with tt', sum(1 for r in rels if 'tt' in r), '/', len(rels), 'trips', n_tr)


def attach_exits(rels, out_st, st_alts, log=print):
    """빠른하차(raw/subway_tt/fast_exit.json, 1~8호선)를 역·노선 L[c]['fx'] = [[다음 역 번호, 칸, 문, 종류 0 계단·1 에스컬레이터·2 엘리베이터]] 로.
    방향은 drtnInfo(진행 방향 다음 역 이름)를 그 역 다음 정차역 이름과 맞춰 고른다. 칸·문 번호는 열차 진행 방향 앞에서부터."""
    p = ROOT / 'raw' / 'subway_tt' / 'fast_exit.json'
    if not p.exists(): return
    rows = json.loads(p.read_text(encoding='utf-8'))
    al = [a | {ALIAS[x] for x in a if x in ALIAS} for a in st_alts]
    nxt = collections.defaultdict(set)  # (역, 노선) → 다음 정차역들
    for r in rels:
        for k in range(len(r['st']) - 1): nxt[(r['st'][k], r['c'])].add(r['st'][k + 1])
    KIND = {'계단': 0, '에스컬레이터': 1, '엘리베이터': 2}
    stat = collections.Counter(); seen = set()
    for x in rows:
        c = CODE.get(x['lineNm']); kind = KIND.get(x['plfmCmgFac'])
        m = re.fullmatch(r'(\d+)-(\d+)', (x['qckgffVhclDoorNo'] or '').strip())
        if not c or kind is None or not m: stat['bad'] += 1; continue
        nm, dn = names(x['stnNm']), names(x['drtnInfo'] or '')
        hit = [i for i, s in enumerate(out_st) if c in s['L'] and al[i] & nm]
        if not hit: stat['no station'] += 1; continue
        si = hit[0]; nn = [j for j in nxt[(si, c)] if al[j] & dn]
        if not nn: stat['no dir'] += 1; continue
        key = (si, c, nn[0], int(m[1]), int(m[2]), kind)
        if key in seen: continue
        seen.add(key); out_st[si]['L'][c].setdefault('fx', []).append(list(key[2:])); stat['ok'] += 1
    log('fast exit', dict(stat), 'stations', len({k[:2] for k in seen}))
