"""실거래가 캐시(raw/rtms) + Overture 단지 위치 → web/data/rtms.bin, web/data/rtms/{구코드}.bin

위치 잡기(키 없이): 실거래 자료엔 좌표가 없고 단지명·법정동·지번만 있다. 그래서
  1) Overture 장소의 주소에 "도곡동 540" 같은 지번이 있으면 그 점을 쓰고,
  2) 아니면 같은 구 안의 이름 있는 주거 단지 경계(land_use)·장소·건물 이름과 맞춘다(동 이름이 같으면 가산점).
못 맞춘 단지는 좌표 없이(x=null) 목록에만 남긴다 → 나중에 브이월드 지번 좌표로 채울 예정.

rtms.bin (gzip JSON): {"upd": "YYYYMM", "ym0": 기준월 인덱스, "c": [단지...], "poly": {단지id: [x0,y0,x1,y1,...]}}
  단지 = [id, 이름, x, y, 구코드, 법정동, 준공년, 종류(0 아파트 1 오피스텔), 대표면적㎡, 대표면적 최근 매매가(만원),
          최근 1년 3.3㎡당 중위가(만원), 대표면적 최근 전세 중위(만원), 최근 1년 매매 건수, 매칭 방식, 대표면적 마지막 매매 월idx]
rtms/{구코드}.bin: {단지id: {"t": [[월idx, 일, 면적*100, 층, 가격(만원), 플래그], ...], "r": [[월idx, 일, 면적*100, 층, 보증금, 월세, 플래그], ...]}}
  월idx = (연-2000)*12 + (월-1).  매매 플래그 1 해제(취소)건 2 직거래.  전월세 플래그 1 갱신계약.
"""
import collections, gzip, json, math, os, re, statistics, sys
from pathlib import Path
import numpy as np, pyarrow.parquet as pq, shapely
from shapely.strtree import STRtree

ROOT = Path(__file__).resolve().parents[1]
RAW = Path(os.environ.get('RTMS_RAW') or ROOT / 'raw' / 'rtms')
OUT = Path(os.environ.get('RTMS_OUT') or ROOT / 'web' / 'data')
LAT0, LON0 = 37.5665, 126.978
phi = math.radians(LAT0)
KY = 111132.92 - 559.82 * math.cos(2 * phi) + 1.175 * math.cos(4 * phi)
KX = 111412.84 * math.cos(phi) - 93.5 * math.cos(3 * phi)
HANGUL = re.compile('[가-힣]')
sys.path.insert(0, str(Path(__file__).parent))
from fetch_rtms import ALL_GU, OLD_LAWD  # noqa: E402


def proj(c):
    o = np.empty_like(c); o[:, 0] = (c[:, 0] - LON0) * KX; o[:, 1] = (c[:, 1] - LAT0) * KY; return o


def load(name, cols):
    t = pq.read_table(ROOT / 'raw' / f'{name}.parquet', columns=cols)
    g = shapely.transform(shapely.from_wkb(t['geometry'].to_numpy(zero_copy_only=False)), proj)
    return g, t.drop(['geometry']).to_pylist()


def ko_name(names):
    if not names: return ''
    p = names.get('primary') or ''
    if HANGUL.search(p): return p.strip()
    c = names.get('common')
    for k, v in (c.items() if isinstance(c, dict) else (c or [])):
        if k == 'ko' and v: return v.strip()
    return ''


