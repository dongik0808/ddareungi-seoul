"""보도 시설물: raw/street/*(tools/fetch_street.py) + raw/infra.parquet(OSM) → web/data/street/p_{px}_{py}.bin(타일 묶음마다) + meta.json

  만들기: .venv/Scripts/python tools/build_street.py   (web/data/p_*.bin 이 먼저 있어야 한다 — 도로 모양이 바뀌면 다시)

실제 자료: 가로수 위치·수종(서울 28만·의정부는 줄기 굵기까지, 산림청 자료의 고양·성남·부평·하남 등), 전봇대·가로등·표지 기둥 위치와 안전표지 번호·글(서울 T-GIS),
그늘막(서울·경기), 벤치·쓰레기통·볼라드·소화전·자전거 거치대·우체통(OSM).
근사: 화면 차도 폭이 실제와 달라 차도 안에 찍힌 것은 가장자리 밖으로 민다(그 밖은 원래 자리), 표지가 보는 쪽(그 길의 차 진행 방향), 나무 크기(줄기 굵기 자료가 없으면 수종 평균).

형식(gzip, 리틀엔디안): u16 타일 수, 타일마다 i16 tx, i16 ty, u16 나무, u16 기둥, u16 물건
  나무 u16 x, u16 y(0.05m), u8 수종 묶음, u8 줄기 지름 cm(0 = 모름)
  기둥 u16 x, u16 y, u8 종류(0 전봇대 1 가로등 2 표지 기둥 3 보행등, +16 = 일방통행 길의 왼쪽), u8 방향(차 진행 방향, 256 = 한 바퀴), u8 표지 수, 표지마다 u16(meta.signs 번호, 0x8000 = 뒤쪽을 봄)
  물건 u16 x, u16 y, u8 종류(ITEM), u8 방향
"""
import collections, csv, gzip, io, json, math, re, struct, sys, time, zipfile
from pathlib import Path
import numpy as np, openpyxl, pyarrow.parquet as pq, shapely
from pyproj import Transformer
from shapely import STRtree
sys.path.insert(0, str(Path(__file__).parent))
import tile_read

ROOT = Path(__file__).resolve().parents[1]; RAW = ROOT / 'raw' / 'street'; DATA = ROOT / 'web' / 'data'; OUT = DATA / 'street'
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
RP, RO, RC, RF = [], [0], [], []; XY, OFF = [], [0]; rn = nx = 0; TILES = set()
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
                    if j - i > 1: RP.append(q[i:j]); rn += j - i; RO.append(rn); RC.append(cls); RF.append(fl)
                    i = max(j, i + 1)
            if cls <= 9 and not fl & 2 and m > 1: RP.append(p + [tx * 1000, ty * 1000]); rn += m; RO.append(rn); RC.append(cls); RF.append(fl)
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

# ---- 2. 가로수
SPEC = [(1, '은행'), (2, '버즘|플라타너스|플라타나스'), (6, '메타|낙우송'), (7, '소나무|잣나무|향나무|주목|히말라|개잎갈|전나무|측백|편백|가이즈까|반송|곰솔|해송|적송|금송|스트로브|독일가문비|구상'),
        (3, '느티|느릅|팽나무|참느릅'), (4, '벚|꽃사과|매화|매실|살구|복숭아|자두|산사|배롱|목련|모과|산수유|꽃아그배'), (5, '이팝|때죽|쪽동백|산딸|마가목|층층'),
        (8, '단풍|복자기|신나무|고로쇠|화살나무|홍단풍'), (9, '회화|백합|목백합|튤립|튜울립|아카시|칠엽|마로니에|가죽|가중|상수리|참나무|대왕|핀오크|루브라|졸참|갈참|계수|오동|피나무|물푸레|아까시|포플러|버드'),
        (10, '무궁화|쥐똥|회양목|사철|영산홍|철쭉|화양목|수수꽃다리|라일락|조팝|남천|박태기')]
