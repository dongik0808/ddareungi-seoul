// 경기데이터드림 파일 받기(BMS 노선 경유정류소·노선인가·정류소): NODE_PATH=.pw/node_modules node tools/fetch_gg_bms.js <infId> <저장 경로>
// 받은 infId: 경유정류소 TEXYY9BODHAA8QZ1ZZG233176356 → raw/bus/gg_route_stops.csv · 노선인가 NY6BP8AQTV2KDB1EAJFK34349407 → gg_routes.csv · 정류소 LSQV0RTU9NXPA8RCZLV933248158 → gg_stops.csv
const { chromium } = require('playwright');
(async () => {
  const [infId, out] = process.argv.slice(2);
  const b = await chromium.launch({ channel: 'chrome' }); const p = await b.newPage({ acceptDownloads: true });
  p.on('dialog', (d) => { console.log('dialog', d.message()); d.accept(); });
  await p.goto(`https://data.gg.go.kr/portal/data/service/selectServicePage.do?infId=${infId}&infSeq=1`, { waitUntil: 'networkidle', timeout: 90000 });
  const dl = p.waitForEvent('download', { timeout: 300000 });
  await p.evaluate(() => showDsUsePurp('C'));
  await p.waitForTimeout(1500);
  // 이용 목적: 첫 라디오 고르고 다운로드
  await p.locator('label', { hasText: '프로그램 개발' }).first().click();
  await p.evaluate(() => downloadFile());
  const d = await dl; await d.saveAs(out); console.log('saved', out, d.suggestedFilename());
  await b.close();
})().catch((e) => { console.error('FAIL', e.message); process.exit(1); });