# ---------------------------------------------------------------- name normalisation
BRAND = [  # 영문 표기 → 실거래가 쪽 한글 표기
    (r'e\s*-?\s*편한세상', '이편한세상'), (r'i\s*-?\s*park', '아이파크'), (r'\bsk\s*view', '에스케이뷰'), (r'\bsk', '에스케이'),
    (r'\blg', '엘지'), (r'\bgs', '지에스'), (r'\bkcc', '케이씨씨'), (r'\bkt', '케이티'), (r'\bsh', '에스에이치'), (r'\blh', '엘에이치'),
    (r'xi', '자이'), (r'the\s*#', '더샵'), (r'the\s*sharp', '더샵'), (r'prugio', '푸르지오'), (r'hillstate', '힐스테이트'),
    (r'raemian', '래미안'), (r'lotte\s*castle', '롯데캐슬'), (r'ipark', '아이파크'), (r'\bwe\'?ve', '위브'),
    (r's\s*-?\s*클래스', '에스클래스'),  # 광교중흥S클래스 ↔ 광교중흥에스클래스
]
DROP = re.compile(r'아파트|apt|apartment|주상복합|오피스텔|\s|[·.,\-_()\[\]{}~\'"]')
NUM = re.compile(r'(\d+)\s*(차|단지|블럭|블록|BL)', re.I)


def norm(s):
    s = (s or '').lower()
    for a, b in BRAND: s = re.sub(a, b, s)
    s = s.replace('제', '') if re.match(r'^제\d', s) else s
    return DROP.sub('', s)


def nums(s):
    return frozenset(int(a) for a, _ in NUM.findall(s or ''))


def base_dong(s):
    """법정동 '대치동' / 행정동 '대치1동' '반포본동' → '대치' '반포'"""
    s = re.sub(r'(제?\d+(가)?|본)?동$', '', s or '')
    return re.sub(r'\d+가$', '', s)


def bigrams(s):
    return {s[i:i + 2] for i in range(len(s) - 1)} or {s}


def dice(a, b):
    A, B = bigrams(a), bigrams(b)
    return 2 * len(A & B) / (len(A) + len(B))


# ---------------------------------------------------------------- 1. load cached transactions
def read_ds(ds):
    d = RAW / ds
    if not d.exists(): return []
    out = []
    for fn in sorted(d.glob('*.json.gz')):
        with gzip.open(fn, 'rt', encoding='utf-8') as f:
            for it in json.load(f):
                it['_lawd'] = fn.name[:5]; out.append(it)
    return out


def num(s):
    try: return float(str(s).replace(',', '').strip() or 0)
    except ValueError: return 0.0


def ym_idx(it):
    return (int(it['dealYear']) - 2000) * 12 + int(it['dealMonth']) - 1


cx = {}  # key → complex


UMD_LAWD = {}  # (옛 코드, 법정동) → 지금 구 코드: 부천 41190 → 원미·소사·오정, 화성 41590 → 4구, 인천 중·동·서구 → 제물포·영종·서해·검단


def complex_of(it, typ):
    nm = (it.get('aptNm') or it.get('offiNm') or '').strip()
    lawd = it.get('sggCd') or it['_lawd']
    umd = (it.get('umdNm') or '').strip()
    if lawd in OLD_LAWD: lawd = UMD_LAWD.get((lawd, umd)) or OLD_LAWD[lawd][0]  # 옛 코드 → 같은 법정동이 지금 속한 구(모르면 첫 구)
    jb = (it.get('jibun') or '').strip()
    k = f'{typ}|{lawd}|{umd}|{jb}|{norm(nm)}'
    c = cx.get(k)
    if not c:
        c = cx[k] = {'nm': nm, 'lawd': lawd, 'umd': umd, 'jibun': jb, 'typ': typ, 'by': 0, 't': [], 'r': [], 'seq': it.get('aptSeq') or ''}
    by = int(num(it.get('buildYear')))
    if by: c['by'] = max(c['by'], by)
    return c


trades = read_ds('apt_trade') or read_ds('apt_trade_basic')
_rents = {ds: read_ds(ds) for ds in ('apt_rent', 'offi_trade', 'offi_rent')}
for it in trades + [x for v in _rents.values() for x in v]:
    lw = it.get('sggCd') or it['_lawd']
    for old, new in OLD_LAWD.items():
        if lw in new: UMD_LAWD[(old, (it.get('umdNm') or '').strip())] = lw
