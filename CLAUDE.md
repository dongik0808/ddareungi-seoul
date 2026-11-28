# CLAUDE.md — 따릉이 서울 임장

## 목적
사용자가 서울 부동산 임장(동네 답사)과 도로망 암기를 위해 쓰는 3D 자전거(따릉이) 게임. 실제 도로·건물·지형 재현이 핵심이고, 재미 요소(소리, 미션, 퀴즈)가 그 다음.

## 실행/빌드
- 실행: `cd web && python3 -m http.server 8000`
- 데이터 재생성: `./tools/fetch_all.sh && python tools/build.py` (raw/ 는 git 제외)
- 아티팩트 패키징: `./tools/package_artifact.sh` → `dist/artifact/`

## 아키텍처 (web/index.html 단일 파일)
- 좌표: 기준점 lat0=37.5665, lon0=126.978 의 로컬 평면(m). x=동쪽, y=북쪽. three.js 에서는 (x, 높이, -y).
- 1km 타일 단위로 시야 반경(설정 1~3)만큼 로드. 8×8 타일이 한 팩 파일(`p_{px}_{py}.bin`, gzip).
- 타일 바이너리 형식(리틀엔디안, 좌표는 타일 원점 기준 0.1m 델타 int16): roads → buildings → areas → lines → points. 정확한 레이아웃은 `parseTile()` 과 `build.py` 의 "encode packs" 부분이 기준.
- 도로 flags: 1 교량(정점별 z 포함), 2 터널/지하, 4 일방통행, 8 연결로, 16 공사중. 도로 cls 1~15, 철도 20~22.
- 건물 kind 하위 7비트(1 아파트, 2 주택·빌라, 3 상업, 4 교육, 5 공공, 6 공업, 7 기타, 8 초고층), 0x80 = 높이 추정.
- 지형: `H(x,y)` 는 지형 메시와 같은 삼각형 보간. 원 DEM(SRTM 계열)에 건물 옥상 높이가 섞여 있어 build.py 에서 시가지만 grey opening 으로 깎음.
- 먼 경관은 overview.jpg 를 입힌 저해상도 전체 지형 메시, 로드된 타일 영역은 마스크 텍스처로 discard.
- 소리는 Web Audio 합성(배경음악 루프, 페달/체인/프리휠/바람/교통/새소리). 음원 파일 없음.

## 알려진 한계 / 다음 할 일 후보
- 건물 높이 실측은 13%뿐(나머지 추정). → 국토부 GIS건물통합정보(층수) 또는 VWorld 3D 건물로 교체하면 크게 개선. API 키 필요.
- DEM 정밀도 한계(골목 경사 부정확). → 국토지리정보원 DEM(5m) 등으로 교체 검토.
- 교차로 횡단보도, 신호등, 차량/보행자 없음.
- 첫 로딩 시 데이터 수 MB 다운로드. 디버그 훅: `window.__ddr`.

## 작업 규칙
- 데이터 형식을 바꾸면 build.py 인코더와 index.html 의 parseTile() 을 함께 수정.
- 화면 문구는 한국어.
