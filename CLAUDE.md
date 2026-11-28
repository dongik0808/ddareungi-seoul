# CLAUDE.md — 따릉이 서울 임장

## 목적
사용자가 서울 부동산 임장(동네 답사)과 도로망 암기를 위해 쓰는 3D 자전거(따릉이) 게임. 실제 도로·건물·지형 재현이 핵심이고, 재미 요소(소리, 미션, 퀴즈)가 그 다음.

## 실행/빌드
- 실행: `cd web && python3 -m http.server 8000`
- 데이터 재생성: `python -m venv .venv && .venv/Scripts/pip install -r requirements.txt` 후
  `PYTHON=$PWD/.venv/Scripts/python bash tools/fetch_all.sh && .venv/Scripts/python tools/build.py` (raw/ 는 git 제외, 다운로드 ~5분, 빌드 ~45초).
  build.py 끝에서 `tools/build_bridges.py`(교량 이름 → `bridges.bin`)도 자동 실행.
- 브라우저 테스트: Playwright + 설치된 Chrome(`channel: 'chrome'`), three 는 jsDelivr 요청을 로컬 파일로 route. `tools/smoke-test.js` 참고.
- 아티팩트 패키징: `./tools/package_artifact.sh` → `dist/artifact/`

## 아키텍처 (web/index.html 단일 파일)
- 좌표: 기준점 lat0=37.5665, lon0=126.978 의 로컬 평면(m). x=동쪽, y=북쪽. three.js 에서는 (x, 높이, -y).
- 1km 타일 단위로 시야 반경(설정 1~3)만큼 로드. 8×8 타일이 한 팩 파일(`p_{px}_{py}.bin`, gzip).
- 타일 바이너리 형식(리틀엔디안, 좌표는 타일 원점 기준 0.1m 델타 int16): roads → buildings → areas → lines → points. 정확한 레이아웃은 `parseTile()` 과 `build.py` 의 "encode packs" 부분이 기준.
- 도로 flags: 1 교량(정점별 z 포함), 2 터널/지하, 4 일방통행, 8 연결로, 16 공사중. 도로 cls 1~15, 철도 20~22.
- 건물 kind 하위 7비트(1 아파트, 2 주택·빌라, 3 상업, 4 교육, 5 공공, 6 공업, 7 기타, 8 초고층), 0x80 = 높이 추정.
- 지형: `H(x,y)` 는 지형 메시와 같은 삼각형 보간. 원 DEM(SRTM 계열)에 건물 옥상 높이가 섞여 있어 build.py 에서 시가지만 grey opening 으로 깎음.
- 먼 경관은 overview.jpg 를 입힌 저해상도 전체 지형 메시, 로드된 타일 영역은 마스크 텍스처로 discard.
- 소리는 Web Audio 합성(배경음악 루프, 페달/체인/프리휠/바람/교통/새소리, 자동차·보트 엔진). `web/music/playlist.json` 이 있으면 실제 음악 파일을 셔플 재생.
- 탈것(`veh`): bike/car/plane/boat. `STEP[veh]` 가 물리, `MODELS[veh]` 가 모델, `VEH[veh]` 가 카메라·안내 문구. 상태는 공용 `bike` 객체(x,y,z,h,v,vz,vh,agl…).
  bike·car 는 `groundMove()`(건물·물·NPC 충돌, 교량 상판 높이) 공유. 보트는 마스크 R(물) 위에서만, 비행기는 지붕 위 착지 가능.
- 교량 이름: 도로 조각엔 도로명(동작대로)만 있어서 Overture infrastructure 의 교량 footprint(`bridges.bin`)로 `currentBridge()` 판별.
- 교량 높이: build.py `deck_profile()` 이 물 위 구간 상판을 수면+4~14m(물 폭 비례, 경사 4.5% 이하)로 올림.
- 교통: 타일 로드 시 `registerEdges()` 가 도로 끝점(0.1m 격자)으로 노드 그래프 구성. `detectSignals()` 가 주요 교차로(간선 3갈래 이상 등)에 신호(2축, 36초 주기)·횡단보도·정지선·가로형 신호등 생성.
  NPC 차·버스(`TRAF.cars`, InstancedMesh)는 차선 오프셋·일방통행·앞차·적신호·플레이어를 지킴. 보행자는 보도/도로 가장자리. 설정 '교통량'(0/1/2).
- 미션(N): 탈것별 — 따릉이 대여소 반납 · 자동차 택시(역까지, 정차해야 완료) · 보트 한강 다리 투어(`HAN_BRIDGES` 3곳 아래 순서대로) · 종이비행기 옥상 착륙. 신호위반·충돌로 별점.
- 신호위반: 타일별 `t.stops`(정지선) 를 적신호에 넘으면 `checkViolations()` 가 경고·카운트(차·따릉이). NPC 는 비신호 교차로에서 큰길·먼저 온 차에 양보.
- POI(점 kind): 1 대여소 2 역 3 단지 4 학교 5 대학 6 공원 7 병원 8 산 9 동 10 건물명 11 아파트 동번호 12 나무 13 대형마트 14 백화점 15 유치원·어린이집 16 도서관.

## 알려진 한계 / 다음 할 일 후보
- 건물 높이 실측은 13%뿐(나머지 추정). → 국토부 GIS건물통합정보(층수) 또는 VWorld 3D 건물로 교체하면 크게 개선. API 키 필요.
- DEM 정밀도 한계(골목 경사 부정확). → 국토지리정보원 DEM(5m) 등으로 교체 검토.
- NPC 좌회전 대기·보행자 양보 없음. 신호 위반 판정은 정지선 통과 순간만(꼬리물기·보행자 신호는 없음).
- Overture 한국 POI 는 일부만(유치원 ~230, 대형마트는 브랜드명으로 추출). 공공데이터 API 로 교체 예정.
- 첫 로딩 시 데이터 수 MB 다운로드. 디버그 훅: `window.__ddr`.

## 작업 규칙
- 데이터 형식을 바꾸면 build.py 인코더와 index.html 의 parseTile() 을 함께 수정.
- 화면 문구는 한국어.