for typ, tr, rt in ((0, trades, _rents['apt_rent']), (1, _rents['offi_trade'], _rents['offi_rent'])):
    for it in tr:
        c = complex_of(it, typ)
        fl = (1 if (it.get('cdealType') or '').strip() else 0) | (2 if '직거래' in (it.get('dealingGbn') or '') else 0)
        c['t'].append([ym_idx(it), int(num(it.get('dealDay'))), round(num(it.get('excluUseAr')) * 100), int(num(it.get('floor'))), int(num(it.get('dealAmount'))), fl])
    for it in rt:
        c = complex_of(it, typ)
        fl = 1 if '갱신' in (it.get('contractType') or '') else 0
        c['r'].append([ym_idx(it), int(num(it.get('dealDay'))), round(num(it.get('excluUseAr')) * 100), int(num(it.get('floor'))),
                       int(num(it.get('deposit'))), int(num(it.get('monthlyRent'))), fl])
print('complexes', len(cx), 'trades', sum(len(c['t']) for c in cx.values()), 'rents', sum(len(c['r']) for c in cx.values()))
if not cx: sys.exit('raw/rtms 가 비어 있습니다. 먼저 tools/fetch_rtms.py 를 실행하세요.')

# ---------------------------------------------------------------- 2. candidate locations from Overture
# 시군구·행정동 경계: admdongkor(raw/admdong, 통계청 SGIS) — 시군구 코드(sgg)가 실거래가 LAWD_CD 와 같다(서울·경기 모두)
_adm = sorted((ROOT / 'raw' / 'admdong').glob('HangJeongDong_ver*.geojson'))[-1]
dongs = []  # (geom, 행정동 이름, 시군구 코드)
for ft in json.load(open(_adm, encoding='utf-8'))['features']:
    pr = ft['properties']
    if pr['sgg'] not in ALL_GU: continue
    dongs.append((shapely.transform(shapely.geometry.shape(ft['geometry']), proj), pr['adm_nm'].split(' ')[-1], pr['sgg']))
dong_tree = STRtree([g for g, _, _ in dongs])


def where(pts):
    """points → (구코드, 행정동 base) per point"""
    P = shapely.points(pts)
    di = np.full(len(pts), -1)
    a = dong_tree.query(P, predicate='within'); di[a[0]] = a[1]
    return [(dongs[d][2], base_dong(dongs[d][1])) if d >= 0 else (None, '') for d in di]


cands = []  # dict(nm, n, nums, x, y, gu, dong, jb, poly, src)
lu_g, lu_r = load('land_use', ['geometry', 'class', 'names'])
for g, r in zip(lu_g, lu_r):
    if r['class'] != 'residential' or g is None or g.geom_type not in ('Polygon', 'MultiPolygon') or g.area < 1500: continue
    nm = ko_name(r['names'])
    if not nm: continue
    rp = g.point_on_surface()
    gp = max(g.geoms, key=lambda p: p.area) if g.geom_type == 'MultiPolygon' else g
    ring = np.round(np.asarray(shapely.simplify(gp, 3).exterior.coords)[:-1, :2]).astype(int).ravel().tolist()
    cands.append({'nm': nm, 'x': rp.x, 'y': rp.y, 'poly': ring, 'geom': gp, 'src': 'lu', 'area': g.area})
JIBUN = re.compile(r'([가-힣]+?\d*가?동)\s*(산\s*)?(\d+(?:-\d+)?)(?:번지)?')
pl_g, pl_r = load('place', ['geometry', 'names', 'basic_category', 'addresses'])
APTNAME = re.compile(r'아파트|단지|자이|래미안|푸르지오|힐스테이트|아이파크|롯데캐슬|e편한세상|이편한세상|더샵|쌍용|현대|주공|오피스텔|타워|팰리스')
for g, r in zip(pl_g, pl_r):
    nm = ko_name(r['names'])
    if not nm or g is None or not APTNAME.search(nm): continue
    if re.search(r'상가|관리사무소|경로당|어린이집|유치원|부동산|공인중개|마트|편의점|주차장|입구|정문|후문|놀이터|헬스|독서실|학원|교회|약국|의원|치과', nm): continue
    jb = None
    for a in r['addresses'] or []:
        m = JIBUN.search(a.get('freeform') or '')
        if m and not m.group(2): jb = (base_dong(m.group(1)), m.group(3)); break
    cands.append({'nm': nm, 'x': g.x, 'y': g.y, 'poly': None, 'src': 'pl', 'jb': jb, 'area': 0})
