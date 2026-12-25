"""가게 간판: 소상공인시장진흥공단 상가(상권)정보(이용허락 제한 없음) → web/data/shops.bin + web/data/shops/c_{cx}_{cy}.bin (2km 칸)

  받기: 공공데이터포털 15083033 파일데이터(분기마다 새 파일) zip → raw/shops/sbiz.zip
  만들기: .venv/Scripts/python tools/build_shops.py   (web/data/p_*.bin 이 먼저 있어야 한다 — build.py 를 다시 돌리면 이것도 다시. 건물 번호로 이어진다)

실제 자료: 상호·업종·층·호·건물 위치. 근사: 건물 안에서 어느 자리인지(길에 면한 벽에 호수 순으로), 층이 빈 가게는 1층 업종이면 1층으로(est),
간판 모양·크기, 체인이 아닌 가게의 간판 색. 은행은 이 자료에 없어 Overture 장소로 넣는다.
"""
import collections, gzip, io, json, math, re, struct, sys, time, zipfile
from pathlib import Path
import numpy as np, pyarrow as pa, pyarrow.compute as pc, pyarrow.csv as pcsv, pyarrow.parquet as pq, shapely
from shapely import STRtree
sys.path.insert(0, str(Path(__file__).parent))
import tile_read
from region import W, S, E, N

ROOT = Path(__file__).resolve().parents[1]; RAW = ROOT / 'raw' / 'shops'; OUT = ROOT / 'web' / 'data'
LAT0, LON0 = 37.5665, 126.978; phi = math.radians(LAT0)
KY = 111132.92 - 559.82 * math.cos(2 * phi) + 1.175 * math.cos(4 * phi); KX = 111412.84 * math.cos(phi) - 93.5 * math.cos(3 * phi)
CELL = 2000; T0 = time.time()
def log(*a): print(f'[{time.time() - T0:5.0f}s]', *a, flush=True)

# ---- 1. 상가 파일(서울·경기·인천만, 지도 범위)
PQ = RAW / 'sbiz.parquet'
if not PQ.exists() or PQ.stat().st_mtime < (RAW / 'sbiz.zip').stat().st_mtime:
    z = zipfile.ZipFile(RAW / 'sbiz.zip'); T = []
    for i in z.infolist():
        n = i.filename if i.flag_bits & 0x800 else i.filename.encode('cp437').decode('cp949')
        if any(k in n for k in ('_서울_', '_경기_', '_인천_')):
            T.append(pcsv.read_csv(io.BytesIO(z.read(i)), convert_options=pcsv.ConvertOptions(strings_can_be_null=True, column_types={c: pa.string() for c in ('층정보', '호정보', '동정보', '지점명', '건물관리번호', '지번코드', '신우편번호', '구우편번호')})))
    t = pa.concat_tables(T, promote_options='permissive'); x, y = t['경도'], t['위도']
    pq.write_table(t.filter(pc.and_(pc.and_(pc.greater(x, W), pc.less(x, E)), pc.and_(pc.greater(y, S), pc.less(y, N)))), PQ, compression='zstd')
t = pq.read_table(PQ, columns=['상호명', '층정보', '호정보', '상권업종대분류명', '상권업종소분류명', '경도', '위도']).to_pydict()
log('상가', len(t['상호명']))

# ---- 2. 간판이 있을 업종만. 값 = 층이 비었을 때 1층으로 볼지(1층 업종)
BIG = {'음식': 1, '소매': 1, '수리·개인': 0, '교육': 0, '예술·스포츠': 0, '부동산': 1, '보건의료': 0, '숙박': 0}
SUB1 = {'미용실', '네일숍', '세탁소', '셀프 빨래방', '의류/이불 수선업', '자동차 정비소', '자동차 세차장', '복권 발행/판매업', '핸드폰/통신장비 수리업', '모터사이클 수리업', '동물병원', '명함/간판/광고물 제작', '사진촬영업', '만화방'}  # 층이 비어도 1층
OKSUB = {'세무사', '법무사', '변호사', '공인회계사', '행정사', '공인노무사', '동물병원', '명함/간판/광고물 제작', '사진촬영업', '여행사', '만화방', '자동차 대여업'}  # 큰 업종은 빼되 간판을 거는 것
NOSUB = {'구내식당', '그 외 기타 개인/가정용품 수리업', '가전제품 수리업', '컴퓨터/노트북/프린터 수리업', '결혼 상담 서비스업', '화장터/묘지/납골당', '기타 교육지원 서비스업', '교육컨설팅업', '직원 훈련기관', '펜션', '기타 오락관련 서비스업', '낚시터 운영업',
         '의료기기 소매업', '컴퓨터/소프트웨어 소매업', '사무기기 소매업', '전기용품/조명장치 소매업', '예술품 소매업', '건강보조식품 소매업', '그 외 기타 상품 전문 소매업', '사회교육시설', '기숙사/고시원'}  # 온라인·방문·사무실이 대부분(건물 바깥 간판이 확실치 않음)
