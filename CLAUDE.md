# CLAUDE.md — 따릉이 서울 임장

## 목적
사용자가 서울 부동산 임장(동네 답사)과 도로망 암기를 위해 쓰는 3D 자전거(따릉이) 게임. 실제 도로·건물·지형 재현이 핵심이고, 재미 요소(소리, 미션, 퀴즈)가 그 다음.

## 실행/빌드
- 실행: `cd web && python3 -m http.server 8000`
- 데이터 재생성: `python -m venv .venv && .venv/Scripts/pip install -r requirements.txt` 후
  `PYTHON=$PWD/.venv/Scripts/python bash tools/fetch_all.sh && .venv/Scripts/python tools/build.py` (raw/ 는 git 제외, 다운로드 ~5분, 빌드 ~2분).
  build.py 끝에서 `tools/build_bridges.py`(교량 이름 → `bridges.bin`)도 자동 실행.
  역별 호선은 `raw/osm_rail.json`(OSM 노선 relation, `tools/fetch_osm_rail.py` 가 Overpass 로 받음)을 `tools/rail_lines.py` 가 역 이름·위치에 맞춘다.
- 지도 범위: `tools/region.py` 한 곳(서울 + 1기 신도시: 경도 126.70~127.19, 위도 37.32~37.72). 바꾸면 raw/ 를 지우고 fetch_all.sh 부터 다시.
  DEM 타일 번호도 여기서 계산한다. 원래 서울만 받던 raw 는 `raw/_seoul_v1/` 에 백업.
- 행정동 경계: `raw/admdong/HangJeongDong_ver*.geojson`(통계청 SGIS 기반 admdongkor, 공공누리 1유형·CC BY 4.0, 출처표시 필수).
  Overture 에 성남·부천·과천 등 동 경계가 없어서 동은 전부 이걸 쓰고, Overture locality 는 구·시 이름만 쓴다.
- 브라우저 테스트: Playwright + 설치된 Chrome(`channel: 'chrome'`), three 는 jsDelivr 요청을 로컬 파일로 route. `tools/smoke-test.js` 참고.
  로컬 전용 테스트 모음은 `.pw/`(git 제외, `npm i playwright three@0.170.0`, `lib.js` 의 open/go/shot, `LIVE=1` 이면 배포 사이트).
- 실거래가: 키는 `.env`(또는 `.env.txt`)의 `DATA_GO_KR_KEY` (git 제외, 화면·로그에 출력 금지).
  `.venv/Scripts/python tools/fetch_rtms.py [개월=36]` → `raw/rtms/` 캐시, `tools/build_rtms.py` → `web/data/rtms.bin` + `web/data/rtms/{구코드}.bin`.
  빌드 스크립트는 `RTMS_RAW`/`RTMS_OUT` 환경변수로 경로를 바꿀 수 있다(합성 데이터 테스트용).
- 지도 데이터 배포: `web/data/` 는 git 제외. `tools/publish_data.py` 가 zip 을 GitHub Release(`data-YYYYMMDD-HHMM`)로 올리고 `DATA_VERSION` 을 갱신,
  Pages 워크플로가 그 릴리스를 받아 함께 배포한다. 코드만 바꿀 땐 DATA_VERSION 그대로. 받기만: `tools/get_data.py`.
- 아티팩트 패키징: `./tools/package_artifact.sh` → `dist/artifact/`

## 아키텍처 (web/index.html 단일 파일)
- 좌표: 기준점 lat0=37.5665, lon0=126.978 의 로컬 평면(m). x=동쪽, y=북쪽. three.js 에서는 (x, 높이, -y).
- 1km 타일 단위로 시야 반경(설정 1~3)만큼 로드. 8×8 타일이 한 팩 파일(`p_{px}_{py}.bin`, gzip).
- 타일 바이너리 형식(리틀엔디안, 좌표는 타일 원점 기준 0.1m 델타 int16): roads → buildings → areas → lines → points. 정확한 레이아웃은 `parseTile()` 과 `build.py` 의 "encode packs" 부분이 기준.
- 도로 flags: 1 교량·고가(상판·교각을 그림), 2 터널/지하, 4 일방통행, 8 연결로, 16 공사중, 32 정점별 z 있음(parseTile 은 fl&33 으로 읽음). 도로 cls 1~15, 철도 20~22.
- 건물 kind 바이트: 하위 4비트 종류(1 아파트, 2 주택·빌라, 3 상업, 4 교육, 5 공공, 6 공업, 7 기타, 8 초고층, 9 전통 건축), 4~6비트 1층 가게 업종(build.py `SHOP_OF`, Overture 장소가 건물 안에 있으면), 0x80 = 높이 추정.
  용도 정보가 없는 건물(서울 빌라촌 대부분)은 면적으로 2~6층 다세대·상가로 추정한다.