b_g, b_r = load('building', ['geometry', 'names', 'class'])
for g, r in zip(b_g, b_r):
    nm = ko_name(r['names'])
    if not nm or g is None or r['class'] not in ('apartments', 'residential', None) or re.fullmatch(r'[\d\sA-Z제동-]+', nm): continue
    if not APTNAME.search(nm) and g.area < 600: continue
    c = g.centroid
    cands.append({'nm': re.sub(r'\s*(제?\d+|[A-Z])동$', '', nm), 'x': c.x, 'y': c.y, 'poly': None, 'src': 'bd', 'area': g.area})
# 국가 GIS건물통합정보(raw/gis_building.parquet)의 필지번호(PNU)로 '시군구·법정동·지번' → 그 필지 건물들의 무게중심.
# 실거래가의 지번과 바로 맞으므로 이름 대조보다 정확하다(단지 대표 지번에 선 건물들)
JB_POS = {}; JB_BLD = collections.defaultdict(list); _g = None
_gp = ROOT / 'raw' / 'gis_building.parquet'
if _gp.exists():
    _G = pq.read_table(_gp, columns=['geometry', 'pnu', 'ldong', 'floors'])
    _g = shapely.transform(shapely.from_wkb(_G['geometry'].to_numpy(zero_copy_only=False)), proj)
    _c = shapely.get_coordinates(shapely.centroid(_g)); _a = shapely.area(_g)
    acc = collections.defaultdict(lambda: [0.0, 0.0, 0.0, 0])
    for i_, (pnu, ld, (x, y), ar, fl) in enumerate(zip(_G['pnu'].to_pylist(), _G['ldong'].to_pylist(), _c, _a, _G['floors'].to_numpy())):
        if not pnu or len(pnu) != 19 or pnu[10] != '1' or ar < 20: continue
        bon, bu = int(pnu[11:15]), int(pnu[15:19])
        k = (pnu[:5], ld, f'{bon}' if bu == 0 else f'{bon}-{bu}')
        w = ar * max(1, fl); q = acc[k]; q[0] += x * w; q[1] += y * w; q[2] += w; q[3] += 1
        if fl >= 3: JB_BLD[k].append(i_)  # 필지의 3층 넘는 건물 → 경계 없는 단지에 '건물 둘레' 경계로
    for k, (sx, sy, w, n) in acc.items(): JB_POS[k] = (sx / w, sy / w, n)
    del _G, _c, _a, acc
    print('gis parcels', len(JB_POS))
loc = where(np.array([[c['x'], c['y']] for c in cands]))
by_gu = collections.defaultdict(list)
for c, (gu, dg) in zip(cands, loc):
    if not gu: continue
    c['gu'], c['dong'] = gu, dg
    c['n'] = norm(c['nm']); c['nums'] = nums(c['nm'])
    if len(c['n']) >= 2: by_gu[gu].append(c)
print('candidates', sum(len(v) for v in by_gu.values()), {s: sum(1 for v in by_gu.values() for c in v if c['src'] == s) for s in ('lu', 'pl', 'bd')})

# ---------------------------------------------------------------- 3. match
SRC_W = {'lu': 6, 'pl': 2, 'bd': 0}
_lu_all = [c for v in by_gu.values() for c in v if c['src'] == 'lu']
_lu_tree = STRtree([c['geom'] for c in _lu_all]) if _lu_all else None
def lu_near(pt):
    return [_lu_all[j] for j in _lu_tree.query(pt)] if _lu_tree is not None else []


