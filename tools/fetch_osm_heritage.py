"""OpenStreetMap 문화재 구역(궁궐·종묘·성문·사찰·왕릉 등) 경계를 Overpass 로 받아 raw/osm_heritage.json 에 저장.
build.py 가 이 구역 안의 낮은 건물을 전통 건축(건물 kind 9: 기와지붕·붉은 벽)으로 그린다.
Overture 에는 경복궁 전각 대부분이 이름·용도·높이 없이 들어 있어 빌라처럼 그려지던 문제를 고치기 위함."""
import sys, time, urllib.request, urllib.parse
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from region import W, S, E, N
OUT = Path(__file__).resolve().parents[1] / 'raw' / 'osm_heritage.json'
B = f'({S},{W},{N},{E})'
Q = f'''[out:json][timeout:180];
(
  wr["historic"~"^(palace|castle|city_gate|fort|monastery|tomb|memorial|temple|shrine|building)$"]{B};
  wr["heritage"]["building"]{B};
  wr["heritage"]["landuse"]{B};
  wr["heritage"]["leisure"]{B};
  wr["amenity"="place_of_worship"]["religion"~"^(buddhist|confucian)$"]{B};
  wr["building"~"^(temple|shrine|hanok|pagoda)$"]{B};
);
out geom;'''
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
