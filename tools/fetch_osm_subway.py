"""지하철 역 안·출구 판단용 OSM 자료를 Overpass 로 받아 raw/osm_subway.json 에 저장.
승강장(railway=platform 등), 역 구역·역사 건물, 출입구(subway_entrance·train_station_entrance), 승강기, 지하상가·지하 실내 구역(level 음수),
광장(place=square·보행 광장 면). build_subway.py 가 읽는다."""
import sys, time, urllib.request, urllib.parse
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from region import W, S, E, N
OUT = Path(__file__).resolve().parents[1] / 'raw' / 'osm_subway.json'
B = f'({S},{W},{N},{E})'
Q = f'''[out:json][timeout:300];
(
  way[railway=platform]{B}; rel[railway=platform]{B};
  way[public_transport=platform][~"^(subway|train|light_rail|monorail)$"~"yes"]{B};
  way[public_transport=station]{B}; rel[public_transport=station]{B};
  way[building=train_station]{B};
  node[railway~"^(subway_entrance|train_station_entrance)$"]{B};
  node[entrance][~"^(subway|railway)$"~"."]{B};
  node[highway=elevator]{B};
  way[shop=mall]{B}; rel[shop=mall]{B};
  way[name~"지하상가|지하쇼핑|지하도상가"]{B}; rel[name~"지하상가|지하쇼핑|지하도상가"]{B};
  way[indoor][level~"^-"]{B};
  way[highway=corridor]{B};
  way[place=square]{B}; rel[place=square]{B};
  way[highway=pedestrian][area=yes]{B}; rel[highway=pedestrian][area=yes]{B}; rel[highway=pedestrian][type=multipolygon]{B};
  way[railway~"^(subway|light_rail|rail)$"][tunnel]{B};
);
out body geom;'''
SERVERS = ['https://overpass-api.de/api/interpreter', 'https://maps.mail.ru/osm/tools/overpass/api/interpreter', 'https://overpass.private.coffee/api/interpreter']
for attempt in range(3):
    for url in SERVERS:
        try:
            req = urllib.request.Request(url, data=urllib.parse.urlencode({'data': Q}).encode(), headers={'User-Agent': 'ddareungi-seoul-build/1.0'})
            body = urllib.request.urlopen(req, timeout=360).read()
            if body.lstrip().startswith(b'{') and len(body) > 100000:
                OUT.parent.mkdir(exist_ok=True); OUT.write_bytes(body); print('saved', OUT, len(body)); sys.exit(0)
            print('bad response from', url, len(body), body[:200])
        except Exception as e:
            print('failed', url, e)
    time.sleep(30 * (attempt + 1))
sys.exit('Overpass 서버에서 받지 못함')
