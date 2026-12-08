"""수도권 지하철·광역철도 실제 시간표 + 빠른하차 → raw/subway_tt/

공공데이터포털 '서울교통공사_열차시간표'(B553766/schedule) — 서울교통공사 노선만이 아니라 1호선(코레일 구간)·경의·경춘·수인분당·
신분당·공항철도·서해·경강·GTX-A·인천·우이신설·신림·김포·의정부·용인까지 열차별 역 도착·출발 시각, 급행 여부가 있다.
'서울교통공사_빠른하차정보'(B553766/inout) — 방향별로 계단·에스컬레이터·엘리베이터에 가장 가까운 칸-문.
키는 .env(.env.txt) 의 DATA_GO_KR_KEY. 화면·파일·오류 메시지에 남기지 않는다. 받은 조합은 건너뛰고, 일일 한도에서 멈춘다.

  python tools/fetch_subway_tt.py            # lines → tt → exit
  python tools/fetch_subway_tt.py tt         # 고른 단계만
"""
import gzip, json, os, pathlib, re, sys, time, urllib.error, urllib.parse, urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / 'raw' / 'subway_tt'
BASE = 'https://apis.data.go.kr/B553766/'
ROWS = 5000
# 노선 이름 찾기용 검색어(포함 검색). 결과의 실제 lineNm 을 모아 정확한 이름으로 받는다.
SEEDS = ['1호선', '2호선', '3호선', '4호선', '5호선', '6호선', '7호선', '8호선', '9호선', '신분당', '공항', '수인', '분당', '경의', '중앙', '경춘',
         '경강', '서해', 'GTX', '인천', '우이', '신림', '김포', '의정부', '용인', '에버', '자기부상', '신안산', '동북', '대곡', '소사', '일산']
DIRS = ['상행', '하행', '내선', '외선']
WKS = ['평일', '주말']  # '공휴일'·'상시' 는 비어 있다(2026-12 확인) — 휴일은 주말 시간표
FIELDS = ('trainno,trainKnd,upbdnbSe,wkndSe,lineNm,brlnNm,stnCd,stnNo,stnNm,dptreStnNm,arvlStnNm,trainDptreTm,trainArvlTm,'
          'etrnYn,lnkgTrainno,tmprTmtblYn,vldBgngDt,vldEndDt')


def load_key():
    for fn in ('.env', '.env.txt'):
        p = ROOT / fn
        if not p.exists(): continue
        for line in p.read_text(encoding='utf-8-sig').splitlines():
            if line.startswith('DATA_GO_KR_KEY='): return line.split('=', 1)[1].strip().strip('"\'')
    sys.exit('DATA_GO_KR_KEY 가 .env(.env.txt) 에 없습니다.')


KEY = load_key(); QKEY = urllib.parse.quote(KEY, safe=''); CALLS = 0


class Quota(Exception): pass


def clean(s): return str(s).replace(KEY, '***').replace(QKEY, '***')


def call(svc, **kw):
    """→ (totalCount, items). 한도 초과면 Quota."""
    global CALLS
    url = BASE + svc + '?serviceKey=' + QKEY + '&dataType=JSON&' + urllib.parse.urlencode(kw)
    err = ''
    for tri in range(4):
        try:
            CALLS += 1; raw = urllib.request.urlopen(url, timeout=90).read().decode('utf-8'); break
        except urllib.error.HTTPError as e:
            body = e.read(400).decode('utf-8', 'replace')
            if 'LIMITED_NUMBER' in body or e.code == 429: raise Quota(svc)
            if e.code in (401, 403): sys.exit('%s: %d %s' % (svc, e.code, clean(re.sub(r'\s+', ' ', body))[:200]))
            err = 'HTTP %d' % e.code
        except Exception as e: err = type(e).__name__
        time.sleep(3 + tri * 5)
    else: raise RuntimeError('%s 실패: %s' % (svc, err))
    if raw.lstrip().startswith('<'):
        if 'LIMITED_NUMBER' in raw: raise Quota(svc)
        raise RuntimeError('%s: %s' % (svc, clean(re.sub(r'\s+', ' ', raw))[:200]))
    d = json.loads(raw)['response']; rc = str(d['header']['resultCode'])
    if rc in ('22',): raise Quota(svc)
    if rc == '03': return 0, []  # 결과 없음
    if rc not in ('00', '0'): raise RuntimeError('%s: resultCode %s %s' % (svc, rc, d['header'].get('resultMsg')))
    b = d['body']; it = (b.get('items') or {}).get('item') or []
    return int(b.get('totalCount') or 0), it if isinstance(it, list) else [it]


