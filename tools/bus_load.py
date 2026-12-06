"""raw/bus 원본(서울·경기·인천)을 한 형식으로 읽는다 → routes, stops.

stops: {sid: dict(name, ars, lon, lat, kind)}  kind: 'c' 중앙차로 · 'b' 가로변 버스차로 · 'v' 마을 · '' 일반
routes: [dict(id, name, region('S'|'G'|'I'), type, seq=[sid...], dist=[누적 m 또는 None])]
type: 'trunk'(간선) 'branch'(지선) 'wide'(광역·직행좌석·M·G) 'circ'(순환) 'night'(심야) 'town'(마을) 'seat'(좌석) 'express'(급행간선) 'gg'(경기 일반)
"""
import csv, collections, pathlib, re
import openpyxl
D = pathlib.Path(__file__).resolve().parent.parent / 'raw' / 'bus'

SEOUL_GU = '종로|중구|용산|성동|광진|동대문|중랑|성북|강북|도봉|노원|은평|서대문|마포|양천|강서|구로|금천|영등포|동작|관악|서초|강남|송파|강동'

def seoul_type(n):
    # 서울 버스 번호 체계(2004): 3자리 간선·4자리 지선(9 로 시작하면 광역)·2자리 순환·N 심야·'구이름+숫자' 마을
    if n.startswith('N'): return 'night'
    if re.match(r'^(%s)\d' % SEOUL_GU, n): return 'town'
    if re.match(r'^(TOUR|투어)', n): return 'tour'
    m = re.match(r'^(\d+)', n)
    if not m: return 'other'
    d = m.group(1)
    if len(d) == 2 and d.startswith('0'): return 'circ'
    if len(d) == 3: return 'trunk'
    if len(d) == 4: return 'wide' if d.startswith('9') else 'branch'
    if n.startswith('M') or n.startswith('P'): return 'wide'
    return 'other'

def gg_type(n):
    # 경기: M·G·P(출퇴근)·4자리 직행좌석(1000~9999 중 광역) 빨강. 나머지 시내·좌석·마을은 번호만으로 못 가른다(GBIS routeTypeCd 필요) → 'gg'
    if re.match(r'^(M|G|P)\d', n): return 'wide'
    if re.match(r'^[1-9]\d{3}(-\d+)?[A-Z가-힣]*(\(.*\))?$', n): return 'wide'  # 3000급·3007예약·5002A·5003A(예약) 같은 꼬리 포함
    if n.startswith('N') or '심야' in n: return 'night'
    return 'gg'

def inc_type(n):
    # 인천 체계: 1000·9000번대 광역, 900번대 급행간선, 500번대 지선, 1~87 간선, 좌석 300번대·111 계열
    m = re.match(r'^(\d+)', n)
    if not m: return 'other'
    v = int(m.group(1))
    if 1000 <= v <= 1999 or 9000 <= v <= 9999: return 'wide'
    if 900 <= v <= 999: return 'express'
    if 500 <= v <= 599: return 'branch'
    if 300 <= v <= 399 or v in (103, 111, 112, 710): return 'seat'
    if v <= 99: return 'trunk'
    return 'branch'

def _xlsx(p):
    ws = openpyxl.load_workbook(p, read_only=True).worksheets[0]
    it = ws.iter_rows(values_only=True); hd = next(it)
    return [dict(zip(hd, r)) for r in it]

