"""OpenStreetMap 철도 노선 relation(지하철·광역철도)과 정차역 노드, 선로 way(모양, 지도에 노선을 그릴 때)를 Overpass API 로 받아 raw/osm_rail.json 에 저장.
build.py 가 역마다 노선(호선) 목록을 붙이는 데 쓴다. 공개 Overpass 서버가 바쁘면 다른 서버로 넘어간다."""
import sys, time, urllib.request, urllib.parse
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from region import W, S, E, N
OUT = Path(__file__).resolve().parents[1] / 'raw' / 'osm_rail.json'
Q = f'''[out:json][timeout:180];
rel[route~"^(subway|light_rail|train|monorail)$"]({S},{W},{N},{E})->.r;
.r out body;
node(r.r);
out;
way(r.r);
out geom;'''
SERVERS = ['https://overpass-api.de/api/interpreter', 'https://maps.mail.ru/osm/tools/overpass/api/interpreter', 'https://overpass.private.coffee/api/interpreter']
for attempt in range(3):
    for url in SERVERS:
        try:
            req = urllib.request.Request(url, data=urllib.parse.urlencode({'data': Q}).encode(), headers={'User-Agent': 'ddareungi-seoul-build/1.0'})
            body = urllib.request.urlopen(req, timeout=240).read()
            if body.lstrip().startswith(b'{') and len(body) > 100000:
                OUT.parent.mkdir(exist_ok=True); OUT.write_bytes(body); print('saved', OUT, len(body)); sys.exit(0)
            print('bad response from', url, len(body))
        except Exception as e:
            print('failed', url, e)
    time.sleep(30 * (attempt + 1))
sys.exit('Overpass 서버에서 받지 못함')