def variants(nm, umd, gu):
    n = norm(nm); out = {n}
    gnm = ALL_GU.get(gu, '').split(' ')[-1]
    for pre in (umd, base_dong(umd), gnm, gnm[:-1]):
        if pre and n.startswith(pre) and len(n) - len(pre) >= 2: out.add(n[len(pre):])
    return out


def score(c, cand):
    if cand.get('jb') and cand['jb'] == (base_dong(c['umd']), c['jibun']): return 120
    vs, cn = c['vars'], cand['n']
    cvs = {cn} | {cn[len(p):] for p in (cand['dong'], base_dong(c['umd'])) if p and cn.startswith(p) and len(cn) - len(p) >= 2}
    if c['nums'] and cand['nums'] and c['nums'] != cand['nums']: return 0
    same_dong = bool(cand['dong']) and cand['dong'] == base_dong(c['umd'])
    if vs & cvs: s = 90
    else:
        best = 0
        for v in vs:
            for w in cvs:
                if min(len(v), len(w)) >= 3 and (v in w or w in v): best = max(best, 72 - 2 * abs(len(v) - len(w)))
                else: best = max(best, 75 * dice(v, w) if dice(v, w) >= 0.6 else 0)
        s = best
    if not s: return 0
    if c['nums'] and not cand['nums']: s -= 8  # "2차" 를 이름 없는 단지에 붙이지 않도록
    return s + (12 if same_dong else 0) + SRC_W[cand['src']]


# bigram inverted index per 구 so each complex only scores candidates sharing part of its name
inv, by_jb = {}, {}
for gu, lst in by_gu.items():
    ix = inv[gu] = collections.defaultdict(set)
    for j, cand in enumerate(lst):
        for b in bigrams(cand['n']): ix[b].add(j)
        if cand.get('jb'): by_jb[(gu,) + cand['jb']] = cand
stat = collections.Counter()
for c in cx.values():
    c['vars'] = variants(c['nm'], c['umd'], c['lawd']); c['nums'] = nums(c['nm'])
    best, bs = None, 0
    lst, ix = by_gu.get(c['lawd'], []), inv.get(c['lawd'], {})
    js = set().union(*[ix.get(b, ()) for v in c['vars'] for b in bigrams(v)]) if ix else set()
    pool = [lst[j] for j in js]
    jc = by_jb.get((c['lawd'], base_dong(c['umd']), c['jibun']))
    if jc: pool.append(jc)
    for cand in pool:
        s = score(c, cand)
        if s > bs: best, bs = cand, s
    gp = JB_POS.get((c['lawd'], c['umd'], c['jibun'])) if bs < 120 else None
    if gp:  # 국가 건물 정보의 같은 지번 필지 → 그 자리. 이름으로 찾은 후보가 그 근처(250m)면 그 후보(단지 경계)를 쓴다
        if best and bs >= 70 and math.hypot(best['x'] - gp[0], best['y'] - gp[1]) < 250: bs = 120
        else: best, bs = {'nm': c['nm'], 'x': gp[0], 'y': gp[1], 'poly': None, 'src': 'gis', 'area': 0}, 120
    if best and bs >= 70:
        c['pos'] = best; c['how'] = 'jibun' if bs >= 120 else best['src']
        if best['src'] != 'lu':  # a place/building point inside a named complex boundary → borrow the boundary for "inside the complex"
            pt = shapely.Point(best['x'], best['y'])
            for cand in by_gu.get(c['lawd'], ()) if best['src'] != 'gis' else lu_near(pt):
                if cand['src'] == 'lu' and abs(cand['x'] - pt.x) < 600 and abs(cand['y'] - pt.y) < 600 and cand['geom'].contains(pt):
                    c['pos'] = dict(best, poly=cand['poly']); break
    stat[c.get('how', 'none')] += 1