BADNM = re.compile(r'업소명없음|출장|하수구|입주청소|이사짐|전단지|아모레카운|무인택배|상호없음|\bATM\b')

BR = []
for l in (ROOT / 'tools' / 'shop_brands.txt').read_text(encoding='utf-8').splitlines():
    if not l.strip() or l.startswith('# '): continue
    l, bg, fg = l.rsplit('|', 2)
    pat, disp = l.split(' => ') if ' => ' in l else l.rsplit('|', 1)
    BR.append((re.compile(pat.strip()), disp.strip(), bg.strip(), fg.strip()))
# 이름만 같은 다른 가게(한샘부동산·미샤바이올린교습소)를 거른다: 상호가 그 이름으로 시작하고(회사 이름 앞붙임은 허용), 아래 간판은 업종도 맞아야 한다
PRE = re.compile(r'(\(주\)|㈜|주식회사|한국|씨제이|CJ|비케이알|카페|에이블씨엔씨|신성통상|코리아|에스피씨|비알코리아|에이치디에스|지에스리테일|지에스|롯데쇼핑|롯데지알에스|푸드빌|비알|신세계푸드|제너시스|파리크라상|다이닝브랜즈그룹|이마트|농협유통|[가-힣]{2,6}농협|[가-힣]{1,4}농업협동조합|아성|씨에스유통|[-_\s])*$')
CATS = {'HANSSEM': '가구|인테리어', 'MISSHA': '화장품', 'ASHLEY': '패밀리|뷔페|경양식|한식', '김가네': '분식', '놀부': '찌개|한정식|보쌈|구이', 'LOTTE HIMART': '가전', '하나로마트': '슈퍼|종합', 'Homeplus': '슈퍼|종합|편의점',
        'ALADIN': '서점|중고', '교보문고': '서점|문구', 'PARKLAND': '의류|운동', 'T world': '핸드폰', 'kt': '핸드폰', 'LG U+': '핸드폰', 'NIKE': '의류|신발|운동', 'adidas': '의류|신발|운동', 'new balance': '의류|신발|운동',
        'BLUE CLUB': '미용', 'JUNO HAIR': '미용', 'RIAHN HAIR': '미용', '투다리': '주점|구이|맥주|한정식', '생활맥주': '주점|맥주|치킨', 'SPAO': '의류', 'TOPTEN10': '의류', 'ZARA': '의류', 'MUSINSA': '의류|신발'}
BANK = re.compile('은행|금고|신협|수협')
def brand(n, sb):
    b = None
    for k, (r, d, *_) in enumerate(BR):
        m = r.search(n)
        if not m or (b is not None and m.start() >= b[0]): continue
        if sb == '은행' or BANK.search(d):
            if not (sb == '은행' and BANK.search(d)): continue  # 은행은 Overture 장소에서만(상가 자료의 '…은행'은 구내식당 등)
        elif not PRE.match(n[:m.start()]) or d in CATS and not re.search(CATS[d], sb): continue
        b = (m.start(), k)
    return b[1] if b else -1
CLEAN = re.compile(r'\(주\)|\(유\)|㈜|주식회사|유한회사|유한책임회사|\([^)]*\)')
def clean(n):
    n = re.sub(r'\s+', ' ', CLEAN.sub('', n)).strip(' .,-_')
    m = re.match(r'^(.{2,}?) \S{1,8}점$', n)  # '○○ 홍대점' → '○○'
    return (m[1] if m else n)[:14]
