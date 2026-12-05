"""국토부 실거래가(data.go.kr RTMS) 수집 → raw/rtms/{ds}/{구코드}_{YYYYMM}.json.gz

키는 프로젝트 루트의 .env(또는 .env.txt) 의 DATA_GO_KR_KEY 에서 읽고, 화면·파일 어디에도 남기지 않는다.
사용: .venv/Scripts/python tools/fetch_rtms.py [개월수=36] [데이터셋,...]
  데이터셋: apt_trade(아파트 매매 상세) apt_rent(아파트 전월세) offi_trade(오피스텔 매매) offi_rent(오피스텔 전월세)
이미 받은 달은 건너뛰고, 최근 2개월은 신고 지연(계약 후 30일 이내 신고) 때문에 매번 다시 받는다.
개발계정 트래픽은 API별 하루 1만 건. 서울 25개 구 + 경기 18개 시·구 × 36개월 ≈ 1550건/데이터셋.
"""
import concurrent.futures as cf, datetime, gzip, json, os, re, sys, time, urllib.parse, urllib.request
import xml.etree.ElementTree as ET

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, 'raw', 'rtms')
BASE = 'https://apis.data.go.kr/1613000/'
DATASETS = {
    'apt_trade': 'RTMSDataSvcAptTradeDev/getRTMSDataSvcAptTradeDev',
    'apt_trade_basic': 'RTMSDataSvcAptTrade/getRTMSDataSvcAptTrade',  # 상세가 안 될 때 대체
    'apt_rent': 'RTMSDataSvcAptRent/getRTMSDataSvcAptRent',
    'offi_trade': 'RTMSDataSvcOffiTrade/getRTMSDataSvcOffiTrade',
    'offi_rent': 'RTMSDataSvcOffiRent/getRTMSDataSvcOffiRent',
}
SEOUL_GU = {
    '11110': '종로구', '11140': '중구', '11170': '용산구', '11200': '성동구', '11215': '광진구', '11230': '동대문구',
    '11260': '중랑구', '11290': '성북구', '11305': '강북구', '11320': '도봉구', '11350': '노원구', '11380': '은평구',
    '11410': '서대문구', '11440': '마포구', '11470': '양천구', '11500': '강서구', '11530': '구로구', '11545': '금천구',
    '11560': '영등포구', '11590': '동작구', '11620': '관악구', '11650': '서초구', '11680': '강남구', '11710': '송파구',
    '11740': '강동구',
}
# 지도 범위(tools/region.py) 안의 경기 시·구 — 1기 신도시(분당·일산·평촌·산본·중동)와 그 사이
GG_GU = {
    '41131': '성남시 수정구', '41133': '성남시 중원구', '41135': '성남시 분당구', '41171': '안양시 만안구', '41173': '안양시 동안구',
    '41192': '부천시 원미구', '41194': '부천시 소사구', '41196': '부천시 오정구', '41190': '부천시',  # 41190: 2023년까지 부천 통합 코드(2024년 구 부활)
    '41210': '광명시', '41281': '고양시 덕양구', '41285': '고양시 일산동구', '41287': '고양시 일산서구', '41290': '과천시', '41310': '구리시',
    '41410': '군포시', '41430': '의왕시', '41450': '하남시',
    # 2026-12-05 범위 확장(수원·인천): 수원 4구, 안산·시흥·김포·용인·남양주·의정부·광주·파주·화성 일부
    '41111': '수원시 장안구', '41113': '수원시 권선구', '41115': '수원시 팔달구', '41117': '수원시 영통구',
    '41271': '안산시 상록구', '41273': '안산시 단원구', '41390': '시흥시', '41570': '김포시',
    '41461': '용인시 처인구', '41463': '용인시 기흥구', '41465': '용인시 수지구', '41360': '남양주시', '41150': '의정부시', '41610': '광주시', '41480': '파주시',
    '41591': '화성시 만세구', '41593': '화성시 효행구', '41590': '화성시',  # 41590: 2026년 구 설치 전 화성 통합 코드
}
# 인천(2026-07 행정체제 개편: 중구·동구 → 제물포구·영종구, 서구 → 서해구·검단구). 28110·28140·28260 은 개편 전 거래 코드
IC_GU = {
    '28125': '제물포구', '28177': '미추홀구', '28185': '연수구', '28200': '남동구', '28237': '부평구', '28245': '계양구', '28275': '서해구', '28290': '검단구',
    '28110': '중구', '28140': '동구', '28260': '서구',
}
# 옛 통합·개편 전 코드 → 지금 구 코드들(법정동 이름으로 나눠 붙이고, 모르면 첫 번째)
OLD_LAWD = {'41190': ('41192', '41194', '41196'), '41590': ('41591', '41593', '41595', '41597'),
            '28110': ('28125', '28155'), '28140': ('28125',), '28260': ('28275', '28290')}