- 건물 외벽: `FACADE_GLSL`(matBld 셰이더)이 winfo(u, 높이, 코드)로 종류별 창 무늬·1층 진열창·업종별 간판 색을 그린다. 코드 = 외벽 종류 + 10×업종 + 100×추정 + 건물 난수(0.01 단위로 양자화해야 깜빡이지 않음).
  `roofBoxes()` 가 옥상 계단·승강기탑을 붙인다. 바닥 그림은 PC 1024px/km(모바일 512), `GRAIN` 노이즈를 곱한다.
- 건물 층수(국가 GIS건물통합정보): 브이월드 '공간정보 다운로드'의 시도별 월간 전체본 SHP(AL_D010_{11|41}_YYYYMMDD, EPSG:5186, EUC-KR)를 `raw/gis_building/` 에 두고
  `tools/build_gisbld.py` → `raw/gis_building.parquet`(지도 범위만, 경위도, use·year·height·name·dong·floors·basement). 컬럼: A9 용도 A13 사용승인일 A16 높이 A24 건물명 A25 동명 A26 지상층 A27 지하층.
  build.py 가 Overture 발자국과 겹침(작은 쪽의 40%↑) 최대인 GIS 건물의 지상층수·용도로 높이·kind 를 정하고(실측 취급), Overture 에 없는 GIS 건물(층수 있음, 30㎡↑, 안 겹침)을 더한다.
  → 건물 61만→91만 동, 실측 13%→85%. 몇 달에 한 번 최신 전체본으로 바꾸면 된다(매일 올라오는 전국 변동분은 안 씀).
- 브이월드 API 키: `.env.txt` `VWORLD_KEY`(2026-11-30 발급, 6개월 유효 → 2027-05-30 무렵 만료). 2D데이터 API 는 `domain=https://dongik0808.github.io` 를 붙여야 통과.
- 단지 정보(K-apt): `tools/fetch_kapt.py` 가 '공동주택 단지 목록제공 서비스'(AptListService4, 시군구별 단지코드)와 '공동주택 상세 정보조회'(AptBasisInfoServiceV5,
  기본: 세대·동수·최고층·사용승인일·난방·시공사·지번 주소 / 상세: 지상 kaptdPcnt·지하 kaptdPcntu 주차, 전기차 충전기, 지하철역)를 `raw/kapt/{단지코드}.json` 에 캐시(이어받기).
  서버가 HTTP_ERROR 04 를 자주 내서 1스레드·재시도(10초씩), 22(하루 한도)·30(미승인)이면 멈춤. 서울+경기 5,219 단지.
  build_rtms.py 가 지번 → 같은 동 이름 순으로 실거래가 단지에 붙여 rtms.bin 'k' 로, 화면은 임장 카드 개요 줄·관심 단지 세대/주차 칸.
  build.py 는 단지 지번 → GIS 필지 → 단지 경계로 지상주차 비율을 구해 30% 이상이면 단지 안 길 양옆 5.5m 를 주차(면 kind 22, 지상 대수×12.5㎡ 까지)로 칠한다.
- 건물 제외: class 'roof'(벽 없는 지붕), 지면 큰길(cls≤4)이 8m 넘게 지나가는 건물(톨게이트 캐노피 등 — 길을 막는 벽이 됐음).
- 자율주행은 경로의 높이(route.bin z)를 기준으로 길을 고른다(고가 시작점 작은 단차에서 고가 밑으로 빠지던 문제).
- 문화재(건물 kind 9): `tools/fetch_osm_heritage.py` → `raw/osm_heritage.json`(OSM 궁궐·성문·사찰·왕릉·문화재 건물). build.py 가 그 구역 안의 낮은 건물
  (박물관·매표소 등 현대 건물, 3층 이상 제외)과 행각(class roof)을 kind 9 로, 높이는 실측 또는 면적(전각 18·13·9·6.5m). index.html `buildHanok()` 이
  돌 기단·붉은 벽·단청 띠·우진각 기와지붕(둘레 직사각형이 발자국의 72% 이상일 때, 처마·네 귀 들림·오목한 경사)으로, 꺾인 행각은 기와 덮개로. `CITY_GATES` 는 높은 석축.
  Overture 엔 경복궁 전각이 이름·용도 없이 들어 있어 빌라로 그려지던 문제.