# 유리 안 모습(web/shops.js 의 ROOM 표와 순서가 같다). 업종은 실제 자료, 그 업종다운 진열은 근사
ROOM = [(1, '편의점|슈퍼마켓|종합 소매'), (10, '빵/도넛|떡/한과|반찬|아이스크림 할인점'), (2, '카페|아이스크림/빙수|토스트'), (12, '주점|노래방|PC방|유흥|비디오방|게임장|오락장|당구장'), (8, '^은행$'),
        (4, '의류|신발|가방|액세서리|한복|침구|섬유|가발'), (5, '미용실|네일|피부 관리'), (6, '약국|안경|핸드폰|화장품|귀금속|가전|건강보조|전자담배|사진기|복권|음반'), (7, '부동산'),
        (9, '정비소|세차장|모터사이클|타이어|자동차 부품|자전거'), (11, '정육|채소|수산|꽃집|건어물|곡물|식물'), (13, '세탁|빨래방|수선'), (15, '의원|병원|동물|마사지|체형|유사 의료'),
        (14, '철물|가구|문구|서점|주방|중고|장난감|기념품|운동용품|벽지|악기|건축|건설|주류|음료 소매|명함|사진촬영|만화방')]
ROOM = [(k, re.compile(r)) for k, r in ROOM]; rmc = {}
def room(bg, sb):
    if sb not in rmc: rmc[sb] = next((k for k, r in ROOM if r.search(sb)), 3 if bg == '음식' else 14 if bg == '소매' else 0)
    return rmc[sb]
bc = {}; S_ = []
for n, fl, ho, bg, sb, lo, la in zip(*(t[k] for k in ('상호명', '층정보', '호정보', '상권업종대분류명', '상권업종소분류명', '경도', '위도'))):
    if not n or BADNM.search(n) or sb in NOSUB: continue
    if (n, sb) not in bc: bc[(n, sb)] = brand(n, sb)
    b = bc[(n, sb)]
    if bg not in BIG and sb not in OKSUB and b < 0: continue
    f = int(fl) if fl and fl.isdigit() else (-1 if fl else 0)  # 0 모름, -1 지하 등
    if f < 0 or f > 9: continue
    if f == 0 and not (b >= 0 or BIG.get(bg) or sb in SUB1): continue
    nm = BR[b][1] if b >= 0 else clean(n)
    if len(nm) < 1: continue
    h = re.search(r'\d+', ho or ''); S_.append(((lo - LON0) * KX, (la - LAT0) * KY, f, b, nm, int(h[0]) if h else 9999, sb, room(bg, sb)))
nb = 0
for r in pq.read_table(ROOT / 'raw' / 'place.parquet', columns=['geometry', 'names', 'basic_category', 'confidence']).filter(pc.field('basic_category') == 'bank_or_credit_union').to_pylist():
    n = (r['names'] or {}).get('primary') or ''; b = brand(n, '은행')
    if b < 0 or (r['confidence'] or 0) < 0.6: continue
    p = shapely.from_wkb(r['geometry']); S_.append(((p.x - LON0) * KX, (p.y - LAT0) * KY, 0, b, BR[b][1], 0, '은행', 8)); nb += 1
log('간판 후보', len(S_), '체인', sum(s[3] >= 0 for s in S_), '은행', nb)

