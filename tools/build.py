"""Build Seoul bike-game data from Overture Maps parquet + terrarium DEM tiles."""
import math, struct, json, gzip, re, hashlib, collections, os, sys, time
import numpy as np, pyarrow.parquet as pq, shapely
from shapely.ops import substring
from shapely.strtree import STRtree
from PIL import Image, ImageDraw, ImageFilter

from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
# 상징 건물 외벽 표(web/facades.json): 이름이 맞으면 이름 칸 끝에 스타일 key(화면이 표를 텍스처로 올려 읽는다). 아파트 연대는 그대로 둔다
FAC_STYLES = json.loads((ROOT / 'web' / 'facades.json').read_text(encoding='utf-8'))['styles']
D = str(ROOT / 'raw')
OUT = str(ROOT / 'web' / 'data')
os.makedirs(OUT, exist_ok=True)
T0 = time.time()
def log(*a): print(f'[{time.time()-T0:6.1f}s]', *a, flush=True)

LAT0, LON0 = 37.5665, 126.978
phi = math.radians(LAT0)
KY = 111132.92 - 559.82 * math.cos(2 * phi) + 1.175 * math.cos(4 * phi)
KX = 111412.84 * math.cos(phi) - 93.5 * math.cos(3 * phi)
sys.path.insert(0, str(Path(__file__).resolve().parent))
from region import W, S, E, N, DEM_X0, DEM_X1, DEM_Y0, DEM_Y1
TS = 1000  # tile size m
PACK = 8
XMIN = math.floor((W - LON0) * KX / TS) * TS
XMAX = math.ceil((E - LON0) * KX / TS) * TS
YMIN = math.floor((S - LAT0) * KY / TS) * TS
YMAX = math.ceil((N - LAT0) * KY / TS) * TS
log('extent', XMIN, XMAX, YMIN, YMAX)

def proj_xy(c):
    o = np.empty_like(c)
    o[:, 0] = (c[:, 0] - LON0) * KX
    o[:, 1] = (c[:, 1] - LAT0) * KY
    return o

def load(name, cols):
    t = pq.read_table(f'{D}/{name}.parquet', columns=cols)
    geoms = shapely.from_wkb(t['geometry'].to_numpy(zero_copy_only=False))
    geoms = shapely.transform(geoms, proj_xy)
    rows = t.drop(['geometry']).to_pylist()
    return geoms, rows

HANGUL = re.compile('[\uac00-\ud7a3]')
def common_ko(names):
    c = names.get('common') if names else None
    if not c: return None
    items = c.items() if isinstance(c, dict) else c
    for k, v in items:
        if k == 'ko' and v: return v
    return None
def pick_name(names):
    if not names: return ''
    p = names.get('primary') or ''
    if p and HANGUL.search(p): return p
    return common_ko(names) or p
def name_rules(names):
    out = []
    for r in (names or {}).get('rules') or []:
        if r.get('variant') in ('common', None) and r.get('language') in ('ko', None) and r.get('value') and HANGUL.search(r['value']):
            out.append((r['between'] or [0.0, 1.0], r['value']))
    return out
def name_at(names, m, rules):
    for (a, b), v in rules:
        if a <= m <= b: return v
    return pick_name(names)

def h32(s):
    return int(hashlib.md5(s.encode()).hexdigest()[:8], 16)

# ---------------------------------------------------------------- DEM
STEP = 20
NX = (XMAX - XMIN) // STEP + 1
NY = (YMAX - YMIN) // STEP + 1
log('dem grid', NX, NY)
Z = 13; NT = 2 ** Z
TX0, TY0 = DEM_X0, DEM_Y0
DTW, DTH = DEM_X1 - DEM_X0 + 1, DEM_Y1 - DEM_Y0 + 1
mos = np.zeros((DTH * 256, DTW * 256), dtype=np.float32)
for i in range(DTW):
    for j in range(DTH):
        im = np.asarray(Image.open(f'{D}/dem/{TX0+i}_{TY0+j}.png').convert('RGB')).astype(np.float32)
        mos[j*256:(j+1)*256, i*256:(i+1)*256] = im[:, :, 0] * 256 + im[:, :, 1] + im[:, :, 2] / 256 - 32768
gx = XMIN + np.arange(NX) * STEP
gy = YMIN + np.arange(NY) * STEP
lon = gx / KX + LON0
lat = gy / KY + LAT0
px = ((lon + 180) / 360 * NT - TX0) * 256 - 0.5
lr = np.radians(lat)
py = ((1 - np.log(np.tan(lr) + 1 / np.cos(lr)) / math.pi) / 2 * NT - TY0) * 256 - 0.5
PX, PY = np.meshgrid(px, py)
x0 = np.floor(PX).astype(int); y0 = np.floor(PY).astype(int)
fx = PX - x0; fy = PY - y0
x0 = np.clip(x0, 0, mos.shape[1] - 2); y0 = np.clip(y0, 0, mos.shape[0] - 2)
dem = (mos[y0, x0] * (1 - fx) * (1 - fy) + mos[y0, x0 + 1] * fx * (1 - fy)
       + mos[y0 + 1, x0] * (1 - fx) * fy + mos[y0 + 1, x0 + 1] * fx * fy)
# light smoothing (3x3 binomial)
k = np.array([1, 2, 1], np.float32) / 4
pad = np.pad(dem, 1, mode='edge')
dem = (pad[:, :-2] * k[0] + pad[:, 1:-1] * k[1] + pad[:, 2:] * k[2])
pad = dem
dem = (pad[:-2] * k[0] + pad[1:-1] * k[1] + pad[2:] * k[2])
dem = np.maximum(dem, 0.0)
# --- remove building tops baked into the radar DSM: grey opening in built-up areas, keep natural terrain
from scipy import ndimage
def raster_mask(gs):
    im = Image.new('L', (NX, NY), 0); dr = ImageDraw.Draw(im)
    for g in gs:
        if g is None: continue
        for p in ([g] if g.geom_type == 'Polygon' else [x for x in getattr(g, 'geoms', []) if x.geom_type == 'Polygon']):
            c = (np.asarray(p.exterior.coords)[:, :2] - (XMIN, YMIN)) / STEP
            if len(c) >= 3: dr.polygon([tuple(v) for v in c], fill=255)
    return np.asarray(im) > 0
_nat = []
# Overture land_cover 에는 세계 지도용 저해상도 판(zoom 0~7, 4개, 최대 1,780만㎢)이 같이 들어 있다. 안양·의왕 일대를 통째로 '숲'으로 덮어
# 도시 빈 땅(8~10차선 대로 중앙 등)에 숲 나무가 확률적으로 심겼다(인덕원 흥안대로). 상세 판(zoom 8~15)은 가장 커도 575㎢ → 2,000㎢ 넘는 것은 버린다
LC_MAX_AREA = 2e9
_g, _r = load('land_cover', ['geometry', 'subtype'])
_nat += [g for g, r in zip(_g, _r) if r['subtype'] in ('forest', 'shrub', 'barren', 'grass', 'wetland') and g is not None and g.area < LC_MAX_AREA]
_g, _r = load('land', ['geometry', 'subtype'])
_nat += [g for g, r in zip(_g, _r) if r['subtype'] in ('forest', 'shrub', 'rock', 'grass')]
_g, _r = load('land_use', ['geometry', 'class'])
_nat += [g for g, r in zip(_g, _r) if r['class'] in ('nature_reserve', 'forest', 'wood', 'cemetery', 'golf_course', 'fairway')]
natural = raster_mask(_nat)
del _g, _r, _nat
opened = ndimage.grey_opening(dem, size=(11, 11))
opened = ndimage.gaussian_filter(opened, 2.5)
wn = ndimage.gaussian_filter(natural.astype(np.float32), 3.0)
wn = np.clip(wn * 1.6, 0, 1)
dem_nat = ndimage.gaussian_filter(dem, 1.0)
dem = np.minimum(dem_nat, wn * dem_nat + (1 - wn) * opened).astype(np.float32)
dem = np.maximum(dem, 0.0)
# dense high-rise districts: wider opening weighted by large-footprint density
_bg = shapely.transform(shapely.from_wkb(pq.read_table(f'{D}/building.parquet', columns=['geometry'])['geometry'].to_numpy(zero_copy_only=False)), proj_xy)
dens = ndimage.gaussian_filter(raster_mask(_bg[shapely.area(_bg) > 400]).astype(np.float32), 4)
del _bg
o21 = ndimage.gaussian_filter(ndimage.grey_opening(dem_nat, size=(21, 21)), 3)
wb = np.clip((dens - 0.12) * 4, 0, 1) * (1 - wn)
dem = np.minimum(dem, wb * o21 + (1 - wb) * dem).astype(np.float32)
# --- 국토지리정보원 1:5,000 수치지형도 등고선·표고점(raw/ngii_pts.npz ← tools/build_ngii_dem.py)이 있는 도엽은 그걸로 다시 만든다.
# 건물 높이가 섞이지 않은 실제 지형이라 위의 '시가지 깎기'로 같이 뭉개지던 동네 언덕(북아현동 등)·제방이 살아난다. 도엽 경계는 100m 에 걸쳐 섞는다
NGII = ROOT / 'raw' / 'ngii_pts.npz'
if NGII.exists():
    from scipy.interpolate import LinearNDInterpolator
    # 도엽마다 삼각망을 짜는 데 10분쯤 걸려서, 점 파일이 그대로면 만든 격자를 다시 쓴다
    _cache = ROOT / 'raw' / 'ngii_grid.npz'; _key = f'{NGII.stat().st_mtime_ns} {NX} {NY} {XMIN} {YMIN} {STEP}'
    if _cache.exists() and str(np.load(_cache)['key']) == _key:
        _ng = np.load(_cache)['g']; _d = _px = _py = _pz = None; log('ngii grid cached')
    else:
        _d = np.load(NGII, allow_pickle=True)
        _px, _py, _pz = (_d['lon'] - LON0) * KX, (_d['lat'] - LAT0) * KY, _d['z'].astype(np.float64)
        _ng = np.full(dem.shape, np.nan)
    for _h in ([] if _d is None else _d['hulls']):
        hp = shapely.Polygon(np.column_stack([(_h[:, 0] - LON0) * KX, (_h[:, 1] - LAT0) * KY]))
        cells = np.argwhere(raster_mask([hp]))
        if not len(cells): continue
        x0, y0, x1, y1 = hp.buffer(300).bounds
        sel = (_px > x0) & (_px < x1) & (_py > y0) & (_py < y1)
        f = LinearNDInterpolator(np.column_stack([_px[sel], _py[sel]]), _pz[sel])
        v = f(XMIN + cells[:, 1] * STEP, YMIN + cells[:, 0] * STEP)
        cur = _ng[cells[:, 0], cells[:, 1]]
        _ng[cells[:, 0], cells[:, 1]] = np.where(np.isnan(cur), v, np.where(np.isnan(v), cur, (cur + v) / 2))
    if _d is not None: np.savez_compressed(_cache, g=_ng, key=_key)
    # 수치지형도엔 물 밑 높이가 없어 강·호수가 양쪽 둑 높이로 메워진다(한강 한가운데가 15m). 물 위 칸은 원래 지형(수면)을 쓴다
    _gw, _rw = load('water', ['geometry', 'class'])
    _wm = raster_mask([g for g, r in zip(_gw, _rw) if r['class'] != 'swimming_pool']); del _gw, _rw
    _ng = np.where(_wm & ~np.isnan(_ng), np.minimum(_ng, dem), _ng)
    _ok = ~np.isnan(_ng)
    if _ok.any():
        _fill = np.where(_ok, _ng, dem)
        _ng = ndimage.gaussian_filter(_fill, 0.7)  # 삼각망 각진 면을 살짝 고름
        _w = np.clip(ndimage.distance_transform_edt(_ok) / 5.0, 0, 1)  # 경계에서 5칸(100m) 안쪽으로 섞기
        _diff = (_ng - dem)[_ok]
        dem = (_w * _ng + (1 - _w) * dem).astype(np.float32)
        log('ngii dem cells', int(_ok.sum()), 'mean diff', round(float(_diff.mean()), 1), 'abs', round(float(np.abs(_diff).mean()), 1))
    del _d, _px, _py, _pz, _ng, _ok
log('dem range', dem.min(), dem.max(), 'natural share', natural.mean())

def H(x, y):
    gxf = (np.asarray(x) - XMIN) / STEP; gyf = (np.asarray(y) - YMIN) / STEP
    ix = np.clip(np.floor(gxf).astype(int), 0, NX - 2); iy = np.clip(np.floor(gyf).astype(int), 0, NY - 2)
    ax = np.clip(gxf - ix, 0, 1); ay = np.clip(gyf - iy, 0, 1)
    return (dem[iy, ix] * (1 - ax) * (1 - ay) + dem[iy, ix + 1] * ax * (1 - ay)
            + dem[iy + 1, ix] * (1 - ax) * ay + dem[iy + 1, ix + 1] * ax * ay)

q = np.round(dem * 10).astype(np.int32)
dq = np.diff(q, axis=1, prepend=0)
assert np.abs(dq).max() < 32767
hdr = json.dumps({'nx': NX, 'ny': NY, 'x0': XMIN, 'y0': YMIN, 'step': STEP}).encode()
with gzip.open(f'{OUT}/dem.bin', 'wb', 9) as f:
    f.write(struct.pack('<I', len(hdr)) + hdr + dq.astype('<i2').tobytes())
log('dem written', os.path.getsize(f'{OUT}/dem.bin'))

# ---------------------------------------------------------------- water clearance for bridge decks
# Bridge z used to be a straight line between the DEM at both ends, which left Han river decks ~1 m above the water.
# Over water we now demand clearance that grows with distance to the shore (wide river → ~14 m, stream → ~4 m).
_gw, _rw = load('water', ['geometry', 'class'])
water_r = raster_mask([g for g, r in zip(_gw, _rw) if r['class'] != 'swimming_pool'])
wdist = ndimage.distance_transform_edt(water_r) * STEP
del _gw, _rw
BRIDGE_SLOPE = 0.045
LOW_DECK = {'잠수교'}  # 물에 잠기는 낮은 다리(반포대교 아래층): 수면 위 여유 3m, 보도 붙이기 안 함, 보행로(cls 10)
def deck_profile(pts, z, cmin=4, cmax=14):
    ix = np.clip(np.round((pts[:, 0] - XMIN) / STEP).astype(int), 0, NX - 1)
    iy = np.clip(np.round((pts[:, 1] - YMIN) / STEP).astype(int), 0, NY - 1)
    d = wdist[iy, ix]
    if not (d > 0).any(): return z
    need = np.where(d > 0, H(pts[:, 0], pts[:, 1]) + np.clip(cmin + d * 0.06, cmin, cmax), -1e9)
    dd = np.concatenate([[0], np.cumsum(np.hypot(*np.diff(pts, axis=0).T))])
    env = (need[None, :] - BRIDGE_SLOPE * np.abs(dd[:, None] - dd[None, :])).max(axis=1)
    # 땅 위에 있는 끝점은 원래 높이에 묶는다(다른 길과 만나는 교차로에서 상판만 4m 떠 있던 문제, 금천교).
    # 물 위 끝점(한강 다리 중간 연결점)은 묶지 않는다. 묶인 끝에서는 6% 로 올라간다
    if d[0] <= 0: env = np.minimum(env, z[0] + 0.06 * dd)
    if d[-1] <= 0: env = np.minimum(env, z[-1] + 0.06 * (dd[-1] - dd))
    # 땅 위 길이 붙는 연결점(물 위 둔치 포함)에서도 상판을 길 높이에 묶는다(한강·안양천 다리 끝이 둔치에서 10~20m 떠 있던 문제)
    G = road_z.GROUND_NODES
    for k in range(len(pts)):
        kx, ky = round(pts[k, 0] * 2), round(pts[k, 1] * 2)
        if any((kx + a, ky + b) in G for a in (-1, 0, 1) for b in (-1, 0, 1)):
            env = np.minimum(env, z[k] + 0.06 * np.abs(dd - dd[k]))
    return np.maximum(z, env)
log('water raster for bridges', water_r.mean())

# ---------------------------------------------------------------- tile store
class Tile:
    __slots__ = ('roads', 'blds', 'areas', 'lines', 'pts', 'ext', 'lift')  # ext: {길 번호: 점별 넓힘} (한강 다리)
    def __init__(self):
        self.roads = []; self.blds = []; self.areas = []; self.lines = []; self.pts = []; self.ext = {}; self.lift = {}  # lift: blds 번호 → 바닥 높이(공중 건물)
tiles = collections.defaultdict(Tile)
def tkey(x, y): return (int(math.floor(x / TS)), int(math.floor(y / TS)))
search = []  # [name, kind, x, y, extra]

# ---------------------------------------------------------------- roads
CLS = {'motorway': 1, 'trunk': 2, 'primary': 3, 'secondary': 4, 'tertiary': 5, 'residential': 6,
       'unclassified': 7, 'unknown': 7, 'living_street': 8, 'service': 9, 'pedestrian': 10, 'footway': 11,
       'path': 12, 'bridleway': 12, 'cycleway': 13, 'steps': 14, 'track': 15}
