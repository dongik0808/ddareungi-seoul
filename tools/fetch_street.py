"""보도 시설물 원본 받기 → raw/street/{이름}/ (키 없이 받는 공개 파일만, 자료마다 자기 폴더).

서울 열린데이터광장: 가로수 위치(OA-23040, 연 1회), 교통안전시설물관리시스템(T-GIS) 지주·안전표지·신호등 부착대·횡단보도.
공공데이터포털: 가로등·그늘막·벤치·자전거보관소·쓰레기통·볼라드(구·시마다 있는 것만).
쓰는 법: python tools/fetch_street.py [이름 …]   (빈칸이면 전부, 이미 받은 것은 건너뜀. 다시 받으려면 그 폴더를 지운다)
경기 그늘막(shade_gg)은 경기데이터드림 화면에서만 받을 수 있다:
  NODE_PATH=.pw/node_modules node tools/fetch_gg_bms.js VQG0PVS7598LH63HFQ9A30143187 raw/street/shade_gg/data.csv
안 쓰는 것(변경금지 4유형): 서초구 자전거보관대, 영등포구 볼라드.
"""
import json, re, sys, urllib.parse, pathlib
from concurrent.futures import ThreadPoolExecutor
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from fetch_bus import get
OUT = pathlib.Path(__file__).resolve().parent.parent / 'raw' / 'street'
SEOUL = {  # 이름: (자료 번호, 파일 이름 규칙)
    'tree_seoul': ('OA-23040', r'가로수.*\.xlsx'), 'tgis_pole': ('OA-15539', r'A062.*\.zip'), 'tgis_sign': ('OA-15540', r'A064.*\.zip'),
    'tgis_signal': ('OA-15546', r'A057.*\.zip'), 'tgis_cross': ('OA-23081', r'횡단보도.*\.xlsx'),
    'shade_seoul': ('OA-22309', r'그늘막.*\.xlsx'), 'bin_seoul': ('OA-15069', r'설치정보_20\d{4}\.xlsx'),
}
GOKR = {  # 이름: 공공데이터포털 번호
    'lamp_seoul': 15107934, 'lamp_gwangjin': 15070592,
    'tree_ujb': 15095497, 'tree_kfs': 15120900, 'bench_gwangjin': 15179840,
}

def save(name, title, body):
    d = OUT / name; d.mkdir(parents=True, exist_ok=True)
    ext = '.zip' if body[:2] == b'PK' and not title.lower().endswith('.xlsx') else pathlib.Path(title).suffix or '.csv'
    if body[:2] == b'PK' and b'[Content_Types].xml' in body[:4000]: ext = '.xlsx'
    (d / ('data' + ext)).write_bytes(body); (d / 'src.txt').write_text(title + '\n', encoding='utf-8')
    return f'{name:14} {len(body):>10,}  {title}'

def seoul(name, inf, pat):
    page = f'https://data.seoul.go.kr/dataList/{inf}/F/1/datasetView.do'
    h = get(page)[0].decode('utf-8', 'replace')
    hit = [m for m in re.finditer(r"title=\"([^\"]+)\" onclick=\"javascript:downloadFile\('(\d+)'\)", h) if re.search(pat, m[1])]
    seq = re.search(r'name="frmFile".*?name="infSeq" value="(\d+)"', h, re.S)[1]
    body, _ = get('https://datafile.seoul.go.kr/bigfile/iot/inf/nio_download.do?&useCache=false',
                  urllib.parse.urlencode({'infId': inf, 'seqNo': '', 'seq': hit[0][2], 'infSeq': seq}).encode(), {'Referer': page})
    return save(name, hit[0][1], body)

def gokr(name, pk):
    h = get(f'https://www.data.go.kr/data/{pk}/fileData.do')[0].decode('utf-8', 'replace')
    title = re.search(r'<title>([^<|]*)', h)[1].strip()
    m = re.search(r"fn_fileDataDown\('%s', '(uddi:[^']+)'" % pk, h)
    if not m: return f'{name:14} 파일 없음(다른 사이트로 연결): {title}'
    j = json.loads(get(f'https://www.data.go.kr/tcs/dss/selectFileDataDownload.do?publicDataPk={pk}&publicDataDetailPk={m[1]}&fileDetailSn=1')[0])
    body, _ = get(f"https://www.data.go.kr/cmm/cmm/fileDownload.do?atchFileId={j['atchFileId']}&fileDetailSn={j['fileDetailSn']}")
    lic = re.search(r'이용허락범위[\s\S]{0,400}?(제한 없음|저작자표시[^<]*|공공누리[^<]*|출처표시[^<]*)', h)
    return save(name, title + (' / ' + lic[1].strip() if lic else ''), body)

def one(name):
    if (OUT / name / 'src.txt').exists(): return f'{name:14} 이미 있음'
    try: return seoul(name, *SEOUL[name]) if name in SEOUL else gokr(name, GOKR[name])
    except Exception as e: return f'{name:14} 실패 {type(e).__name__} {e}'

if __name__ == '__main__':
    if hasattr(sys.stdout, 'reconfigure'): sys.stdout.reconfigure(encoding='utf-8')
    with ThreadPoolExecutor(4) as ex:
        for r in ex.map(one, sys.argv[1:] or [*SEOUL, *GOKR]): print(r, flush=True)