# ---- 3. 화면이 그리는 건물 바닥(타일)과 길
XY, OFF, META = [], [0], []; ntile = {}
RP, RO, RC = [], [0], []
nx = 0; rn = 0
for f in sorted(OUT.glob('p_*.bin')):
    px, py = map(int, f.stem.split('_')[1:]); hdr, b, base = tile_read._pack(px, py); tile_read._cache.clear(); names = hdr['names']
    for key, e in hdr['tiles'].items():
        tx, ty = map(int, key.split('_')); o = base + e[0]; n = struct.unpack_from('<I', b, o)[0]; o += 4
        for _ in range(n):
            cls, fl, nid, m = struct.unpack_from('<BBIH', b, o); o += 8
            p = np.cumsum(np.frombuffer(b, '<i2', m * 2, o).reshape(-1, 2).astype(float), 0) / 10; o += m * 4 + (m * 2 if fl & 33 else 0) + (m if fl & 64 else 0)
            if cls <= 12 and not fl & 2 and m > 1: RP.append(p + [tx * 1000, ty * 1000]); rn += m; RO.append(rn); RC.append(cls)
        n = struct.unpack_from('<I', b, o)[0]; o += 4; bi = -1
        for _ in range(n):
            h, kb, nid, m = struct.unpack_from('<HBIH', b, o); o += 9; nm = names[nid - 1] if nid else ''
            p = np.cumsum(np.frombuffer(b, '<i2', m * 2, o).reshape(-1, 2).astype(float), 0) / 10; o += m * 4
            lift = nm[:1] == '\x02'  # 공중 건물 '\x02바닥높이|이름'
            if lift: nm = nm[nm.index('|') + 1:]
            if nm == '\x01': continue  # 안뜰 구멍(parseTile 과 같은 규칙 — 앞 건물에 붙어 번호가 없다)
            bi += 1
            if m < 3: continue
            XY.append(p + [tx * 1000, ty * 1000]); nx += m; OFF.append(nx); META.append((tx, ty, bi, kb & 15, h / 10, lift))
        ntile[(tx, ty)] = bi + 1
log('건물', len(META), '길', len(RC))
XY = np.concatenate(XY); OFF = np.array(OFF); MA = np.array([m[:4] for m in META]); BH = np.array([m[4] for m in META]); LIFT = np.array([m[5] for m in META])
cl = np.concatenate([XY, np.zeros((0, 2))]); k = np.arange(len(OFF) - 1)  # 고리를 닫은 다각형
src = np.empty(len(XY) + len(OFF) - 1, int); o2 = OFF + np.arange(len(OFF)); src[:] = -1; src[o2[1:] - 1] = OFF[:-1]; src[src < 0] = np.arange(len(XY))
G = shapely.polygons(shapely.linearrings(XY[src], indices=np.repeat(k, np.diff(o2)))); shapely.prepare(G)
BT = STRtree(G)
RC = np.array(RC); RL = shapely.linestrings(np.concatenate(RP), indices=np.repeat(np.arange(len(RC)), np.diff(RO))); RT = STRtree(RL)
del RP

# ---- 4. 가게 → 건물(안에 있으면 그 건물, 아니면 12m 안 가장 가까운). 한옥·공중 건물은 뺀다
PT = shapely.points([(s[0], s[1]) for s in S_]); of = np.full(len(S_), -1)
bad = (MA[:, 3] == 9) | LIFT | (BH < 2.6); apt = MA[:, 3] == 1; g1 = np.array([s[2] == 1 and s[6] not in ('입시·교과학원',) for s in S_])  # 아파트 동은 1층이라고 적힌 가게만(주상복합 저층)
a, b = BT.query(PT, predicate='within'); ok = ~bad[b] & (~apt[b] | g1[a]); of[a[ok]] = b[ok]; inbad = np.zeros(len(S_), bool); inbad[a[~ok]] = True
rest = np.nonzero((of < 0) & ~inbad)[0]; a, b = BT.query(PT[rest], predicate='dwithin', distance=12); ok = ~bad[b] & ~apt[b]; a, b = a[ok], b[ok]
d = shapely.distance(PT[rest[a]], G[b]); q = np.lexsort((d, a)); a, b = a[q], b[q]; first = np.r_[True, a[1:] != a[:-1]] if len(a) else []; of[rest[a[first]]] = b[first]
log('건물에 붙음', int((of >= 0).sum()), '/', len(S_), '아파트 동 등 제외', int(inbad.sum()))
BY = collections.defaultdict(list)
for i, g in enumerate(of): 
    if g >= 0: BY[int(g)].append(i)

