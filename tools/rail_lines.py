"""역별 지하철 노선 목록: raw/osm_rail.json(OpenStreetMap 노선 relation, tools/fetch_osm_rail.py)의 정차역을
Overture 역 이름·위치에 맞춘다. build.py 가 import 해서 쓴다."""
import json, math, re, os

# 노선 코드 — index.html 의 LINES 표와 같은 코드를 쓴다
def line_code(tags):
    ref, name, route = (tags.get('ref') or '').strip(), tags.get('name') or '', tags.get('route')
    if route == 'subway' and ref in '123456789' and len(ref) == 1 and '인천' not in name: return ref
    for pat, code in [(r'^(AREX|공항철도)$', 'AR'), (r'^GTX-A$', 'GA'), (r'경의', 'GJ'), (r'^경춘$', 'GC'), (r'^서해$', 'WS'),
                      (r'수인', 'SB'), (r'^신분당$', 'SS'), (r'^W$', 'UI'), (r'^Silim$', 'SL'), (r'김포', 'GG'), (r'^(I1|인천1)$', 'I1'), (r'^(I2|인천2)$', 'I2'), (r'^(EV|용인)$', 'EV')]:
        if re.search(pat, ref): return code
    if '우이신설' in name: return 'UI'
    if '신림선' in name: return 'SL'
    return None

def norm(nm):
    nm = re.sub(r'\(.*?\)', '', nm or '').replace(' ', '')
    return nm[:-1] if nm.endswith('역') and len(nm) > 2 else nm
def alts(nm):
    """'총신대입구(이수)' -> {'총신대입구', '이수'}"""
    return {norm(nm)} | {norm(m) for m in re.findall(r'\((.*?)\)', nm or '')} - {''}

ORDER = ['1', '2', '3', '4', '5', '6', '7', '8', '9', 'GJ', 'SB', 'SS', 'AR', 'GA', 'GC', 'WS', 'UI', 'SL', 'GG', 'I1', 'I2', 'EV']

def load_stops(path, proj):
    """[(x, y, 정규화 이름, 코드)] — proj(lon, lat) -> (x, y)"""
    if not os.path.exists(path): return []
    d = json.load(open(path, encoding='utf-8'))
    nodes = {e['id']: e for e in d['elements'] if e['type'] == 'node'}
    out = []
    for r in d['elements']:
        if r['type'] != 'relation': continue
        code = line_code(r.get('tags') or {})
        if not code: continue
        for m in r['members']:
            if m['type'] != 'node' or not m['role'].startswith('stop'): continue
            n = nodes.get(m['ref'])
            if not n: continue
            t = n.get('tags') or {}
            nm = t.get('name') or t.get('name:ko') or ''
            x, y = proj(n['lon'], n['lat'])
            out.append((x, y, alts(nm), code))
    return out

def load_lines(path, proj):
    """노선 코드 → 선로 모양 [[(x, y), ...], ...] (같은 선로 way 는 한 번만). osm_rail.json 에 way geometry 가 있어야 한다."""
    if not os.path.exists(path): return {}
    d = json.load(open(path, encoding='utf-8'))
    ways = {e['id']: e for e in d['elements'] if e['type'] == 'way' and e.get('geometry')}
    out, seen = {}, set()
    for r in d['elements']:
        if r['type'] != 'relation': continue
        code = line_code(r.get('tags') or {})
        if not code: continue
        for m in r['members']:
            if m['type'] != 'way' or (m.get('role') or '') not in ('', 'route', 'forward', 'backward'): continue
            w = ways.get(m['ref'])
            if not w or (code, w['id']) in seen: continue
            seen.add((code, w['id']))
            out.setdefault(code, []).append([proj(g['lon'], g['lat']) for g in w['geometry']])
    return out

def match(stations, stops):
    """stations: [(이름, x, y)] -> 각 역의 노선 코드 목록(ORDER 순).
    정차역마다 이름이 같은 가장 가까운 역(700m 안)에, 없으면 80m 안의 가장 가까운 역에 붙인다(같은 이름의 다른 역 구분: 2호선 신촌 vs 경의선 신촌)."""
    codes = [set() for _ in stations]
    na = [alts(nm) for nm, _, _ in stations]
    for sx, sy, sn, c in stops:
        best = None
        for i, (nm, x, y) in enumerate(stations):
            d = math.hypot(sx - x, sy - y)
            if d < 700 and sn & na[i] and (best is None or d < best[0]): best = (d, i)
        if best is None:
            for i, (nm, x, y) in enumerate(stations):
                d = math.hypot(sx - x, sy - y)
                if d < 80 and (best is None or d < best[0]): best = (d, i)
        if best: codes[best[1]].add(c)
    return [[c for c in ORDER if c in cs] for cs in codes]
