"""경기 버스 최신 노선(GBIS, 공공데이터포털 '경기도_버스노선 조회' v2) → raw/bus/gbis/

키는 .env(.env.txt) 의 DATA_GO_KR_KEY. 화면·파일·오류 메시지 어디에도 남기지 않는다.
단계(이어 받기 가능, 받은 노선은 건너뜀):
  list      노선 목록: 키워드(숫자·영문·한글 첫 글자) 검색을 합쳐 routes.json  (routeId·번호·유형코드·기종점)
  stations  노선별 경유 정류소(순서·좌표·중앙차로·회차점)      stations/{routeId}.json
  info      노선 상세: 평일·토·일 첫막차, 출퇴근·평시 배차, 회사  info/{routeId}.json      (지도 범위를 지나는 노선만)
  line      노선 실제 운행 경로 좌표                            line/{routeId}.json      (지도 범위를 지나는 노선만)
일일 호출 한도에 걸리면 그 자리에서 멈추고, 다음 날 같은 명령으로 이어 받는다.

  python tools/fetch_gg_routes.py            # 네 단계 차례로
  python tools/fetch_gg_routes.py info line  # 고른 단계만
"""
import csv, json, os, pathlib, re, sys, time, urllib.error, urllib.parse, urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'tools'))
import region

OUT = ROOT / 'raw' / 'bus' / 'gbis'
BASE = 'https://apis.data.go.kr/6410000/busrouteservice/v2/'
MARGIN = 0.01  # 지도 범위 바깥 여유(도)


def load_key():
    for fn in ('.env', '.env.txt'):
        p = ROOT / fn
        if not p.exists(): continue
        for line in p.read_text(encoding='utf-8-sig').splitlines():
            if line.startswith('DATA_GO_KR_KEY='):
                return line.split('=', 1)[1].strip().strip('"\'')
    sys.exit('DATA_GO_KR_KEY 가 .env(.env.txt) 에 없습니다.')


KEY = load_key()
QKEY = urllib.parse.quote(KEY, safe='')
CALLS = 0


class Quota(Exception): pass


def clean(s):
    return str(s).replace(KEY, '***').replace(QKEY, '***')


def call(op, **kw):
    """GBIS v2 한 번 호출 → msgBody(dict, 결과 없으면 {}). 한도 초과면 Quota."""
    global CALLS
    url = BASE + op + '?serviceKey=' + QKEY + '&format=json&' + urllib.parse.urlencode(kw)
    for tri in range(4):
        try:
            CALLS += 1
            raw = urllib.request.urlopen(url, timeout=30).read().decode('utf-8')
            break
        except urllib.error.HTTPError as e:
            body = e.read(400).decode('utf-8', 'replace')
            if 'LIMITED_NUMBER' in body or e.code == 429: raise Quota(op)
            if e.code in (401, 403): sys.exit('%s: %d %s' % (op, e.code, clean(re.sub(r'\s+', ' ', body))[:200]))
            err = 'HTTP %d' % e.code
        except Exception as e:  # 네트워크 끊김 등: 잠깐 쉬고 다시
            err = type(e).__name__
        time.sleep(2 + tri * 3)
    else:
        raise RuntimeError('%s 실패: %s' % (op, err))
    if raw.lstrip().startswith('<'):  # 오류는 XML 로 온다
        if 'LIMITED_NUMBER' in raw: raise Quota(op)
        raise RuntimeError('%s: %s' % (op, clean(re.sub(r'\s+', ' ', raw))[:200]))
    d = json.loads(raw)['response']
    h = d.get('msgHeader') or {}
    rc = int(h.get('resultCode', 0))
    if rc == 4: return {}  # 결과 없음
    if rc == 22: raise Quota(op)
    if rc != 0: raise RuntimeError('%s: resultCode %s %s' % (op, rc, h.get('resultMessage')))
    return d.get('msgBody') or {}


def as_list(x):
    return x if isinstance(x, list) else [x] if x else []


def save(p, obj):
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix('.tmp')
    with open(tmp, 'w', encoding='utf-8', newline='\n') as f: json.dump(obj, f, ensure_ascii=False, separators=(',', ':'))
    os.replace(tmp, p)