# ---- 5. 벽: 거의 곧은 변을 합치고(12cm 안), 바깥 법선. 옆 건물에 붙은 벽은 빼고 길 쪽 벽 점수
ED = []  # (건물, ax, ay, bx, by, L)
for g in BY:
    P = XY[OFF[g]:OFF[g + 1]]
    if np.hypot(*(P[0] - P[-1])) < 0.05: P = P[:-1]
    x, y = P[:, 0], P[:, 1]
    if np.sum(x * np.roll(y, -1) - np.roll(x, -1) * y) < 0: P = P[::-1]
    P = [tuple(p) for p in P]; ch = True
    while ch and len(P) > 3:
        ch = False
        for i in range(len(P)):
            A, B_, C = P[i - 1], P[i], P[(i + 1) % len(P)]; L = math.hypot(C[0] - A[0], C[1] - A[1])
            if L > 0.1 and abs((C[0] - A[0]) * (B_[1] - A[1]) - (C[1] - A[1]) * (B_[0] - A[0])) / L < 0.12 and (B_[0] - A[0]) * (C[0] - A[0]) + (B_[1] - A[1]) * (C[1] - A[1]) > 0: P.pop(i); ch = True; break
    for i in range(len(P)):
        A, B_ = P[i], P[(i + 1) % len(P)]; L = math.hypot(B_[0] - A[0], B_[1] - A[1])
        if L >= 2.4: ED.append((g, *A, *B_, L))
ED = np.array(ED); eg = ED[:, 0].astype(int); L = ED[:, 5]; ux, uy = (ED[:, 3] - ED[:, 1]) / L, (ED[:, 4] - ED[:, 2]) / L; nX, nY = uy, -ux  # 반시계 → 오른쪽이 바깥
mx, my = (ED[:, 1] + ED[:, 3]) / 2, (ED[:, 2] + ED[:, 4]) / 2
o1 = shapely.points(mx + nX * 1.1, my + nY * 1.1); a, b = BT.query(o1, predicate='within'); blocked = np.zeros(len(ED), bool); blocked[a[b != eg[a]]] = True
P4 = shapely.points(mx + nX * 4, my + nY * 4); P0 = shapely.points(mx, my); score = np.zeros(len(ED))
for lo in range(0, len(ED), 200000):
    s = slice(lo, lo + 200000); a, b = RT.query(P4[s], predicate='dwithin', distance=26); d4 = shapely.distance(P4[s][a], RL[b]); d0 = shapely.distance(P0[s][a], RL[b])
    v = np.where(d0 - d4 > 2.0, np.where(RC[b] <= 4, 3.0, np.where(RC[b] <= 6, 2.4, np.where(RC[b] <= 9, 1.7, 1.2))) - d4 / 26, 0)  # 벽이 그 길을 마주 볼 때만
    np.maximum.at(score, lo + a, v)
score = np.where(blocked, -1, score * np.minimum(L, 9) / 9 + 0.01 * np.minimum(L, 20)); log('벽', len(ED), '막힘', int(blocked.sum()))
EB = collections.defaultdict(list)
for i in range(len(ED)):
    if score[i] >= 0: EB[int(eg[i])].append(i)

