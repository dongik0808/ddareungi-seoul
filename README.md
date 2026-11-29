# 따릉이 서울 임장

실제 서울 도로망·건물·지형 위를 따릉이로 달리며 동네를 익히는 3D 라이딩 게임 (Three.js, 정적 웹).

**플레이: https://dongik0808.github.io/ddareungi-seoul/** (master 에 push 하면 GitHub Actions 가 `web/` 을 자동 배포)

## 바로 실행

```bash
cd web
python3 -m http.server 8000
```

브라우저에서 http://localhost:8000 을 엽니다. (파일을 더블클릭해서 열면 데이터 fetch가 막히므로 꼭 로컬 서버로 여세요.)

## 데이터 다시 만들기

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
./tools/fetch_all.sh          # raw/ 에 Overture Maps + 지형 타일 다운로드 (~180MB)
python tools/build.py         # web/data/ 생성 (~1분)
```

## 구조

- `web/index.html` — 게임 전체 (HTML/CSS/JS 한 파일, three@0.170.0 을 jsDelivr에서 import)
- `web/data/` — 빌드된 데이터: `p_X_Y.bin`(8km 팩, 1km 타일), `dem.bin`(20m 고도), `admin.bin`(동 경계), `search.bin`(검색 색인), `overview.jpg`(전체 지도)
- `tools/build.py` — 원천 데이터 → 게임 데이터 변환
- `tools/fetch_overture.py`, `tools/fetch_all.sh` — 원천 데이터 다운로드
- `tools/package_artifact.sh` — Claude 아티팩트 배포용 패키징
- `tools/smoke-test.js` — Playwright 헤드리스 스모크 테스트

## 데이터 출처

© OpenStreetMap contributors (ODbL), Overture Maps Foundation (release 2026-11-18.0), AWS Terrain Tiles (Mapzen terrarium).