ALL_GU = {**SEOUL_GU, **GG_GU, **IC_GU}


def load_key():
    for fn in ('.env', '.env.txt'):
        p = os.path.join(ROOT, fn)
        if not os.path.exists(p): continue
        for line in open(p, encoding='utf-8-sig'):
            if line.startswith('DATA_GO_KR_KEY='):
                k = line.split('=', 1)[1].strip().strip('"\'')
                return urllib.parse.unquote(k) if '%' in k else k
    return ''


KEY = load_key()


class ApiError(Exception):
    pass


def call(ds, lawd, ymd, page, rows=1000):
    q = urllib.parse.urlencode({'serviceKey': KEY, 'LAWD_CD': lawd, 'DEAL_YMD': ymd, 'numOfRows': rows, 'pageNo': page})
    with urllib.request.urlopen(BASE + DATASETS[ds] + '?' + q, timeout=60) as r:
        body = r.read()
    root = ET.fromstring(body)
    err = root.findtext('.//errMsg') or root.findtext('.//returnAuthMsg')
    code = root.findtext('.//resultCode')
    if err or (code and code not in ('00', '000')):
        raise ApiError(f"{err or ''} {root.findtext('.//returnReasonCode') or code} {root.findtext('.//resultMsg') or ''}".strip())
    items = [{c.tag: (c.text or '').strip() for c in it} for it in root.iter('item')]
    return items, int(root.findtext('.//totalCount') or 0)


def fetch_month(ds, lawd, ymd):
    out = []
    for page in range(1, 100):
        for attempt in range(4):
            try:
                items, total = call(ds, lawd, ymd, page)
                break
            except ApiError as e:
                # 키 문제는 재시도해도 소용없다
                if re.search('SERVICE_KEY|LIMITED|NOT_REGISTERED|DEADLINE', str(e)): raise
                if attempt == 3: raise
            except Exception:
                if attempt == 3: raise
            time.sleep(1.5 * (attempt + 1))
        out += items
        if len(out) >= total or not items: break
    return out


def months(n):
    d = datetime.date.today().replace(day=1)
    res = []
    for _ in range(n):
        res.append(d.strftime('%Y%m'))
        d = (d - datetime.timedelta(days=1)).replace(day=1)
    return res


def main():
    if not KEY:
        sys.exit('DATA_GO_KR_KEY 가 .env(.env.txt) 에 없습니다.')
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 36
    dss = sys.argv[2].split(',') if len(sys.argv) > 2 else ['apt_trade', 'apt_rent', 'offi_trade', 'offi_rent']
    ms = months(n)
    fresh = set(ms[:2])
    jobs = []
    for ds in dss:
        os.makedirs(os.path.join(OUT, ds), exist_ok=True)
        for lawd in ALL_GU:
            for ymd in ms:
                fn = os.path.join(OUT, ds, f'{lawd}_{ymd}.json.gz')
                if os.path.exists(fn) and ymd not in fresh: continue
                jobs.append((ds, lawd, ymd, fn))
    print(f'{len(jobs)} 건 요청 예정 ({", ".join(dss)}, {ms[-1]}~{ms[0]})', flush=True)
    done = fail = rec = 0
    dead = set()  # 키 오류가 난 데이터셋은 더 부르지 않는다

    def work(j):
        ds, lawd, ymd, fn = j
        if ds in dead: return j, None, 'skip'
        try:
            items = fetch_month(ds, lawd, ymd)
        except ApiError as e:
            if re.search('SERVICE_KEY|NOT_REGISTERED|LIMITED|HTTP_ERROR', str(e)): dead.add(ds)
            return j, None, str(e)
        except Exception as e:
            return j, None, type(e).__name__ + ' ' + str(e)[:80]
        tmp = fn + '.tmp'
        with gzip.open(tmp, 'wt', encoding='utf-8') as f:
            json.dump(items, f, ensure_ascii=False, separators=(',', ':'))
        os.replace(tmp, fn)
        return j, len(items), None

    errs = {}
    with cf.ThreadPoolExecutor(int(os.environ.get("RTMS_THREADS", 2))) as ex:  # 6 이면 429(요청 과다)로 막힌다
        for j, cnt, err in ex.map(work, jobs):
            if err:
                fail += 1
                if err != 'skip': errs.setdefault(j[0], err)
            else:
                done += 1; rec += cnt
            if (done + fail) % 100 == 0: print(f'  {done + fail}/{len(jobs)} 받음 {rec} 건', flush=True)
    print(f'완료 {done}, 실패 {fail}, 거래 {rec} 건')
    for ds, e in errs.items():
        print(f'  {ds}: {e}')


if __name__ == '__main__':
    main()