- 동상(`buildStatues`): 광화문광장 이순신 장군상·세종대왕상을 LANDMARKS 로 직접 모델링(받침·청동/금빛, 남쪽을 봄).
- 도시 랜드마크(`buildCityLandmarks`): 롯데월드타워(555m, 초타원 단면이 가늘어짐)·63빌딩(금빛, 위가 좁음)·국회의사당(열주+청록 돔)·DDP(은빛 곡면).
  원본 건물은 build.py `LM_SKIP`(무게중심 좌표 12m 안, 2000㎡ 이상)으로 빼고, 위치·방향은 원본 발자국에서 잰 값.
- 단지 녹지(면 kind 21)·주차장(22): build.py 가 아파트 단지 경계(`apt_polys`)에서 동 둘레 5m·단지 안 도로(폭/2+보도)·주차장(Overture infrastructure parking 면)을 뺀 나머지를 잔디로.
  index.html 은 바닥 마스크 B 채널(비트 8)로 단지 녹지를 알아 `buildTrees()` 에서 조경수를 촘촘히(타일당 최대 2800그루) 심는다.
- 지형 보강(국토지리정보원 1:5,000 수치지형도 Ver2.0 SHP): 국토정보플랫폼 '수치지도'에서 도엽별 zip 을 `raw/dem5/` 에 두고 `tools/build_ngii_dem.py` →
  `raw/ngii_pts.npz`(등고선 N3L_F0010000 필드[1]·표고점 N3P_F0020000 필드[0], EPSG:5186, 5m 간격 점 + 도엽 볼록 껍질). build.py 가 도엽마다 삼각망(LinearND)으로
  20m 격자를 다시 만들어 기존 지형에 100m 걸쳐 섞는다(시가지 깎기로 뭉개진 동네 언덕·제방 복원). '공개DEM'(90m)은 기존보다 거칠어 안 씀.
- 지형: `H(x,y)` 는 지형 메시와 같은 삼각형 보간. 원 DEM(SRTM 계열)에 건물 옥상 높이가 섞여 있어 build.py 에서 시가지만 grey opening 으로 깎음.
- 먼 경관은 overview.jpg 를 입힌 저해상도 전체 지형 메시, 로드된 타일 영역은 마스크 텍스처로 discard.
- 화면 톤: 밝은 지도 앱 스타일(흰 카드 + 옅은 그림자, 강조색 따릉이 초록). 글꼴은 Pretendard(OFL, jsDelivr 가변 woff2 2MB) 하나.
  3D 라벨은 캔버스에 그려 캐시하므로 boot 가 글꼴 로드를 최대 4초 기다리고, 늦게 오면 `refreshLabelFont()` 로 다시 그린다.
- 지도 그림: 미니맵·전체 지도 확대는 `drawMapTile()`(타일별 512px, 프레임당 2장씩 지연 생성 `mapCanvas()`)이 그린 지도 스타일 타일을 쓰고,
  3D 바닥(`drawGround`)과는 따로다. 색 `MAP_BG`·`MAP_AREA`·`MAP_ROAD` 는 build.py 의 overview.jpg 색과 같아야 이어져 보인다.
  전체 지도 지명은 멀리서 구·시·신도시, 가까이서 역·동 순으로 겹치면 뺀다.
- 낮·밤(`settings.tod` 0 지금 1 낮 2 노을 3 밤, L 키): `applyTOD()` 가 해 고도(지금 = `solarSeoul()` 서울 실제 해 위치, 15초마다)로 하늘·안개·햇빛(밤엔 달빛)·하늘빛을 바꾸고
  `uNight`(0~1)로 창문 불빛(FACADE_GLSL 의 wm/wc/wp, 칸마다 난수로 켜짐)·간판·먼 경관 큰길 빛·가로등(`buildStreetLights` 기둥·등·가산 혼합 빛 웅덩이)·차 불빛(`TRAF.carLamp/beam`)·내 전조등(SpotLight)·N서울타워 조명을 조절.
  빛 개수를 바꾸지 않고 세기만 바꿔 셰이더 재컴파일이 없다.