def load():
    stops, routes = {}, []
    # 전국 정류장(경기 GGB·인천 ICB…): id 앞 3글자 떼면 각 시스템 정류장 id
    inc_ars = {}  # 인천 노선 파일의 정류소아이디(BMS)는 전국 파일 id 와 달라 ARS(모바일 단축번호)로 잇는다
    for r in csv.DictReader(open(D / 'nation_stops.csv', encoding='cp949')):
        if not any(k in r['도시명'] for k in ('서울', '경기', '인천')): continue
        sid = re.sub(r'^[A-Z]+', '', r['정류장번호'])
        stops.setdefault(sid, dict(name=r['정류장명'], ars=r['모바일단축번호'], lon=float(r['경도']), lat=float(r['위도']), kind=''))
        if '인천' in r['도시명'] and r['모바일단축번호'] and (r['관리도시명'] == '인천BIS' or r['모바일단축번호'] not in inc_ars): inc_ars[r['모바일단축번호']] = sid
    for r in csv.DictReader(open(D / 'gg_stops.csv', encoding='cp949')):
        s = stops.get(r['정류장아이디'])
        if s and r['중앙차로여부'] == 'Y': s['kind'] = 'c'
    for r in _xlsx(D / 'seoul_stops.xlsx'):
        k = {'중앙차로': 'c', '가로변시간': 'b', '가로변전일': 'b', '마을버스': 'v', '한강선착장': 'x'}.get(r['정류소타입'], '')
        stops[str(r['NODE_ID'])] = dict(name=r['정류소명'], ars=str(r['ARS_ID'] or ''), lon=float(r['X좌표']), lat=float(r['Y좌표']), kind=k)
    # 서울 노선별 정류소(순번 순)
    by = collections.defaultdict(list); nm = {}
    for r in _xlsx(D / 'seoul_route_stops.xlsx'):
        sid = str(r['NODE_ID']); by[r['ROUTE_ID']].append((int(r['순번']), sid)); nm[r['ROUTE_ID']] = str(r['노선명'])
        if sid not in stops and r['X좌표']:
            stops[sid] = dict(name=r['정류소명'], ars=str(r['ARS_ID'] or ''), lon=float(r['X좌표']), lat=float(r['Y좌표']), kind='')
    for rid, L in by.items():
        L.sort(); routes.append(dict(id='S%s' % rid, name=nm[rid], region='S', type=seoul_type(nm[rid]), seq=[s for _, s in L], dist=None))
    # 경기 BMS
    gname = {r['노선ID']: r['노선명'] for r in csv.DictReader(open(D / 'gg_routes.csv', encoding='cp949'))}
    by = collections.defaultdict(list)
    for r in csv.DictReader(open(D / 'gg_route_stops.csv', encoding='cp949')):
        if r['사용구분'] not in ('', 'Y'): continue
        by[r['노선아이디']].append((int(r['정류장순서']), r['정류장아이디'], float(r['누적거리'] or 0)))
    for rid, L in by.items():
        if rid not in gname: continue
        L.sort(); n = gname[rid]
        routes.append(dict(id='G' + rid, name=n, region='G', type=gg_type(n), seq=[s for _, s, _ in L], dist=[d for _, _, d in L]))
    # 인천(상행·하행을 한 줄로)
    by = collections.defaultdict(list); nm = {}
    for r in csv.DictReader(open(D / 'incheon_route_stops.csv', encoding='utf-8-sig')):
        k = r['노선아이디']; nm[k] = r['노선번호']
        sid = r['정류소아이디'] if r['정류소아이디'] in stops else inc_ars.get(r['정류소번호'], r['정류소아이디'])
        by[k].append((0 if r['상_하행'] == '상행' else 1, int(r['순번']), sid, float(r['정류소간누적거리'] or 0)))
    for rid, L in by.items():
        L.sort(); n = nm[rid]
        routes.append(dict(id='I' + rid, name=n, region='I', type=inc_type(n), seq=[s for *_, s, _ in L], dist=None))
    return routes, stops

if __name__ == '__main__':
    import sys; sys.path.insert(0, str(pathlib.Path(__file__).parent)); import region
    routes, stops = load()
    inb = lambda s: s and region.W <= s['lon'] <= region.E and region.S <= s['lat'] <= region.N
    miss = collections.Counter(); keep = []
    for r in routes:
        ins = [s for s in r['seq'] if inb(stops.get(s))]
        miss[r['region']] += sum(1 for s in r['seq'] if s not in stops)
        if len(ins) >= 2: keep.append((r, len(ins)))
    print('routes', collections.Counter(r['region'] for r in routes), 'stops', len(stops), 'missing stop refs', miss)
    print('in region', len(keep), collections.Counter((r['region'], r['type']) for r, _ in keep).most_common(30))
    used = {s for r, _ in keep for s in r['seq'] if inb(stops.get(s))}
    print('stops used in region', len(used), collections.Counter(stops[s]['kind'] for s in used))
    print('stop-visits in region', sum(n for _, n in keep), 'unique pairs', len({(a, b) for r, _ in keep for a, b in zip(r['seq'], r['seq'][1:]) if inb(stops.get(a)) and inb(stops.get(b))}))
    import random; random.seed(1)
    for r, _ in random.sample(keep, 12): print(r['region'], r['name'], r['type'], len(r['seq']))