# ---- 6. 자리 나누기
cells = collections.defaultdict(list); stat = collections.Counter(); chars = collections.Counter()
AREA = shapely.area(G)
for g, ids in BY.items():
    es = sorted(EB.get(g, []), key=lambda i: -score[i])
    if not es: stat['벽 없음'] += len(ids); continue
    seen = set(); F = collections.defaultdict(list)
    for i in ids:
        s = S_[i]; f = s[2] or 1; key = (f, s[4])
        if key in seen: stat['중복'] += 1; continue
        if s[2] == 0 and (1, s[4]) in seen: continue
        if MA[g][3] == 2 and s[2] == 0 and s[3] < 0 and s[6] not in SUB1 and BH[g] < 7: stat['주택 층 모름'] += 1; continue
        seen.add(key); F[f].append(i)
    for f, L_ in F.items():
        # 층을 아는 가게·체인 먼저. 자리가 모자라면 뒤는 버린다(건물 안쪽 가게)
        L_.sort(key=lambda i: (S_[i][3] < 0, S_[i][2] == 0)); front = [i for i in es if score[i] > 0.5] or es[:1]; big_ = max(L[i] for i in front); front = [i for i in front if L[i] >= min(4.0, big_ * 0.4)] or front[:1]
        if f > 1: front = front[:1]
        mall = f == 1 and len(L_) > 25 and AREA[g] > 2500
        cap = [max(1, int(L[e] / (7.0 if mall else 3.0 if f == 1 else 2.6))) for e in front]; room = sum(cap)
        stat['자리 모자람'] += max(0, len(L_) - room); L_ = L_[:room]; L_.sort(key=lambda i: S_[i][5]); k = 0
        if f == 1 and len(L_) < len(front): L_ = (L_ * 4)[:min(len(front), len(L_) * 2, 4)]; stat['모퉁이 두 면'] += 1  # 1층 가게가 길 쪽 벽 수보다 적으면(모퉁이 건물) 같은 간판을 다른 길 쪽 벽에도
        for e, c in zip(front, cap):
            # 첫 벽을 너무 빽빽하지 않게(4m) 채우고 남으면 다음 벽
            left = len(L_) - k
            if not left: break
            rest_ = sum(cap[front.index(e) + 1:]); m = min(left, max(left - rest_, min(c, max(1, int(L[e] / 4.2)), max(1, round(len(L_) * L[e] / sum(L[q] for q in front))) if len(L_) <= sum(cap) * 0.6 else c))); m = min(m, c); w = L[e] / m
            for j in range(m):
                s = S_[L_[k]]; k += 1; at = (j + 0.5) * w; X = ED[e, 1] + ux[e] * at; Y = ED[e, 2] + uy[e] * at
                ww = min(w - 0.25, 13.0 if s[3] >= 0 else 10.0) if f == 1 else min(w - 0.3, 7.0)
                cells[(math.floor(X / CELL), math.floor(Y / CELL))].append((X, Y, math.atan2(uy[e], ux[e]), ww, f | s[7] << 4, s[3] + 1, int(MA[g][0]), int(MA[g][1]), int(MA[g][2]), s[4]))
                chars.update(set(s[4])); stat['체인' if s[3] >= 0 else '일반'] += 1; stat[f'{min(f, 5)}층'] += 1; stat[f'방{s[7]}'] += f == 1
log(dict(stat))

# ---- 7. 쓰기. 글자판에 드문 글자(전국 3번 미만)만 쓰는 간판은 그 글자를 뺀다
ok = {c for c, n in chars.items() if n >= 3 and (c.isalnum() or c in " &'-.+!?·/") and ord(c) < 0xFFFF}; cs = ''.join(sorted(ok - {' '}))
(OUT / 'shops').mkdir(exist_ok=True)
for f in (OUT / 'shops').glob('c_*.bin'): f.unlink()
tot = 0; lst = []
for (cx, cy), R in sorted(cells.items()):
    R.sort(key=lambda r: (math.floor(r[0] / 250), math.floor(r[1] / 250))); nm = [re.sub(r'\s+', ' ', ''.join(c for c in r[9] if c in ok or c == ' ')).strip() for r in R]
    R = [(r, n) for r, n in zip(R, nm) if n]; b = bytearray(struct.pack('<I', len(R)))
    for r, _ in R: b += struct.pack('<hhhBBBBH', round((r[0] - cx * CELL) * 10), round((r[1] - cy * CELL) * 10), round(r[2] * 10000), round(r[3] * 10), r[4], r[5], (r[6] - 2 * cx) | (r[7] - 2 * cy) << 1 if 0 <= r[6] - 2 * cx < 2 and 0 <= r[7] - 2 * cy < 2 else 255, r[8])
    b += '\n'.join(n for _, n in R).encode(); z = gzip.compress(bytes(b), 9, mtime=0); (OUT / 'shops' / f'c_{cx}_{cy}.bin').write_bytes(z); tot += len(z); lst.append([cx, cy])
idx = {'src': '소상공인시장진흥공단 상가(상권)정보 2026-09-30', 'cell': CELL, 'cells': lst, 'chars': cs, 'brands': [[d, bg, fg] for _, d, bg, fg in BR]}
(OUT / 'shops.bin').write_bytes(gzip.compress(json.dumps(idx, ensure_ascii=False, separators=(',', ':')).encode(), 9, mtime=0))
log('칸', len(lst), '파일', tot // 1024, 'KB, 글자', len(cs), '가장 큰 칸', max(f.stat().st_size for f in (OUT / 'shops').glob('*.bin')) // 1024, 'KB')