- 소리는 Web Audio 합성(배경음악 루프, 페달/체인/프리휠/바람/교통/새소리, 자동차·보트 엔진). `web/music/playlist.json` 이 있으면 실제 음악 파일을 셔플 재생.
- 탈것(`veh`): bike/car/plane/boat. `STEP[veh]` 가 물리, `MODELS[veh]` 가 모델, `VEH[veh]` 가 카메라·안내 문구. 상태는 공용 `bike` 객체(x,y,z,h,v,vz,vh,agl…).
  bike·car 는 `groundMove()`(건물·물·NPC 충돌, 교량 상판 높이) 공유. 보트는 마스크 R(물) 위에서만, 비행기는 지붕 위 착지 가능.
- 교량 이름: 도로 조각엔 도로명(동작대로)만 있어서 Overture infrastructure 의 교량 footprint(`bridges.bin`)로 `currentBridge()` 판별.
- 교량 높이: build.py `deck_profile()` 이 물 위 구간 상판을 수면+4~14m(물 폭 비례, 경사 4.5% 이하)로 올림.
- 고가·램프·터널 높이: `tools/road_z.py` 가 segment 를 connector·속성 경계로 잘라 그래프로 보고 계산(build.py·build_route.py 공용).
  다리·level≥1 중 낮은 층 도로·철도를 실제로 가로지르는 덩어리만 층당 6.5m 띄우고, 이어지는 일반 도로 한 갈래에 6% 램프. 개천 다리는 안 띄움.
  터널은 '터널 사슬'의 두 입구를 직선으로 잇되 지면 7.5m 아래보다 얕지 않게(입구 7% 경사). 터널 조각 둘을 잇는 점은 다른 길이 붙어도 터널 안으로 본다.
  터널 입구: 원본엔 진입로가 터널 표시가 없어 산비탈을 타고 오른다. 진입로를 따라가(같은 등급·50° 안, 700m) '최대 경사(고속·간선 5%, 그 밖 8%)로 닿는 가장 낮은 높이'를
  입구로 삼고(`ZP`), 입구에 이어진 땅 위 길 전부를 그 경사선 아래로 깎는다(`APR`, 땅보다 낮으면 tflag → build.py 가 땅 위·깎은 구간으로 조각을 나눔).
  고가 끝 경사로: 이어지는 땅 위 길이 다음 교차로까지 내려올 수 있는 높이(K×길이)까지만 넘긴다(모자라면 고가가 미리 내려옴).
  다리 상판(build.py `deck_profile`): 땅 위 길이 붙는 연결점(`road_z.GROUND_NODES`)과 땅 위 끝점에서는 길 높이에 묶고 6% 로 오른다.
  점검: `.pw/zcheck.js`(교차점 높이 단차 전수, 1.5m 넘는 곳 1835→268), `.pw/tour-all.sh`(긴 터널·고가 자동 순회), `.pw/drive.js`(터널 드나들 때 장면).
  화면: `emitTunnel()` 벽(열린 곳은 땅+0.4m)·옹벽 위 마감대(바깥 1.8m)·입구 위 벽·천장(묻힌 곳만)·조명. 지형 구멍은 옹벽 안쪽 1.2m 씩 좁게, 열림 기준은 천장 위 흙 0.3m(cov 와 같음), 반쯤 열린 구간은 drawGround 가 지형에 구멍(alphaTest). `roadAt(x,y,r,zref)` 가 높이로 위·아래 길을 가르고,
  groundMove 는 터널 벽·고가 난간에서 막고 지하에선 건물 충돌을 안 한다. 터널 안 카메라는 가깝고 천장 아래.
- 교통: 타일 로드 시 `registerEdges()` 가 도로 끝점(0.1m 격자)으로 노드 그래프 구성. `detectSignals()` 가 주요 교차로(간선 3갈래 이상 등)에 신호(2축, 36초 주기)·횡단보도·정지선·가로형 신호등 생성.
  NPC 차·버스(`TRAF.cars`, InstancedMesh)는 차선 오프셋·일방통행·앞차·적신호·플레이어를 지킴. 보행자는 보도/도로 가장자리. 설정 '교통량'(0/1/2).