# 경계 없는 단지(지번·장소 점만): 화면은 경계가 없으면 점 45m 안에서만 '단지 안'으로 쳐서, 점이 단지 가장자리에 찍힌 곳(광교 한국1 ↔ '한국 1차 아파트' 90m)은
# 단지를 지나도 실거래가가 안 떴다. ① 300m 안 이름이 맞는(70점↑) 단지 경계를 빌리고 ② 없으면 같은 필지 3층↑ 건물들 둘레(12m 여유)를 경계로
nfill = collections.Counter()
for c in cx.values():
    q = c.get('pos')
    if not q or q.get('poly'): continue
    pt = shapely.Point(q['x'], q['y']); best, bs = None, 0
    for cand in lu_near(pt.buffer(300)):
        if cand.get('gu') != c['lawd'] or cand['geom'].distance(pt) > 300: continue
        s_ = score(c, cand)
        if s_ > bs: best, bs = cand, s_
    if best and bs >= 70: c['pos'] = dict(q, poly=best['poly']); nfill['lu'] += 1; continue
    ix_ = JB_BLD.get((c['lawd'], c['umd'], c['jibun'])) if _g is not None else None
    if ix_ and len(ix_) >= 2:
        hull = shapely.convex_hull(shapely.union_all(_g[ix_])).buffer(12, join_style=2)
        if hull.area < 250000 and hull.distance(pt) < 60:
            c['pos'] = dict(q, poly=np.round(np.asarray(shapely.simplify(hull, 3).exterior.coords)[:-1, :2]).astype(int).ravel().tolist()); nfill['parcel'] += 1
print('boundary filled', dict(nfill))
n_t =lambda f: sum(len(c['t']) for c in cx.values() if f(c))
print('match', dict(stat), f"trade coverage {n_t(lambda c: 'pos' in c) / max(1, n_t(lambda c: True)):.0%}")

# ---------------------------------------------------------------- 3b. 공동주택관리정보(K-apt, raw/kapt ← tools/fetch_kapt.py)
# 단지 기본·상세 정보를 지번(시군구·법정동·지번) → 같은 동 안 이름 비슷한 단지 순으로 실거래가 아파트 단지에 붙인다.
# 출력 rtms.bin 'k': {단지 id: [세대수, 동수, 최고층, 지상주차, 지하주차, 사용승인 YYYYMM, 난방, 시공사, 전기차충전기, 지하철역, 역 도보시간]}
KAPT = {}
_kd = ROOT / 'raw' / 'kapt'
if (_kd / 'list.json').exists():
    _lst = json.loads((_kd / 'list.json').read_text(encoding='utf-8'))
    _by_jb, _by_umd = {}, collections.defaultdict(list)
    for c in cx.values():
        if c['typ'] == 0:
            _by_jb.setdefault((c['lawd'], c['umd'], c['jibun']), c); _by_umd[(c['lawd'], c['umd'])].append(c)
    ik = lambda v: int(float(v)) if v not in (None, '') else 0
    stat_k = collections.Counter()
    for sgg, items in _lst.items():
        for it in items:
            fn = _kd / f"{it['kaptCode']}.json"
            if not fn.exists(): continue
            d = json.loads(fn.read_text(encoding='utf-8')); B, Dt = d.get('bass') or {}, d.get('dtl') or {}
            umd = (it.get('as4') or it.get('as3') or '').strip() if not (it.get('as3') or '').endswith(('동', '가')) else it['as3'].strip()
            lawd = (B.get('bjdCode') or it.get('bjdCode') or sgg)[:5]
            m = re.search(re.escape(umd) + r'\s+(산\s*)?(\d+(?:-\d+)?)', B.get('kaptAddr') or '') if umd else None
            c = _by_jb.get((lawd, umd, m.group(2))) if m and not m.group(1) else None
            how = 'jb'
            if c is None:  # 같은 동, 이름이 가장 비슷한 단지
                kn = norm(B.get('kaptName') or it.get('kaptName')); best, bs = None, 0.0
                for q in _by_umd.get((lawd, umd), ()):
                    sc = dice(kn, norm(q['nm'])) if kn and norm(q['nm']) else 0
                    if sc > bs: best, bs = q, sc
                c = best if bs >= 0.55 else None; how = 'nm'
            if c is None: stat_k['none'] += 1; continue
            stat_k[how] += 1
            ud = str(B.get('kaptUsedate') or '')
            KAPT[id(c)] = [ik(B.get('kaptdaCnt') or B.get('hoCnt')), ik(B.get('kaptDongCnt')), ik(B.get('kaptTopFloor')), ik(Dt.get('kaptdPcnt')), ik(Dt.get('kaptdPcntu')),
                           int(ud[:6]) if ud[:6].isdigit() else 0, (B.get('codeHeatNm') or '').strip(), (B.get('kaptBcompany') or '').strip(),
                           ik(Dt.get('groundElChargerCnt')) + ik(Dt.get('undergroundElChargerCnt')), (Dt.get('subwayStation') or '').strip(), (Dt.get('kaptdWtimesub') or '').strip()]
    print('kapt matched', dict(stat_k), 'with parking', sum(1 for v in KAPT.values() if v[3] or v[4]))