SPEC = [(k_, re.compile(v)) for k_, v in SPEC]; _sp = {}; unk = collections.Counter()
def spec(n):
    n = (n or '').strip()
    if n not in _sp: _sp[n] = next((k_ for k_, r in SPEC if r.search(n)), 0)
    if not _sp[n]: unk[n] += 1
    return _sp[n]
tx_, ty_, ts, td = [], [], [], []
wb = openpyxl.load_workbook(RAW / 'tree_seoul' / 'data.xlsx', read_only=True); n0 = 0
for ws in wb:
    lo, la = [], []
    for r in ws.iter_rows(min_row=4, values_only=True):
        x, y = num(r[5] if len(r) > 5 else None), num(r[6] if len(r) > 6 else None)
        if 37 < x < 38 and 126 < y < 128: x, y = y, x  # 경도·위도가 뒤바뀐 줄
        if '공분' in str(r[2]): continue  # 나무가 없는 빈 자리
        if 126 < x < 128 and 37 < y < 38: lo.append(x); la.append(y); ts.append(spec(r[2])); td.append(0)
        elif r[0]: n0 += 1
    x, y = ll(lo, la) if lo else ([], []); tx_ += list(x); ty_ += list(y)
log('서울 가로수', len(tx_), '좌표 없음', n0)
for r in csv.DictReader(io.open(RAW / 'tree_ujb' / 'data.csv', encoding='cp949', errors='replace', newline='')):
    x, y = num(r['수목경도']), num(r['수목위도'])
    if 126 < x < 128 and 37 < y < 38: a, b = ll(x, y); tx_.append(float(a)); ty_.append(float(b)); ts.append(spec(r['수목명'])); d = num(r['흉고직경']); td.append(int(min(d, 90)) if d > 0 else 0)
K = collections.defaultdict(dict)  # 산림청: 부평구 줄이 최대 48번씩 되풀이돼 있어 좌표가 같은 줄은 하나로
with io.open(RAW / 'tree_kfs' / 'data.csv', encoding='cp949', errors='replace', newline='') as f:
    for r in csv.reader(f):
        if len(r) > 13 and r[12].startswith('EPSG') and r[0][:2] in ('경기', '인천', '서울'): K[r[12]].setdefault((r[10], r[11]), (r[4], r[5]))
for code, m in K.items():
    P = [(num(a), num(b), *v) for (a, b), v in m.items()]; P = [p for p in P if p[0] == p[0] and p[1] == p[1]]
    x, y = tm(code, [p[0] for p in P], [p[1] for p in P]); tx_ += x.tolist(); ty_ += y.tolist()
    for p in P: ts.append(spec(p[2])); d = num(p[3]); td.append(int(min(d, 90)) if d > 0 else 0)
P = np.column_stack([tx_, ty_]); ts, td = np.array(ts), np.array(td)
inmap = lambda P: np.array([(int(a), int(b)) in TILES for a, b in np.floor(P / 1000)], bool)
m = np.isfinite(P).all(1); P, ts, td = P[m], ts[m], td[m]; m = inmap(P); P, ts, td = P[m], ts[m], td[m]; log('지도 안', len(P), '수종 모름', unk.most_common(12))
_l = pq.read_table(ROOT / 'raw' / 'land.parquet', columns=['geometry', 'subtype', 'class']).to_pylist(); O = shapely.from_wkb([r['geometry'] for r in _l if r['subtype'] == 'tree' and r['class'] == 'tree'])
O = O[shapely.get_type_id(O) == 0]; ox, oy = ll(shapely.get_x(O), shapely.get_y(O)); osm = STRtree(shapely.points(ox, oy)); del _l
m = thin(P, 0.8); P, ts, td = P[m], ts[m], td[m]; dup = np.zeros(len(P), bool); dup[osm.query(shapely.points(P), predicate='dwithin', distance=3)[0]] = True  # 타일에 이미 든 OSM 나무
UP = np.nonzero(RF & 1)[0]; UT = STRtree(RL[UP])
def under(P, mg):  # 다리·고가 상판 밑(나무·전봇대가 상판을 뚫고 솟는다)
    g = shapely.points(P); a, r = UT.query(g, predicate='dwithin', distance=9 + mg); m = shapely.distance(g[a], RL[UP[r]]) < RH[UP[r]] + mg; h = np.zeros(len(P), bool); h[a[m]] = True; return h