- 미션(N): 탈것별 — 따릉이 대여소 반납 · 자동차 택시(역까지, 정차해야 완료) · 보트 한강 다리 투어(`HAN_BRIDGES` 3곳 아래 순서대로) · 종이비행기 옥상 착륙. 신호위반·충돌로 별점.
- 신호위반: 타일별 `t.stops`(정지선) 를 적신호에 넘으면 `checkViolations()` 가 경고·카운트(차·따릉이). NPC 는 비신호 교차로에서 큰길·먼저 온 차에 양보.
- 실거래가(`RT`): 서울 25개 구 + 경기 18개 시·구(fetch_rtms.py `ALL_GU`, 부천은 2023년 통합 코드 41190 → 법정동으로 원미·소사·오정에 붙임), 36개월.
  요청은 2스레드(`RTMS_THREADS`, 6이면 429). build_rtms.py 가 ① GIS건물통합정보 필지번호(PNU)로 '시군구·법정동·지번' → 그 필지 건물 무게중심(`JB_POS`, 이름 후보가 250m 안이면 그 단지 경계 사용)
  ② Overture 장소 주소 지번 ③ 단지 경계·장소·건물 이름 순으로 위치를 맞춤(거래 기준 93%). 시군구·동 경계는 admdongkor. 못 맞춘 단지는 x=null.
  단지 위 시세 라벨(3.3㎡당 가격 구간별 색, `LST.price0..4`, 텍스트 '이름	가격'은 두 색), 단지 경계에 들어가면 임장 카드(`#imj`, I 키로 고정)가 열리고 구별 상세 파일을 그때 불러옴.
  카드의 입지 정보는 search.bin 의 역·학교·마트·병원·공원·도서관·대여소까지 직선거리.
- 지하철 호선: 역 점 이름이 `'강남역|2,SS'`, search.bin 역 항목 5번째 칸이 `'2,SS'`. 코드·공식 색은 index.html `LINES` 와 rail_lines.py `ORDER` 가 같아야 한다.
  역 라벨·핀·미니맵·전체 지도·검색·임장 카드가 호선 배지/색을 쓴다(1~9호선은 숫자 원, 나머지는 이름 막대).
  노선 모양: fetch_osm_rail.py 가 relation 의 선로 way geometry 도 받고(`out geom`), build.py 가 `lines.bin`({코드: [[x,y,...]]}, 4m 단순화)을 만든다.
  `drawRail()` 이 전체 지도·미니맵에 흰 테두리+공식 색으로 그림(설정 '지하철 노선' `settings.rail`).
- 랜드마크(`LANDMARKS`): N서울타워는 Overture 에 높이 없는 바닥 건물뿐이라 `buildLandmarks()` 가 직접 모델링(정상 위 236.7m). 타일과 무관하게 늘 장면에 있고,
  장면 안개 대신 `updateLandmarks()` 가 거리별로 지평선 색을 약하게 섞어 멀리서도 보인다. 라벨은 34개 한도와 상관없이 표시, `LM_SOLID` 로 `bldAt()` 충돌.
  build.py 는 타워 120m 안의 추정 높이 건물을 9m 로 낮춘다.
- 길찾기·자율주행: `tools/build_route.py` 가 Overture connector 로 자른 도로 그래프 `route.bin`(약 5MB, 처음 쓸 때만 받음, 형식은 파일 머리말).
  `RMODE`(도보·자전거·자동차)가 다닐 수 있는 도로 등급·일방통행·속도를 정하고 `findRoute()` 가 A*(시간 최소). 탈것별 가장 큰 연결 덩어리에만 출발·도착점을 붙인다.
  `stepAuto()` 가 경로를 실제 속도×배속으로 따라가며(굽은 길 감속, 차로·보도 쪽 `routeSide()` 오프셋, 높이는 `groundMove(dt,0,0)`), 신호·충돌은 무시. 방향키를 누르면 수동으로.
  진입: 검색 결과 '길찾기', 지도(M)에서 고른 곳 '여기로 길찾기'·'여기서 출발', G 키 시작·정지. 임장 카드의 역·초등학교 도보 시간도 이 그래프로 잰다.