def save_json(p, obj, gz=False):
    p.parent.mkdir(parents=True, exist_ok=True); tmp = p.with_name(p.name + '.tmp')
    data = json.dumps(obj, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
    with open(tmp, 'wb') as f: f.write(gzip.compress(data) if gz else data)
    os.replace(tmp, p)


def step_lines():
    p = OUT / 'lines.json'
    st = json.loads(p.read_text(encoding='utf-8')) if p.exists() else {'seeds': [], 'lines': []}
    for s in SEEDS:
        if s in st['seeds']: continue
        names = set()
        for d in ('상행', '내선'):
            _, it = call('schedule/getTrainSch', pageNo=1, numOfRows=ROWS, tmprTmtblYn='N', upbdnbSe=d, wkndSe='평일', lineNm=s, selectFields='lineNm')
            names |= {i['lineNm'] for i in it if i.get('lineNm')}
        st['lines'] = sorted(set(st['lines']) | names); st['seeds'].append(s); save_json(p, st)
    print('lines:', ', '.join(st['lines']))
    return st['lines']


def safe(s): return re.sub(r'[^0-9A-Za-z가-힣]+', '_', s)


def step_tt():
    lines = json.loads((OUT / 'lines.json').read_text(encoding='utf-8'))['lines']
    n = 0
    for ln in lines:
        for d in (['내선', '외선', '상행', '하행'] if ln == '2호선' else ['상행', '하행']):  # 2호선 본선은 내선·외선, 성수·신정 지선은 상·하행
            for wk in WKS:
                for tmp in ('N', 'Y'):  # Y = 임시 시간표(행사·공사). 있으면 같이 받아 두고 빌드에서 고른다
                    p = OUT / 'tt' / ('%s_%s_%s_%s.json.gz' % (safe(ln), d, wk, tmp))
                    if p.exists(): continue
                    rows, page, tot = [], 1, None
                    while True:
                        tot, it = call('schedule/getTrainSch', pageNo=page, numOfRows=ROWS, tmprTmtblYn=tmp, upbdnbSe=d, wkndSe=wk, lineNm=ln, selectFields=FIELDS)
                        rows += [i for i in it if i.get('lineNm') == ln]  # 포함 검색이라 다른 노선이 섞일 수 있다
                        if page * ROWS >= tot or not it: break
                        page += 1
                    save_json(p, rows, gz=True); n += 1
                    if rows: print('  %s %s %s %s: %d (전체 %d)' % (ln, d, wk, tmp, len(rows), tot), flush=True)
    print('tt: 이번에 %d 조합, 호출 %d' % (n, CALLS))


def step_exit():
    p = OUT / 'fast_exit.json'
    if p.exists(): print('exit: 이미 있음'); return
    rows, page = [], 1
    while True:
        tot, it = call('inout/getFstExit', pageNo=page, numOfRows=ROWS)
        rows += it
        if page * ROWS >= tot or not it: break
        page += 1
    save_json(p, rows); print('exit:', len(rows))


STEPS = {'lines': step_lines, 'tt': step_tt, 'exit': step_exit}

if __name__ == '__main__':
    if hasattr(sys.stdout, 'reconfigure'): sys.stdout.reconfigure(encoding='utf-8')
    todo = sys.argv[1:] or list(STEPS)
    bad = [s for s in todo if s not in STEPS]
    if bad: sys.exit('모르는 단계: %s (가능: %s)' % (bad, ' '.join(STEPS)))
    try:
        for s in todo: STEPS[s]()
    except Quota as q:
        print('일일 호출 한도에 걸렸습니다(%s). 내일 같은 명령으로 이어 받으세요. 이번 호출 %d' % (q, CALLS)); sys.exit(2)
    except RuntimeError as e:
        print('멈춤:', clean(e)); sys.exit(1)
    print('끝. 호출', CALLS)