Q, ok = push(P, 0.9); moved = np.hypot(*(Q - P).T); ib = inside_bld(Q); ud = under(Q, 1.2); m = ok & ~ib & ~dup & ~ud & (moved < 5.5) & inmap(Q)
log(f'가로수 {m.sum()} / 겹침 뺀 {len(P)} (OSM 과 겹침 {dup.sum()}, 건물 안 {ib.sum()}, 고가 밑 {ud.sum()}, 길 한가운데 {(~ok | (moved >= 5.5)).sum()}, 차도 밖으로 민 것 {(moved > 0.01).sum()} 중앙값 {np.median(moved[moved > 0.01]):.1f}m)')
TREE = (Q[m], ts[m], td[m]); log('수종 묶음', dict(collections.Counter(ts[m].tolist())))

# ---- 3. 기둥(T-GIS 지주)과 안전표지
def shp(name):
    z = zipfile.ZipFile(RAW / name / 'data.zip'); n = [i for i in z.namelist() if i.lower().endswith('.dbf')][0]; f = z.read(n); N, hl, rl = struct.unpack('<IHH', f[4:12]); F = {}; o = 1
    for i in range(32, hl - 1, 32):
        if f[i] == 13: break
        F[f[i:i + 11].split(b'\0')[0].decode()] = (o, f[i + 16]); o += f[i + 16]
    s = z.read(n[:-3] + 'shp'); pts = []; o = 100
    while o < len(s):
        L = struct.unpack('>i', s[o + 4:o + 8])[0] * 2; t = struct.unpack('<i', s[o + 8:o + 12])[0]; pts.append(struct.unpack('<2d', s[o + 12:o + 28]) if t in (1, 11, 21) else (math.nan, math.nan)); o += 8 + L
    def rows():
        for i in range(N):
            r = f[hl + i * rl:hl + (i + 1) * rl]; yield lambda k, r=r: r[F[k][0]:F[k][0] + F[k][1]].decode('cp949', 'replace').strip()
    return pts, rows
pt, rows = shp('tgis_pole'); KIND = {'008': 0, '015': 0, '007': 1, '001': 2, '005': 2, '006': 2, '016': 2, '017': 2, '014': 2, '013': 2, '018': 2, '999': 2}
pole = {}  # 관리번호 → [종류, x, y]
for p, g in zip(pt, rows()):
    k_ = KIND.get(g('A062_KND_C'))
    if k_ is None or g('EVE_CDE') != '001' or g('FRM_CDE') == '003' or p[0] != p[0]: continue
    pole[g('MGRNU')] = [k_, *p]