- 도보 생활권(J 키, 지도에서 고른 곳 '도보 생활권'): `walkField()` 가 길 그래프를 도보 규칙으로 15분까지 다익스트라, `showIso()` 가 닿는 길 양옆 40m 를 5·10·15분 색으로 칠한 그림(`ISO.cv`, 2m/px)을
  전체 지도·미니맵에 겹치고, search.bin 시설(역·학교·마트·병원·공원·도서관·대여소)까지 걷는 시간을 `#iso`·`#miIso` 에 보여 준다. 시간 배열은 Float64(32비트면 힙 비교가 어긋남).
- 관심 단지(K 키·지도 상단 '★ 관심 단지'·지도에서 고른 곳 버튼): `FAVS`(localStorage `ddr_favs`, 이 브라우저에만)에 단지(search.bin 'apt' 항목)·별점·메모를 저장.
  저장 후 `favWalkFill()` 이 `walkField`+`isoSummary` 로 역·초등학교·마트·공원까지 걷는 시간을 재 `f.walk` 에 넣는다(비교·정렬용). 3D 는 노란 ★ 라벨(`LST.fav`, 같은 이름의 일반 단지 라벨은 숨김),
  지도·미니맵은 별 표시. 시세: `favRT(f)` 가 350m 안 실거래가 단지 중 이름이 가장 비슷한 것(없으면 그 자리 단지 경계)을 찾아 `f._rt`(저장 안 함)에 캐시.
  카드에 최근 매매·3.3㎡당·전세 중위(전세가율 80%↑ 주의색)·준공 연차, 2곳 이상이면 비교표(`#favCmp`, 싼 값·새 아파트·짧은 도보 초록, 전세가율은 강조 안 함).
  정렬 매매가순·평당가순, 임장 카드의 '☆ 관심 단지에 저장' 버튼(`#imjFav`), '시세 카드'로 임장 카드 열기, 메모 복사에 시세 포함.
- POI(점 kind): 1 대여소 2 역 3 단지 4 학교 5 대학 6 공원 7 병원 8 산 9 동 10 건물명 11 아파트 동번호 12 나무 13 대형마트 14 백화점 15 유치원·어린이집 16 도서관 17 웨딩홀·컨벤션(이름 규칙으로 걸러냄).
- 표시 필터(P 키·미니맵 ◉·설정): `settings.poi_*`(subway·school·hosp·shop·kinder·lib·park·apt·bike·peak·wed·lm) 0 끔 · 1 가까이(라벨 거리 안에서만 이름표) · 2 멀리(PIN 핀).
  기본은 지하철만 2, 웨딩홀 0, 나머지 1. 프리셋 `POI_PRESET` 기본·임장·깔끔. 랜드마크 이름은 '가까이'면 1.2km(200m 넘는 탑은 2.5km) 안에서만(3D 모형은 늘 보임).
- 라벨 아이콘: `ICON`(색 원 + 흰 기호를 캔버스로 그림)이 라벨 앞에 붙는다. 라벨 거리 밖이거나 34개 한도에서 밀린 주요 시설은 `PIN` 표의 거리·개수·우선순위대로 글자 없는 핀으로 보이고,
  `placePins()` 가 화면 좌표로 글자 라벨·다른 핀과 겹치는 것을 뺀다(동·산 이름은 무시). 병원은 `BIG_HOSP` 이름만, 단지는 큰 단지만 핀. 설정 '랜드마크 아이콘'(icons).

## 알려진 한계 / 다음 할 일 후보
- 건물 높이: GIS건물통합정보로 85% 실측. 나머지(층수 없는 건물)는 추정.
- DEM 정밀도 한계(골목 경사 부정확). → 국토지리정보원 DEM(5m) 등으로 교체 검토.
- NPC 좌회전 대기·보행자 양보 없음. 신호 위반 판정은 정지선 통과 순간만(꼬리물기·보행자 신호는 없음).
- Overture 한국 POI 는 일부만(유치원 ~230, 대형마트는 브랜드명으로 추출). 공공데이터 API 로 교체 예정.
- 첫 로딩 시 데이터 수 MB 다운로드. 디버그 훅: `window.__ddr`.

## 작업 규칙
- 데이터 형식을 바꾸면 build.py 인코더와 index.html 의 parseTile() 을 함께 수정.
- 화면 문구는 한국어.
