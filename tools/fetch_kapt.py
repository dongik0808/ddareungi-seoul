"""공동주택관리정보(K-apt) 단지 정보 수집 → raw/kapt/

국토교통부 '공동주택 단지 목록제공 서비스'(AptListService4) 로 시군구별 단지코드를 받고,
'공동주택 상세 정보조회 서비스'(AptBasisInfoServiceV5) 로 단지마다 기본정보(세대수·동수·최고층·사용승인일·난방·시공사·지번 주소)와
상세정보(지상·지하 주차대수·승강기·전기차 충전기·지하철역)를 받는다. 키는 .env(.env.txt) 의 DATA_GO_KR_KEY (fetch_rtms.py 와 같음, 화면에 찍지 않음).
이미 받은 단지는 건너뛴다(raw/kapt/{단지코드}.json). 개발계정은 API 별 하루 1만 건이라 상세(2건/단지)는 5천 단지까지.
  .venv/Scripts/python tools/fetch_kapt.py
"""
import concurrent.futures as cf, json, os, sys, time, urllib.error, urllib.parse, urllib.request
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from fetch_rtms import KEY, ALL_GU, OLD_LAWD

OUT = Path(__file__).resolve().parents[1] / 'raw' / 'kapt'
STOP = []  # 한도 초과·키 문제면 멈춘다(내일 다시 실행하면 이어서)
BASE = 'https://apis.data.go.kr/1613000/'


class LimitError(Exception):
    pass


def call(path, **q):
    url = BASE + path + '?' + urllib.parse.urlencode({'serviceKey': KEY, **q})
    for attempt in range(5):
        try:
            with urllib.request.urlopen(url, timeout=40) as r:
                d = json.loads(r.read().decode('utf-8'))
            if 'OpenAPI_ServiceResponse' in d:  # 게이트웨이 오류: 04 서버 오류(잠시 뒤 재시도), 22 하루 한도 초과, 30 키 미승인
                h = d['OpenAPI_ServiceResponse']['cmmMsgHeader']; code = str(h.get('returnReasonCode'))
                if code in ('22', '30', '12'): raise LimitError(f"{code} {h.get('errMsg')}")
                if attempt == 4: raise RuntimeError(f"{code} {h.get('errMsg')}")
                time.sleep(10 * (attempt + 1)); continue
            h = d['response']['header']
            if h.get('resultCode') not in ('00', '000'): raise RuntimeError(f"{h.get('resultCode')} {h.get('resultMsg')}")
            return d['response']['body']
        except urllib.error.HTTPError as e:
            if e.code in (401, 403): raise RuntimeError(f'HTTP {e.code} (키 미승인?)')
            if attempt == 4: raise RuntimeError(f'HTTP {e.code}')
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as e:
            if attempt == 4: raise RuntimeError(type(e).__name__)
        time.sleep(2 * (attempt + 1))


def main():
    if not KEY: sys.exit('DATA_GO_KR_KEY 가 .env(.env.txt) 에 없습니다.')
    OUT.mkdir(parents=True, exist_ok=True)
    lst_fn = OUT / 'list.json'
    lst = json.loads(lst_fn.read_text(encoding='utf-8')) if lst_fn.exists() else {}
    for sgg in ALL_GU:
        if sgg in OLD_LAWD or sgg in lst: continue  # 옛 통합·개편 전 코드(부천 41190, 화성 41590, 인천 중·동·서구)는 목록 서비스에 없다
        items, page = [], 1
        while True:
            b = call('AptListService4/getSigunguAptList4', sigunguCode=sgg, numOfRows=1000, pageNo=page)
            got = b.get('items') or []
            if isinstance(got, dict): got = got.get('item') or []
            if isinstance(got, dict): got = [got]
            items += got
            if len(items) >= int(b.get('totalCount') or 0) or not got: break
            page += 1
        lst[sgg] = items
        lst_fn.write_text(json.dumps(lst, ensure_ascii=False), encoding='utf-8')
        print(f'  목록 {ALL_GU[sgg]} {len(items)} 단지', flush=True)
    codes = [it['kaptCode'] for v in lst.values() for it in v if it.get('kaptCode')]
    todo = [c for c in codes if not (OUT / f'{c}.json').exists()]
    print(f'단지 {len(codes)} 곳, 상세 받을 곳 {len(todo)}', flush=True)

    def work(code):
        if STOP: return code, 'stop'
        time.sleep(float(os.environ.get('KAPT_DELAY', 0.3)))
        try:
            bass = call('AptBasisInfoServiceV5/getAphusBassInfoV5', kaptCode=code).get('item') or {}
            dtl = call('AptBasisInfoServiceV5/getAphusDtlInfoV5', kaptCode=code).get('item') or {}
        except LimitError as e:
            STOP.append(str(e)); return code, str(e)
        except Exception as e:
            return code, str(e)
        (OUT / f'{code}.json').write_text(json.dumps({'bass': bass, 'dtl': dtl}, ensure_ascii=False), encoding='utf-8')
        return code, None

    done = fail = 0; errs = {}
    with cf.ThreadPoolExecutor(int(os.environ.get('KAPT_THREADS', 1))) as ex:
        for code, err in ex.map(work, todo):
            if err: fail += 1; errs[err] = errs.get(err, 0) + 1
            else: done += 1
            if (done + fail) % 200 == 0: print(f'  {done + fail}/{len(todo)}', flush=True)
    print(f'완료 {done}, 실패 {fail}', errs, ('멈춤: ' + STOP[0]) if STOP else '')


if __name__ == '__main__':
    main()