ids = list(pole); x, y = tm('EPSG:5186', [pole[i][1] for i in ids], [pole[i][2] for i in ids])
for i, a, b in zip(ids, x.tolist(), y.tolist()): pole[i][1:] = [a, b]
SPEED = {'220-1': 30, '220-2': 40, '220-3': 50, '220-4': 60, '220-5': 70, '220-6': 80}
PIC = set('101 104 107 111 112 119 129 132 133 134 140 203 205 211 212 213 214 216 217 218 219 226 227 228 230 301 302 303 304 306 307 308 309 311 312 313 317 322 324 325 326 327 328 329 330'.split())
DEF = {'428': '견인지역', '418': '구간내', '417': '여기부터', '419': '여기까지'}; TEXT = set('401 402 403 405 406 407 412 413 414 415 416 417 418 419 425 428'.split())
def sign_type(n, rmk):
    s = re.sub(r'\(양면표지\)|양면표지|양면설치|LED|발광형?|태양광|[/\r\n]|신규|교체|\?', ' ', rmk); s = re.sub(r'\s+', ' ', s).strip(' ,.-()'); d = re.search(r'(?<!\d)(\d0)(?!\d|m|M)', s)
    if n in PIC: return n, ''
    if n in SPEED or n == '224': v = d[1] if d and int(d[1]) in (20, 30, 40, 50, 60, 70, 80, 90) else SPEED.get(n); return ('224', str(v)) if v else None
    if n == '751': return '751', d[1] if d and d[1] in ('20', '30', '40', '50') else '30'
    if n == '221': h = re.search(r'(\d(?:\.\d)?)\s*[mM]?', s); return ('221', f'{float(h[1]):.1f}') if h and 1.8 <= float(h[1]) <= 6 else None
    if n in TEXT:
        if n == '428': return n, '견인지역'
        if n == '418': h = re.search(r'\d+', s); return (n, f'구간내 {h[0]}m') if h and len(s) < 9 else (n, s or '구간내')
        if not s: return (n, DEF[n]) if n in DEF else None
        if n in ('417', '419'): h = re.fullmatch(r'(\d+)\s*[mM]?', s); return n, f'{DEF[n]} {h[1]}m' if h else s
        return (n, s) if 1 < len(s) <= 26 else None
    return None
pt, rows = shp('tgis_sign'); on = collections.defaultdict(list); cnt = collections.Counter(); NRM = {}; lost = collections.Counter()
for g in rows():
    if g('MRK_MET_CD') in ('002', '004') or g('FRM_CDE') == '003': continue  # 가로 팔·문형 위 표지는 팔 모양 자료가 없어 뺀다
    i = g('A062_MGRNU')
    if i not in pole: continue
    t = sign_type(g('MRK_NUM'), g('RMK'))
    if t and t[0] in TEXT:  # 보조표지는 글만 남긴다(띄어쓰기만 다른 것은 하나로)
        v = t[1] + ')' * max(0, t[1].count('(') - t[1].count(')')); v = v if v.count('(') >= v.count(')') else v.replace(')', ''); t = ('4', NRM.setdefault(re.sub(r'[\s·,]', '', v).lower(), v))
    if t: on[i].append(t); cnt[t] += 1
    else: lost[g('MRK_NUM')] += 1
WIDE = [t for t, c in cnt.most_common() if t[0] == '4' and c >= 6][:200]; SIGNS = [t for t, c in cnt.most_common() if t[0] != '4' and c >= 4] + WIDE; SI = {t: i for i, t in enumerate(SIGNS)}
log('표지', sum(cnt.values()), '그림', len(SIGNS), '글 드물어 뺌', sum(c for t, c in cnt.items() if t not in SI), '모르는 번호', lost.most_common(8))
pp = []
for i in ids:
    k_, x, y = pole[i]; s, seen = [], collections.Counter()
    for t in sorted((t for t in on.get(i, []) if t in SI), key=lambda t: (t[0] == '4', t[1] == '견인지역')):
        if seen[t] < 2 and len(s) < 6: s.append(SI[t] | (0x8000 if seen[t] else 0)); seen[t] += 1
    if k_ == 2 and not s: continue  # 표지 없는 철주(신호등 기둥)는 게임 신호등이 따로 있다
    pp.append((x, y, k_, s))
def add_lamps(x, y): pp.extend((a, b, 1, []) for a, b in zip(x, y))
for n in ('lamp_seoul', 'lamp_gwangjin'):
    R = [(num(r[2]), num(r[1])) for r in csv.reader(io.open(RAW / n / 'data.csv', encoding='cp949', errors='replace', newline='')) if len(r) > 2]; R = [r for r in R if 126 < r[0] < 128 and 37 < r[1] < 38]; add_lamps(*map(list, ll([r[0] for r in R], [r[1] for r in R])))
