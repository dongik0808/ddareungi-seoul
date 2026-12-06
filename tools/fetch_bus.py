"""버스 원본 파일 받기 → raw/bus/ (키 없이 받는 공개 파일만).

서울: 열린데이터광장 OA-1095 '서울시 버스노선별 정류소 정보'(노선ID·노선명·순번·정류소ID·ARS·이름·경위도, 월별 xlsx) — 가장 최근 것.
인천: 공공데이터포털 15048265 '버스노선별 정류장 현황'(반기), 15134389 '노선별 경유노드'.
전국: 공공데이터포털 15067528 '전국 버스정류장 위치정보'(경기 정류장 위치·이름).
경기: 경기데이터드림 '버스 노선 경유정류소'(공공데이터포털 15124068 이 링크로 넘김).
"""
import json, re, sys, urllib.request, urllib.parse, pathlib
OUT = pathlib.Path(__file__).resolve().parent.parent / 'raw' / 'bus'
OUT.mkdir(parents=True, exist_ok=True)
UA = {'User-Agent': 'Mozilla/5.0'}

def get(url, data=None, headers=None):
    req = urllib.request.Request(url, data=data, headers={**UA, **(headers or {})})
    with urllib.request.urlopen(req, timeout=300) as r:
        return r.read(), r.headers

def seoul(inf='OA-1095', infseq='2', match=r'노선별정류소정보\((\d{8})\)\.xlsx', name='seoul_route_stops.xlsx'):
    page = f'https://data.seoul.go.kr/dataList/{inf}/F/1/datasetView.do'
    h = get(page)[0].decode('utf-8', 'replace')
    best = None
    for m in re.finditer(r"downloadFile\('(\d+)'\)", h):
        t = re.findall(r'>([^<>]*\.(?:csv|xlsx|zip))<', h[max(0, m.start() - 400):m.start()])
        if t and re.search(match, t[-1]):
            d = re.search(match, t[-1]).group(1)
            if not best or d > best[0]: best = (d, m.group(1), t[-1])
    m = re.search(r'name="frmFile".*?name="infSeq" value="(\d+)"', h, re.S)
    if m: infseq = m.group(1)
    print('seoul', inf, best, infseq)
    body, hd = get('https://datafile.seoul.go.kr/bigfile/iot/inf/nio_download.do?&useCache=false',
                   urllib.parse.urlencode({'infId': inf, 'seqNo': '', 'seq': best[1], 'infSeq': infseq}).encode(), {'Referer': page})
    assert body[:2] == b'PK' or name.endswith('.csv'), body[:200]
    (OUT / name).write_bytes(body); (OUT / (name + '.src')).write_text(best[2] + '\n', encoding='utf-8')

def datagokr(pk, name):
    h = get(f'https://www.data.go.kr/data/{pk}/fileData.do')[0].decode('utf-8', 'replace')
    m = re.search(r"fn_fileDataDown\('%s', '(uddi:[^']+)'" % pk, h)
    j = json.loads(get(f'https://www.data.go.kr/tcs/dss/selectFileDataDownload.do?publicDataPk={pk}&publicDataDetailPk={m.group(1)}&fileDetailSn=1')[0])
    body, hd = get(f"https://www.data.go.kr/cmm/cmm/fileDownload.do?atchFileId={j['atchFileId']}&fileDetailSn={j['fileDetailSn']}")
    title = re.search(r'<title>([^<|]*)', h).group(1).strip()
    print('data.go.kr', pk, title, len(body))
    (OUT / name).write_bytes(body); (OUT / (name + '.src')).write_text(title + '\n', encoding='utf-8')

if __name__ == '__main__':
    what = sys.argv[1:] or ['seoul', 'incheon', 'nation']
    if 'seoul' in what:
        seoul()
        seoul('OA-15067', '3', r'정류소위치정보\((\d{8})\)\.xlsx', 'seoul_stops.xlsx')
    if 'incheon' in what:
        datagokr('15048265', 'incheon_route_stops.csv'); datagokr('15134389', 'incheon_route_nodes.csv')
    if 'nation' in what: datagokr('15067528', 'nation_stops.csv')
    if 'info' in what:  # 노선 유형·첫차·막차·배차(서울 노선 정보, 인천 노선 현황)
        seoul('OA-15066', '1', r'노선기본정보\((\d{8})\)\.xlsx', 'seoul_route_info.xlsx')