# ---------------------------------------------------------------- 4. summaries + output
last = max((t[0] for c in cx.values() for t in c['t'] + c['r']), default=0)


def summary(c):
    t = [x for x in c['t'] if not x[5] & 1]
    recent = [x for x in t if x[0] > last - 12]
    buck = collections.Counter(round(x[2] / 100) for x in (recent or t))
    rep = buck.most_common(1)[0][0] if buck else (collections.Counter(round(x[2] / 100) for x in c['r']).most_common(1) or [[0]])[0][0]
    same = sorted((x for x in t if abs(x[2] / 100 - rep) <= 2), key=lambda x: (x[0], x[1]))
    rp = same[-1][4] if same else 0
    rym = same[-1][0] if same else 0
    py = round(statistics.median(x[4] / (x[2] / 100) * 3.3058 for x in recent)) if recent else 0
    js = [x[4] for x in c['r'] if x[5] == 0 and abs(x[2] / 100 - rep) <= 2 and x[0] > last - 6]
    return rep, rp, py, (round(statistics.median(js)) if js else 0), len(recent), rym


OUT.joinpath('rtms').mkdir(exist_ok=True)
items = sorted(cx.values(), key=lambda c: (c['lawd'], c['umd'], c['nm']))
index, polys, detail, kapt_out = [], {}, collections.defaultdict(dict), {}
for i, c in enumerate(items):
    cid = i + 1
    rep, rp, py, js, n12, rym = summary(c)
    p = c.get('pos')
    index.append([cid, c['nm'], round(p['x']) if p else None, round(p['y']) if p else None, c['lawd'], c['umd'], c['by'], c['typ'],
                  rep, rp, py, js, n12, c.get('how', ''), rym])
    if p and p.get('poly'): polys[cid] = p['poly']
    if id(c) in KAPT: kapt_out[cid] = KAPT[id(c)]
    detail[c['lawd']][cid] = {'t': sorted(c['t']), 'r': sorted(c['r'])}
upd = f'{2000 + last // 12}{last % 12 + 1:02d}'
with gzip.open(OUT / 'rtms.bin', 'wb', 9) as f:
    f.write(json.dumps({'upd': upd, 'c': index, 'poly': polys, 'k': kapt_out}, ensure_ascii=False, separators=(',', ':')).encode())
for lawd, d in detail.items():
    with gzip.open(OUT / 'rtms' / f'{lawd}.bin', 'wb', 9) as f:
        f.write(json.dumps(d, separators=(',', ':')).encode())
sz = sum(f.stat().st_size for f in (OUT / 'rtms').glob('*.bin'))
print('rtms.bin', (OUT / 'rtms.bin').stat().st_size, 'detail', len(detail), 'files', sz, 'bytes', 'upd', upd)
if '-v' in sys.argv:
    for c in [c for c in items if 'pos' not in c and c['typ'] == 0 and len(c['t']) > 20][:40]:
        print('  unmatched', ALL_GU.get(c['lawd'], c['lawd']), c['umd'], c['jibun'], c['nm'], len(c['t']))