def step_list():
    """keyword 는 '포함' 검색. 숫자 10개 + 영문 + 한글 첫 글자(2023 BMS 노선명·검색 결과에서)로 전부 덮는다."""
    p = OUT / 'routes.json'
    done = json.loads(p.read_text(encoding='utf-8')) if p.exists() else {'kw': [], 'routes': {}}
    kws = list('0123456789') + [chr(c) for c in range(ord('A'), ord('Z') + 1)]
    bms = ROOT / 'raw' / 'bus' / 'gg_routes.csv'
    if bms.exists():
        for r in csv.DictReader(open(bms, encoding='cp949')):
            c = r['노선명'][:1]
            if '가' <= c <= '힣' and c not in kws: kws.append(c)
    i = 0
    while i < len(kws):
        kw = kws[i]; i += 1
        if kw in done['kw']: continue
        for r in as_list(call('getBusRouteListv2', keyword=kw).get('busRouteList')):
            rid = str(r['routeId']); r['routeName'] = str(r['routeName'])
            done['routes'][rid] = r
            c = r['routeName'][:1]
            if '가' <= c <= '힣' and c not in kws: kws.append(c)
        done['kw'].append(kw); save(p, done)
    print('list: 노선', len(done['routes']), '키워드', len(done['kw']))
    return done['routes']


def routes():
    p = OUT / 'routes.json'
    if not p.exists(): sys.exit('먼저 list 단계를 받으세요.')
    return json.loads(p.read_text(encoding='utf-8'))['routes']


def in_map(rid):
    p = OUT / 'stations' / (rid + '.json')
    if not p.exists(): return False
    W, S, E, N = region.W - MARGIN, region.S - MARGIN, region.E + MARGIN, region.N + MARGIN
    return any(W <= s['x'] <= E and S <= s['y'] <= N for s in json.loads(p.read_text(encoding='utf-8')) if s.get('x'))


# 지도 범위(region.py)에 걸치는 시·군. 정류소는 이 노선들부터 받는다(일일 한도 1,000회라 며칠에 나눠 받으므로)
NEAR = ('서울', '인천', '수원', '성남', '고양', '부천', '안양', '광명', '과천', '의왕', '군포', '하남', '구리', '남양주', '의정부', '김포', '시흥', '안산', '용인')


def order(R):
    near = lambda r: any(c in (r.get('regionName') or '') for c in NEAR)
    return sorted(R, key=lambda k: (0 if near(R[k]) else 1, k))


def step_each(kind, op, field, only_map):
    R = routes(); n = new = 0
    for rid in order(R):
        p = OUT / kind / (rid + '.json')
        if p.exists(): n += 1; continue
        if only_map and not in_map(rid): continue
        body = call(op, routeId=rid).get(field)
        save(p, body if kind == 'info' else as_list(body))
        n += 1; new += 1
        if new % 200 == 0: print(' ', kind, n, '(호출', CALLS, ')', flush=True)
    tot = len(R) if not only_map else sum(1 for r in R if in_map(r))
    print('%s: %d/%d (이번에 %d)' % (kind, n, tot, new))


STEPS = {
    'list': step_list,
    'stations': lambda: step_each('stations', 'getBusRouteStationListv2', 'busRouteStationList', False),
    'info': lambda: step_each('info', 'getBusRouteInfoItemv2', 'busRouteInfoItem', True),
    'line': lambda: step_each('line', 'getBusRouteLineListv2', 'busRouteLineList', True),
}

if __name__ == '__main__':
    todo = sys.argv[1:] or list(STEPS)
    bad = [s for s in todo if s not in STEPS]
    if bad: sys.exit('모르는 단계: %s (가능: %s)' % (bad, ' '.join(STEPS)))
    try:
        for s in todo: STEPS[s]()
    except Quota as q:
        print('일일 호출 한도에 걸렸습니다(%s). 내일 같은 명령으로 이어 받으세요. 이번 호출 %d' % (q, CALLS))
        sys.exit(2)
    except RuntimeError as e:
        print('멈춤:', clean(e)); sys.exit(1)
    print('끝. 호출', CALLS)