_i = pq.read_table(ROOT / 'raw' / 'infra.parquet', columns=['geometry', 'class']).to_pylist(); OI = collections.defaultdict(list)
for r in _i: OI[r['class']].append(r['geometry'])
def osmpts(c): g = shapely.centroid(shapely.from_wkb(OI[c])); return ll(shapely.get_x(g), shapely.get_y(g))
add_lamps(*map(list, osmpts('street_lamp')))
P = np.array([p[:2] for p in pp]); kd = np.array([p[2] for p in pp]); sg = [p[3] for p in pp]; m = np.isfinite(P).all(1) & inmap(P); P, kd = P[m], kd[m]; sg = [s for s, a in zip(sg, m) if a]
# 가로등: 가장 가까운 길이 다리면 뺀다(화면이 상판 높이로 그리는 등이 이미 있다). 차도에서 8m 안이면 가장자리에 붙이고, 멀면 보행등
L = np.nonzero(kd == 1)[0]; h, e, r, q = heading(P[L], AT, np.arange(len(RC))); drop = np.zeros(len(P), bool); drop[L[RF[r] & 3 > 0]] = True; far = e > 8; kd[L[far]] = 3
v = P[L] - q; n_ = np.hypot(*v.T); n_[n_ < 0.1] = 1; edge = ~far & (RC[r] <= 6); P[L[edge]] = (q + v / n_[:, None] * (RH[r] + 0.7)[:, None])[edge]
Q, ok = push(P, 0.45); ib = inside_bld(Q)
for mg in (0.2, 0.0, -0.35):  # 골목: 밀면 건물에 묻히는 전봇대는 길 가장자리에 바싹
    j = np.nonzero(ib)[0]
    if len(j): R_, o_ = push(P[j], 0.45); h, e, r, q = heading(R_); v = R_ - q; n_ = np.hypot(*v.T); n_[n_ < 0.1] = 1; R_ = q + v / n_[:, None] * (RH[r] + mg)[:, None]; near = np.hypot(*(R_ - P[j]).T) < 4; Q[j[near]] = R_[near]; ib = inside_bld(Q)
mv = np.hypot(*(Q - P).T); keep = ok & ~ib & ~drop & ~under(Q, 0.5) & (mv < 5.5)
o = np.argsort(np.array([(k_ == 1) * 2 + (not s) for k_, s in zip(kd, sg)]), kind='stable'); o = o[keep[o]]; m = thin(Q[o], 1.0); o = o[m]  # 같은 자리면 표지 달린 것·전봇대 우선
la = np.nonzero(np.isin(kd[o], (1, 3)))[0]; m = thin(Q[o[la]], 9); o = np.delete(o, la[~m]); P, kd, sg = Q[o], kd[o], [sg[i] for i in o]; H, _, r, q = heading(P); left = np.cos(H) * (P[:, 1] - q[:, 1]) - np.sin(H) * (P[:, 0] - q[:, 0]) > 0; kd = kd + left * 16
log('기둥', dict(zip(['전봇대', '가로등', '표지 기둥', '보행등'], np.bincount(kd & 15, minlength=4).tolist())), '표지', sum(map(len, sg)), '다리 위라 뺌', drop.sum(), '건물 안', ib.sum()); POLE = (P, kd, sg, H)

# ---- 4. 물건
ITEM = ['bench', 'waste_basket', 'bollard', 'fire_hydrant', 'bicycle_parking', 'post_box', 'shade', 'smart']; it = []
for i, c in enumerate(ITEM[:6]): x, y = osmpts(c); it += [(a, b, i) for a, b in zip(x, y)]
for r in csv.DictReader(io.open(RAW / 'bench_gwangjin' / 'data.csv', encoding='cp949', errors='replace', newline='')): a, b = ll(num(r['경도']), num(r['위도'])); it.append((float(a), float(b), 0))
n0 = len(it)
for r in openpyxl.load_workbook(RAW / 'shade_seoul' / 'data.xlsx', read_only=True).worksheets[0].iter_rows(min_row=8, values_only=True):
    if len(r) > 10 and num(r[9]) == num(r[9]): a, b = ll(num(r[9]), num(r[10])); it.append((float(a), float(b), 7 if '스마트' in str(r[1]) else 6))
