"""OpenStreetMap 지하철 출구(railway=subway_entrance, 출구 번호 ref)를 Overpass 로 받아 raw/osm_exits.json 에 저장.
build.py 가 가까운 역에 붙여 출구 점(점 kind 18)으로 굽고, 화면은 출구 지붕·계단과 번호 표지를, 임장 카드는 가장 가까운 출구까지 걷는 시간을 쓴다."""
import sys, time, urllib.request, urllib.parse
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from region import W, S, E, N
OUT = Path(__file__).resolve().parents[1] / 'raw' / 'osm_exits.json'
Q = f'[out:json][timeout:180];node["railway"="subway_entrance"]({S},{W},{N},{E});out;'
SERVERS = ['https://overpass-api.de/api/interpreter', 'https://maps.mail.ru/osm/tools/overpass/api/interpreter', 'https://overpass.private.coffee/api/interpreter']
for attempt in range(3):
    for url in SERVERS:
        try:
            req = urllib.request.Request(url, data=urllib.parse.urlencode({'data': Q}).encode(), headers={'User-Agent': 'ddareungi-seoul-build/1.0'})
            body = urllib.request.urlopen(req, timeout=240).read()
            if body.lstrip().startswith(b'{') and len(body) > 20000:
                OUT.parent.mkdir(exist_ok=True); OUT.write_bytes(body); print('saved', OUT, len(body)); sys.exit(0)
            print('bad response from', url, len(body))
        except Exception as e:
            print('failed', url, e)
    time.sleep(30 * (attempt + 1))
sys.exit('Overpass 서버에서 받지 못함')