RAIL = {'subway': 20, 'standard_gauge': 21, 'unknown': 21, 'light_rail': 22, 'monorail': 22, 'tram': 22, 'funicular': 22}
# 고가·램프·터널 높이 프로필(tools/road_z.py). build_route.py 도 같은 결과를 쓴다
sys.path.insert(0, str(ROOT / 'tools')); import road_z
ROADZ = road_z.compute(load, H, log)
geoms, rows = load('segment', ['geometry', 'subtype', 'class', 'names', 'road_flags', 'access_restrictions', 'level_rules'])
log('segments', len(rows))
geoms = shapely.segmentize(geoms, 120.0)
road_name_best = {}  # (name, pack) -> (len, x, y, heading)
nroad = 0
for si, (g, r) in enumerate(zip(geoms, rows)):
    if g is None or g.geom_type != 'LineString':
        continue
    if r['subtype'] == 'road':
        cls = CLS.get(r['class'] or 'unknown', 7)
    elif r['subtype'] == 'rail':
        cls = RAIL.get(r['class'] or 'unknown', 21)
    else:
        continue
    oneway = 0
    for a in (r['access_restrictions'] or []):
        w = a.get('when') or {}
        if a.get('access_type') == 'denied' and w.get('heading') == 'backward' and not w.get('mode') and not w.get('vehicle') and not w.get('using') and not w.get('recognized'):
            oneway = 4
    base = oneway
    # 128: 버스 전용 길 — 구간 전체 규칙에 버스 허용·지정이 있고 일반 차 허용은 없거나 관계자(recognized)만(연세로 대중교통전용지구, 남산공원길·남산남측순환로).
    # 화면 교통은 버스만 다닌다
    if cls <= 9:
        _wh = [(a.get('access_type'), a.get('when') or {}) for a in (r['access_restrictions'] or []) if a.get('between') is None]
        _bus = any(t in ('allowed', 'designated') and w.get('mode') == ['bus'] for t, w in _wh)
        _car = any(t in ('allowed', 'designated') and set(w.get('mode') or []) & {'motor_vehicle', 'car', 'vehicle'} and not w.get('recognized') for t, w in _wh)
        if _bus and not _car: base |= 128
    ranges = []
    for f in (r['road_flags'] or []):
        bit = 0
        for v in f['values']:
            if v == 'is_bridge': bit |= 1
            elif v == 'is_tunnel': bit |= 2
            elif v == 'is_link': bit |= 8
            elif v == 'is_under_construction': bit |= 16
        if not bit: continue
        if f['between'] is None:
            base |= bit
        else:
            ranges.append((f['between'][0], f['between'][1], bit))
    for lv in (r.get('level_rules') or []):
        v = lv.get('value')
        if v is None or v >= 0: continue
        if lv.get('between') is None: base |= 2
        else: ranges.append((lv['between'][0], lv['between'][1], 2))
    for f in (r['road_flags'] or []):
        if any(v in ('is_covered', 'is_indoor') for v in f['values']) and cls >= 20:
            if f['between'] is None: base |= 2
            else: ranges.append((f['between'][0], f['between'][1], 2))
    pieces = []
    nrules = name_rules(r['names'])
    if ranges or any(rr[0] != [0.0, 1.0] for rr in nrules):
        cuts = sorted(set([0.0, 1.0] + [x for a, b, _ in ranges for x in (a, b)] + [x for (a, b), _ in nrules for x in (a, b)]))
        for a, b in zip(cuts[:-1], cuts[1:]):
            if b - a < 1e-6: continue
            m = (a + b) / 2
            fl = base
            for ra, rb, bit in ranges:
                if ra <= m <= rb: fl |= bit
            sub = substring(g, a, b, normalized=True)
            if sub.geom_type == 'LineString' and len(sub.coords) >= 2:
                pieces.append((np.asarray(sub.coords)[:, :2], fl, name_at(r['names'], m, nrules), a))
    else:
        pieces.append((np.asarray(g.coords)[:, :2], base, name_at(r['names'], 0.5, nrules), 0.0))
    prof = ROADZ.get(si); cls0 = cls
    for pts, fl, name, fa in pieces:
        cls = 10 if name in LOW_DECK else cls0  # 잠수교: 데이터는 자전거길이지만 차를 막은 보행 다리 → 보행로(화면이 폭 18m 로 그림)
        if cls >= 20 and (fl & 2):
            continue  # skip rail tunnels
        # z 가 있으면 flag 32. 고가·램프(지면보다 높음)는 1(상판·교각을 그림), 터널은 2 그대로
        z = None; subs = None
        if prof is not None:
            P2, zz, off, tf = road_z.piece_z(prof, g.length, fa, pts)
            if (fl & 1) and not tf.any(): zz = deck_profile(P2, zz, *((3, 3) if name in LOW_DECK else ()))
            hh = H(P2[:, 0], P2[:, 1])
            if tf.any() and not tf.all() and not (fl & 2):
                # 터널 진입로처럼 일부만 땅 아래(깎은 길)면 땅 위·아래 구간으로 나눈다(경계 점은 양쪽이 같이 씀)
                subs, st = [], 0
                for k in range(1, len(tf) + 1):
                    if k == len(tf) or tf[k] != tf[st]:
                        e = min(k, len(tf) - 1)
                        if e > st:
                            f2 = fl | 32 | (2 if tf[st] else 0)
                            if not tf[st] and (zz[st:e + 1] - hh[st:e + 1]).max() > 0.3: f2 |= 1
                            subs.append((P2[st:e + 1], zz[st:e + 1], f2))
                        st = k  # 다음 구간은 경계 점 k 부터
            elif tf.any() or (fl & 1) or np.abs(off).max() > 0.3:
                pts, z = P2, zz; fl |= 32
                if not tf.any() and (zz - hh).max() > 0.3: fl |= 1
                if tf.any(): fl |= 2
        elif fl & 1:
            dd = np.concatenate([[0], np.cumsum(np.hypot(*np.diff(pts, axis=0).T))])
            L = dd[-1] if dd[-1] > 0 else 1
            h0 = float(H(pts[0, 0], pts[0, 1])); h1 = float(H(pts[-1, 0], pts[-1, 1]))
            z = deck_profile(pts, h0 + (h1 - h0) * dd / L, *((3, 3) if name in LOW_DECK else ())); fl |= 32
        for pts, z, fl in (subs or [(pts, z, fl)]):
            if name and cls < 20 and not (fl & 2):
                L = float(np.hypot(*np.diff(pts, axis=0).T).sum())
                mid = len(pts) // 2
                mx, my = pts[mid] if len(pts) > 2 else pts.mean(axis=0)
                tk = tkey(mx, my); pk = (tk[0] // PACK, tk[1] // PACK)
                k2 = (name, pk)
                if k2 not in road_name_best or road_name_best[k2][0] < L:
                    d = pts[-1] - pts[0]
                    road_name_best[k2] = (L, mx, my, math.atan2(d[1], d[0]), cls)
            # split by tile
            tk = [tkey(x, y) for x, y in pts]
            start = 0
            for i in range(1, len(pts)):
                if tk[i] != tk[start] or i == len(pts) - 1:
                    tiles[tk[start]].roads.append((cls, fl, name, pts[start:i + 1], None if z is None else z[start:i + 1]))
                    nroad += 1
                    start = i
for (name, pk), (L, x, y, hd, cls) in road_name_best.items():
    search.append([name, 'road', round(x), round(y), round(hd, 2), cls])
log('road pieces', nroad)
del geoms, rows

# ---------------------------------------------------------------- 한강 다리: 상하행 차도를 한 상판으로
# 지도 데이터는 상하행 차도를 중심선 두 줄로 주는데(마포대교 24m 간격) 화면 폭(RW×0.72)은 그보다 좁아 가운데 15~18m 가 물 위 빈칸이었고,
# 두 방향 높이도 따로 계산돼 4~8m 어긋났다(동작대교). 실제 한강 다리는 상하행이 한 상판 + 낮은 중앙분리대(ref 스트리트뷰).
# 한강을 건너는 다리(on_han_bridge) 위에서 나란한(20° 안) 반대편 다리 차도가 5~34m 안에 있으면: 높이는 둘의 평균, 폭은 가운데 쪽으로 빈틈 절반만큼 넓힌다(점별 값 →
# 타일 fl 64 + int8×0.2m). 사이에 선로가 있으면(동작·동호대교 지하철) 선로 가장자리까지만 넓히고, 선로는 양쪽 상판 높이로 내린다(데이터 층수로 9~25m 떠 있었다).
# 짝이 없는 점은 40m(선로 150m)에 걸쳐 서서히 원래대로. 빈틈이 24m 넘으면 따로 놓인 다리로 보고 넓히지 않는다
def road_w_client(cls, fl): return RWB_SNAP.get(cls, 3) * (0.72 if (fl & 4) and cls <= 5 else 1.6 if cls <= 2 else 1)  # index.html roadW 와 같게
RWB_SNAP = {1: 10.5, 2: 11, 3: 12, 4: 9, 5: 7, 6: 5, 7: 4.5, 8: 4, 9: 3.6}
_hg, _hr = load('water', ['geometry', 'names'])
HAN_W = shapely.union_all([g_ for g_, r_ in zip(_hg, _hr) if r_['names'] and r_['names'].get('primary') == '한강' and g_.geom_type in ('Polygon', 'MultiPolygon')])
shapely.prepare(HAN_W); del _hg, _hr
# 강을 건너는 점: 도로 좌우 60m 가 모두 한강 물(강변북로·올림픽대로처럼 강을 따라가는 길, 강가 램프는 한쪽이 땅이라 빠진다)
_cross = []
for _t in tiles.values():
    for cls, fl, nm, pts, z in _t.roads:
        if not (fl & 1) or z is None or not (cls <= 5 or cls in (20, 21)) or len(pts) < 2: continue
        for k in range(0, len(pts)):
            d = pts[min(k + 1, len(pts) - 1)] - pts[max(k - 1, 0)]; dl = np.hypot(*d)
            if dl < 1e-6: continue
            d = d / dl; nv = np.array([-d[1], d[0]])
            if HAN_W.contains(shapely.Point(pts[k])) and HAN_W.contains(shapely.Point(pts[k] + nv * 60)) and HAN_W.contains(shapely.Point(pts[k] - nv * 60)):
                _cross.append((*pts[k], *d))
import scipy.spatial
_cross = np.array(_cross); _ckd = scipy.spatial.cKDTree(_cross[:, :2])
def on_han_bridge(P, d):  # 강을 건너는 점에서 250m 안, 방향이 나란한(25° 안) 곳 = 다리 본체 + 양끝 진입부
    js = _ckd.query_ball_point(P, 250)
    return bool(js) and np.abs(_cross[js, 2:] @ d).max() > 0.9
_pc, _pr = [], []  # 다리 차도·선로 선분 (a, b, za, zb, cls, fl, 조각 id)
for _t in tiles.values():
    for ri, (cls, fl, nm, pts, z) in enumerate(_t.roads):
        if not (fl & 1) or z is None or nm in LOW_DECK: continue
        L_ = _pc if cls <= 5 else _pr if cls in (20, 21) else None
        if L_ is None: continue
        for i in range(len(pts) - 1):
            if np.hypot(*(pts[i + 1] - pts[i])) > 0.3: L_.append((pts[i], pts[i + 1], z[i], z[i + 1], cls, fl, id(pts)))
_pct = STRtree([shapely.LineString([a_, b_]) for a_, b_, *_ in _pc]); _prt = STRtree([shapely.LineString([a_, b_]) for a_, b_, *_ in _pr])
def _side_hits(P, d, segs, tree, R, me=None):  # P 에서 방향 d 에 나란한 선분들의 (가로 위치(왼쪽 +), 높이, cls, fl)
    out = []
    for j in tree.query(shapely.Point(P).buffer(R)):
        a_, b_, za, zb, cc, ff, pid = segs[j]
        if pid == me: continue
        ab = b_ - a_; L = np.hypot(*ab); u = ab / L
        if abs(u @ d) < 0.94: continue
        s_ = (P - a_) @ u
        if s_ < -1 or s_ > L + 1: continue
        s_ = min(max(s_, 0), L); q = a_ + u * s_; w_ = q - P; lat = d[0] * w_[1] - d[1] * w_[0]
        if abs(lat) <= R: out.append((lat, za + (zb - za) * s_ / L, cc, ff, u @ d))
    return out
def _fade(pts, ok, vals, dist):
    dd = np.concatenate([[0], np.cumsum(np.hypot(*np.diff(pts, axis=0).T))]); mi = np.where(ok)[0]
    for k in np.where(~ok)[0]:
        j = mi[np.argmin(np.abs(dd[mi] - dd[k]))]; f = max(0.0, 1 - abs(dd[j] - dd[k]) / dist)
        for v in vals: v[k] = v[j] * f
PAIR_FIX = []  # 다음에 build_route 가 같은 높이 보정을 쓰게: (x, y, dz)
_fix = []
npair = npair_pts = nrail = 0
for _t in tiles.values():
    _t.ext = {}
    for ri, (cls, fl, nm, pts, z) in enumerate(_t.roads):
        if not (fl & 1) or z is None or len(pts) < 2 or nm in LOW_DECK: continue
        if cls <= 5:
            n = len(pts); w = road_w_client(cls, fl); e = np.zeros(n); dz = np.zeros(n); ok = np.zeros(n, bool)
            for k in range(n):
                d = pts[min(k + 1, n - 1)] - pts[max(k - 1, 0)]; dl = np.hypot(*d)
                if dl < 1e-6: continue
                d = d / dl
                if not on_han_bridge(pts[k], d): continue
                hs = [h for h in _side_hits(pts[k], d, _pc, _pct, 34, id(pts)) if abs(h[0]) >= 5 and abs(h[1] - z[k]) <= 10]
                if not hs: continue
                lat, zq, cc, ff, ud = min(hs, key=lambda h: abs(h[0])); sg = 1 if lat > 0 else -1
                if (fl & 4) and (ff & 4) and ud > 0: continue  # 가장 가까운 게 같은 방향(갈라지는 램프)이면 합치지 않는다 — 반대편 차로만
                gap = abs(lat) - w / 2 - road_w_client(cc, ff) / 2
                if gap > 24: continue
                rl = [abs(h[0]) for h in _side_hits(pts[k], d, _pr, _prt, abs(lat)) if h[0] * sg > 0]
                ext = max(0.0, min(rl) - 1.9 - w / 2) if rl else max(0.0, gap / 2 + 0.15)
                e[k] = sg * min(ext, 25); dz[k] = (zq - z[k]) / 2; ok[k] = True
            if not ok.any(): continue
            _fade(pts, ok, (e, dz), 40)
            _fix.append((_t, ri, dz, e)); npair += 1; npair_pts += int(ok.sum())
        elif cls in (20, 21):
            n = len(pts); dz = np.zeros(n); ok = np.zeros(n, bool)
            for k in range(n):
                d = pts[min(k + 1, n - 1)] - pts[max(k - 1, 0)]; dl = np.hypot(*d)
                if dl < 1e-6: continue
                d = d / dl
                if not on_han_bridge(pts[k], d): continue
                hs = _side_hits(pts[k], d, _pc, _pct, 30)
                lft = [h for h in hs if h[0] > 0]; rgt = [h for h in hs if h[0] < 0]
                if not lft or not rgt: continue
                zl = min(lft, key=lambda h: h[0])[1]; zr = max(rgt, key=lambda h: h[0])[1]
                if abs(zl - zr) > 12: continue
                dz[k] = (zl + zr) / 2 - z[k]; ok[k] = True
            if ok.sum() < 2: continue
            _fade(pts, ok, (dz,), 150)
            _fix.append((_t, ri, dz, None)); nrail += 1
for _t, ri, dz, e in _fix:
    cls, fl, nm, pts, z = _t.roads[ri]
    _t.roads[ri] = (cls, fl, nm, pts, z + dz)
    if e is not None and np.abs(e).max() > 0.3: _t.ext[ri] = e
    if cls <= 5:
        for k in np.where(np.abs(dz) > 0.05)[0]: PAIR_FIX.append((pts[k][0], pts[k][1], dz[k]))
PAIR_FIX = np.array(PAIR_FIX) if PAIR_FIX else np.zeros((0, 3))
log('han bridge carriageways paired', npair, 'points', npair_pts, 'rails lowered onto deck', nrail)
del _pc, _pr, _pct, _prt, _fix

# ---------------------------------------------------------------- 다리 위 보도·자전거길을 차도 상판 끝에 붙이기
# OSM 은 다리 보도·자전거길(cls 10~13)을 차도와 따로 그어 차도 중심에서 5~15m 떨어져 있고, 높이도 따로 계산돼 ±3~12m 어긋났다
# (마포대교 옆 '샛길' 같은 좁은 다리, 원효대교 보도가 차도보다 8m 위). 22m 안에 나란한(20° 안) 다리 차도가 있으면 그 차도 끝(반폭 + 보도 반폭 + 1m)으로
# 옮기고 높이를 차도에 맞춘다. 높이 차가 가장 작은 차도를 고른다(잠수교 보도가 위층 반포대교로 붙지 않게). 맞는 차도가 없는 점은 30m 에 걸쳐 서서히 원래대로
_cs = []
for _t in tiles.values():
    for cls, fl, nm, pts, z in _t.roads:
        if cls <= 9 and (fl & 1) and z is not None:
            for i in range(len(pts) - 1):
                if np.hypot(*(pts[i + 1] - pts[i])) > 0.3: _cs.append((pts[i], pts[i + 1], z[i], z[i + 1], road_w_client(cls, fl)))
_ctree = STRtree([shapely.LineString([a_, b_]) for a_, b_, *_ in _cs])
nsnap = nsnap_pts = 0
for _t in tiles.values():
    for ri, (cls, fl, nm, pts, z) in enumerate(_t.roads):
        if not (10 <= cls <= 13) or not (fl & 1) or z is None or len(pts) < 2 or nm in LOW_DECK: continue
        n = len(pts); off = np.zeros((n, 2)); dz = np.zeros(n); ok = np.zeros(n, bool)
        for k in range(n):
            d = pts[min(k + 1, n - 1)] - pts[max(k - 1, 0)]; dl = np.hypot(*d)
            if dl < 1e-6: continue
            d = d / dl; best = None
            for j in _ctree.query(shapely.Point(pts[k]).buffer(22)):
                a_, b_, za, zb, cc = _cs[j]; ab = b_ - a_; L = np.hypot(*ab); u = ab / L
                if abs(u @ d) < 0.94: continue
                v = pts[k] - a_; s_ = v @ u
                if s_ < -2 or s_ > L + 2: continue
                s_ = min(max(s_, 0), L); lat = u[0] * v[1] - u[1] * v[0]; zq = za + (zb - za) * s_ / L
                if abs(lat) > 22 or abs(z[k] - zq) > 14: continue
                sc = abs(lat) + 1.5 * abs(z[k] - zq)
                if best is None or sc < best[0]: best = (sc, a_ + u * s_, u, lat, zq, cc)
            if best is None: continue
            _, q, u, lat, zq, cc = best; nv = np.array([-u[1], u[0]]) * (1 if lat >= 0 else -1)
            off[k] = q + nv * (cc / 2 + {10: 5, 11: 2.4, 12: 1.7, 13: 2.6}[cls] / 2 + 0.1) - pts[k]; dz[k] = zq - z[k]; ok[k] = True  # cc: 차도 화면 폭. 난간(차도 끝 벽)에 바로 붙게
        if not ok.any(): continue
        dd = np.concatenate([[0], np.cumsum(np.hypot(*np.diff(pts, axis=0).T))]); mi = np.where(ok)[0]
        for k in np.where(~ok)[0]:
            j = mi[np.argmin(np.abs(dd[mi] - dd[k]))]; f = max(0.0, 1 - abs(dd[j] - dd[k]) / 30)
            off[k] = off[j] * f; dz[k] = dz[j] * f
        _t.roads[ri] = (cls, fl, nm, pts + off, z + dz); nsnap += 1; nsnap_pts += int(ok.sum())
log('bridge sidewalks snapped to deck edge', nsnap, 'points', nsnap_pts)
del _cs, _ctree

# ---------------------------------------------------------------- land use (needed for building heuristics)
lu_geoms, lu_rows = load('land_use', ['id', 'geometry', 'subtype', 'class', 'names', 'source_tags'])
NOT_APT = re.compile(r'(빌라|연립|주택|빌$|하우스|맨션|타운하우스|다세대|다가구|원룸|오피스텔|빌리지$)')
apt_polys, apt_names = [], []
for g, r in zip(lu_geoms, lu_rows):
    nm = pick_name(r['names'])
    if r['class'] == 'residential' and nm and g is not None and g.geom_type in ('Polygon', 'MultiPolygon'):
        if not NOT_APT.search(nm) and g.area > 4000:
            apt_polys.append(g); apt_names.append(nm)
apt_tree = STRtree(apt_polys)
log('apt complexes', len(apt_polys))

# ---------------------------------------------------------------- buildings
geoms, rows = load('building', ['id', 'geometry', 'names', 'height', 'num_floors', 'class', 'subtype', 'is_underground', 'min_height'])
# underground malls / car parks and elevated sky-bridges would otherwise be extruded from the ground and block streets
UNDER = re.compile(r'지하\s*(쇼핑|상가|도상가|광장|아케이|주차장)|지하$')
nskip = 0
log('buildings', len(rows))
geoms = shapely.simplify(geoms, 0.4, preserve_topology=True)
cent = shapely.centroid(geoms)
in_apt = np.zeros(len(geoms), bool)
apt_id = np.full(len(geoms), -1, np.int64)
idx = apt_tree.query(cent, predicate='within')
in_apt[idx[0]] = True
apt_id[idx[0]] = idx[1]
apt_blds = collections.defaultdict(list)  # 단지 번호 → 단지 안 건물 바닥(단지 녹지 계산용)
# 국가 GIS건물통합정보(raw/gis_building.parquet ← tools/build_gisbld.py, 브이월드 월간 전체본): 실제 지상층수·높이·용도·사용승인연도.
# Overture 발자국과 겹침(작은 쪽 40%↑, 면적 비 0.4~2.5) 최대인 건물을 짝으로 삼는다
GIS_PATH = ROOT / 'raw' / 'gis_building.parquet'
gis_of = np.full(len(geoms), -1, np.int64); gis_n = 0
HANGARS = []  # 격납고 바닥(공항 여객기 놓기)
GIS_MULTI = {}; LM_GIS = set()  # Overture 큰 발자국 → 안에 든 GIS 여러 동의 가중 평균 높이
USE_KIND = {}
for u in ('단독주택',): USE_KIND[u] = 2
for u in ('제1종근린생활시설', '제2종근린생활시설', '판매시설', '업무시설', '숙박시설', '위락시설', '관광휴게시설'): USE_KIND[u] = 3
for u in ('교육연구시설', '노유자시설'): USE_KIND[u] = 4
for u in ('문화및집회시설', '종교시설', '의료시설', '운동시설', '공공용시설', '교정및군사시설', '방송통신시설', '장례식장', '발전시설'): USE_KIND[u] = 5
for u in ('공장', '창고시설', '위험물저장및처리시설', '자동차관련시설', '동물및식물관련시설', '분뇨.쓰레기처리시설', '자원순환관련시설'): USE_KIND[u] = 6
def gis_kind(use, fl):
    if use == '공동주택': return 1 if fl >= 5 else 2
    return USE_KIND.get(use, 0)
def gis_height(use, fl, hg):
    per = 2.9 if use == '공동주택' else 3.2 if use == '단독주택' else 3.8
    return float(hg) if 2.2 * fl <= hg <= 6 * fl + 8 else fl * per + 1.0
ELEV_GIS = set()  # GIS 실측으로 바꿀 공중 Overture 건물 번호
if GIS_PATH.exists():
    _G = pq.read_table(GIS_PATH)
    gis_g = shapely.transform(shapely.from_wkb(_G['geometry'].to_numpy(zero_copy_only=False)), proj_xy)
    gis_wood = np.array(['목구조' in v for v in _G['strct'].to_pylist()]) if 'strct' in _G.column_names else np.zeros(_G.num_rows, bool)  # 구조명 목구조 → 한옥 살림집 후보
    gis_fl = _G['floors'].to_numpy(); gis_h = _G['height'].to_numpy(); gis_use = _G['use'].to_numpy(zero_copy_only=False); gis_yr = _G['year'].to_numpy(); gis_dong = _G['dong'].to_numpy(zero_copy_only=False)
    del _G
    _bad = ~shapely.is_valid(gis_g); gis_g[_bad] = shapely.make_valid(gis_g[_bad])
    _gv = geoms.copy(); _bad = ~shapely.is_valid(_gv); _gv[_bad] = shapely.make_valid(_gv[_bad])
    _a, _b = STRtree(gis_g).query(_gv, predicate='intersects')
    _ia = shapely.area(shapely.intersection(_gv[_a], gis_g[_b]))
    _fr = _ia / np.maximum(np.minimum(shapely.area(_gv[_a]), shapely.area(gis_g[_b])), 1e-6)
    # 짝: 작은 쪽의 40% 이상 겹치고 면적 차이 2.5배 안. 면적 비를 안 보면 새 아파트 동 안에 남은 철거 전 저층 건물(국가 데이터가 늦게 갱신)과 짝지어져 낮게 그려졌다
    _ar = shapely.area(gis_g[_b]) / np.maximum(shapely.area(_gv[_a]), 1e-6)
    # 또는 GIS 쪽이 훨씬 크고(2.5~12배) Overture 발자국의 80% 넘게 덮을 때: 한 건물을 Overture 가 잘게 나눈 것(국립현대미술관이 GIS 12m 대신 상가 추정 50m 로 솟던 문제).
    # 공동주택 GIS(지하주차장·저층 상가 판이 동 발자국을 덮는 경우)와 1층짜리는 빼서 탑이 낮아지지 않게
    _ovm = np.array([bool((r['height'] or 0) > 0 or (r['num_floors'] or 0) > 0) for r in rows])  # Overture 자체 높이가 있는 건물(초고층 등)은 그대로
    _big = (_fr > 0.8) & (_ar >= 2.5) & (_ar < 12) & (gis_fl[_b] >= 2) & (gis_use[_b] != '공동주택') & ~_ovm[_a]
    _o = np.argsort(_ia); _k = _o[((_fr[_o] > 0.4) & (_ar[_o] > 0.4) & (_ar[_o] < 2.5)) | _big[_o]]  # 면적 차이 2.5배 안(또는 큰 GIS 가 덮음)
    log('gis pairs by big cover', int(_big.sum()))
    gis_of[_a[_k]] = _b[_k]  # 겹침이 큰 짝이 나중에 덮어써서 남는다
    # 공중 Overture 건물(바닥 3m↑)을 층수 있는 GIS 건물이 40% 넘게 덮으면 GIS 실측을 쓴다(영등포역: Overture 6~24m 판 하나 ↔ GIS 민자역사 10층 60m + 2층 역사)
    _lift = np.array([float(r['min_height'] or 0) for r in rows]); _el = (_lift[_a] > 3) & (gis_fl[_b] > 0)
    _ecov = collections.Counter(); [_ecov.update({int(a_): float(ia)}) for a_, ia in zip(_a[_el], _ia[_el])]
    ELEV_GIS.update(a_ for a_, v in _ecov.items() if v > 0.4 * shapely.area(_gv[a_]))
    gis_touched = np.zeros(len(gis_g), bool); gis_touched[_b[(_fr > 0.05) & ~np.isin(_a, list(ELEV_GIS))]] = True  # Overture 와 조금이라도 겹치면 따로 추가하지 않음
    # 큰 Overture 발자국 하나가 GIS 여러 동을 품은 경우(코엑스: Overture 6.5만㎡ '3층' ↔ GIS 2만㎡ 39m·8천㎡ 28.5m … 짝이 안 돼 10.5m 로 낮았다):
    # 짝이 없고 안에 든 GIS(2층 이상, 공동주택 제외)가 발자국의 40% 넘게 덮으면 그 높이를 겹친 면적으로 가중 평균해 쓴다(자기 높이보다 높을 때만)
    _cov = {}
    _oa = shapely.area(geoms)
    for a_, b_, ia in zip(_a.tolist(), _b.tolist(), _ia.tolist()):
        if gis_of[a_] >= 0 or gis_fl[b_] < 2 or gis_use[b_] == '공동주택' or _oa[a_] < 2000: continue
        c = _cov.setdefault(a_, [0.0, 0.0]); c[0] += ia; c[1] += ia * gis_height(gis_use[b_], int(gis_fl[b_]), gis_h[b_])
    GIS_MULTI = {a_: c[1] / c[0] for a_, c in _cov.items() if c[0] > 0.4 * _oa[a_]}
    log('gis multi-building covers', len(GIS_MULTI))
    del _gv, _a, _b, _ia, _fr, _o, _k, _cov
    log('gis buildings', len(gis_g), 'paired with overture', int((gis_of >= 0).sum()), 'with floors', int(((gis_of >= 0) & (gis_fl[np.maximum(gis_of, 0)] > 0)).sum()))
apt_tw = collections.Counter()  # 단지 번호 → 아파트 동 수
# 1층 가게 종류: 건물 안에 있는 Overture 장소의 업종 중 가장 많은 것(index.html 이 간판 색으로 씀). 건물 kind 바이트의 4~6비트.
# 1 음식점·술집 2 카페 3 편의점 4 상점 5 병원·약국 6 미용·운동 7 은행·학원·부동산 등 서비스
SHOP_OF = {}
for c in ('restaurant', 'casual_eatery', 'fast_food_restaurant', 'bar', 'food_and_beverage_store', 'bakery', 'pub', 'dessert_shop'): SHOP_OF[c] = 1
for c in ('cafe', 'coffee_shop', 'non_alcoholic_beverage_venue', 'tea_room'): SHOP_OF[c] = 2
SHOP_OF['convenience_store'] = 3
for c in ('fashion_and_apparel_store', 'shopping', 'personal_care_and_beauty_store', 'electronics_store', 'flowers_and_gifts_store', 'sporting_goods_store',
          'books_music_and_video_store', 'hardware_home_and_garden_store', 'arts_crafts_and_hobby_store', 'specialty_store', 'eyewear_store', 'grocery_store',
          'supermarket', 'furniture_store', 'jewelry_store', 'shoe_store', 'mobile_phone_store', 'toy_store'): SHOP_OF[c] = 4
for c in ('hospital', 'dental_clinic', 'pharmacy_and_drug_store', 'specialized_health_care', 'surgery', 'diagnostics_imaging_or_lab_service',
          'complementary_and_alternative_medicine', 'clinic_or_treatment_center', 'doctor', 'animal_hospital', 'veterinarian'): SHOP_OF[c] = 5
for c in ('personal_or_beauty_service', 'gym', 'fitness_studio', 'sport_or_fitness_facility', 'wellness_service', 'beauty_salon', 'hair_salon', 'nail_salon'): SHOP_OF[c] = 6
for c in ('bank_or_credit_union', 'financial_service', 'real_estate_service', 'specialty_school', 'education', 'professional_service', 'animal_or_pet_service',
          'travel_service', 'home_service', 'media_service'): SHOP_OF[c] = 7
_g, _r = load('place', ['geometry', 'basic_category', 'confidence'])
_sp = [(g, SHOP_OF[r['basic_category']]) for g, r in zip(_g, _r) if g is not None and g.geom_type == 'Point' and (r['confidence'] or 0) >= 0.5 and r['basic_category'] in SHOP_OF]
_pi = STRtree([g for g, _ in _sp]).query(geoms, predicate='contains')
_cnt = collections.defaultdict(collections.Counter)
for gi, pi in zip(*_pi): _cnt[gi][_sp[pi][1]] += 1
shop_of = np.zeros(len(geoms), np.uint8)
for gi, c in _cnt.items(): shop_of[gi] = c.most_common(1)[0][0]
log('shops in buildings', len(_cnt), 'of', len(_sp), 'places')
del _g, _r, _sp, _pi, _cnt
NUMNAME = re.compile(r'^(제?\s?\d{1,4}\s?동?|[A-Z]동|\d{1,4}-\d)$')
KIND_OF = {'residential': 2, 'commercial': 3, 'education': 4, 'civic': 5, 'religious': 5, 'medical': 5,
           'industrial': 6, 'agricultural': 6, 'outbuilding': 7, 'transportation': 3, 'entertainment': 3, 'service': 6, 'military': 6}
CLS_KIND = {'apartments': 1, 'house': 2, 'detached': 2, 'residential': 2, 'terrace': 2, 'semidetached_house': 2,
            'commercial': 3, 'retail': 3, 'office': 3, 'hotel': 3, 'school': 4, 'university': 4, 'college': 4, 'kindergarten': 4,
            'church': 5, 'public': 5, 'hospital': 5, 'temple': 5, 'government': 5, 'civic': 5,
            'industrial': 6, 'warehouse': 6, 'greenhouse': 6, 'factory': 6, 'roof': 7, 'garage': 7, 'garages': 7, 'shed': 7}
NSEOUL = ((126.98821 - LON0) * KX, (37.55124 - LAT0) * KY)  # N서울타워
# index.html buildCityLandmarks() 가 직접 모델링하는 랜드마크의 원본 건물(무게중심 좌표)은 뺀다: 롯데월드타워·63빌딩·국회의사당·DDP·고척스카이돔
LM_SKIP = [(11013.2, -5988.8), (-3335.0, -5177.8), (-5636.8, -3845.8), (2795.8, 34.8), (10611.6, -6136.8), (5715.3, -11331.0), (-9802.3, -7581.0)]; nlmskip = 0
# 빼고 나서 그 자리를 GIS 건물(실측 높이)로 채우는 랜드마크 덩어리(롯데월드: Overture 는 실내관·백화점·민속관을 한 덩어리로 가짐)와,
# GIS 로도 채우지 않는(index.html 이 직접 만드는) 건물 무게중심 — 롯데월드 어드벤처 실내관(위락시설)
# 한강버스 선착장(Overture infra ferry_terminal 면, 한강 물 위 또는 30m 안, 300~3,000m²): 바지선 위 2층 정자로 index.html 이 직접 만든다(점 25).
# 그 자리 원본 '건물'(5~6층 상자로 강 위에 서 있었다)은 뺀다. 이름은 자기 이름 또는 150m 안 '한강버스' 이름(점·장소)
_ft, _fr = load('infra', ['geometry', 'class', 'names'])
_hbn = [(g.centroid, (r['names'] or {}).get('primary') or '') for g, r in zip(_ft, _fr) if r['class'] == 'ferry_terminal' and g is not None and '한강버스' in ((r['names'] or {}).get('primary') or '')]
HB_TERM = []  # (polygon, 이름)
for g, r in zip(_ft, _fr):
    if r['class'] != 'ferry_terminal' or g is None or g.geom_type != 'Polygon' or not (300 < g.area < 3000): continue
    if HAN_W.distance(g.centroid) > 30: continue
    nm = (r['names'] or {}).get('primary') or next((n for c, n in _hbn if c.distance(g.centroid) < 150), '')
    HB_TERM.append((g, nm.replace('한강버스', '').strip() or '선착장'))
HB_TREE = STRtree([g.buffer(6) for g, _ in HB_TERM]) if HB_TERM else None
del _ft, _fr, _hbn
LM_FILL = {(10611.6, -6136.8), (5715.3, -11331.0)}; LM_FILL_POLYS = []; LM_GIS_SKIP = [(10617.8, -6154.1)]
if GIS_PATH.exists():  # index.html 이 직접 만드는 랜드마크(LM_SKIP 중 GIS 로 채우지 않는 것) 자리의 초고층 GIS: 짝지어진 옆 Overture 조각이 그 높이를 받지 않게
    _gt = STRtree(gis_g); LM_GIS = {int(j) for lx, ly in LM_SKIP if (lx, ly) not in LM_FILL for j in _gt.query(shapely.Point(lx, ly).buffer(40), predicate='intersects') if gis_fl[j] >= 11}  # 63빌딩 GIS 는 모델 중심에서 31m; del _gt
    log('landmark gis', len(LM_GIS))
# 크기와 상관없이 빼는 자리(index.html 이 직접 만드는 작은 랜드마크): (x, y, 반경) — 매직아일랜드 매직캐슬·자이로드롭
# 사진·항공사진 기준 외벽(본사·랜드마크·대학 …)은 web/facades.json 의 at(게임 좌표 무게중심 15m 안, 세 번째 값은 높이 보정)·match_building(이름)으로 찾는다
nfac_at = collections.Counter(); TREE_XY = []  # 실측 나무 점(주차 칸에서 뺀다)
FAC_AT = [(q[0], q[1], (q[2] if len(q) > 2 else None), f['key']) for f in FAC_STYLES for q in f.get('at', [])]
def fac_at(x, y):
    return next(((k_, hh_) for ax, ay, hh_, k_ in FAC_AT if math.hypot(x - ax, y - ay) < 15), (None, None))
LM_DEL = [(10778.0, -6392.0, 14.0), (10826.0, -6411.0, 8.0), (10700.0, -6393.3, 13.0), (10753.1, -6464.1, 10.0), (4798.7, 2551.8, 12.0), (238.2, 3899.2, 10.0), (-313.7, 3579.5, 12.0), (853.1, -1646.7, 6.0), (1496.9, -6081.6, 14.0), (1587.9, -5998.6, 10.0), (1487.9, -5989.6, 8.0)]  # + 고려대 본관, 북악팔각정, 북악산로 숲속 빈 기록(항공사진에 건물 없음), 남산 팔각정, 세빛섬 3동
# 놀이공원(land_use theme_park) 안 높이 모르는 건물은 낮은 놀이시설(6~11m, kind 7)로 — 매직아일랜드에 상가 4층이 서 있던 문제
THEME = [g for g, r in zip(lu_geoms, lu_rows) if r['class'] == 'theme_park' and g is not None]; theme_tree = STRtree(THEME)
# 한옥마을(land_use 이름에 '한옥마을': 은평·익선동·송도·남산골 등) 구역 안의 낮고 작은 집은 살림집 한옥(kind 9, 이름 'H')으로. 은평한옥마을이 빌라로 그려졌다
# 좌표로 지정한 전통 건축 [x, y(무게중심 12m 안), 용마루 높이 m, 이름]: 신라호텔 영빈관(항공사진: 기와 한옥 두 동, GIS 는 큰 동을 '숙박시설 22층'으로 잘못 가짐)
HANOK_AT = [(2494.0, -1118.0, 14.0, '영빈관'), (2497.0, -1153.0, 11.0, '')]
HVIL = [g for g, r in zip(lu_geoms, lu_rows) if g is not None and g.geom_type in ('Polygon', 'MultiPolygon') and '한옥마을' in (pick_name(r['names']) or '')]
HV_TREE = STRtree(HVIL) if HVIL else None; nhv = 0
HV_NOUSE = ('공장', '창고', '동.식물', '동물', '식물', '위험물', '자동차')
def hanok_house(j, c, a, nm):
    """한옥 살림집: 국가 GIS 구조명이 '…목구조'인 2층 이하·700㎡ 미만 건물(공장·창고·축사 빼고). 1990년 이후 목조는 판교 등 현대 목조주택일 수 있어
    한옥마을 구역(land_use 이름 '한옥마을': 은평·익선동·송도…) 안일 때만. GIS 구조 정보가 없는 곳(인천)은 한옥마을 구역 안 낮은 집만"""
    if a >= 700 or (nm and MODERN.search(nm)): return False
    in_v = HV_TREE is not None and len(HV_TREE.query(c, predicate='within')) > 0
    if j < 0: return in_v
    if gis_fl[j] > 2 or any(u in str(gis_use[j]) for u in HV_NOUSE): return False
    if gis_wood[j]: return in_v or not (gis_yr[j] >= 1990)
    return in_v and not GIS_PATH.exists()
log('hanok villages', len(HVIL))
# 공원(land_use park) 안 높이·층수·용도를 모르는 작은 건물(400m² 미만)은 화장실·매점·관리소 같은 단층(4~5m) — 북악팔각정 공원 화장실이 빌라 3층으로 솟던 문제
APT_REC = []; napt_small = 0; SMALL_REC = []  # 단지 안 45m² 미만 단층 → 정문 옆이면 경비실  # 아파트 동(kind 1) 기록: (타일, blds 번호, 단지 번호, GIS 번호, Overture 이름) — 단지 정보가 모인 뒤 이름 칸에 동 번호·연대·브랜드를 쓴다
PARKP = [g for g, r in zip(lu_geoms, lu_rows) if r['class'] == 'park' and g is not None and g.geom_type in ('Polygon', 'MultiPolygon')]; park_tree = STRtree(PARKP); npark_low = 0
nb = 0; nlift = 0
# 길을 덮는 지붕(톨게이트·주유소 캐노피 등)은 원본에 벽 있는 건물로 들어와 도로를 막는 벽이 된다(남군포TG, 금천TG).
# class 'roof'(벽 없는 지붕)와, 지면 큰길(주·보조간선 이상)이 8m 넘게 지나가는 건물은 뺀다
_brl = [shapely.LineString(pts) for t in tiles.values() for cls, fl, nm, pts, z in t.roads if cls <= 4 and not (fl & 3) and len(pts) >= 2]
# 다리·고가 표시가 있어도 땅 높이(3m 안)로 달리는 구간은 같이 본다(군포 산본IC 연결로가 톨게이트 건물을 뚫고 지나가던 문제)
for t in tiles.values():
    for cls, fl, nm, pts, z in t.roads:
        if cls > 4 or not (fl & 1) or (fl & 2) or z is None or len(pts) < 2: continue
        P = np.asarray(pts, float); low = (np.asarray(z, float) - H(P[:, 0], P[:, 1])) < 3.0
        i = 0
        while i < len(P):
            if not low[i]: i += 1; continue
            j = i
            while j + 1 < len(P) and low[j + 1]: j += 1
            if j > i: _brl.append(shapely.LineString(P[i:j + 1]))
            i = j + 1
big_road_tree = STRtree(_brl); nroof = ncover = 0; ROOF_L = []; nhole = nstad = 0
STADIUM_NM = re.compile(r'(경기장|야구장|운동장|스타디움|위즈파크|랜더스필드|볼파크)$', re.I)  # 수원kt위즈파크: 이름이 '…야구장' 이 아니라 평평한 지붕 고리로 그려졌다
# 경기장 그라운드(구멍) 안의 이름·높이 없는 건물은 뺀다(항공사진: KT위즈파크 내야 302㎡·수원종합운동장 필드 904㎡ 상자 — 실제론 없음)
_sh = []; STAD_GROUNDS = []  # (건물 id, 고리 번호, 그라운드 면) → 아래 운동장 면 칠하기
for g, r in zip(geoms, rows):
    if g is None or g.geom_type != 'Polygon' or not len(g.interiors): continue
    nm_ = pick_name(r['names'])
    if r['class'] in ('stadium', 'grandstand') or (nm_ and STADIUM_NM.search(nm_)):
        for k_, q in enumerate(g.interiors):
            if shapely.Polygon(q).area >= 1500: _sh.append(shapely.Polygon(q)); STAD_GROUNDS.append((r['id'], k_, _sh[-1], nm_ or ''))
STAD_HOLE = STRtree(_sh) if _sh else None; nstadin = 0; del _sh
def in_stad_hole(pt): return STAD_HOLE is not None and len(STAD_HOLE.query(pt, predicate='within')) > 0
# 문화재(raw/osm_heritage.json, tools/fetch_osm_heritage.py): 궁궐·종묘·성문·사찰·왕릉 구역 안 낮은 건물과 문화재로 표시된 건물은
# 전통 건축(kind 9 — index.html 이 기단·붉은 벽·기와지붕으로 그림). 현대 건물(박물관·매표소 등, 3층 이상)은 제외
HERIT = []
# 궁궐 담장(궁장): 이 이름의 문화재 구역 테두리를 따라 담장(선 kind 3)을 세운다
PALACE_NAMES = {'경복궁', '창덕궁', '창경궁', '덕수궁', '운현궁', '종묘', '경희궁'}; PALACES = []; HERIT_BLD = []
_hp = ROOT / 'raw' / 'osm_heritage.json'
if _hp.exists():
    for e in json.load(open(_hp, encoding='utf-8'))['elements']:
        tg = e.get('tags') or {}
        rings = []
        if e['type'] == 'way' and e.get('geometry'): rings = [e['geometry']]
        elif e['type'] == 'relation': rings = [m['geometry'] for m in e.get('members', []) if m.get('geometry') and m.get('role') in ('outer', '')]
        lines = [shapely.LineString(proj_xy(np.array([[q['lon'], q['lat']] for q in rg]))) for rg in rings if len(rg) >= 2]  # relation 테두리 조각은 점 2개짜리도 있다(버리면 고리가 끊김)
        if not lines: continue
        pg = shapely.unary_union(list(shapely.ops.polygonize(shapely.unary_union(lines))))
        if pg.is_empty or pg.area < 20: continue
        HERIT.append(pg)
        if (tg.get('name') or '') in PALACE_NAMES: PALACES.append(pg)
herit_tree = STRtree(HERIT); nherit = 0
MODERN = re.compile(r'(박물관|미술관|기념관|전시관|센터|빌딩|타워|호텔|아파트|오피스|매표소|화장실|관리|사무소|주차|편의|카페|식당|학교|교회|성당)')
def herit_of(p, nm, r):
    if not HERIT or (nm and MODERN.search(nm)) or (r['num_floors'] or 0) >= 3 or (r['height'] or 0) > 32 or p.area > 6000: return False
    c = p.representative_point()
    return any(HERIT[j].contains(c) for j in herit_tree.query(c))
for i, (g, r) in enumerate(zip(geoms, rows)):
    if g is None or g.is_empty: continue
    polys = [g] if g.geom_type == 'Polygon' else (list(g.geoms) if g.geom_type == 'MultiPolygon' else [])
    nm = pick_name(r['names'])
    # 공중 건물(바닥 min_height 가 3m 넘음): 선로 위 역사(영등포역 6~24m)·건물 사이 다리·필로티 위 몸체. 예전엔 통째로 버려 영등포역이 빈 터였다.
    # 벽 없는 지붕(class roof)·높이가 바닥보다 3m 안 높은 것은 그대로 뺀다. 화면은 그 높이에 떠 있게 그리고 땅 충돌은 안 한다
    lift = float(r['min_height'] or 0)
    if r['is_underground'] or (nm and UNDER.search(nm)) or (lift > 3 and (r['class'] == 'roof' or not r['height'] or r['height'] < lift + 3)):
        nskip += 1; continue
    if lift <= 3: lift = 0.0
    elif i in ELEV_GIS: nskip += 1; continue  # 그 자리는 GIS 건물(아래 'GIS 에만 있는 건물')로
    rnd = h32(r['id']) / 2 ** 32
    if r['class'] == 'roof' and not any(herit_of(pp, nm, r) for pp in polys):  # 궁궐 행각(회랑)은 살린다
        nroof += 1; ROOF_L.extend((pp, r['height']) for pp in polys if 15 < pp.area < 900); continue  # 지하주차장 경사로 지붕 후보(아래에서 고른다)
    for p in polys:
        a = p.area
        if a < 12: continue
        cc = p.centroid
        if any(math.hypot(cc.x - lx, cc.y - ly) < lr for lx, ly, lr in LM_DEL): nlmskip += 1; continue
        if HB_TREE is not None and len(HB_TREE.query(cc, predicate='within')): nlmskip += 1; continue  # 한강버스 선착장 자리
        if not nm and not (r['height'] or r['num_floors']) and a < 5000 and in_stad_hole(cc): nstadin += 1; continue  # 경기장 그라운드 안
        if a > 2000 and any(math.hypot(cc.x - lx, cc.y - ly) < 12 for lx, ly in LM_SKIP):
            nlmskip += 1
            if any(math.hypot(cc.x - lx, cc.y - ly) < 12 for lx, ly in LM_FILL): LM_FILL_POLYS.append(p)
            continue
        ri = big_road_tree.query(p, predicate='intersects') if not lift else []  # 공중 건물 밑은 길·선로가 지나간다
        if len(ri) and sum(_brl[j].intersection(p).length for j in ri) > 8: ncover += 1; continue
        ext = np.asarray(p.exterior.coords)[:-1, :2]
        if len(ext) < 3: continue
        if len(ext) > 2000: continue
        kind = CLS_KIND.get(r['class'] or '', 0) or KIND_OF.get(r['subtype'] or '', 7)
        if r['class'] == 'hangar': HANGARS.append(p)
        unknown = not r['class'] and not r['subtype']  # 서울 건물의 상당수는 용도 정보가 없다(빌라촌 대부분)
        numeric = bool(nm and NUMNAME.match(nm.strip()))
        h = r['height']
        fl = r['num_floors']
        measured = bool((h and 0 < h <= 600) or (fl and 0 < fl < 130))
        c0 = p.centroid
        cell = h32(f'{int(c0.x // 150)}_{int(c0.y // 150)}') / 2 ** 32  # neighbourhood-consistent variation
        jit = 1 if rnd < 0.15 else (-1 if rnd > 0.88 else 0)
        is_tower = (in_apt[i] and a > 220) or (numeric and a > 250) or (kind == 1 and a > 450)
        if is_tower: kind = 1
        elif kind == 1: kind = 2  # small "apartments" are 빌라
        gj = gis_of[i] if not lift else -1  # 공중 건물은 Overture 높이(지붕)·바닥 그대로(GIS 층수는 땅에서 센 값)
        if gj >= 0 and gj in LM_GIS: gj = -1  # 직접 만든 랜드마크의 GIS(63빌딩 저층부 4,887㎡)는 옆 부속동이 탑 높이 249m 를 받지 않게 버린다
        if gj >= 0 and gis_fl[gj] > 0:  # 국가 건물 정보의 실제 층수·용도가 있으면 그걸 쓴다
            fl = int(gis_fl[gj]); h = gis_height(gis_use[gj], fl, gis_h[gj]); measured = True; gis_n += 1
            k2 = gis_kind(gis_use[gj], fl)
            if k2: kind = k2
        elif i in GIS_MULTI and GIS_MULTI[i] > ((h if h and 0 < h <= 600 else 0) or ((fl or 0) * 3.0 + 1.5)):
            h = GIS_MULTI[i]; fl = max(1, round(h / 3.8)); measured = True
        if (h is None or h <= 0 or h > 600) and not fl and HAN_W.intersects(p) and HAN_W.intersection(p).area > 0.5 * a:
            h = 7.0; fl = 2  # 한강 위 수상 건물(서래나루·수상 식당 등) 높이 모름 → 2층. 상업 기본값으로 12층이 강 위에 섰다
        if h is None or h <= 0 or h > 600:
            if fl and 0 < fl < 130:
                h = fl * 3.0 + 1.5
            elif kind == 1:
                base = h32(f'apt{apt_id[i]}') / 2 ** 32 if apt_id[i] >= 0 else cell
                h = (13 + int(base * 12) + (jit if rnd < 0.3 or rnd > 0.88 else 0)) * 2.9 + 2
            elif kind == 2:
                f0 = 2 if a < 110 else 3 if a < 200 else 4 if a < 320 else 5
                h = (f0 + (jit if rnd < 0.15 else 0)) * 3.0 + 0.5
            elif kind == 3:
                f0 = 3 if a < 250 else 5 if a < 700 else 8 if a < 1800 else 12
                h = (f0 + int(cell * 3) + jit) * 3.6
            elif kind == 4:
                h = 4 * 3.6
            elif kind == 6:
                h = 7 + cell * 3
            elif kind == 7 and unknown and a >= 35:
                # 용도 모름: 면적으로 다세대·상가 추정(예전엔 전부 3.5m 창고로 그려 빌라촌이 담벼락처럼 보였다)
                if a < 90: f0 = 2
                elif a < 600: f0 = 3 + (a >= 150) + int(cell * 2) + (jit if rnd < 0.15 else 0)
                else: f0 = 4 + int(cell * 3) + jit
                kind = 3 if a >= 600 or (shop_of[i] and a >= 250) else 2
                h = f0 * 3.0 + 0.5
            elif kind == 7:
                h = 3.5
            else:
                f0 = 2 if a < 150 else 3 if a < 300 else 4 if a < 800 else 6
                h = (f0 + jit) * 3.3
        c = p.centroid; hv_house = False
        _ha = next((q for q in HANOK_AT if math.hypot(c.x - q[0], c.y - q[1]) < 12), None)
        if _ha:  # 좌표로 지정한 전통 건축(데이터 높이·용도가 틀린 곳)
            kind = 9; h = _ha[2]; nm = nm or _ha[3]; nherit += 1; HERIT_BLD.append(p); measured = True
        elif herit_of(p, nm, r):
            # 전통 건축 높이(용마루까지): 실측이 있으면 쓰고, 없으면 면적으로(전각 18 · 큰 건물 13 · 9 · 작은 건물 6.5m), 문은 12m 이상
            kind = 9; nherit += 1; HERIT_BLD.append(p)
            if not (r['height'] and 0 < r['height'] <= 32): h = 18.0 if a >= 800 else 13.0 if a >= 300 else 9.0 if a >= 120 else 6.5
            if nm and nm.endswith('문') and a >= 150: h = max(h, 12.0)
            if r['class'] == 'roof' and not r['height']: h = 6.0
        elif kind not in (1, 8) and h <= 10 and hanok_house(gj, c, a, nm):
            kind = 9; h = 6.0 if a < 150 else 7.0; hv_house = True; nhv += 1  # 한옥 살림집(목구조): 낮은 기단·흰 벽·기와(화면 이름 'H')
        # 남산 정상 광장 건물은 낮다(타워는 index.html 이 따로 그림). Overture 높이만 있는 건물도(송신소 건물에 안테나 높이 60m 가 붙어 유리 빌딩처럼 솟았다 — 항공사진은 2층 건물)
        if not (gj >= 0 and gis_fl[gj] > 0) and math.hypot(c.x - NSEOUL[0], c.y - NSEOUL[1]) < 120: h = min(h, 9.0)
        if not measured and kind != 9 and len(theme_tree.query(c, predicate='within')): h = 6.0 + rnd * 5; kind = 7  # 놀이공원 안 놀이시설
        elif not measured and unknown and kind != 9 and a < 400 and len(park_tree.query(c, predicate='within')): h = 4.0 + rnd; npark_low += 1
        # 아파트 단지 안 정보 없는 작은 건물(220m² 미만): 경비실·분리수거장·전기실(60m² 미만, 단층 3m)·관리사무소·노인정·어린이집(1~2층).
        # 예전엔 빌라 추정(2~4층)이라 단지 안에 작은 주택이 솟아 있었다
        elif not measured and unknown and kind != 9 and in_apt[i] and a < 220:
            h = 3.0 if a < 60 else 4.2 if a < 120 else 7.4; kind = 7 if a < 60 else 5; napt_small += 1
        if h > 120 and kind not in (1, 9): kind = 8
        fk_at, fh_at = fac_at(c.x, c.y)  # 표 기반 외벽(위치로 찾음)
        if fh_at: h = fh_at
        tk = tkey(c.x, c.y)
        lab = ''
        if nm and (numeric and kind == 1 or (not numeric and (a > 900 or (kind == 9 and not hv_house and a > 60)))):  # 문화재는 작아도 이름(근정전·경회루)
            lab = nm.strip()
        if hv_house: lab = 'H'  # 살림집 한옥은 이름표 없이(익선동 카페 이름이 다 뜨지 않게)
        # 표 기반 외벽(web/facades.json): 건물 이름 칸만 'F|key|이름'(이름표·검색은 그대로 lab). 아파트·문화재는 제외
        fk_ = fk_at if fk_at and kind not in (1, 9) else None
        if not fk_ and nm and kind not in (1, 9):
            fk_ = next((f['key'] for f in FAC_STYLES if any(m in nm.replace(' ', '') for m in f.get('match_building', []))), None)
        if fk_: nfac_at[fk_] += 1
        tiles[tk].blds.append((h, kind | (int(shop_of[i]) << 4) | (0 if measured else 0x80), f'F|{fk_}|{(nm or "").strip()}' if fk_ else lab, ext))
        if lift: tiles[tk].lift[len(tiles[tk].blds) - 1] = lift; nlift += 1
        if kind == 1: APT_REC.append((tk, len(tiles[tk].blds) - 1, int(apt_id[i]), int(gj), nm))
        elif in_apt[i] and not lab and ((a < 45 and h <= 4.5) or (nm and '경비' in nm and a < 150)): SMALL_REC.append((tk, len(tiles[tk].blds) - 1, c.x, c.y, bool(nm and '경비' in nm)))
        # 안뜰(구멍): 60m² 넘는 안쪽 고리는 바로 뒤 이름 '' 레코드로(화면이 앞 건물의 구멍으로 붙인다). 예전엔 바깥 고리만 써서
        # 잠실야구장·상암월드컵경기장 그라운드가 지붕으로 덮였다. 경기장(class stadium·grandstand, 이름 …경기장·야구장)이고 구멍이 바닥의 15% 넘으면
        # 이름 'S' → 화면이 바깥 꼭대기에서 그라운드 쪽으로 내려가는 관중석 그릇
        hl_ = [q for q in p.interiors if shapely.Polygon(q).area >= 60 and len(q.coords) <= 1500]
        if hl_:
            if (r['class'] in ('stadium', 'grandstand') or (nm and STADIUM_NM.search(nm))) and sum(shapely.Polygon(q).area for q in hl_) > 0.15 * shapely.Polygon(p.exterior).area:
                hh_, kb_, lb_, ex_ = tiles[tk].blds[-1]; tiles[tk].blds[-1] = (hh_, kb_, 'S', ex_); nstad += 1
            for q in hl_: tiles[tk].blds.append((h, 0, '', np.asarray(q.coords)[:-1, :2])); nhole += 1
        if apt_id[i] >= 0: apt_blds[int(apt_id[i])].append(p); apt_tw[int(apt_id[i])] += kind == 1
        nb += 1
        if lab == 'H': pass  # 한옥마을 살림집 표시(글씨 아님)
        elif lab and not numeric:
            tiles[tk].pts.append((10, lab, c.x, c.y, min(65535, int(h * 10))))
            if a > 2500 or kind == 9: search.append([lab, 'bldg', round(c.x), round(c.y)])
        elif lab:
            tiles[tk].pts.append((11, lab, c.x, c.y, min(65535, int(h * 10))))
# GIS 에만 있는 건물(Overture 에 빠진 빌라·상가): 층수가 있고 30㎡ 넘고 Overture 건물과 겹치지 않는 것만 더한다
ngis_add = ngis_road = 0
if GIS_PATH.exists():
    # 모든 차도·골목(cls≤10, 지면)과 3m 넘게 겹치는 건물은 넣지 않는다(단지 진입로·골목 위에 얹히던 문제)
    _arl = [shapely.LineString(pts) for t in tiles.values() for cls, fl, nm, pts, z in t.roads if cls <= 10 and not (fl & 3) and len(pts) >= 2]
    _art = STRtree(_arl)
    for _lp in LM_FILL_POLYS: gis_touched[STRtree(gis_g).query(_lp, predicate='intersects')] = False  # 뺀 랜드마크 덩어리 자리는 GIS 건물로
    _LM_OWN = [shapely.Point(lx, ly) for lx, ly in LM_SKIP if (lx, ly) not in LM_FILL]; nlm_gis = 0
    _cand = np.where(~gis_touched & (gis_fl > 0) & (shapely.area(gis_g) >= 30))[0]
    _gs = shapely.simplify(gis_g[_cand], 0.4, preserve_topology=True)
    _ct = shapely.centroid(_gs)
    _hi = herit_tree.query(_ct, predicate='within')[0] if HERIT else np.array([], int)
    _skip = np.zeros(len(_cand), bool); _skip[_hi] = True
    _ap = apt_tree.query(_ct, predicate='within'); _apt = np.full(len(_cand), -1); _apt[_ap[0]] = _ap[1]
    _skip[_ap[0]] = True  # 아파트 단지 안은 Overture 동 발자국만(철거된 옛 건물이 새 단지 안에 남는 것 방지)
    for k, (j, p) in enumerate(zip(_cand, _gs)):
        if _skip[k] or p is None or p.geom_type != 'Polygon': continue
        if any(math.hypot(_ct[k].x - lx, _ct[k].y - ly) < 15 for lx, ly in LM_GIS_SKIP): continue
        if any(p.distance(_lmpt) < 5 for _lmpt in _LM_OWN): nlm_gis += 1; continue  # index.html 이 직접 만드는 랜드마크 자리(63빌딩: GIS 발자국 중심이 37m 비켜 249m 상자가 하나 더 섰다)
        if HB_TREE is not None and len(HB_TREE.query(_ct[k], predicate='within')): continue
        if in_stad_hole(_ct[k]): continue
        ri = _art.query(p, predicate='intersects')
        if len(ri) and sum(_arl[q].intersection(p).length for q in ri) > 3: ngis_road += 1; continue
        ext = np.asarray(p.exterior.coords)[:-1, :2]
        if len(ext) < 3 or len(ext) > 2000: continue
        fl = int(gis_fl[j]); kind = gis_kind(gis_use[j], fl) or (2 if fl <= 5 else 3); h = gis_height(gis_use[j], fl, gis_h[j])
        fk_at, fh_at = fac_at(_ct[k].x, _ct[k].y)  # 표 기반 외벽(위치로 찾음), 높이 보정
        if fh_at: h = fh_at
        if h > 120 and kind != 1: kind = 8
        c = p.centroid
        if fk_at and kind != 1: nfac_at[fk_at] += 1
        hv_ = kind != 1 and hanok_house(int(j), c, p.area, None)  # 한옥 살림집(목구조)
        if hv_: kind = 9; h = 6.0 if p.area < 150 else 7.0; nhv += 1
        tiles[tkey(c.x, c.y)].blds.append((h, kind, 'H' if hv_ else f'F|{fk_at}|' if fk_at and kind != 1 else '', ext)); ngis_add += 1; nb += 1
        if kind == 1: APT_REC.append((tkey(c.x, c.y), len(tiles[tkey(c.x, c.y)].blds) - 1, int(_apt[k]), int(j), None))
        if _apt[k] >= 0: apt_blds[int(_apt[k])].append(p); apt_tw[int(_apt[k])] += kind == 1
    del _cand, _gs, _ct, _arl, _art
log('gis floors used', gis_n, 'gis-only added', ngis_add, 'skipped on roads', ngis_road, 'landmark spots', nlm_gis if GIS_PATH.exists() else 0)
log('facade styles (at/match_building)', dict(nfac_at))
# 궁장: 구역 테두리 0.8m 안쪽, 차 길(보도 포함 폭)·전통 건물(문루·행각) 자리는 비운다. 선 kind 3, wdm = 높이×10
if PALACES:
    _hbt = STRtree(HERIT_BLD) if HERIT_BLD else None; nwall = 0
    _RW0 = {1: 11, 2: 11, 3: 12, 4: 9, 5: 7, 6: 5, 7: 4.5, 8: 4, 9: 3.6}
    road_l0, road_w0 = [], []
    for t in tiles.values():
        for cls, fl, nm, pts, z in t.roads:
            if cls in _RW0 and not (fl & 3) and len(pts) >= 2: road_l0.append(shapely.LineString(pts)); road_w0.append(_RW0[cls] / 2 + 1.5)
    road_tree0 = STRtree(road_l0) if road_l0 else None
    for pg in PALACES:
        ring = pg.buffer(-0.8).boundary
        if ring.is_empty: continue
        cut = []
        ri = road_tree0.query(ring.buffer(10)) if road_tree0 is not None else []
        if len(ri): cut.append(shapely.union_all([road_l0[j].buffer(road_w0[j]) for j in ri]))
        if _hbt is not None:
            bi = _hbt.query(ring, predicate='intersects')
            if len(bi): cut.append(shapely.union_all([HERIT_BLD[j].buffer(0.4) for j in bi]))
        wall = ring.difference(shapely.union_all(cut)) if cut else ring
        for ln in getattr(wall, 'geoms', [wall]):
            if ln.geom_type != 'LineString' or ln.length < 3: continue
            pts = np.asarray(shapely.segmentize(ln, 40).coords)[:, :2]; tk = [tkey(x, y) for x, y in pts]; st = 0
            for i in range(1, len(pts)):
                if tk[i] != tk[st] or i == len(pts) - 1: tiles[tk[st]].lines.append((3, 45, pts[st:i + 1])); st = i
            nwall += ln.length
    log('palace walls m', round(nwall), 'palaces', len(PALACES))
log('building courtyards (holes)', nhole, 'stadium bowls', nstad, 'removed inside grounds', nstadin, 'hanok village houses', nhv)
log('building polys', nb, 'skipped underground/elevated', nskip, 'lifted', nlift, 'elevated→GIS', len(ELEV_GIS), 'roof', nroof, 'over big roads', ncover, 'heritage areas', len(HERIT), 'traditional', nherit, 'landmark replaced', nlmskip, 'park low', npark_low, 'apt small facilities', napt_small)
del geoms, rows, cent

# ---------------------------------------------------------------- areas
AREA_ORDER = {}
def add_area(g, kind):
    if g is None or g.is_empty: return
    if g.geom_type not in ('Polygon', 'MultiPolygon'): return
    g = shapely.simplify(g, 0.8, preserve_topology=True)
    minx, miny, maxx, maxy = g.bounds
    for tx in range(int(math.floor(minx / TS)), int(math.floor(maxx / TS)) + 1):
        for ty in range(int(math.floor(miny / TS)), int(math.floor(maxy / TS)) + 1):
            if tx * TS < XMIN or tx * TS >= XMAX or ty * TS < YMIN or ty * TS >= YMAX: continue
            c = shapely.clip_by_rect(g, tx * TS - 2, ty * TS - 2, (tx + 1) * TS + 2, (ty + 1) * TS + 2)
            if c.is_empty: continue
            ps = [c] if c.geom_type == 'Polygon' else [x for x in getattr(c, 'geoms', []) if x.geom_type == 'Polygon']
            for p in ps:
                if p.area < 4: continue
                rings = [np.asarray(p.exterior.coords)[:-1, :2]] + [np.asarray(h.coords)[:-1, :2] for h in p.interiors]
                rings = [rr for rr in rings if len(rr) >= 3]
                if rings: tiles[(tx, ty)].areas.append((kind, rings))

# kinds: 1 water 2 forest 3 grass 4 park 5 residential 6 commercial 7 industrial 8 pitch 9 farmland 10 cemetery
# 11 education 12 medical 13 military 14 golf 15 plaza 16 railway 17 bare 18 sand 19 construction 20 scrub 21 단지 녹지 22 주차장
g_lc, r_lc = load('land_cover', ['geometry', 'subtype'])
LC = {'forest': 2, 'shrub': 20, 'grass': 3, 'crop': 9, 'barren': 17, 'wetland': 3}
nlc_low = 0
for g, r in zip(g_lc, r_lc):
    k = LC.get(r['subtype'])
    if k and g is not None and g.area >= LC_MAX_AREA: nlc_low += 1; continue
    if k: add_area(g, k)
log('land_cover low-zoom polygons skipped', nlc_low)
log('land_cover done')
g_l, r_l = load('land', ['geometry', 'subtype', 'class', 'names'])
LAND = {'forest': 2, 'grass': 3, 'rock': 17, 'sand': 18, 'shrub': 20, 'wetland': 3}
tree_pts = []; FOREST_L = []
for g, r in zip(g_l, r_l):
    if r['subtype'] in LAND and g.geom_type in ('Polygon', 'MultiPolygon'):
        add_area(g, LAND[r['subtype']])
        if r['subtype'] == 'forest': FOREST_L.append(g)
    elif r['subtype'] == 'physical' and r['class'] == 'peak' and r['names'] and g.geom_type == 'Point':
        nm = pick_name(r['names'])
        el = float(H(g.x, g.y))
        tiles[tkey(g.x, g.y)].pts.append((8, nm, g.x, g.y, int(el * 10)))
        search.append([nm, 'peak', round(g.x), round(g.y)])
    elif r['subtype'] == 'tree' and r['class'] == 'tree' and g.geom_type == 'Point':
        tiles[tkey(g.x, g.y)].pts.append((12, '', g.x, g.y, 0)); TREE_XY.append((g.x, g.y))
log('land done')
LU = {('park', 'park'): 4, 'grass': 3, 'garden': 4, 'pitch': 8, 'playground': 8, 'track': 8, 'recreation_ground': 4,
      'farmland': 9, 'meadow': 3, 'orchard': 9, 'allotments': 9, 'cemetery': 10, 'residential': 5, 'commercial': 6,
      'retail': 6, 'industrial': 7, 'school': 11, 'kindergarten': 11, 'university': 11, 'college': 11, 'hospital': 12,
      'military': 13, 'golf_course': 14, 'fairway': 14, 'pedestrian': 15, 'plaza': 15, 'railway': 16, 'construction': 19,
      'brownfield': 19, 'flowerbed': 3, 'village_green': 3, 'nature_reserve': 2, 'forest': 2, 'wood': 2}
def dedupe_add(lst, kind, nm, x, y, rad):
    for e in lst:
        if e[0] == nm and (e[1] - x) ** 2 + (e[2] - y) ** 2 < rad * rad: return False
    lst.append((nm, x, y)); return True
seen = collections.defaultdict(list)
# 군부대(military) 면은 숲(land forest) 과 겹친 곳을 빼고 칠한다 — 북악산 포대처럼 산속 부대는 항공사진상 거의 숲인데 회색 맨땅 면이 숲을 덮었다
forest_tree = STRtree(FOREST_L); nmil_forest = 0; PLAYG = []
# 운동장·코트(pitch/track): 면 kind 40 + 종목×4 + 표면. 종목 0 기타·다목적 1 축구 2 육상 트랙 3 테니스 4 농구·배구·배드민턴·족구 5 야구 6 경마 주로
# 표면 0 흙 1 초록 2 빨강 3 포장 — raw/pitch_surface.json(tools/pitch_surface.py, 항공사진 평균 색·OSM 태그)이 없으면 종목 기본값. 화면은 실제 모양·방향대로 종목별 선을 그린다
_PS = ROOT / 'raw' / 'pitch_surface.json'; PITCH_SURF = json.loads(_PS.read_text(encoding='utf-8')) if _PS.exists() else {}
SPORT_IDX = {'soccer': 1, 'futsal': 1, 'football': 1, 'american_football': 1, 'rugby': 1, 'running': 2, 'athletics': 2, 'tennis': 3,
             'basketball': 4, 'volleyball': 4, 'badminton': 4, '족구': 4, 'handball': 4, 'baseball': 5, 'softball': 5, 'horse_racing': 6}
DEF_SURF = {0: 0, 1: 0, 2: 2, 3: 1, 4: 3, 5: 0, 6: 0}
npitch = collections.Counter(); _PITCH_G = []
for g, r in zip(lu_geoms, lu_rows):
    k = LU.get((r['subtype'], r['class'])) or LU.get(r['class'])
    if r['class'] == 'playground' and g is not None and g.geom_type in ('Polygon', 'MultiPolygon'): PLAYG.append(g); k = None  # 단지 준공연도를 안 뒤 바닥(고무·모래)으로
    if r['class'] in ('pitch', 'track'):
        spt = dict(r['source_tags'] or []).get('sport')
        sp = 6 if spt == 'horse_racing' else 2 if r['class'] == 'track' else SPORT_IDX.get(spt, 0)
        sf = 0 if sp == 6 else (PITCH_SURF.get(r['id']) or [DEF_SURF[sp]])[0]; k = 40 + sp * 4 + sf; npitch[(sp, sf)] += 1
        # 경마 주로(6, 모래): 데이터 모양 그대로. 구멍 없이 통째로 그린 안쪽 주로(렛츠런파크 안쪽 타원)는 바깥 14m 띠만 — 안쪽 공원 잔디를 덮지 않게
        if sp == 6 and g is not None and g.geom_type == 'Polygon' and not g.interiors and g.area > 50000:
            add_area(g.buffer(-14), 4); g = g.difference(g.buffer(-14))  # 안쪽(데이터에 면 없음)은 실제처럼 공원 — 회색 맨땅으로 남지 않게
    if k == 13 and g is not None and g.geom_type in ('Polygon', 'MultiPolygon'):
        fi = forest_tree.query(g, predicate='intersects')
        if len(fi):
            g0 = g.area; g = shapely.make_valid(g).difference(shapely.union_all([FOREST_L[j] for j in fi]).buffer(0))
            if g.geom_type == 'GeometryCollection': g = shapely.union_all([q for q in shapely.get_parts(g) if q.geom_type in ('Polygon', 'MultiPolygon')])
            nmil_forest += g0 - g.area
    if k: add_area(g, k)
    if r['class'] in ('pitch', 'track') and g is not None: _PITCH_G.append(g)
    nm = pick_name(r['names'])
    if not nm or g is None or g.geom_type not in ('Polygon', 'MultiPolygon'): continue
    rp = g.point_on_surface(); a = g.area
    imp = min(65535, int(math.sqrt(a)))
    pk = None
    if r['class'] == 'residential' and a > 1500: pk = 3
    elif r['class'] in ('school', 'kindergarten'): pk = 4
    elif r['class'] in ('university', 'college'): pk = 5
    elif r['class'] == 'park' and a > 3000: pk = 6
    elif r['class'] == 'hospital': pk = 7
    if pk and dedupe_add(seen[pk], pk, nm, rp.x, rp.y, 150):
        tiles[tkey(rp.x, rp.y)].pts.append((pk, nm, rp.x, rp.y, imp))
        search.append([nm, {3: 'apt', 4: 'school', 5: 'univ', 6: 'park', 7: 'hospital'}[pk], round(rp.x), round(rp.y)])
# 경기장 그라운드(건물 안쪽 고리): land_use 운동장 면이 절반 넘게 덮지 않으면 항공사진 판별 표면(pitch_surface.json 'S:id:k')으로 칠한다
# (수원kt위즈파크는 운동장 면 데이터가 없어 그라운드가 경기장 부지 맨땅색이었다). 아주 흰 것(돔 지붕)·포장은 칠하지 않음
_ptt = STRtree(_PITCH_G) if _PITCH_G else None; nground = 0
# 종목 7(면 68~71) = 경기장 그라운드: 표면만 칠하고 규격선은 안 그린다(부채꼴에 직사각형 테두리를 그리면 관중석 밖으로 흰 선이 삐져나왔다)
from shapely import affinity as _aff
BB_NM = re.compile(r'(야구장|위즈파크|랜더스필드|볼파크|베이스볼|라이온즈파크|챔피언스필드)', re.I)
def home_plate(hp):
    # 야구장 그라운드(부채꼴)의 대칭축: 무게중심을 지나는 축 0~179°(1° 간격) 중 접어서 겹침(IoU)이 가장 큰 것.
    # 축 양 끝 20% 지점 폭이 좁은 쪽이 홈(내야), 그 끝에서 18m(백스톱, 짧으면 13%) 안쪽이 홈플레이트. 잠실·KT위즈파크 항공사진과 5m·7° 안
    c = hp.centroid; best = (-1.0, 0.0)
    for d in range(180):
        th = math.radians(d); c2, s2 = math.cos(2 * th), math.sin(2 * th)
        q = _aff.affine_transform(hp, [c2, s2, s2, -c2, c.x - c2 * c.x - s2 * c.y, c.y - s2 * c.x + c2 * c.y])
        iou = hp.intersection(q).area / max(1e-9, hp.union(q).area)
        if iou > best[0]: best = (iou, th)
    ux, uy = math.cos(best[1]), math.sin(best[1])
    P = np.asarray(hp.exterior.coords)[:, :2]; sv = P @ [ux, uy]; s0, s1 = sv.min(), sv.max(); L = s1 - s0
    def width(v_):
        px_, py_ = ux * v_, uy * v_
        return hp.intersection(shapely.LineString([(px_ - uy * 1e3, py_ + ux * 1e3), (px_ + uy * 1e3, py_ - ux * 1e3)])).length
    off = min(18.0, 0.13 * L); cs = c.x * ux + c.y * uy
    if width(s0 + 0.2 * L) < width(s1 - 0.2 * L): hs = s0 + off; dx, dy = ux, uy
    else: hs = s1 - off; dx, dy = -ux, -uy
    return c.x + ux * (hs - cs), c.y + uy * (hs - cs), math.degrees(math.atan2(dy, dx)) % 360, best[0]
nbb = []
for bid, k_, hp, snm in STAD_GROUNDS:
    v = PITCH_SURF.get(f'S:{bid}:{k_}')
    if v and v[0] in (0, 1, 2):
        try: cov = sum(shapely.make_valid(_PITCH_G[j]).intersection(hp).area for j in _ptt.query(hp, predicate='intersects')) if _ptt is not None else 0
        except Exception: cov = 0
        if cov < 0.5 * hp.area: add_area(hp, 68 + v[0]); nground += 1
    # 야구장: 홈플레이트 점 26(값 = 2루 쪽 방향°×100)을 그라운드가 걸친 타일마다 — 화면 drawGround 가 흙 내야·잔디 내야·마운드·파울선을 그라운드 안에만 그린다
    if BB_NM.search(snm) and v and v[0] == 1 and 6000 < hp.area < 20000:
        hx, hy, hd, iou = home_plate(hp)
        if iou < 0.9: continue
        x0_, y0_, x1_, y1_ = hp.bounds
        for tx_ in range(int(x0_ // TS), int(x1_ // TS) + 1):
            for ty_ in range(int(y0_ // TS), int(y1_ // TS) + 1): tiles[(tx_, ty_)].pts.append((26, '', hx, hy, int(hd * 100)))
        nbb.append((snm, round(hx), round(hy), round(hd)))
log('land_use done; pitches by (sport, surface)', dict(npitch), 'military area left to forest m2', int(nmil_forest), 'stadium grounds painted', nground, 'baseball diamonds', nbb)

# ---------------------------------------------------------------- 단지 녹지(21)·주차장(22)
# 아파트 단지 경계에서 건물 둘레(통로)·단지 안 도로·주차장을 뺀 나머지를 잔디로 칠한다. index.html 이 여기에 나무를 촘촘히 심는다.
# 주차장은 Overture infrastructure 의 parking 면(단지 밖 포함)을 회색으로.
_gi, _ri = load('infra', ['geometry', 'class', 'source_tags'])
# 주차장 면: OSM parking=underground·multi-storey·rooftop 은 땅 위 주차장이 아니다(지하주차장 범위가 단지 잔디 위에 회색 판으로 칠해졌다)
park_lots = [g for g, r in zip(_gi, _ri) if r['class'] == 'parking' and g is not None and g.geom_type in ('Polygon', 'MultiPolygon') and g.area > 60
             and dict(r['source_tags'] or []).get('parking') not in ('underground', 'multi-storey', 'rooftop')]
PARK_ENT = [(g, dict(r['source_tags'] or [])) for g, r in zip(_gi, _ri) if r['class'] == 'parking_entrance' and g is not None and g.geom_type == 'Point']
OSM_GATE = [g for g, r in zip(_gi, _ri) if r['class'] in ('gate', 'lift_gate') and g is not None and g.geom_type == 'Point']  # OSM 문·차단기 점(정문 위치 보정)
del _gi, _ri
lot_tree = STRtree(park_lots)  # 칠하기는 단지 지상주차 대수를 안 뒤(지상 0대 단지 안 면은 지하 범위로 보고 뺀다)
RWB = {1: 11, 2: 11, 3: 12, 4: 9, 5: 7, 6: 5, 7: 4.5, 8: 4, 9: 3.6, 10: 5, 11: 2.4, 12: 1.7, 13: 2.6, 14: 2.2, 15: 3}
rl, rw, rcar = [], [], []
for t in tiles.values():
    for cls, fl, nm, pts, z in t.roads:
        if cls in RWB and len(pts) >= 2:
            rl.append(shapely.LineString(pts)); rw.append(RWB[cls] / 2 + (2.5 if cls <= 10 else 0.8))  # 차로 옆 보도·연석
            rcar.append(5 <= cls <= 9 and not (fl & 3))  # 지상주차 칸을 댈 수 있는 땅 위 차 길(보행로·지하 진입로·고가 제외)
rl = np.asarray(rl, dtype=object); rw = np.asarray(rw); rcar = np.asarray(rcar, bool); road_tree = STRtree(rl)
# K-apt 지상·지하 주차대수(raw/kapt ← tools/fetch_kapt.py)로 단지마다 지상주차 비율. 단지 지번 → GIS 필지 건물 무게중심 → 그 점을 품은 단지 경계
APT_GROUND = {}  # 단지 경계 번호 → (지상 비율, 지상 주차대수)
APT_KNAME = {}  # 단지 경계 번호 → K-apt 단지 이름(외벽 단지명 도색)
_nrm = lambda s_: re.sub(r'\(.*?\)|아파트|\s', '', s_ or '')
APT_BY_NORM = collections.defaultdict(list); nkname = 0
for _i, _n in enumerate(apt_names): APT_BY_NORM[_nrm(_n)].append(_i)
APT_YEAR = {}  # 단지 경계 번호 → K-apt 사용승인 연도(정문 모양에 씀)
_kd = ROOT / 'raw' / 'kapt'
if (_kd / 'list.json').exists() and GIS_PATH.exists():
    _P = pq.read_table(GIS_PATH, columns=['pnu', 'ldong'])
    _cc = shapely.get_coordinates(shapely.centroid(gis_g))
    jbxy = {}
    for (pnu, ld), (x, y) in zip(zip(_P['pnu'].to_pylist(), _P['ldong'].to_pylist()), _cc):
        if pnu and len(pnu) == 19 and pnu[10] == '1':
            bon, bu = int(pnu[11:15]), int(pnu[15:19]); jbxy.setdefault((pnu[:5], ld, f'{bon}' if bu == 0 else f'{bon}-{bu}'), []).append((x, y))
    del _P, _cc
    for sgg, items in json.loads((_kd / 'list.json').read_text(encoding='utf-8')).items():
        for it in items:
            fn = _kd / f"{it['kaptCode']}.json"
            if not fn.exists(): continue
            try: d = json.loads(fn.read_text(encoding='utf-8'))
            except ValueError: continue  # fetch_kapt 가 쓰는 중인 파일
            B_, D_ = d.get('bass') or {}, d.get('dtl') or {}
            pg, pu = int(float(D_.get('kaptdPcnt') or 0)), int(float(D_.get('kaptdPcntu') or 0))
            umd = (it.get('as3') or '').strip()
            m = re.search(re.escape(umd) + r'\s+(\d+(?:-\d+)?)', B_.get('kaptAddr') or '') if umd else None
            xy = jbxy.get(((B_.get('bjdCode') or sgg)[:5], umd, m.group(1))) if m else None
            if not xy:  # 재건축 뒤 지번이 GIS 필지에 아직 없으면(고덕 아르테온 상일동 519) 이름이 같은 단지 경계 하나에
                cand_ = APT_BY_NORM.get(_nrm(B_.get('kaptName')), [])
                if len(cand_) != 1: continue
                xy = [tuple(apt_polys[cand_[0]].representative_point().coords[0])]; nkname += 1
            # 필지 안 건물 무게중심 전부로 단지 경계를 고른다(첫 건물이 단지 밖 상가면 못 붙던 문제 — 은마). 가장 많이 든 경계 하나
            _q = apt_tree.query(shapely.points(xy[:80]), predicate='within')[1]
            hit = [collections.Counter(_q.tolist()).most_common(1)[0][0]] if len(_q) else []
            ud = str(B_.get('kaptUsedate') or '')[:4]
            for ai in hit:
                if B_.get('kaptName'): APT_KNAME[int(ai)] = B_['kaptName']
                if ud.isdigit(): APT_YEAR[int(ai)] = int(ud)
                if pg + pu > 0: APT_GROUND[int(ai)] = (pg / (pg + pu), pg, pg + pu, int(float(B_.get('kaptdaCnt') or B_.get('hoCnt') or 0)))
    del jbxy
    log('kapt linked by name (no GIS lot)', nkname)
    log('kapt parking linked to complexes', len(APT_GROUND), 'mostly ground', sum(1 for v in APT_GROUND.values() if v[0] >= 0.5))
lot_ok = np.ones(len(park_lots), bool)
for k_, g_ in enumerate(park_lots):
    _h = apt_tree.query(g_.representative_point(), predicate='within')
    if len(_h) and APT_GROUND.get(int(_h[0]), (1, 1))[1] == 0: lot_ok[k_] = False
for k_ in np.where(lot_ok)[0]: add_area(park_lots[k_], 22)
log('parking lots painted', int(lot_ok.sum()), 'skipped in all-underground complexes', int((~lot_ok).sum()))
ngreen, agreen, nlot, nrow = 0, 0.0, 0, 0; PARK_ROWS = []
for ai, cpoly in enumerate(apt_polys):
    inner = cpoly.buffer(-2.5)
    if inner.is_empty: continue
    cut = []
    if apt_blds.get(ai): cut.append(shapely.union_all(apt_blds[ai]).buffer(5.0, join_style='mitre'))  # 동 둘레 통로·화단 턱
    ri = road_tree.query(inner)
    if len(ri): cut.append(shapely.union_all(shapely.buffer(rl[ri], rw[ri], cap_style='flat')))
    li = [j for j in lot_tree.query(inner) if lot_ok[j]]
    if len(li): cut.append(shapely.union_all([park_lots[j] for j in li]).buffer(0.8))
    gr = inner.difference(shapely.union_all(cut)) if cut else inner
    gr = gr.buffer(-0.6).buffer(0.6)  # 실오라기 같은 틈 정리
    if gr.is_empty: continue
    gr0 = gr
    gnd = APT_GROUND.get(ai); rc = ri[rcar[ri]] if len(ri) else ri  # 주차 칸은 차 길 옆에만(보행로 옆에 차가 둘러서던 문제)
    if gnd and gnd[0] >= 0.3 and len(rc):
        # 지상주차가 많은 단지(2000년대 초반까지 흔함): 단지 안 길 양옆을 지상주차 칸(폭 5.5m)으로. 칸 면적은 대당 12.5㎡ 로 지상 대수만큼까지
        lots = shapely.union_all(shapely.buffer(rl[rc], rw[rc] + 5.5, cap_style='flat')).intersection(gr)
        need = gnd[1] * 12.5
        if not lots.is_empty and lots.area > need * 1.3:  # 필요한 것보다 훨씬 넓으면 비율만큼 줄인다(길에서 가까운 쪽 우선)
            lots = shapely.union_all(shapely.buffer(rl[rc], rw[rc] + 5.5 * min(1, need / lots.area * 1.3), cap_style='flat')).intersection(gr)
        if not lots.is_empty and lots.area > 30:
            add_area(lots, 22); gr = gr.difference(lots).buffer(-0.6).buffer(0.6); nlot += 1
            # 주차 줄(선 kind 4, 값 = 칸 채움 비율×1000): 길 양옆 칸 가운데 선. 칸 깊이 5m 가 되는 띠만, 대수 = 지상 주차대수(칸 2.5m)
            fw = min(1.0, need / max(1.0, shapely.union_all(shapely.buffer(rl[rc], rw[rc] + 5.5, cap_style='flat')).intersection(gr0).area) * 1.3)
            if fw * 5.5 >= 4.8:
                rows = []
                for j in rc:
                    for sd in (1, -1):
                        try: oc = shapely.offset_curve(rl[j], sd * (rw[j] + 2.75 * fw))
                        except Exception: continue
                        cl_ = oc.intersection(lots.buffer(-0.4))
                        for ln in getattr(cl_, 'geoms', [cl_]):
                            if ln.geom_type == 'LineString' and ln.length > 6: rows.append(ln)
                PARK_ROWS.append((ai, rows))  # 놀이터·경사로·정문을 안 뒤 다듬어 타일에 넣는다(아래 '주차 줄 마무리')
            if gr.is_empty: continue
    add_area(gr, 21); ngreen += 1; agreen += gr.area
log('apt green', ngreen, 'km2', round(agreen / 1e6, 2), 'parking lots', len(park_lots), 'ground-parking complexes', nlot)

# ---------------------------------------------------------------- 단지 울타리·정문
# 단지 경계 1m 안쪽을 따라 울타리(선 kind 2, wdm 0 철제 펜스 · 1 생울타리). 길(보도 포함)·건물과 겹치는 곳은 비운다.
# 차가 다니는 길(cls ≤ 9)이 경계를 지나는 곳에 정문(점 kind 19, 이름 '모양|폭|단지 이름', 값 = 방향×100).
# 모양은 준공연도(단지 안 GIS 공동주택 사용승인 중앙값): 2008년 이후 1 문주(큰길 쪽 정문 하나, 양옆 이름 기둥) + 2 쪽문 기둥, 그 전 0 경비실·차단기
_car = [(shapely.LineString(pts), cls) for t in tiles.values() for cls, fl, nm, pts, z in t.roads if cls <= 9 and not (fl & 3) and len(pts) >= 2]
_carnm = [nm or '' for t in tiles.values() for cls, fl, nm, pts, z in t.roads if cls <= 9 and not (fl & 3) and len(pts) >= 2]
PUBNM = re.compile(r'(로|길)$')
car_tree = STRtree([l for l, _ in _car])
_gyt = STRtree(gis_g) if GIS_PATH.exists() else None
nfence, lfence, ngate = 0, 0.0, collections.Counter(); APT_YR_ALL = {}; ALL_GATES = []; ngate_osm = 0
osm_gate_tree = STRtree(OSM_GATE) if OSM_GATE else None
for ai, cpoly in enumerate(apt_polys):
    yr = APT_YEAR.get(ai, 0)
    if not yr and _gyt is not None and apt_blds.get(ai):
        # 지금 동(Overture 발자국) 무게중심마다 겹치는 GIS 공동주택 중 가장 늦은 사용승인 → 동들의 중앙값.
        # 단지 전체로 보면 철거 전 옛 동 기록(국가 데이터가 늦게 갱신)이 섞여 2018년 헬리오시티가 1982년으로 나왔다
        ys = []
        for bp in apt_blds[ai]:
            _k = _gyt.query(bp.centroid, predicate='intersects')
            yk = [int(gis_yr[k]) for k in _k if gis_use[k] == '공동주택' and gis_yr[k] and 1950 < gis_yr[k] < 2100]
            if yk: ys.append(max(yk))
        if ys: yr = int(np.median(ys))
    modern = yr >= 2008; APT_YR_ALL[ai] = yr
    ring = shapely.make_valid(cpoly).buffer(-1.0).boundary
    if ring.is_empty: continue
    cut = []
    ri = road_tree.query(ring.buffer(12))
    if len(ri): cut.append(shapely.union_all(shapely.buffer(rl[ri], rw[ri] + 0.6, cap_style='flat')))
    if apt_blds.get(ai): cut.append(shapely.union_all(apt_blds[ai]).buffer(0.8))  # 경계에 붙은 동·상가 벽에는 안 세운다
    fence = ring.difference(shapely.union_all(cut)) if cut else ring
    for ln in getattr(fence, 'geoms', [fence]):
        if ln.geom_type != 'LineString' or ln.length < 4: continue
        pts = np.asarray(shapely.segmentize(ln, 60).coords)[:, :2]
        tk = [tkey(x, y) for x, y in pts]; st = 0
        for i in range(1, len(pts)):
            if tk[i] != tk[st] or i == len(pts) - 1:
                tiles[tk[st]].lines.append((2, 10 * int(modern), pts[st:i + 1])); st = i
        nfence += 1; lfence += ln.length
    # 정문(항공사진 대조로 다시 짬, 2026-12-04): 단지 경계는 큰길 위까지 그려진 곳이 많아 '차 길이 경계를 지나는 점'만으로는
    # 큰길 한가운데(반포자이 신반포로)·경계를 따라 달리는 길 위에 정문이 섰다. ① 실제 담장선 = 경계에서 큰길(cls≤5)·주로 밖에 있는 길·
    # 경계를 따라 달리는 길의 차로+보도 폭을 잘라낸 것 ② 그 선을 지나 단지 안으로 12m 넘게 들어가는 길만 진입로 ③ 정문은 담장선 2.5m 안
    # ④ OSM 문·차단기 점이 경계 25m 안 진입로 위에 있으면 그 자리 ⑤ 정문(문주)은 붙은 바깥 길이 가장 큰 곳
    P_ = shapely.make_valid(cpoly); PB_ = P_.boundary
    near_ = car_tree.query(P_.buffer(5))
    def _along(l):
        li = l.intersection(P_.buffer(3))
        return li.length >= 1 and li.intersection(PB_.buffer(6)).length > 0.5 * li.length
    thr_ = set()  # 도로명(…로·…길)이 붙고 단지를 들어갔다 나가는 길 = 단지를 가르는 공공도로(고덕 아르테온 고덕로80길). 같은 이름 조각은 이어서 본다
    byn_ = collections.defaultdict(list)
    for q in near_:
        if _car[q][1] <= 7 and PUBNM.search(_carnm[q]): byn_[_carnm[q]].append(int(q))
    for nm_, qs_ in byn_.items():
        ins = shapely.line_merge(shapely.union_all([_car[q][0] for q in qs_])).intersection(P_)
        for c in getattr(ins, 'geoms', [ins]):
            if c.geom_type == 'LineString' and c.length > 30 and PB_.distance(shapely.Point(c.coords[0])) < 1 and PB_.distance(shapely.Point(c.coords[-1])) < 1:
                thr_.update(q for q in qs_ if _car[q][0].distance(c) < 1)
    outer_ = [q for q in near_ if _car[q][1] <= 5 or _car[q][0].intersection(P_).length < 0.5 * _car[q][0].length or _along(_car[q][0]) or int(q) in thr_]
    Q_ = P_.difference(shapely.union_all([_car[q][0].buffer(RWB[_car[q][1]] / 2 + 2.5, cap_style='flat') for q in outer_])) if outer_ else P_
    Q_ = Q_.buffer(-0.5).buffer(0.5)
    if Q_.is_empty: continue
    QB_ = Q_.boundary; outer_s = set(int(q) for q in outer_); cands = []
    for q in car_tree.query(QB_, predicate='intersects'):
        if int(q) in outer_s: continue
        l, cls = _car[q]
        if cls <= 5: continue
        ins = l.intersection(Q_); it = l.intersection(QB_)
        for pt in [w for w in getattr(it, 'geoms', [it]) if w.geom_type == 'Point']:
            comp = [c for c in getattr(ins, 'geoms', [ins]) if c.geom_type == 'LineString' and c.distance(pt) < 0.5]
            if not comp: continue
            c = max(comp, key=lambda c: c.length)
            if c.length < 10 or float(shapely.distance(shapely.points(np.asarray(shapely.segmentize(c, 4).coords)[:, :2]), QB_).max()) < 12: continue
            cout = min([_car[o][1] for o in outer_ if _car[o][0].distance(pt) < RWB[_car[o][1]] / 2 + 12], default=9)
            f0 = c.project(pt); g_ = c.interpolate(f0 + (2.5 if f0 < c.length / 2 else -2.5)); f = c.project(g_)
            a_ = c.interpolate(max(0, f - 2)); b_ = c.interpolate(min(c.length, f + 2))
            cands.append([g_.x, g_.y, math.degrees(math.atan2(b_.y - a_.y, b_.x - a_.x)) % 180, cls, cout, 1])
    for o in osm_gate_tree.query(PB_.buffer(25)) if OSM_GATE else []:
        og = OSM_GATE[o]
        if not P_.buffer(10).contains(og): continue
        js = [q for q in car_tree.query(og.buffer(4)) if _car[q][0].distance(og) < 4 and int(q) not in outer_s and _car[q][1] > 5]
        if not js: continue
        l, cls = _car[js[0]]; f = l.project(og); a_ = l.interpolate(max(0, f - 2)); b_ = l.interpolate(min(l.length, f + 2))
        nr = [c for c in cands if math.hypot(c[0] - og.x, c[1] - og.y) < 30]
        for c in nr: cands.remove(c)
        cands.append([og.x, og.y, math.degrees(math.atan2(b_.y - a_.y, b_.x - a_.x)) % 180, cls, min([c[4] for c in nr], default=9), 0]); ngate_osm += 1
    gates = []
    for c in sorted(cands, key=lambda c: (c[5], c[4])):
        if all(math.hypot(c[0] - d[0], c[1] - d[1]) >= 25 for d in gates): gates.append(c)
    gates.sort(key=lambda c: (c[4], c[5]))
    for k, (gx, gy, ang, cls, cout, _) in enumerate(gates[:6]):
        sty = (1 if k == 0 else 2) if modern else 0
        tiles[tkey(gx, gy)].pts.append((19, f'{sty}|{RWB.get(cls, 5):.1f}|{apt_names[ai]}', gx, gy, int(ang * 100)))
        ngate[sty] += 1; ALL_GATES.append((gx, gy, tkey(gx, gy), len(tiles[tkey(gx, gy)].pts) - 1))
log('apt fences', nfence, 'km', round(lfence / 1000), 'gates', dict(ngate), 'snapped to OSM gate points', ngate_osm)
# 경비실: 단지 정문(위 출입구 점)에서 22m 안의 작은 단층 건물 → 이름 'G'(화면이 사방 유리창 띠 + 처마 지붕)
if ALL_GATES and SMALL_REC:
    _gt = scipy.spatial.cKDTree(np.asarray([g_[:2] for g_ in ALL_GATES])); nguard = 0; gmark = set()
    for tk, bi_, x_, y_, named in SMALL_REC:
        d_, j_ = _gt.query([x_, y_])
        if d_ < 22 or named:  # 이름이 '경비실·경비소'인 건물은 거리와 상관없이
            h_, kb_, lab_, ext_ = tiles[tk].blds[bi_]; tiles[tk].blds[bi_] = (h_, kb_, 'G', ext_); nguard += 1
            if d_ < 22: gmark.add(int(j_))
    for j_ in gmark:  # 진짜 경비실이 옆에 있는 정문은 화면이 대신 그리던 부스를 빼게 '|g'
        _, _, tk, pi_ = ALL_GATES[j_]; q_ = tiles[tk].pts[pi_]; tiles[tk].pts[pi_] = (q_[0], q_[1] + '|g') + tuple(q_[2:])
    log('guard houses', nguard, 'of small', len(SMALL_REC))

# ---------------------------------------------------------------- 아파트 동 외벽 정보(이름 칸 'A|연대|동번호|도색 글자')
# 연대: 1 1989년까지(옛 판상형, 크림·베이지) 2 1990~2004 3 2005년부터(새 단지: 석재 저층부·옥상 크라운) 0 모름 — 단지 준공연도, 없으면 그 동 GIS 사용승인.
# 동번호: GIS 동명('101동'·'제101동') → 없으면 Overture 이름 숫자. 도색 글자: 단지 이름의 브랜드 영문 표기(래미안 → RAEMIAN), 브랜드가 없으면 짧은 단지 이름(6자까지)
BRANDS = [('디에이치', 'THE H'), ('아크로', 'ACRO'), ('푸르지오써밋', 'PRUGIO SUMMIT'), ('푸르지오', 'PRUGIO'), ('래미안', 'RAEMIAN'), ('힐스테이트', 'HILLSTATE'),
          ('아이파크', 'IPARK'), ('e편한세상', 'e편한세상'), ('e-편한세상', 'e편한세상'), ('이편한세상', 'e편한세상'), ('롯데캐슬', 'LOTTE CASTLE'), ('더샵', 'the #'),
          ('SK뷰', 'SK VIEW'), ('SK VIEW', 'SK VIEW'), ('에스케이뷰', 'SK VIEW'), ('센트레빌', 'CENTREVILLE'), ('호반써밋', 'HOBAN SUMMIT'), ('꿈에그린', '꿈에그린'),
          ('위브', "WE'VE"), ('데시앙', 'DESIAN'), ('하늘채', '하늘채'), ('스위첸', 'SWITZEN'), ('더휴', 'THE HUE'), ('포레나', 'FORENA'), ('자이', 'Xi')]
DONG_RE = re.compile(r'^제?\s*(\d{1,4}|[A-Z]|[가-하])\s*동?$')
def apt_label(nm):
    if not nm: return ''
    for k, v in BRANDS:
        if k in nm: return v
    s = re.sub(r'\(.*?\)', '', nm)
    s = re.sub(r'(아파트|주상복합|APT)', '', s)
    s = re.sub(r'\s*(제?\d+|[A-Z])\s*(차|단지|블럭|블록|BL)\s*$', '', s).strip()
    s = re.sub(r'\s+', '', s)  # K-apt 이름은 '고덕 그라시움 아파트'처럼 띄어 쓴 것이 많다: 벽 글씨는 붙여 쓴다
    return s if 1 < len(s) <= 7 else ''
# 지하주차장 입구(infra parking_entrance 점 → 점 kind 21, 이름 '경사로 폭', 값 = 내려가는 방향×100): 15m 안에 지하로 내려가는 길(터널 표시, cls ≤ 9)이 있을 때만.
# 방향은 그 길에서 입구 쪽보다 높이가 낮은 쪽. 화면이 경사로 위 지붕(캐노피)을 세운다
_tun = [(shapely.LineString(pts[:, :2]), pts, z, cls) for t in tiles.values() for cls, fl, nm, pts, z in t.roads if cls <= 9 and (fl & 2) and z is not None and len(pts) >= 2]
_tun_tree = STRtree([q[0] for q in _tun]) if _tun else None; npent = 0
# 지하주차장 경사로 지붕(Overture building class roof, 벽 없는 지붕): 지하로 내려가는 차 길(터널 표시)을 3m 넘게 덮거나,
# 지하주차장 입구 점 12m 안에서 차 길(cls≤9)이 지나는 것. 건물 이름 'R|높이' → 화면 rampRoof(): 지붕판 + 길이 드나드는 변 말고 옆벽(아래 콘크리트·위 유리)
_pe_tree = STRtree([g for g, _ in PARK_ENT]) if PARK_ENT else None
_car9 = [shapely.LineString(pts) for t in tiles.values() for cls, fl, nm, pts, z in t.roads if cls <= 9 and len(pts) >= 2]; _car9_tree = STRtree(_car9)
RAMP_R = []; nrr = collections.Counter()
for p, hh in ROOF_L:
    pb = p.buffer(1.0)
    by_tun = _tun_tree is not None and any(_tun[j][0].intersection(pb).length > 3 for j in _tun_tree.query(pb))
    # 길쭉한 지붕(긴 변/짧은 변 ≥ 1.6) 안을 차 길이 긴 축 따라(긴 변의 절반 넘게) 지나면 경사로 지붕 — 항공사진 대조: 단지 안 이런 지붕은 유리·곡선 경사로 지붕이고,
    # 길이 짧은 축으로 가로지르는 긴 지붕은 육교 같은 다른 것(전농동). 단지 밖은 주차장 입구 25m 안일 때만(주유소·드라이브스루 지붕과 헷갈리지 않게)
    mr_ = np.asarray(shapely.minimum_rotated_rectangle(p).exterior.coords); s1_, s2_ = np.hypot(*(mr_[1] - mr_[0])), np.hypot(*(mr_[2] - mr_[1])); lng_ = max(s1_, s2_)
    run_ = sum(_car9[j].intersection(pb).length for j in _car9_tree.query(pb))
    along_ = lng_ / max(0.1, min(s1_, s2_)) >= 1.6 and run_ >= 0.5 * lng_
    in_apt_ = len(apt_tree.query(p.centroid, predicate='within')) > 0
    near_pe = _pe_tree is not None and len(_pe_tree.query(p.buffer(25))) > 0
    by_pe = not by_tun and along_ and (in_apt_ or near_pe)
    if not (by_tun or by_pe): continue
    h_ = float(hh) if hh and 2.5 < hh < 9 else 4.0
    ext_ = np.asarray(shapely.orient_polygons(p).exterior.coords if hasattr(shapely, 'orient_polygons') else p.exterior.coords)[:-1, :2]
    c_ = p.representative_point(); tiles[tkey(c_.x, c_.y)].blds.append((h_, 7, f'R|{h_:.1f}', ext_)); RAMP_R.append(p); nrr['tunnel' if by_tun else 'complex' if in_apt_ else 'entrance'] += 1
log('ramp roofs (real data)', dict(nrr), 'of roof-class', len(ROOF_L))
_rr_tree = STRtree(RAMP_R) if RAMP_R else None
for g, tg in PARK_ENT:
    if _tun_tree is None or tg.get('parking') in ('surface', 'multi-storey', 'rooftop'): continue
    if _rr_tree is not None and len(_rr_tree.query(g.buffer(15))): continue  # 실제 지붕 데이터가 있으면 대신 그리던 캐노피는 안 세운다
    best = None
    for j in _tun_tree.query(g.buffer(15)):
        d = _tun[j][0].distance(g)
        if d < 15 and (best is None or d < best[0]): best = (d, j)
    if not best: continue
    ln, pts, z, cls = _tun[best[1]]; f = ln.project(g)
    def zat(ff):
        q = ln.interpolate(ff); seg = np.hypot(*np.diff(pts[:, :2], axis=0).T); cum = np.concatenate([[0], np.cumsum(seg)])
        return float(np.interp(ff, cum, z)) - float(H(q.x, q.y))
    fa, fb = max(0, f - 8), min(ln.length, f + 8)
    a_, b_ = ln.interpolate(fa), ln.interpolate(fb)
    if zat(fb) > zat(fa): a_, b_ = b_, a_  # a_ → b_ 가 내려가는 방향
    p0 = ln.interpolate(f); ang = math.degrees(math.atan2(b_.y - a_.y, b_.x - a_.x)) % 360
    tiles[tkey(p0.x, p0.y)].pts.append((21, f'{RWB.get(cls, 5):.1f}', p0.x, p0.y, int(ang * 100))); npent += 1
log('parking entrance canopies', npent, 'of', len(PARK_ENT))
# 놀이터(land_use playground): 1995년 전 단지 안은 모래(면 24), 그 밖(새 단지·공원)은 고무 포장(23). 화면이 기구를 놓는다
npg = collections.Counter()
for g in PLAYG:
    hit = apt_tree.query(g.representative_point(), predicate='within')
    yr = APT_YR_ALL.get(int(hit[0]), 0) if len(hit) else 0
    kk = 24 if (yr and yr < 1995) else 23; add_area(g, kk); npg[kk] += 1
log('playgrounds', dict(npg))
# 주차 줄 마무리(선 kind 4, 값 = 칸 채움 비율×1000, 화면이 2.5m 칸마다 그 비율로 차를 놓는다):
# ① 길 모서리를 따라 둥글게 휜 줄(차가 부채꼴로 둘러섬)을 20° 넘게 꺾이는 곳에서 자르고 끝마다 2.5m 비움(모서리·교차로 앞은 비워 둔다)
# ② 놀이터 2m·실측 나무 2.5m·경사로 지붕 2m·지하주차장 입구 8m·정문 9m 안 칸은 뺌
# ③ 채움은 늘 꽉 차 답답했다 → 세대당 주차대수(K-apt 지상+지하 ÷ 세대)로 0.8대 이하 70% ~ 1.4대 이상 30%, 단지·줄마다 무작위로 흔들되 30~70%
#    지상 칸 수보다 많이는 안 채운다
_obs = [g.buffer(2.0) for g in PLAYG] + [shapely.Point(x, y).buffer(2.5, 4) for x, y in TREE_XY] + [g.buffer(2.0) for g in RAMP_R]
_obs += [g.buffer(8.0, 8) for g, _ in PARK_ENT] + [shapely.Point(gx, gy).buffer(9.0, 8) for gx, gy, _, _ in ALL_GATES]
_obs_tree = STRtree(_obs) if _obs else None
def _h01(*v):
    return int(hashlib.md5(repr(v).encode()).hexdigest()[:8], 16) / 0xFFFFFFFF
def _split_bends(ln, deg=20.0, trim=2.5):
    c = np.asarray(ln.simplify(0.6).coords)[:, :2]
    if len(c) < 2: return []
    cuts = [0]
    for k in range(1, len(c) - 1):
        a1 = math.atan2(c[k][1] - c[k - 1][1], c[k][0] - c[k - 1][0]); a2 = math.atan2(c[k + 1][1] - c[k][1], c[k + 1][0] - c[k][0])
        if abs((a2 - a1 + math.pi) % (2 * math.pi) - math.pi) > math.radians(deg): cuts.append(k)
    cuts.append(len(c) - 1); out = []
    for a_, b_ in zip(cuts[:-1], cuts[1:]):
        seg = shapely.LineString(c[a_:b_ + 1])
        if seg.length > 2 * trim + 5.0: out.append(substring(seg, trim, seg.length - trim))
    return out
nrow, nslot, ncar, nrow_drop = 0, 0.0, 0.0, 0
for ai, rows in PARK_ROWS:
    gnd = APT_GROUND.get(ai)
    pieces = [q for ln in rows for q in _split_bends(ln)]
    if _obs_tree is not None and pieces:
        kept = []
        for q in pieces:
            hit = _obs_tree.query(q, predicate='intersects')
            if len(hit): q = q.difference(shapely.union_all([_obs[j] for j in hit]))
            for part in getattr(q, 'geoms', [q]):
                if part.geom_type == 'LineString' and part.length >= 5.0: kept.append(part)
                else: nrow_drop += 1
        pieces = kept
    if not pieces: continue
    slots = sum(q.length for q in pieces) / 2.5
    ppl = gnd[2] / gnd[3] if gnd and len(gnd) > 3 and gnd[3] > 0 else 1.1  # 세대당 주차대수
    occ0 = 0.7 - 0.4 * min(1.0, max(0.0, (ppl - 0.8) / 0.6)) + (_h01('apt', ai) - 0.5) * 0.12
    occ0 = min(occ0, gnd[1] / max(1.0, slots)) if gnd else occ0
    for q in pieces:
        occ = min(0.7, max(0.3 if occ0 >= 0.3 else occ0 * 0.8, occ0 * (0.75 + 0.5 * _h01('row', round(q.coords[0][0], 1), round(q.coords[0][1], 1)))))
        pts = np.asarray(q.coords)[:, :2]; tk0 = tkey(*pts[len(pts) // 2])
        tiles[tk0].lines.append((4, int(occ * 1000), pts)); nrow += 1; nslot += q.length / 2.5; ncar += q.length / 2.5 * occ
log('parking rows', nrow, 'slots', int(nslot), 'cars', int(ncar), 'fill', round(ncar / max(1, nslot), 2), 'dropped pieces', nrow_drop)
# 사진(ref/) 기준 상징 단지 외벽: 연대 자리에 스타일 번호(4~). 이름(K-apt·단지 경계, 공백 뺀)에 들어 있으면
nera = collections.Counter(); ndong = 0; nfac = collections.Counter()
for tk, bi_, ai, gj, onm in APT_REC:
    h_, kb_, lab_, ext_ = tiles[tk].blds[bi_]
    yr = APT_YR_ALL.get(ai, 0) if ai >= 0 else 0
    if not yr and gj >= 0 and 1950 < gis_yr[gj] < 2100: yr = int(gis_yr[gj])
    era = 0 if not yr else 1 if yr < 1990 else 2 if yr < 2005 else 3
    dg = ''
    for sname in ((str(gis_dong[gj]) if gj >= 0 else None), onm):
        m = DONG_RE.match(sname.strip()) if sname and sname != 'None' else None
        if m: dg = m.group(1); break
    lb = apt_label(APT_KNAME.get(ai) or (apt_names[ai] if ai >= 0 else '')) if ai >= 0 else ''
    nm_all = ((APT_KNAME.get(ai) or '') + (apt_names[ai] if ai >= 0 else '')).replace(' ', '')
    fs_ = next((f for f in FAC_STYLES if any(m in nm_all for m in f.get('match', []))), None)
    fk_ = ''
    if fs_:
        fk_ = fs_['key']; nfac[fk_] += 1; pt_ = fs_.get('paint') or {}
        if not pt_.get('label', True): lb = ''
        if not pt_.get('dong', True): dg = ''
    tiles[tk].blds[bi_] = (h_, kb_, f'A|{era}|{dg}|{lb}|{fk_}' if fk_ else f'A|{era}|{dg}|{lb}', ext_)
    nera[era] += 1; ndong += bool(dg)
log('apt buildings', len(APT_REC), 'era', dict(nera), 'with dong number', ndong, 'facade styles', dict(nfac))

g_w, r_w = load('water', ['geometry', 'subtype', 'class', 'names'])
WL = {'stream': 30, 'river': 80, 'canal': 60, 'drain': 30, 'ditch': 20}
# 물길 중심선은 물 면(5,000m² 넘는 강·호수) 밖 구간만: 한강 한가운데 중심선이 물 위에 밝은 띠로 한 번 더 칠해졌다(반포)
_wpu = shapely.union_all([g for g in g_w if g is not None and g.geom_type in ('Polygon', 'MultiPolygon') and g.area > 5000]).buffer(-3)
shapely.prepare(_wpu)
for g, r in zip(g_w, r_w):
    if g is None: continue
    if g.geom_type in ('Polygon', 'MultiPolygon'):
        if r['class'] == 'swimming_pool': continue
        add_area(g, 1)
    elif g.geom_type in ('LineString', 'MultiLineString'):
        wdm = WL.get(r['class'], 25)
        if _wpu.intersects(g): g = g.difference(_wpu)
        ls = [q for q in getattr(g, 'geoms', [g]) if q.geom_type == 'LineString' and q.length > 1]
        for l in ls:
            l = shapely.segmentize(l, 150)
            pts = np.asarray(l.coords)[:, :2]
            tk = [tkey(x, y) for x, y in pts]
            st = 0
            for i in range(1, len(pts)):
                if tk[i] != tk[st] or i == len(pts) - 1:
                    tiles[tk[st]].lines.append((1, wdm, pts[st:i + 1])); st = i
log('water done')

# ---------------------------------------------------------------- infra points
g_i, r_i = load('infra', ['geometry', 'subtype', 'class', 'names'])
# 톨게이트(Overture barrier/toll_booth 점): 70m 안 점들을 요금소 하나로 묶고, 그 자리를 지나는 차로를 모두 덮는 통 지붕(차선별 부스 없이 하이패스식 뚜껑).
# 점 kind 20, 이름 '폭|이름', 값 = 길 방향×100. 위치는 지붕 가운데(차로 폭의 가운데)
_tb = []
for g, r in zip(g_i, r_i):
    if r['class'] != 'toll_booth' or g is None: continue
    p = g if g.geom_type == 'Point' else g.centroid
    for cl in _tb:
        if math.hypot(cl[0] - p.x, cl[1] - p.y) < 70: cl[2].append((p.x, p.y)); cl[3] = cl[3] or pick_name(r['names']); break
    else: _tb.append([p.x, p.y, [(p.x, p.y)], pick_name(r['names'])])
ntoll, _pl, ntoll_park = 0, [], 0
def _booth_cls(x, y):  # 부스가 놓인 길(12m 안 가장 가까운 차도)의 등급, 없으면 99
    j = car_tree.nearest(shapely.Point(x, y)); l, cls = _car[j]
    return cls if l.distance(shapely.Point(x, y)) < 12 else 99
for cx, cy, pp, tnm in _tb:
    cx, cy = float(np.mean([q[0] for q in pp])), float(np.mean([q[1] for q in pp]))
    # OSM 은 주차장·캠퍼스 입구 정산 부스도 toll_booth 로 찍는다(서울대 정문 안, 경기장·공원 주차장). 부스가 보조간선(4) 이상 위에 있거나,
    # 집산도로(5) 위라도 70m 안에 고속·도시고속(1·2)이 있으면(나들목 요금소) 요금소로 본다. 항공사진으로 확인(관악·광명역·탄천·강일·시흥)
    mc = min(_booth_cls(x, y) for x, y in pp)
    if mc > 5 or (mc == 5 and not any(_car[j][1] <= 2 and _car[j][0].distance(shapely.Point(cx, cy)) < 70 for j in car_tree.query(shapely.Point(cx, cy).buffer(70)))):
        ntoll_park += 1; continue
    near = []
    for j in car_tree.query(shapely.Point(cx, cy).buffer(70)):
        l, cls = _car[j]
        if cls > 5: continue
        f = l.project(shapely.Point(cx, cy)); a_ = l.interpolate(max(0, f - 5)); b_ = l.interpolate(min(l.length, f + 5)); q_ = l.interpolate(f)
        if math.hypot(q_.x - cx, q_.y - cy) > 70: continue
        near.append((math.atan2(b_.y - a_.y, b_.x - a_.x), q_.x, q_.y, RWB.get(cls, 8) / 2, l.length))
    if not near: continue
    vx = sum(math.cos(2 * t_) * w for t_, *_, w in near); vy = sum(math.sin(2 * t_) * w for t_, *_, w in near); th = math.atan2(vy, vx) / 2  # 길이로 가중한 주 방향(180° 대칭)
    ux, uy, nx_, ny_ = math.cos(th), math.sin(th), -math.sin(th), math.cos(th)
    lat = []
    for t_, qx, qy, hw, _ in near:
        if abs(math.sin(t_ - th)) > 0.5: continue  # 주 방향에서 30° 넘게 꺾인 길(연결로 갈림)은 뺀다
        if abs((qx - cx) * ux + (qy - cy) * uy) > 35: continue
        lt = (qx - cx) * nx_ + (qy - cy) * ny_; lat += [lt - hw - 1.5, lt + hw + 1.5]
    lat += [(qx - cx) * nx_ + (qy - cy) * ny_ for qx, qy in pp]
    lo, hi = min(lat), max(lat)
    if hi - lo < 8: lo, hi = lo - 4, hi + 4
    _pl.append([cx, cy, th, lo, hi, tnm])
# 같은 방향(15° 안)이고 길 방향으로 40m, 옆으로 30m 안에 붙은 지붕은 하나로(넓은 요금소가 상·하행 두 덩어리로 나뉘어 겹치던 것, 성남)
merged = True
while merged:
    merged = False
    for i in range(len(_pl)):
        for j in range(i + 1, len(_pl)):
            A, B = _pl[i], _pl[j]
            if abs(math.sin(A[2] - B[2])) > 0.26: continue
            ux, uy, nx_, ny_ = math.cos(A[2]), math.sin(A[2]), -math.sin(A[2]), math.cos(A[2])
            dl = (B[0] - A[0]) * nx_ + (B[1] - A[1]) * ny_
            if abs((B[0] - A[0]) * ux + (B[1] - A[1]) * uy) > 40 or B[3] + dl > A[4] + 30 or B[4] + dl < A[3] - 30: continue
            A[3], A[4] = min(A[3], B[3] + dl), max(A[4], B[4] + dl); A[5] = A[5] or B[5]; del _pl[j]; merged = True; break
        if merged: break
for cx, cy, th, lo, hi, tnm in _pl:
    nx_, ny_ = -math.sin(th), math.cos(th); mx, my = cx + nx_ * (lo + hi) / 2, cy + ny_ * (lo + hi) / 2
    tiles[tkey(mx, my)].pts.append((20, f'{hi - lo:.0f}|{tnm or ""}', mx, my, int((math.degrees(th) % 180) * 100))); ntoll += 1
log('toll plazas', ntoll, 'from booths', sum(len(c[2]) for c in _tb), 'parking booths skipped', ntoll_park)
for g, r in zip(g_i, r_i):
    c = r['class']
    if c not in ('bicycle_rental', 'subway_station', 'railway_station'): continue
    p = g if g.geom_type == 'Point' else g.centroid
    nm = pick_name(r['names'])
    if c == 'bicycle_rental':
        nm = nm or '자전거 대여소'
        if dedupe_add(seen[1], 1, nm, p.x, p.y, 60):
            tiles[tkey(p.x, p.y)].pts.append((1, nm, p.x, p.y, 0))
            search.append([nm, 'bike', round(p.x), round(p.y)])
    else:
        if not nm: continue
        nm2 = nm if nm.endswith('역') else nm + '역'
        dedupe_add(seen[2], 2, nm2, p.x, p.y, 500)
# 역별 노선(OpenStreetMap 노선 relation, raw/osm_rail.json): 점 이름은 '강남역|2,SS', 검색 항목 5번째 칸도 '2,SS'
sys.path.insert(0, str(ROOT / 'tools')); import rail_lines
stops = rail_lines.load_stops(f'{D}/osm_rail.json', lambda lon, lat: ((lon - LON0) * KX, (lat - LAT0) * KY))
lines_of = rail_lines.match(seen[2], stops) if stops else [[] for _ in seen[2]]
for (nm2, x, y), ln in zip(seen[2], lines_of):
    tiles[tkey(x, y)].pts.append((2, nm2 + ('|' + ','.join(ln) if ln else ''), x, y, 0))
    search.append([nm2, 'subway', round(x), round(y)] + ([','.join(ln)] if ln else []))
# 지하철 출구(raw/osm_exits.json ← tools/fetch_osm_exits.py): 점 kind 18, 이름 '번호|역이름|노선'. 검색 항목 'exit' [이름, 'exit', x, y, 역이름].
# 역은 설명('잠실역 7번출구')의 역 이름으로(1.5km 안), 없으면 600m 안 가장 가까운 역
EXITS = f'{D}/osm_exits.json'; nexit = 0
if os.path.exists(EXITS):
    st_xy = [(nm2, x, y, ','.join(ln)) for (nm2, x, y), ln in zip(seen[2], lines_of)]
    by_nm = {}
    for s_ in st_xy: by_nm.setdefault(s_[0].replace(' ', ''), []).append(s_)
    for e in json.load(open(EXITS, encoding='utf-8'))['elements']:
        tg = e.get('tags', {}); x, y = (e['lon'] - LON0) * KX, (e['lat'] - LAT0) * KY
        if not (XMIN <= x < XMAX and YMIN <= y < YMAX): continue
        ref = (tg.get('ref') or '').strip()
        m = re.match(r'\s*(.+?)\s*(\d+(?:-\d+)?)\s*번\s*출구', tg.get('description:ko') or tg.get('description') or '')
        cand = []
        if m:
            nm = m.group(1).replace(' ', ''); nm = nm if nm.endswith('역') else nm + '역'
            cand = [s_ for s_ in by_nm.get(nm, []) if math.hypot(s_[1] - x, s_[2] - y) < 1500]
            if not ref: ref = m.group(2)
        if not cand: cand = [s_ for s_ in st_xy if math.hypot(s_[1] - x, s_[2] - y) < 600]
        if not cand: continue
        s_ = min(cand, key=lambda q: math.hypot(q[1] - x, q[2] - y))
        if len(ref) > 6: ref = ''
        tiles[tkey(x, y)].pts.append((18, f'{ref}|{s_[0]}|{s_[3]}', x, y, 0))
        search.append([f'{s_[0]} {ref}번 출구' if ref else f'{s_[0]} 출구', 'exit', round(x), round(y), s_[0]])
        nexit += 1
log('subway exits', nexit)
# 노선 모양 → lines.bin: {코드: [[x0,y0,x1,y1,...], ...]} (m 정수, 4m 단순화, 지도 범위로 자름). 지도·미니맵에 공식 색으로 그린다
_ls = rail_lines.load_lines(f'{D}/osm_rail.json', lambda lon, lat: ((lon - LON0) * KX, (lat - LAT0) * KY))
_box = shapely.box(XMIN, YMIN, XMAX, YMAX); LINES_OUT = {}
for code, parts in _ls.items():
    ml = shapely.line_merge(shapely.MultiLineString([pp for pp in parts if len(pp) >= 2]))
    ml = shapely.simplify(shapely.intersection(ml, _box), 4)
    gs = [ml] if ml.geom_type == 'LineString' else list(getattr(ml, 'geoms', []))
    out = [np.round(np.asarray(g.coords)[:, :2]).astype(int).ravel().tolist() for g in gs if g.geom_type == 'LineString' and g.length > 20]
    if out: LINES_OUT[code] = out
with gzip.open(f'{OUT}/lines.bin', 'wb', 9) as f:
    f.write(json.dumps(LINES_OUT, separators=(',', ':')).encode())
log('rail lines', {k: len(v) for k, v in LINES_OUT.items()}, os.path.getsize(f'{OUT}/lines.bin'))
log('infra done; bike', len(seen[1]), 'stations', len(seen[2]), 'with lines', sum(1 for l in lines_of if l), '(no osm_rail.json)' if not stops else '')

# places: schools not already covered
g_p, r_p = load('place', ['geometry', 'basic_category', 'names', 'confidence'])
for g, r in zip(g_p, r_p):
    bc = r['basic_category']
    if bc in ('elementary_school', 'middle_school', 'high_school') and (r['confidence'] or 0) > 0.6:
        nm = pick_name(r['names'])
        if not nm or not nm.endswith('학교'): continue
        if dedupe_add(seen[4], 4, nm, g.x, g.y, 400):
            tiles[tkey(g.x, g.y)].pts.append((4, nm, g.x, g.y, 80))
            search.append([nm, 'school', round(g.x), round(g.y)])
log('places done; schools', len(seen[4]))

# places: 입지 POIs (Overture's Korean coverage is partial — public-data APIs will replace these later)
# kinds: 7 hospital (shared with land_use), 13 large mart, 14 department store/outlet, 15 kindergarten/daycare, 16 library, 17 wedding hall
MART = re.compile(r'^(이마트(?!\s*(24|에브리데이))|홈플러스(?!\s*익스프레스)|롯데마트|코스트코|트레이더스|(농협\s*)?하나로마트)')
# 17 wedding hall: Overture files many under fashion/restaurant, so trust a strong name token; plain '웨딩' only for event categories
WED_STRONG = re.compile(r'웨딩홀|예식장|컨벤션')
WED_WEAK = re.compile(r'웨딩\s*(시티|타워|스퀘어|하우스|부페|프라자)|타워\s*웨딩|파티움|아르테스|여율리')
WED_BAD = re.compile(r'드레스|스튜디오|촬영|플래너|협회|네트웍스|페어|준비|라운지|꾸뛰르|프로포즈|투어|장례|고등학교|부띠크|샵|그룹|\(주\)|아이엔씨|_|앞$|\d{3,}')
npoi = collections.Counter()
for g, r in zip(g_p, r_p):
    if g is None or g.geom_type != 'Point': continue
    nm = pick_name(r['names']); bc = r['basic_category']; conf = r['confidence'] or 0
    if not nm or conf < 0.5: continue
    kind = st = None
    if MART.search(nm): kind, st = 13, 'mart'
    elif bc == 'department_store' and re.search('백화점|아울렛', nm): kind, st = 14, 'dept'
    elif bc == 'hospital' and nm.endswith('병원'): kind, st = 7, 'hospital'
    elif bc == 'preschool' and re.search('(유치원|어린이집)$', nm): kind, st = 15, 'kinder'
    elif bc == 'library' and '도서관' in nm: kind, st = 16, 'library'
    elif not WED_BAD.search(nm) and (WED_STRONG.search(nm) or (WED_WEAK.search(nm) and bc in ('event_or_party_service', 'event_venue'))): kind, st = 17, 'wedding'
    if kind and dedupe_add(seen[kind], kind, nm, g.x, g.y, 150):
        tiles[tkey(g.x, g.y)].pts.append((kind, nm, g.x, g.y, 0))
        search.append([nm, st, round(g.x), round(g.y)]); npoi[st] += 1
log('poi', dict(npoi))

# ---------------------------------------------------------------- admin
g_d, r_d = load('division_area', ['geometry', 'subtype', 'names', 'admin_level'])
REG_SHORT = {'서울특별시': '서울', '인천광역시': '인천', '경기도': '경기'}
regions = [(g, r['names']['primary']) for g, r in zip(g_d, r_d) if r['subtype'] == 'region']
counties = [(g, r['names']['primary']) for g, r in zip(g_d, r_d) if r['subtype'] == 'county']
locs = [(g, r['names']['primary']) for g, r in zip(g_d, r_d) if r['subtype'] == 'locality'
        and not re.fullmatch(r'\d+\s*(통|반)', r['names']['primary'] or '')]  # 통/반 sub-units clutter the sky
admin = []
bbox_poly = shapely.box(XMIN, YMIN, XMAX, YMAX)
# 행정동 경계: 통계청 SGIS 기반 admdongkor(raw/admdong/*.geojson, 공공누리 1유형·CC BY 4.0)가 있으면 그걸 쓴다.
# Overture 는 성남·부천·과천·안양 만안구 등에 동 경계가 없다. 이때 Overture locality 는 구·시 이름만 남긴다.
import glob
from shapely.geometry import shape as _shape
ADM = sorted(glob.glob(f'{D}/admdong/HangJeongDong_ver*.geojson'))
adm_dongs = []
if ADM:
    for ft in json.load(open(ADM[-1], encoding='utf-8'))['features']:
        pr = ft['properties']
        g = shapely.transform(_shape(ft['geometry']), proj_xy)
        if not g.intersects(bbox_poly): continue
        nm = pr['adm_nm'].split(' ')[-1]
        m = re.fullmatch(r'(.+?시)(.+구)', pr['sggnm'])  # '성남시분당구' → '성남시 분당구'
        sgg = m.group(1) + ' ' + m.group(2) if m else pr['sggnm']
        adm_dongs.append((g, nm, ' '.join([REG_SHORT.get(pr['sidonm'], pr['sidonm']), sgg, nm])))
    log('admdong', os.path.basename(ADM[-1]), len(adm_dongs))
for g, nm in locs:
    if not g.intersects(bbox_poly): continue
    if adm_dongs and not (nm.endswith('구') or nm.endswith('시')): continue
    rp = g.point_on_surface()
    reg = next((REG_SHORT.get(n, n) for gg, n in regions if gg.contains(rp)), '')
    cty = [n for gg, n in counties if gg.contains(rp)]
    mid = [n for gg, n in locs if n != nm and n.endswith('구') and gg.area > g.area and gg.contains(rp)]
    full = ' '.join([reg] + cty[:1] + mid[:1] + [nm]).strip()
    gs = shapely.simplify(g, 6)
    ps = [gs] if gs.geom_type == 'Polygon' else [x for x in getattr(gs, 'geoms', []) if x.geom_type == 'Polygon']
    rings = [np.round(np.asarray(p.exterior.coords)[:-1, :2]).astype(int).ravel().tolist() for p in ps]
    admin.append({'n': full, 's': nm, 'a': round(g.area), 'r': rings})
    if not nm.endswith('구') and not nm.endswith('시'):
        tiles[tkey(rp.x, rp.y)].pts.append((9, nm, rp.x, rp.y, min(65535, int(math.sqrt(g.area)))))
        search.append([nm, 'dong', round(rp.x), round(rp.y), full])
    elif g.area > 4e6 and bbox_poly.contains(rp):  # 구·시 이름(분당구, 일산동구…)도 검색으로 바로 갈 수 있게
        search.append([nm, 'dong', round(rp.x), round(rp.y), full])
for g, nm, full in adm_dongs:
    rp = g.point_on_surface()
    gs = shapely.simplify(g, 6)
    ps = [gs] if gs.geom_type == 'Polygon' else [x for x in getattr(gs, 'geoms', []) if x.geom_type == 'Polygon']
    rings = [np.round(np.asarray(p.exterior.coords)[:-1, :2]).astype(int).ravel().tolist() for p in ps]
    admin.append({'n': full, 's': nm, 'a': round(g.area), 'r': rings})
    if bbox_poly.contains(rp):
        tiles[tkey(rp.x, rp.y)].pts.append((9, nm, rp.x, rp.y, min(65535, int(math.sqrt(g.area)))))
        search.append([nm, 'dong', round(rp.x), round(rp.y), full])
for g, nm in counties:  # 시 이름(군포시, 광명시…)
    rp = g.point_on_surface()
    if bbox_poly.contains(rp):
        reg = next((REG_SHORT.get(n, n) for gg, n in regions if gg.contains(rp)), '')
        search.append([nm, 'dong', round(rp.x), round(rp.y), (reg + ' ' + nm).strip()])
# 신도시는 행정구역 이름이 아니라서 따로 넣는다(중심 역 부근).
NEWTOWNS = [('분당신도시', 37.3850, 127.1234, '성남시 분당구'), ('일산신도시', 37.6597, 126.7733, '고양시 일산동구·일산서구'),
            ('평촌신도시', 37.3920, 126.9570, '안양시 동안구'), ('산본신도시', 37.3580, 126.9330, '군포시'),
            ('중동신도시', 37.5045, 126.7630, '부천시')]
for nm, la, lo, sub in NEWTOWNS:
    search.append([nm, 'dong', round((lo - LON0) * KX), round((la - LAT0) * KY), '경기 ' + sub + ' · 1기 신도시'])
with gzip.open(f'{OUT}/admin.bin', 'wb', 9) as f:
    f.write(json.dumps(admin, ensure_ascii=False, separators=(',', ':')).encode())
log('admin', len(admin), os.path.getsize(f'{OUT}/admin.bin'))
with gzip.open(f'{OUT}/search.bin', 'wb', 9) as f:
    f.write(json.dumps(search, ensure_ascii=False, separators=(',', ':')).encode())
log('search', len(search), os.path.getsize(f'{OUT}/search.bin'))

# ---------------------------------------------------------------- 한강 자전거길: 한강 물가 120m 안 자전거길(13)에 이름이 없으면 '한강 자전거길'.
# 화면은 이름에 '한강'·'자전거'가 든 13 을 시내 붉은 자전거길과 달리 회색 아스팔트 4m + 노란 가운데 점선 + 흰 가장자리선으로 그린다(항공사진: 한강북자전거길 마포 구간)
_hw120 = HAN_W.buffer(120); shapely.prepare(_hw120); nhb = 0
for t in tiles.values():
    for k, (cls, fl, nm, pts, z) in enumerate(t.roads):
        if cls == 13 and not nm and len(pts) >= 2 and _hw120.contains(shapely.Point(pts[len(pts) // 2])):
            t.roads[k] = (cls, fl, '한강 자전거길', pts, z); nhb += 1
log('han bike paths named', nhb)
del _hw120

# ---------------------------------------------------------------- 공항: Overture infra 의 계류장(면 25)·활주로(선 5)·유도로(선 6)·여객기(점 22)
# 예전엔 하나도 안 그려 김포공항이 허허벌판이었다. 여객기는 탑승구(airport_gate) 앞 계류장 쪽(코가 터미널 쪽)과 격납고 앞(코가 문 쪽)에 세운다.
# 점 22: 이름 '길이m|도색번호', 값 = 기수 방향(도, x 축 기준 반시계) × 100
g_ap, r_ap = load('infra', ['geometry', 'subtype', 'class'])
_k = [i for i, r in enumerate(r_ap) if r['subtype'] == 'airport' and r['class'] in ('apron', 'runway', 'taxiway', 'airport_gate')]
g_ap = g_ap[_k]; c_ap = [r_ap[i]['class'] for i in _k]; del r_ap
def add_wline(kind, wid, ln):  # 폭 있는 선: 폭만큼 넓힌 테두리가 닿는 타일마다 잘라 넣는다(타일 경계에서 끊기지 않게)
    ln = shapely.segmentize(ln, 30); minx, miny, maxx, maxy = ln.bounds; m = wid / 2 + 3
    for tx in range(int(math.floor((minx - m) / TS)), int(math.floor((maxx + m) / TS)) + 1):
        for ty in range(int(math.floor((miny - m) / TS)), int(math.floor((maxy + m) / TS)) + 1):
            if tx * TS < XMIN or tx * TS >= XMAX or ty * TS < YMIN or ty * TS >= YMAX: continue
            c = shapely.clip_by_rect(ln, tx * TS - m, ty * TS - m, (tx + 1) * TS + m, (ty + 1) * TS + m)
            for q in getattr(c, 'geoms', [c]):
                if q.geom_type == 'LineString' and q.length > 0.5: tiles[(tx, ty)].lines.append((kind, int(wid * 10), np.asarray(q.coords)[:, :2]))
aprons = [g for g, c in zip(g_ap, c_ap) if c == 'apron' and g.geom_type in ('Polygon', 'MultiPolygon')]
for g in aprons: add_area(g, 25)
AP_U = shapely.union_all(aprons) if aprons else None
nrw = ntw = nlane = 0
for g, c in zip(g_ap, c_ap):
    if c in ('runway', 'taxiway') and g.geom_type == 'LineString':
        if c == 'taxiway' and AP_U is not None and g.intersection(AP_U).length > 0.5 * g.length:
            add_wline(7, 1.0, g); nlane += 1; continue  # 계류장 안 주기장 유도선(선 7): 노란 줄만(예전엔 23m 아스팔트 띠라 계류장이 줄무늬)
        add_wline(5 if c == 'runway' else 6, 45.0 if c == 'runway' else 23.0, g)
        if c == 'runway': nrw += 1
        else: ntw += 1
nplane = 0; PLANES = []
def plane_fits(x, y, a, L, gate=False):  # 동체·날개 끝이 계류장 안(탑승구는 터미널 앞 기수 쪽 띠가 계류장 면에서 빠져 있어 가운데·꼬리만)이고 다른 여객기와 안 겹치게
    ca, sa = math.cos(a), math.sin(a)
    pts_ = ((0, 0), (-L / 2, 0), (-L * 0.45, L * 0.18), (-L * 0.45, -L * 0.18)) if gate else ((L / 2, 0), (-L / 2, 0), (0, L * 0.47), (0, -L * 0.47), (-L * 0.45, L * 0.18), (-L * 0.45, -L * 0.18))
    corners = [(x + ca * dx - sa * dy, y + sa * dx + ca * dy) for dx, dy in pts_]
    if AP_U is None or not all(AP_U.covers(shapely.Point(q)) for q in corners): return False
    return all(math.hypot(x - px, y - py) > (L + pl) / 2 + 4 for px, py, pl in PLANES)
def put_plane(x, y, a, L, liv):
    global nplane
    PLANES.append((x, y, L)); nplane += 1
    tiles[tkey(x, y)].pts.append((22, f'{L:.0f}|{liv}', x, y, int((math.degrees(a) % 360) * 100)))
# 탑승구: 계류장 안쪽(그 방향으로 10~60m 가 가장 많이 계류장)으로 L/2+4m 나가서 코를 탑승구 쪽으로. 국제선 쪽 일부는 큰 기체
for g, c in zip(g_ap, c_ap):
    if c != 'airport_gate' or AP_U is None: continue
    gx, gy = g.x, g.y; best = None
    for k in range(36):
        a = k * math.pi / 18; sc = sum(AP_U.covers(shapely.Point(gx + math.cos(a) * d, gy + math.sin(a) * d)) for d in (10, 20, 30, 40, 50, 60))
        if best is None or sc > best[0]: best = (sc, a)
    if best[0] < 4: continue
    hsh = h32(f'gate{gx:.0f}{gy:.0f}') / 2 ** 32
    done_ = False
    for L in ((58.0, 38.0) if hsh < 0.25 else (38.0, 33.0)):
        for off in (4, 10, 16):
            x, y = gx + math.cos(best[1]) * (L / 2 + off), gy + math.sin(best[1]) * (L / 2 + off)
            if plane_fits(x, y, best[1] + math.pi, L, gate=True): put_plane(x, y, best[1] + math.pi, L, int(hsh * 997) % 6); done_ = True; break
        if done_: break
# 격납고: 계류장을 향한 긴 변 앞에 코가 문 쪽으로(문 크기에 맞춰 작은 기체부터)
for hg in HANGARS:
    if AP_U is None or hg.distance(AP_U) > 30: continue
    rr = np.asarray(hg.minimum_rotated_rectangle.exterior.coords)[:4]
    for k in range(4):
        p0, p1 = rr[k], rr[(k + 1) % 4]; ex, ey = p1 - p0; Ls = math.hypot(ex, ey)
        if Ls < 20: continue
        mx, my = (p0 + p1) / 2; nx, ny = ey / Ls, -ex / Ls
        if hg.contains(shapely.Point(mx + nx * 3, my + ny * 3)): nx, ny = -nx, -ny
        a = math.atan2(ny, nx); hsh = h32(f'hg{mx:.0f}{my:.0f}') / 2 ** 32
        for L in (38.0, 33.0, 22.0, 14.0):
            if L > Ls * 1.05: continue
            x, y = mx + nx * (L / 2 + 8), my + ny * (L / 2 + 8)
            if plane_fits(x, y, a + math.pi, L): put_plane(x, y, a + math.pi, L, int(hsh * 997) % 6); break
log('airport aprons', len(aprons), 'runways', nrw, 'taxiways', ntw, 'apron taxilanes', nlane, 'hangars', len(HANGARS), 'planes', nplane)
del g_ap, c_ap

# ---------------------------------------------------------------- 송전선(Overture infra power_line, OSM voltage): 송전탑(점 23)·전선 구간(선 8)
# 예전엔 하나도 안 그렸다. OSM 송전선의 꼭짓점은 송전탑이다: 가운데 꼭짓점은 모두 탑, 끝 꼭짓점은 power_tower 점이 6m 안에 있을 때만 탑(아니면 변전소 철구, 14m).
# 탑 높이는 전압 기준 근사(154kV 45m, 345kV 65m, 둘 다 70m, 모름 40m). 점 23: 이름 = 높이 m, 값 = 선로 방향(도)×100(두 구간 방향의 가운데).
# 선 8: 구간 하나(두 점, 시작 꼭짓점 타일), 폭값 = 높이×10 + 10000(시작이 탑 아님) + 20000(끝이 탑 아님)
g_pw, r_pw = load('infra', ['geometry', 'class', 'source_tags', 'names'])
_tw = [g for g, r in zip(g_pw, r_pw) if r['class'] == 'power_tower' and g is not None and g.geom_type == 'Point']
_twt = STRtree(_tw) if _tw else None
def _is_tw(x, y): return _twt is not None and len(_twt.query(shapely.Point(x, y).buffer(6))) > 0
def _in_ext(x, y): return XMIN <= x < XMAX and YMIN <= y < YMAX
npt = nspan = 0
for g, r in zip(g_pw, r_pw):
    if r['class'] != 'power_line' or g is None or g.geom_type != 'LineString': continue
    if dict(r['source_tags'] or []).get('line') in ('bay', 'busbar'): continue  # 변전소 안 짧은 연결선·모선(낮은 철구) — 송전탑을 세우면 변전소 안에 45m 탑이 섰다
    v = str(dict(r['source_tags'] or []).get('voltage') or '')
    H_ = 70 if ('345' in v and '154' in v) else 65 if '345' in v else 45 if '154' in v else 40
    c = np.asarray(g.coords)[:, :2]
    if len(c) < 2: continue
    tw = [0 < k < len(c) - 1 or _is_tw(*c[k]) for k in range(len(c))]
    for k in range(len(c)):
        x, y = c[k]
        if tw[k] and _in_ext(x, y):
            d0 = c[min(k + 1, len(c) - 1)] - c[max(k - 1, 0)]; a = math.degrees(math.atan2(d0[1], d0[0])) % 360
            tiles[tkey(x, y)].pts.append((23, str(H_), float(x), float(y), int(a * 100))); npt += 1
        if k < len(c) - 1 and _in_ext(x, y) and math.dist(c[k], c[k + 1]) < 1500:
            tiles[tkey(x, y)].lines.append((8, H_ * 10 + (0 if tw[k] else 10000) + (0 if tw[k + 1] else 20000), np.array([c[k], c[k + 1]]))); nspan += 1
log('power towers', npt, 'spans', nspan, 'osm tower points', len(_tw))
# 헬기장(Overture infra airport/helipad, OSM aeroway=helipad): 대부분 고층 옥상 비상 헬기장. 점 24: 이름 = 반지름 m(면적 기준, 4~11m), 값 = 방향(도)×100(면의 최소 사각형 변).
# 화면이 그 자리 건물 옥상(bldAt) 위에, 건물이 없으면 땅 위에 H 표시를 깐다
nheli = 0
for g, r in zip(g_pw, r_pw):
    if r['class'] != 'helipad' or g is None: continue
    if g.geom_type in ('Polygon', 'MultiPolygon'):
        c = g.representative_point(); rad = min(11.0, max(4.0, 0.8 * math.sqrt(g.area / math.pi)))
        e = np.asarray(g.minimum_rotated_rectangle.exterior.coords); a_ = math.degrees(math.atan2(e[1][1] - e[0][1], e[1][0] - e[0][0])) % 90
    elif g.geom_type == 'Point': c = g; rad = 7.0; a_ = 0.0
    else: continue
    if not _in_ext(c.x, c.y): continue
    tiles[tkey(c.x, c.y)].pts.append((24, f'{rad:.1f}', float(c.x), float(c.y), int(a_ * 100))); nheli += 1
log('helipads', nheli)
# 분수(OSM amenity=fountain 면): 물(면 1)로 칠한다. '바닥분수'(평소엔 마른 바닥)와 15m² 미만은 뺀다
nfount = 0
for g, r in zip(g_pw, r_pw):
    if r['class'] != 'fountain' or g is None or g.geom_type not in ('Polygon', 'MultiPolygon') or g.area < 15: continue
    if '바닥' in str((r['names'] or {}).get('primary') or ''): continue
    if HAN_W.intersection(g).area > 0.3 * g.area: continue  # 한강 위 분수(반포대교 달빛무지개분수)는 강물 위에 밝은 띠만 남겼다
    add_area(g, 1); nfount += 1
log('fountains', nfount)
# 한강버스 선착장 → 점 25: 이름 '이름|길이|폭|연결다리 끝 dx|dy', 값 = 긴 변 방향(도)×100. 연결다리는 가운데에서 가장 가까운 한강 물가(HAN_W 경계)로
from shapely.ops import nearest_points
for g, nm in HB_TERM:
    c = g.centroid; e = np.asarray(g.minimum_rotated_rectangle.exterior.coords)
    s1, s2 = e[1] - e[0], e[2] - e[1]; L1, L2 = math.hypot(*s1), math.hypot(*s2)
    lv, L, Wd = (s1, L1, L2) if L1 >= L2 else (s2, L2, L1)
    a = math.degrees(math.atan2(lv[1], lv[0])) % 180
    b = nearest_points(HAN_W.boundary, c)[0]
    tiles[tkey(c.x, c.y)].pts.append((25, f'{nm}|{L:.1f}|{Wd:.1f}|{b.x - c.x:.1f}|{b.y - c.y:.1f}', float(c.x), float(c.y), int(a * 100)))
log('hangang bus terminals', len(HB_TERM), [n for _, n in HB_TERM])
# 잔교·부두(OSM man_made=pier 면): 물 위 데크(면 26, 물 위에 칠함)
npier = 0
for g, r in zip(g_pw, r_pw):
    if r['class'] == 'pier' and g is not None and g.geom_type in ('Polygon', 'MultiPolygon') and g.area > 20: add_area(g, 26); npier += 1
log('piers', npier)
# 성곽(OSM barrier=city_wall: 한양도성·수원화성·남한산성 …): 선 kind 9, wdm = 성벽 높이×10(태그 3~8m, 없으면 5m).
# 선 방향을 '바깥이 왼쪽'으로 맞춘다(화면이 왼쪽에 여장을 올림): 3km 안 성곽 점들의 무게중심에서 먼 쪽이 바깥.
# 차 길(보도 포함 폭)이 지나는 자리와 전통 건물(성문 문루) 자리는 비운다(성벽이 길·성문을 막지 않게)
_cw = [(g, r) for g, r in zip(g_pw, r_pw) if r['class'] == 'city_wall' and g is not None and g.geom_type in ('LineString', 'MultiLineString')]
_cwp = np.array([q for g, _ in _cw for q in shapely.segmentize(g, 50).coords[:]] if _cw else np.zeros((0, 2)))[:, :2] if _cw else np.zeros((0, 2))
_hbt2 = STRtree(HERIT_BLD) if HERIT_BLD else None; ncw = 0
for g, r in _cw:
    tg = dict(r['source_tags'] or [])
    try: hh = float(str(tg.get('height', '')).replace('m', '').strip())
    except ValueError: hh = 0
    hh = min(8.0, max(3.0, hh)) if hh else 5.0
    for ln in getattr(g, 'geoms', [g]):
        if ln.length < 3: continue
        c = np.asarray(ln.coords)[:, :2]; m = c.mean(axis=0)
        near = _cwp[np.hypot(*(_cwp - m).T) < 3000]; ctr = near.mean(axis=0) if len(near) > 4 else m
        d = np.diff(c, axis=0); mid = (c[:-1] + c[1:]) / 2; nl = np.column_stack([-d[:, 1], d[:, 0]])  # 왼쪽 법선
        if np.sum(np.einsum('ij,ij->i', nl, mid - ctr)) < 0: ln = shapely.LineString(c[::-1])  # 왼쪽이 안쪽이면 뒤집는다
        cut = []
        ri = car_tree.query(ln.buffer(12))
        if len(ri): cut.append(shapely.union_all([_car[j][0].buffer({1: 11, 2: 11, 3: 12, 4: 9, 5: 7, 6: 5, 7: 4.5, 8: 4, 9: 3.6}.get(_car[j][1], 4) / 2 + 1.5) for j in ri]))
        if _hbt2 is not None:
            bi = _hbt2.query(ln, predicate='intersects')
            if len(bi): cut.append(shapely.union_all([HERIT_BLD[j].buffer(0.4) for j in bi]))
        wall = ln.difference(shapely.union_all(cut)) if cut else ln
        for q in getattr(wall, 'geoms', [wall]):
            if q.geom_type != 'LineString' or q.length < 3: continue
            pts = np.asarray(shapely.segmentize(q, 30).coords)[:, :2]; tk = [tkey(x, y) for x, y in pts]; st = 0
            for i in range(1, len(pts)):
                if tk[i] != tk[st] or i == len(pts) - 1:
                    if _in_ext(*pts[st]): tiles[tk[st]].lines.append((9, int(hh * 10), pts[st:i + 1]))
                    st = i
            ncw += q.length
log('city walls m', round(ncw))
del _cw, _cwp
del g_pw, r_pw, _tw, _twt

# ---------------------------------------------------------------- 길 끝 높이 마지막 맞추기(road_z.unify_nodes, build_route.py 도 같은 규칙)
# 모든 높이 보정이 끝난 뒤 한 점(0.1m 격자, 화면 길 그래프와 같은 키)에 모인 길 끝 높이가 다르면 NPC 차가 점프하고 길이 계단이 됐다
_items, _ref = [], []
for _tk, _t in tiles.items():
    for _k, (cls, fl, nm, pts, z) in enumerate(_t.roads):
        P2 = np.asarray(pts)[:, :2]
        _items.append([P2, None if z is None else np.asarray(z, dtype=float), fl, cls,
                       (round(P2[0][0] * 10), round(P2[0][1] * 10)), (round(P2[-1][0] * 10), round(P2[-1][1] * 10))]); _ref.append((_tk, _k))
road_z.unify_nodes(_items, H, log)
for it, (_tk, _k) in zip(_items, _ref):
    cls, fl, nm, pts, z = tiles[_tk].roads[_k]
    pts = np.asarray(pts)
    if len(it[0]) != len(pts) or not np.array_equal(it[0], pts[:, :2]):
        pts = it[0] if pts.shape[1] == 2 else np.column_stack([it[0], np.zeros(len(it[0]))])
    tiles[_tk].roads[_k] = (cls, fl, nm, pts, it[1] if z is not None else None)
del _items, _ref

# ---------------------------------------------------------------- encode packs
def enc_pts(buf, pts, ox, oy, z=None):  # pts 에 셋째 열(점별 넓힘)이 있으면 같이 걸러 넷째 값으로 돌려준다
    ex = pts[:, 2] if pts.shape[1] > 2 else None; pts = pts[:, :2]
    q = np.round((pts - (ox, oy)) * 10).astype(np.int64)
    d = np.diff(q, axis=0, prepend=[[0, 0]])
    if len(d) > 1:
        keep = np.ones(len(d), bool); keep[1:] = np.any(d[1:] != 0, axis=1)
        if not keep.all():
            q = q[keep]; d = np.diff(q, axis=0, prepend=[[0, 0]])
            if z is not None: z = np.asarray(z)[keep]
            if ex is not None: ex = ex[keep]
    if np.abs(d).max() > 32767 or np.abs(q[0]).max() > 32767:
        return None
    if ex is not None: return d.astype('<i2'), q, z, ex
    return (d.astype('<i2'), q) if z is None else (d.astype('<i2'), q, z)

packs = collections.defaultdict(dict)
for tk in tiles:
    if XMIN <= tk[0] * TS < XMAX and YMIN <= tk[1] * TS < YMAX:
        packs[(tk[0] // PACK, tk[1] // PACK)][tk] = tiles[tk]
index = {}
total = 0
for pk, tl in packs.items():
    names = {}; nlist = []
    def nid(s):
        if not s: return 0
        if s not in names: names[s] = len(nlist) + 1; nlist.append(s)
        return names[s]
    body = bytearray(); toff = {}
    for (tx, ty), t in tl.items():
        ox, oy = tx * TS, ty * TS
        b = bytearray()
        recs = []
        ext = getattr(t, 'ext', {})
        for ri, (cls, fl, nm, pts, z) in enumerate(t.roads):
            ex = ext.get(ri)
            e = enc_pts(b, np.column_stack([pts, ex]) if ex is not None else pts, ox, oy, z)
            if e is None or len(e[0]) < 2: continue
            d, qq = e[0], e[1]
            if z is not None: z = e[2]
            if z is None: fl &= ~33  # 높이 없으면 높이 표시도 없앤다(parseTile 이 fl&33 으로 읽음)
            if ex is not None: fl |= 64; ex = e[3]
            r = struct.pack('<BBIH', cls, fl, nid(nm), len(d)) + d.tobytes()
            if z is not None: r += np.round(np.asarray(z) * 10).astype('<i2').tobytes()
            if ex is not None: r += np.clip(np.round(ex / 0.2), -127, 127).astype('i1').tobytes()  # 64: 점별 가운데 쪽 넓힘(왼쪽 +, 0.2m)
            recs.append(r)
        b += struct.pack('<I', len(recs)) + b''.join(recs)
        recs = []
        last_ok = False
        for bi_, (h, kind, lab, ext) in enumerate(t.blds):
            if lab == '' and not last_ok: continue  # 앞 건물이 빠졌으면 그 구멍도 뺀다(다른 건물에 붙지 않게)
            e = enc_pts(b, ext, ox, oy)
            if e is None or len(e[0]) < 3:
                if lab != '': last_ok = False
                continue
            if lab != '': last_ok = True
            if bi_ in t.lift: lab = f'\x02{t.lift[bi_]:.1f}|{lab}'  # 공중 건물: 이름 앞 '\x02바닥높이|'(parseTile 이 떼어 b.lift)
            recs.append(struct.pack('<HBIH', min(65535, int(h * 10)), kind, nid(lab), len(e[0])) + e[0].tobytes())
        b += struct.pack('<I', len(recs)) + b''.join(recs)
        recs = []
        for kind, rings in t.areas:
            rr = []
            for ring in rings:
                e = enc_pts(b, ring, ox, oy)
                if e is None or len(e[0]) < 3: continue
                rr.append(struct.pack('<H', len(e[0])) + e[0].tobytes())
            if rr: recs.append(struct.pack('<BH', kind, len(rr)) + b''.join(rr))
        b += struct.pack('<I', len(recs)) + b''.join(recs)
        recs = []
        for kind, wdm, pts in t.lines:
            e = enc_pts(b, pts, ox, oy)
            if e is None or len(e[0]) < 2: continue
            recs.append(struct.pack('<BHH', kind, wdm, len(e[0])) + e[0].tobytes())
        b += struct.pack('<I', len(recs)) + b''.join(recs)
        recs = []
        for kind, nm, x, y, hh in t.pts:
            qx, qy = round((x - ox) * 10), round((y - oy) * 10)
            if abs(qx) > 32767 or abs(qy) > 32767: continue
            recs.append(struct.pack('<BIhhH', kind, nid(nm), qx, qy, hh))
        b += struct.pack('<I', len(recs)) + b''.join(recs)
        toff[f'{tx}_{ty}'] = [len(body), len(b)]
        body += b
    hdr = json.dumps({'names': nlist, 'tiles': toff}, ensure_ascii=False, separators=(',', ':')).encode()
    fn = f'p_{pk[0]}_{pk[1]}.bin'
    with gzip.open(f'{OUT}/{fn}', 'wb', 9) as f:
        f.write(struct.pack('<I', len(hdr)) + hdr + bytes(body))
    sz = os.path.getsize(f'{OUT}/{fn}'); total += sz
    index[f'{pk[0]}_{pk[1]}'] = sz
log('packs', len(packs), 'total bytes', total)
meta = {'lat0': LAT0, 'lon0': LON0, 'kx': KX, 'ky': KY, 'ts': TS, 'pack': PACK,
        'xmin': XMIN, 'xmax': XMAX, 'ymin': YMIN, 'ymax': YMAX, 'packs': index,
        'source': 'Overture Maps Foundation release 2026-11-18.0 (OpenStreetMap contributors, ODbL et al.); terrain: AWS Terrain Tiles (Mapzen terrarium); 행정동 경계: 통계청 SGIS(KOGL Type 1) via github.com/vuski/admdongkor (CC BY 4.0)'}
import hbus_route  # 한강버스 운항 노선·선착장(index.html HBUS)
try: meta['hbus'] = hbus_route.route()
except Exception as e: log('hbus route failed', e)
json.dump(meta, open(f'{OUT}/meta.json', 'w', encoding='utf-8'), ensure_ascii=False)

# ---------------------------------------------------------------- overview map
MPP = 10
OW, OH = (XMAX - XMIN) // MPP, (YMAX - YMIN) // MPP
log('overview', OW, OH)
# hillshade from dem
dzdx = np.gradient(dem, STEP, axis=1); dzdy = np.gradient(dem, STEP, axis=0)
az, alt = math.radians(315), math.radians(40)
slope = np.arctan(np.hypot(dzdx, dzdy) * 1.5); aspect = np.arctan2(dzdy, -dzdx)
hs = np.sin(alt) * np.cos(slope) + np.cos(alt) * np.sin(slope) * np.cos(az - math.pi / 2 + aspect)
hs = np.clip(hs, 0, 1)
hsimg = Image.fromarray((hs[::-1] * 255).astype(np.uint8)).resize((OW, OH), Image.BILINEAR)
# 밝은 지도 앱 톤. 색은 index.html 의 MAP_BG·MAP_AREA·MAP_ROAD 와 맞춘다(미니맵·전체 지도 확대 타일과 이어져 보이게).
hx = lambda h: tuple(int(h[i:i + 2], 16) for i in (1, 3, 5))
BG = hx('#f2efe9')
img = Image.new('RGB', (OW, OH), BG)
dr = ImageDraw.Draw(img)
COL = {k: hx(v) for k, v in {1: '#aad3f2', 2: '#cfe6c0', 3: '#dcefd2', 4: '#c4e5b4', 5: '#eeeae3', 6: '#f6e9e4', 7: '#ebe8ef', 8: '#bfe3b9',
       9: '#eef0d9', 10: '#d6e5cc', 11: '#f6eed6', 12: '#f7e3e3', 13: '#e5e2da', 14: '#cdeabc', 15: '#ebe8e3', 16: '#e6e3de', 17: '#e9e5dc',
       18: '#f3ead0', 19: '#ebe5d9', 20: '#d5e8c6', 21: '#d3eac4', 22: '#e2e0dc', 23: '#cfe8cf', 24: '#efe3c4'}.items()}
for _k in range(40, 72): COL[_k] = hx(['#e6d5b4', '#bfe3b9', '#e8c3b4', '#dde1e6'][(_k - 40) % 4])  # 운동장: 흙·초록·빨강·포장
ORDER = [17, 9, 20, 3, 2, 5, 21, 22, 6, 7, 16, 13, 19, 11, 12, 15, 10, 14, 4, 8, 23, 24] + [40 + s * 4 + f for s in (7, 2, 0, 5, 1, 3, 4) for f in range(4)] + [1]
def P(xy):
    return [((x - XMIN) / MPP, (YMAX - y) / MPP) for x, y in xy]
for kind in ORDER:
    for t in tiles.values():
        for k, rings in t.areas:
            if k != kind: continue
            dr.polygon(P(rings[0]), fill=COL[k])
            for hole in rings[1:]:
                if kind == 1: dr.polygon(P(hole), fill=BG)
for t in tiles.values():
    for k, wdm, pts in t.lines:
        if k == 1: dr.line(P(pts), fill=COL[1], width=max(1, int(wdm / 10 / MPP * 2)))
# 도로: [채움, 테두리, 폭 px]. 큰 길만 테두리, 테두리를 먼저 다 깐 뒤 채움.
RS = {1: ('#f8a35b', '#d9823f', 4), 2: ('#fbbd6e', '#dc9a4b', 4), 3: ('#ffd98c', '#e0b35c', 3), 4: ('#fff6d6', '#d6c48e', 2),
      5: ('#ffffff', None, 2), 6: ('#ffffff', None, 1), 7: ('#ffffff', None, 1), 8: ('#ffffff', None, 1), 9: ('#ffffff', None, 1)}
for pas in (0, 1):
    for lvl in [9, 8, 7, 6, 5, 4, 3, 2, 1]:
        fill, edge, w = RS[lvl]
        if pas == 0 and not edge: continue
        for t in tiles.values():
            for cls, fl, nm, pts, z in t.roads:
                if cls != lvl or (fl & 2): continue
                dr.line(P(pts), fill=hx(edge) if pas == 0 else hx(fill), width=w + 2 if pas == 0 else w)
for t in tiles.values():
    for cls, fl, nm, pts, z in t.roads:
        if cls in (21, 22) and not (fl & 2): dr.line(P(pts), fill=(160, 166, 172), width=1)
# 산 그림자는 옅게: 평지는 그대로(1.0), 그늘진 사면만 어둡게
flat = math.sin(alt)
shade = np.clip(1 + 0.3 * (np.asarray(hsimg).astype(np.float32) / 255 - flat), 0.84, 1.05)
arr = np.asarray(img).astype(np.float32) * shade[..., None]
Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8)).save(f'{OUT}/overview.jpg', quality=84, optimize=True)
log('overview written', os.path.getsize(f'{OUT}/overview.jpg'))

# ---------------------------------------------------------------- routing graph (길찾기·자율주행, tools/build_route.py)
sys.path.insert(0, str(ROOT / 'tools')); import build_route
build_route.run(globals())

# ---------------------------------------------------------------- named bridge footprints (separate script, needs raw/infra.parquet)
import runpy
runpy.run_path(str(ROOT / 'tools' / 'build_bridges.py'), run_name='__main__')