for r in csv.DictReader(io.open(RAW / 'shade_gg' / 'data.csv', encoding='cp949', errors='replace', newline='')):
    a, b = ll(num(r['경도']), num(r['위도'])); it.append((float(a), float(b), 7 if '스마트' in (r['그늘막유형'] or '') + (r['세부위치'] or '') else 6))
P = np.array([i[:2] for i in it]); kd = np.array([i[2] for i in it]); m = np.isfinite(P).all(1); P, kd = P[m], kd[m]; m = inmap(P); P, kd = P[m], kd[m]; big = kd >= 6
Q = P.copy(); ok = np.ones(len(P), bool)
for s, mg in ((big, 1.3), (~big & (kd != 2), 0.8), (kd == 2, 0.3)): Q[s], ok[s] = push(P[s], mg)
ib = inside_bld(Q); m = ok & ~ib & ~under(Q, 0.5) & (np.hypot(*(Q - P).T) < 7); Q, kd = Q[m], kd[m]
for k_ in range(8):
    j = np.nonzero(kd == k_)[0]
    if len(j): t = thin(Q[j], 2.5 if k_ >= 6 else 0.6); Q = np.delete(Q, j[~t], 0); kd = np.delete(kd, j[~t])
log('물건', dict(zip(ITEM, np.bincount(kd, minlength=8).tolist())), '건물 안', ib.sum()); THING = (Q, kd, heading(Q)[0])

# ---- 5. 쓰기
def group(P): c = np.floor(P / 1000).astype(int); g = collections.defaultdict(list); [g[(a, b)].append(i) for i, (a, b) in enumerate(c.tolist())]; return g
def q16(P, i, t): return np.clip(np.round((P[i] - [t[0] * 1000, t[1] * 1000]) * 20), 0, 19999).astype('<u2')
ang = lambda h: int(round(h / (2 * math.pi) * 256)) & 255
gt, gp, gi = group(TREE[0]), group(POLE[0]), group(THING[0]); packs = collections.defaultdict(list)
for t in sorted(set(gt) | set(gp) | set(gi)): packs[(t[0] // 8, t[1] // 8)].append(t)
OUT.mkdir(exist_ok=True); tot = 0; [f.unlink() for f in OUT.glob('p_*.bin')]
for (px, py), tl in packs.items():
    b = bytearray(struct.pack('<H', len(tl)))
    for t in tl:
        i, j, l = gt.get(t, []), gp.get(t, []), gi.get(t, []); b += struct.pack('<hhHHH', *t, len(i), len(j), len(l))
        for (x, y), n in zip(q16(TREE[0], i, t).tolist() if i else [], i): b += struct.pack('<HHBB', x, y, TREE[1][n], TREE[2][n])
        for (x, y), n in zip(q16(POLE[0], j, t).tolist() if j else [], j): b += struct.pack(f'<HHBBB{len(POLE[2][n])}H', x, y, POLE[1][n], ang(POLE[3][n]), len(POLE[2][n]), *POLE[2][n])
        for (x, y), n in zip(q16(THING[0], l, t).tolist() if l else [], l): b += struct.pack('<HHBB', x, y, THING[1][n], ang(THING[2][n]))
    z = gzip.compress(bytes(b), 9, mtime=0); (OUT / f'p_{px}_{py}.bin').write_bytes(z); tot += len(z)
(OUT / 'meta.json').write_text(json.dumps({'packs': [f'{a}_{b}' for a, b in packs], 'signs': SIGNS}, ensure_ascii=False, separators=(',', ':')), encoding='utf-8', newline='\n')
log('묶음', len(packs), f'{tot / 1e6:.1f}MB', '타일당 최대 나무', max(map(len, gt.values())), '기둥', max(map(len, gp.values())))
