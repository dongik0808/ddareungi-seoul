// 보도 시설물(data/street/* ← tools/build_street.py): 가로수·가로등·전봇대·안전표지·벤치·그늘막 …
// 위치·수종·표지 번호와 글은 실제 자료, 모형의 모양·나무 크기(줄기 굵기 자료가 없을 때)는 근사. 표지 그림은 도로교통법 시행규칙 별표 6 도안을 코드로 그린다.
// 나무는 buildTrees, 가로등은 buildStreetLights 가 이 자료를 받아 그리고(그리기 호출이 늘지 않음), 여기 build() 는 나머지를 타일마다 종류별 인스턴스 하나로 그린다.
import * as THREE from 'three';
import * as GFX from './gfx.js?v=20261226c';

const mob = matchMedia('(pointer:coarse)').matches, TS = 1000;
let X = null, META = null; const packs = new Map();
export const S = { n: 0, atlas: null }, keep = new Set(); // keep: 타일이 내려가도 지우지 않는 공유 재질
let ready = null;
export function init(h) { X = h; return (ready = load()); }
async function load() { try { META = await (await fetch('data/street/meta.json')).json(); META.has = new Set(META.packs); } catch (e) { META = null; } }
export async function pack(px, py) { // 묶음 하나 → Map('tx_ty' → {trees, poles, items}). 없거나 못 받으면 null(예전처럼 그린다)
  const k = px + '_' + py; await ready; if (!META || !META.has.has(k)) return null;
  if (!packs.has(k)) packs.set(k, X.fetchBin(`data/street/p_${k}.bin`).then(parse).catch((e) => { console.warn('street', e.message); packs.delete(k); return null; }));
  return packs.get(k);
}
function parse(buf) {
  const d = new DataView(buf), M = new Map(); let o = 2; const u8 = () => d.getUint8(o++), u16 = () => { o += 2; return d.getUint16(o - 2, true); };
  for (let n = d.getUint16(0, true); n > 0; n--) {
    const key = d.getInt16(o, true) + '_' + d.getInt16(o + 2, true); o += 4; const nt = u16(), np = u16(), ni = u16(), T = { trees: [], poles: [], items: [] };
    for (let i = 0; i < nt; i++) T.trees.push([u16() / 20, u16() / 20, u8(), u8()]);
    for (let i = 0; i < np; i++) { const x = u16() / 20, y = u16() / 20, k = u8(), h = u8() / 128 * Math.PI, m = u8(), s = []; for (let j = 0; j < m; j++) s.push(u16()); T.poles.push({ x, y, k: k & 15, left: k & 16, h, s }); }
    for (let i = 0; i < ni; i++) T.items.push([u16() / 20, u16() / 20, u8(), u8() / 128 * Math.PI]);
    M.set(key, T);
  }
  return M;
}

// ---- 가로수: 수종 묶음(build_street.py SPEC 순서) → [줄기 높이, 수관 반지름, 세로 비율, 원뿔?, 색, 보통 줄기 지름 cm]
const SP = [[2.5, 2.2, 1.1, 0, '#557f3c', 20], [3.0, 2.0, 1.6, 0, '#76963c', 24], [3.5, 2.9, 1.35, 0, '#6c8c46', 34], [2.8, 3.1, 1.02, 0, '#4d7737', 26], [2.2, 2.6, 0.95, 0, '#5b7e42', 22], [2.3, 1.8, 1.15, 0, '#648c49', 14],
  [2.2, 2.3, 2.3, 1, '#648f4e', 30], [3.0, 1.9, 0.75, 0, '#3f6239', 22], [2.1, 2.0, 1.05, 0, '#6d7f3c', 16], [3.0, 2.7, 1.2, 0, '#567c40', 24], [0.4, 0.8, 0.95, 0, '#4a6f38', 4]].map((a) => { a[4] = new THREE.Color(a[4]); return a; });
export function treeShape(sp, dbh, r) { // → [줄기 높이, 수관 반지름, 세로 비율, 원뿔?, 색]
  const a = SP[sp] || SP[0], k = dbh ? Math.min(1.45, Math.max(0.55, Math.sqrt(dbh / a[5]))) : 0.85 + r * 0.3; return [a[0] * (0.55 + 0.45 * k), a[1] * k, a[2], a[3], a[4]];
}

// ---- 모형(꼭짓점 색). parts: [형상, 색]
function merge(parts) {
  const P = [], N = [], C = []; for (const [g0, c] of parts) { const g = g0.index ? g0.toNonIndexed() : g0, k = new THREE.Color(c), n = g.attributes.position.count; P.push(...g.attributes.position.array); N.push(...g.attributes.normal.array); for (let i = 0; i < n; i++) C.push(k.r, k.g, k.b); g.dispose(); g0.dispose(); }
  const g = new THREE.BufferGeometry(); g.setAttribute('position', new THREE.Float32BufferAttribute(P, 3)); g.setAttribute('normal', new THREE.Float32BufferAttribute(N, 3)); g.setAttribute('color', new THREE.Float32BufferAttribute(C, 3)); return g;
}
const box = (w, h, d, x = 0, y = 0, z = 0) => new THREE.BoxGeometry(w, h, d).translate(x, y, z), cyl = (r0, r1, h, x = 0, y = 0, z = 0, n = 8) => new THREE.CylinderGeometry(r0, r1, h, n).translate(x, y, z);
const month = new Date(Date.now() + 9 * 36e5).getUTCMonth() + 1, open = month >= 5 && month <= 10; // 그늘막은 5~10월에만 펼친다(지자체 운영 기간)
const CON = '#a5a39c', STEEL = '#a9adb0';
const GEO = { // 앞 = -z(차도 쪽)
  pole: () => merge([[cyl(0.115, 0.185, 11, 0, 5.5, 0), CON], [box(1.7, 0.09, 0.09, 0, 10.3, 0.14), '#7d8082'], [box(1.3, 0.09, 0.09, 0, 9.5, 0.14), '#7d8082'], ...[-0.75, -0.35, 0.35, 0.75].map((x) => [cyl(0.045, 0.06, 0.2, x, 10.44, 0.14, 6), '#d9d4c8']), [cyl(0.05, 0.05, 1.1, 0.24, 7.6, 0, 6), '#4b4d50']]),
  post: () => merge([[cyl(0.04, 0.04, 3.2, 0, 1.6, 0, 6), STEEL]]),
  lampS: () => merge([[cyl(0.045, 0.07, 4.2, 0, 2.1, 0, 8), '#4a4f52'], [cyl(0.11, 0.13, 0.25, 0, 0.12, 0), '#3e4245'], [cyl(0.2, 0.2, 0.05, 0, 4.62, 0, 10), '#3e4245']]),
  lampH: () => new THREE.SphereGeometry(0.17, 10, 6).translate(0, 4.4, 0),
  bench: () => merge([...[-0.15, 0, 0.15].map((z) => [box(1.6, 0.04, 0.12, 0, 0.44, z), '#8a6240']), ...[0.62, 0.78].map((y) => [box(1.6, 0.11, 0.035, 0, y, 0.24 + (y - 0.6) * 0.2), '#8a6240']), ...[-0.65, 0.65].flatMap((x) => [[box(0.05, 0.42, 0.42, x, 0.21, 0.02), '#4c4f52'], [box(0.05, 0.46, 0.04, x, 0.64, 0.25), '#4c4f52']])]),
  bin: () => merge([...[-0.24, 0.24].flatMap((x) => [[box(0.44, 0.95, 0.44, x, 0.5, 0), x < 0 ? '#6f7377' : '#3f7d5b'], [box(0.28, 0.1, 0.02, x, 0.84, -0.225), '#17191a'], [box(0.46, 0.05, 0.46, x, 1.0, 0), '#4c5053']])]),
  bollard: () => merge([[cyl(0.08, 0.08, 0.85, 0, 0.425, 0, 10), '#8f9498'], [cyl(0.084, 0.084, 0.12, 0, 0.7, 0, 10), '#e0a91c'], [new THREE.SphereGeometry(0.08, 10, 4, 0, 6.3, 0, 1.57).translate(0, 0.85, 0), '#8f9498']]),
  hydrant: () => merge([[cyl(0.1, 0.12, 0.6, 0, 0.3, 0, 10), '#c4261d'], [cyl(0.03, 0.13, 0.14, 0, 0.67, 0, 10), '#c4261d'], ...[-1, 1].map((s) => [cyl(0.05, 0.05, 0.14, 0, 0, 0, 8).rotateZ(Math.PI / 2).translate(s * 0.14, 0.45, 0), '#b9bdc0'])]),
  rack: () => merge([[box(4.2, 0.05, 0.05, 0, 0.08, -0.3), STEEL], [box(4.2, 0.05, 0.05, 0, 0.08, 0.3), STEEL], ...Array.from({ length: 8 }, (_, i) => -1.95 + i * 0.557).flatMap((x) => [[cyl(0.022, 0.022, 0.75, x, 0.45, -0.18, 6), STEEL], [cyl(0.022, 0.022, 0.75, x, 0.45, 0.18, 6), STEEL], [box(0.044, 0.044, 0.4, x, 0.82, 0), STEEL]])]),
  post2: () => merge([[box(0.34, 0.42, 0.3, 0, 0.21, 0), '#4a4e51'], [box(0.5, 0.88, 0.42, 0, 0.86, 0), '#c8231c'], [box(0.5, 0.06, 0.44, 0, 1.33, 0), '#a81b15'], [box(0.3, 0.05, 0.02, 0, 1.13, -0.215), '#1a1a1a'], [box(0.34, 0.2, 0.012, 0, 0.88, -0.214), '#efe9df']]),
  shade: () => merge(open ? [[cyl(0.045, 0.06, 3.35, 0, 1.68, 0), '#d8dadb'], [cyl(0.28, 0.32, 0.12, 0, 0.06, 0, 12), '#8d9092'], [new THREE.ConeGeometry(2.3, 0.75, 8, 1, true).rotateY(Math.PI / 8).translate(0, 3.15, 0), '#2f6d50'], [new THREE.ConeGeometry(2.28, 0.72, 8, 1, true).scale(-1, 1, 1).rotateY(Math.PI / 8).translate(0, 3.13, 0), '#255640'], [cyl(2.13, 2.13, 0.2, 0, 2.72, 0, 8, 1).rotateY(Math.PI / 8), '#2a6249']]
    : [[cyl(0.045, 0.06, 3.35, 0, 1.68, 0), '#d8dadb'], [cyl(0.28, 0.32, 0.12, 0, 0.06, 0, 12), '#8d9092'], [cyl(0.07, 0.17, 1.9, 0, 2.3, 0, 8), '#3d6a55'], [cyl(0.175, 0.175, 0.06, 0, 1.7, 0, 8), '#c9ccc6']]), // 접어서 덮개를 씌운 모습
  smart: () => merge([[cyl(0.09, 0.11, 3.3, 0, 1.65, 0), '#4b5257'], [box(0.42, 0.14, 0.42, 0, 0.07, 0), '#3c4246'], [box(0.02, 0.5, 0.26, 0.1, 1.5, 0), '#22272a'], ...(open ? [[new THREE.ConeGeometry(2.6, 0.5, 4, 1, true).rotateY(Math.PI / 4).translate(0, 3.35, 0), '#e6e8e6'], [new THREE.ConeGeometry(2.58, 0.48, 4, 1, true).scale(-1, 1, 1).rotateY(Math.PI / 4).translate(0, 3.33, 0), '#b9bdba']] : [[cyl(0.1, 0.19, 1.7, 0, 2.6, 0, 8), '#dfe1de']])]),
};
const ITEMS = ['bench', 'bin', 'bollard', 'hydrant', 'rack', 'post2', 'shade', 'smart']; const _g = {}; let mat = null, matSign = null;
const geo = (k) => { if (!_g[k]) { _g[k] = GEO[k](); X.shared.add(_g[k]); } return _g[k]; };

// ---- 안전표지 판: 그림은 128px 칸, 글 보조표지는 128×64 칸. 단위는 0~100
const RED = '#c9202b', BLUE = '#1553a5', YEL = '#ffd10a', BK = '#16181a', W = '#ffffff';
function drawSign(g, id, tx, FONT) {
  const circ = (r, c) => { g.fillStyle = c; g.beginPath(); g.arc(50, 50, r, 0, 7); g.fill(); }, poly = (p, c) => { g.fillStyle = c; g.beginPath(); p.forEach(([x, y], i) => (i ? g.lineTo(x, y) : g.moveTo(x, y))); g.closePath(); g.fill(); };
  const T = (s, x, y, z, c, w = 90) => { g.fillStyle = c; g.font = `800 ${z}px ${FONT}`; g.textAlign = 'center'; g.textBaseline = 'middle'; g.fillText(s, x, y, w); };
  const line = (p, w, c, cap = 'butt') => { g.strokeStyle = c; g.lineWidth = w; g.lineCap = cap; g.lineJoin = 'round'; g.beginPath(); p.forEach(([x, y], i) => (i ? g.lineTo(x, y) : g.moveTo(x, y))); g.stroke(); };
  const head = (x, y, a, s, c) => poly([[0, -s], [s * 0.85, s * 0.45], [-s * 0.85, s * 0.45]].map(([u, v]) => [x + u * Math.cos(a) - v * Math.sin(a), y + u * Math.sin(a) + v * Math.cos(a)]), c);
  const ring = () => { circ(48, RED); circ(37, W); }, slash = (x = 0) => { line([[22, 22], [78, 78]], 9, RED); if (x) line([[78, 22], [22, 78]], 9, RED); };
  const tri = () => { poly([[50, 5], [98, 92], [2, 92]], RED); poly([[50, 20], [85, 84], [15, 84]], YEL); }, inv = () => { poly([[50, 96], [2, 8], [98, 8]], RED); poly([[50, 78], [18, 17], [82, 17]], W); };
  const rect = (c, x = 4, y = 4, w = 92, h = 92) => { g.fillStyle = c; g.beginPath(); g.roundRect(x, y, w, h, 6); g.fill(); };
  const man = (x, y, s, c) => { g.save(); g.translate(x, y); g.scale(s, s); g.fillStyle = c; g.beginPath(); g.arc(1, -17, 4.6, 0, 7); g.fill(); line([[0, -11], [0, 2]], 7, c, 'round'); line([[0, 2], [6, 10], [5, 19]], 4.6, c, 'round'); line([[0, 2], [-3, 11], [-9, 18]], 4.6, c, 'round'); line([[0, -9], [7, -3], [11, -5]], 3.4, c, 'round'); line([[0, -9], [-6, -2], [-9, 2]], 3.4, c, 'round'); g.restore(); };
  const bike = (x, y, s, c) => { g.save(); g.translate(x, y); g.scale(s, s); g.strokeStyle = c; g.lineWidth = 3.2; for (const u of [-15, 15]) { g.beginPath(); g.arc(u, 7, 10, 0, 7); g.stroke(); } line([[-15, 7], [-6, -8], [10, -8], [0, 7], [-15, 7]], 3, c, 'round'); line([[0, 7], [-7, -11], [-12, -11]], 3, c, 'round'); line([[15, 7], [9, -13], [15, -14]], 3, c, 'round'); g.restore(); };
  const car = (x, y, s, c) => { g.save(); g.translate(x, y); g.scale(s, s); g.fillStyle = c; g.beginPath(); g.roundRect(-17, -4, 34, 13, 3); g.fill(); poly([[-12, -4], [-8, -13], [8, -13], [12, -4]], c); for (const u of [-10, 10]) { g.beginPath(); g.arc(u, 10, 4.5, 0, 7); g.fill(); } g.restore(); };
  const turn = (d, c, x = 0) => { line([[50 - d * 8 + x, 76], [50 - d * 8 + x, 44], [50 + d * 12 + x, 44]], 9, c); head(50 + d * 18 + x, 44, d * Math.PI / 2, 12, c); }, up = (c, x = 0, y0 = 76) => { line([[50 + x, y0], [50 + x, 38]], 9, c); head(50 + x, 32, 0, 13, c); };
  const uturn = (c) => { g.strokeStyle = c; g.lineWidth = 9; g.beginPath(); g.moveTo(64, 76); g.lineTo(64, 44); g.arc(50, 44, 14, 0, Math.PI, true); g.lineTo(36, 56); g.stroke(); head(36, 64, Math.PI, 12, c); };
  const penta = (c) => poly([[50, 3], [97, 38], [97, 97], [3, 97], [3, 38]], c);
  switch (id) {
    case '219': circ(48, RED); circ(39, BLUE); line([[21, 21], [79, 79]], 9, RED); T('주차금지', 50, 50, 21, W, 72); break;
    case '218': circ(48, RED); circ(39, BLUE); slash(1); T('주정차금지', 50, 50, 18, W, 74); break;
    case '214': ring(); turn(-1, BK); slash(); break; case '213': ring(); turn(1, BK); slash(); break; case '212': ring(); up(BK); slash(); break; case '216': ring(); uturn(BK); slash(); break;
    case '211': circ(48, RED); rect(W, 16, 42, 68, 16); T('진입금지', 50, 73, 13, W, 60); break;
    case '224': ring(); T(tx, 50, 53, 46, BK, 66); break;
    case '221': ring(); T(tx + 'm', 50, 52, 24, BK, 62); poly([[50, 36], [40, 20], [60, 20]], BK); poly([[50, 67], [40, 83], [60, 83]], BK); break;
    case '217': ring(); car(35, 52, 0.72, RED); car(66, 52, 0.72, BK); slash(); break; case '205': ring(); bike(50, 52, 1.25, BK); slash(); break;
    case '203': ring(); g.fillStyle = BK; g.fillRect(24, 36, 32, 25); poly([[58, 44], [68, 44], [76, 53], [76, 61], [58, 61]], BK); for (const u of [34, 67]) { g.beginPath(); g.arc(u, 64, 6, 0, 7); g.fill(); } slash(); break;
    case '230': ring(); man(50, 52, 1.4, BK); slash(); break;
    case '226': inv(); T('천천히', 50, 32, 17, BK, 54); T('SLOW', 50, 49, 11, BK, 34); break; case '228': inv(); T('양보', 50, 32, 19, BK, 50); T('YIELD', 50, 49, 11, BK, 34); break;
    case '227': poly([[30, 2], [70, 2], [98, 30], [98, 70], [70, 98], [30, 98], [2, 70], [2, 30]], W); poly([[31, 5], [69, 5], [95, 31], [95, 69], [69, 95], [31, 95], [5, 69], [5, 31]], RED); T('정지', 50, 42, 32, W, 74); T('STOP', 50, 70, 18, W, 60); break;
    case '302': circ(48, BLUE); bike(50, 42, 1.3, W); T('자전거전용', 50, 73, 13, W, 62); break; case '303': circ(48, BLUE); man(50, 32, 1, W); bike(50, 68, 1.05, W); break;
    case '317': circ(48, BLUE); bike(28, 50, 0.72, W); man(70, 50, 1.05, W); line([[50, 12], [50, 88]], 3, W); break; case '325': penta(BLUE); bike(50, 48, 1.25, W); T('자전거횡단', 50, 84, 14, W, 80); break;
    case '322': penta(BLUE); poly([[50, 16], [84, 78], [16, 78]], W); man(50, 56, 0.95, BK); T('횡단보도', 50, 88, 13, W, 70); break;
    case '324': penta(BLUE); man(38, 48, 0.95, W); man(64, 53, 0.78, W); T('어린이보호', 50, 84, 15, W, 82); break;
    case '326': case '327': { const d = id === '326' ? -1 : 1; rect(BLUE, 2, 24, 96, 52); line([[50 - d * 36, 43], [50 + d * 22, 43]], 13, W); head(50 + d * 31, 43, d * Math.PI / 2, 15, W); T('일방통행', 50, 65, 13, W, 80); break; }
    case '328': rect(BLUE, 20, 2, 60, 96); up(W, 0, 72); T('일방통행', 50, 85, 12.5, W, 54); break; case '329': rect(BLUE); turn(-1, W, 2); T('비보호', 50, 86, 17, W, 70); break;
    case '330': rect(BLUE); rect(W, 20, 22, 60, 38); g.fillStyle = BLUE; for (const u of [25, 39, 53, 67]) g.fillRect(u, 28, 10, 13); g.fillStyle = W; for (const u of [33, 67]) { g.beginPath(); g.arc(u, 62, 7, 0, 7); g.fill(); } T('전용', 50, 83, 19, W, 70); break;
    case '301': circ(48, BLUE); car(50, 42, 1.3, W); T('전용', 50, 73, 18, W, 60); break;
    case '306': circ(48, BLUE); turn(1, W); break; case '307': circ(48, BLUE); turn(-1, W); break; case '311': circ(48, BLUE); uturn(W); T('유턴', 50, 86, 11, W); break;
    case '308': circ(48, BLUE); up(W, -10, 80); line([[40, 58], [64, 58]], 9, W); head(71, 58, Math.PI / 2, 11, W); break; case '309': circ(48, BLUE); up(W, 10, 80); line([[60, 58], [36, 58]], 9, W); head(29, 58, -Math.PI / 2, 11, W); break;
    case '304': circ(48, BLUE); for (let i = 0; i < 3; i++) { const a = i * 2.094; g.strokeStyle = W; g.lineWidth = 9; g.beginPath(); g.arc(50, 50, 25, -a - 0.35, -a - 1.75, true); g.stroke(); const b = -a - 1.85; head(50 + 25 * Math.cos(b), 50 + 25 * Math.sin(b), b, 11, W); } break;
    case '312': circ(48, BLUE); for (const d of [-1, 1]) { line([[50 + d * 10, 32], [50 + d * 25, 58]], 8, W); head(50 + d * 29, 66, Math.PI - d * 0.5, 11, W); } break; case '313': circ(48, BLUE); line([[34, 30], [58, 58]], 10, W); head(66, 67, 2.36, 14, W); break;
    case '101': tri(); line([[50, 36], [50, 80]], 7, BK); line([[31, 60], [69, 60]], 7, BK); break; case '104': tri(); line([[46, 36], [46, 80]], 7, BK); line([[46, 60], [67, 60]], 7, BK); break;
    case '107': tri(); line([[48, 80], [48, 44]], 7, BK); head(48, 40, 0, 9, BK); line([[66, 78], [50, 60]], 6, BK); break;
    case '111': case '112': { const d = id === '111' ? 1 : -1; tri(); line([[50 - d * 7, 80], [50 - d * 7, 62], [50 + d * 5, 48]], 7, BK); head(50 + d * 8, 44, d * 0.7, 9, BK); break; }
    case '119': tri(); line([[42, 80], [42, 42]], 6, BK); line([[60, 80], [60, 66], [54, 56], [54, 42]], 6, BK); break;
    case '129': tri(); g.fillStyle = BK; g.beginPath(); g.moveTo(24, 76); g.quadraticCurveTo(38, 76, 42, 66); g.quadraticCurveTo(50, 54, 58, 66); g.quadraticCurveTo(62, 76, 76, 76); g.fill(); break;
    case '132': tri(); man(50, 60, 0.95, BK); break; case '133': tri(); man(42, 64, 0.75, BK); man(59, 67, 0.62, BK); break; case '134': tri(); bike(50, 66, 0.85, BK); break; case '140': tri(); T('위험', 50, 68, 19, BK, 44); break;
    case '751': rect(YEL, 14, 1, 72, 98); T('어린이', 50, 13, 15, BK, 62); T('보호구역', 50, 28, 15, BK, 64); g.save(); g.translate(20, 34); g.scale(0.6, 0.6); ring(); T(tx, 50, 53, 46, BK, 66); g.restore(); break;
    default: rect('#d9dbdc'); // 도안 없는 번호
  }
}
function wrap(s) { // 보조표지 글을 1~3줄로
  const t = s.replace(/(?=\()|(?<=[^\d~(:\s])(?=\d\d:\d\d)/g, ' ').replace(/\s+/g, ' ').trim(), n = t.length <= 6 ? 1 : t.length <= 14 ? 2 : 3; if (n === 1) return [t];
  const w = t.split(' '), out = []; let c = ''; const L = Math.ceil(t.length / n) + 1;
  for (const a of w) { let b = a; if (c && (c + ' ' + b).length > L) { out.push(c); c = ''; } c = c ? c + ' ' + b : b; while (c.length > L + 3 && !/[~:]/.test(c)) { out.push(c.slice(0, L)); c = c.slice(L); } } if (c) out.push(c); return out;
}
export function sheet() {
  const k = mob ? 0.5 : 1, Z = 2048 * k, U = 128 * k, c = document.createElement('canvas'); c.width = c.height = Z; const g = c.getContext('2d'), FONT = 'Pretendard, "Pretendard Variable", sans-serif', uv = [], pic = META.signs.filter((s) => s[0] !== '4').length, wy = Math.ceil(pic / 16);
  META.signs.forEach(([id, tx], i) => {
    const w = id === '4', j = i - pic, x = (w ? j >> 1 & 15 : i & 15) * U, y = w ? (wy + (j >> 5)) * U + (j & 1) * U / 2 : (i >> 4) * U; if (y >= Z) return void uv.push(null);
    g.save(); g.beginPath(); g.rect(x, y, U, w ? U / 2 : U); g.clip(); g.translate(x + 2 * k, y + 2 * k); g.scale((U - 4 * k) / 100, (U - 4 * k) / 100);
    if (w) { g.fillStyle = BK; g.beginPath(); g.roundRect(0, 0, 100, 48, 4); g.fill(); g.fillStyle = tx === '견인지역' ? RED : W; g.beginPath(); g.roundRect(1.6, 1.6, 96.8, 44.8, 3); g.fill(); const L = wrap(tx), z = Math.min([0, 30, 20, 14][L.length] || 11, 92 / Math.max(...L.map((s) => s.length)) * 1.15); g.fillStyle = tx === '견인지역' ? W : BK; g.font = `800 ${z}px ${FONT}`; g.textAlign = 'center'; g.textBaseline = 'middle'; L.forEach((s, n) => g.fillText(s, 50, 24.5 + (n - (L.length - 1) / 2) * z * 1.1, 93)); }
    else drawSign(g, id, tx, FONT); // 751(어린이보호구역 통합표지)만 세로로 긴 판
    g.restore(); const e = 2 * k; uv.push([(x + e) / Z, 1 - (y + e) / Z, (x + U - e) / Z, 1 - (y + (w ? U / 2 - e / 2 : U) - e) / Z, w ? 0.62 : id === '751' ? 1.05 : 0.62, w ? 0.3 : id === '751' ? 1.05 : 0.62]);
  });
  return { c, uv };
}
function atlas() {
  const { c, uv } = sheet(), t = new THREE.CanvasTexture(c); t.colorSpace = THREE.SRGBColorSpace; t.anisotropy = 8; X.renderer.initTexture(t); c.width = c.height = 0; return { t, uv };
}

// ---- 타일 하나
export const lampsOf = (t) => (t.st ? t.st.poles.filter((p) => p.k === 1) : []);
export function build(t, grp) {
  const D = t.st; if (!D) return; const ox = t.tx * TS, oy = t.ty * TS, H = X.H;
  if (!mat) { mat = new GFX.LMat({ vertexColors: true }); keep.add(mat); }
  const wet = (x, y) => t.mask[Math.floor((1 - y / TS) * 128) * 128 + Math.floor(x / TS * 128)] & 1; // 물 위에 찍힌 것
  const M = new THREE.Matrix4(), Q = new THREE.Quaternion(), Y = new THREE.Vector3(0, 1, 0), V = new THREE.Vector3(), SC = new THREE.Vector3(1, 1, 1);
  const inst = (k, L, m = mat, shadow = true) => { if (!L.length) return; const o = new THREE.InstancedMesh(typeof k === 'string' ? geo(k) : k, m, L.length); L.forEach(([x, y, h, sy], i) => o.setMatrixAt(i, M.compose(V.set(x, H(ox + x, oy + y) - 0.03, -y), Q.setFromAxisAngle(Y, h), SC.set(1, sy > 0 ? sy : 1, 1)))); o.castShadow = shadow; o.receiveShadow = shadow; o.computeBoundingSphere(); grp.add(o); return o; };
  const by = [[], [], [], []]; for (const p of D.poles) if (!wet(p.x, p.y)) by[p.k].push([p.x, p.y, p.h + (p.left ? Math.PI : 0), p]);
  if (!S.atlas) S.atlas = atlas();
  for (const p of D.poles) { p.sum = 0; for (const s of p.s) { const u = S.atlas.uv[s & 0x7fff]; if (u && !(s >> 15)) p.sum += u[5] + 0.03; } }
  inst('pole', by[0]); inst('post', by[2].map((a) => [a[0], a[1], a[2], (topOf(a[3], a[3].sum) + 0.06) / 3.2]));
  if (by[3].length) { inst('lampS', by[3]); inst('lampH', by[3], X.matHead, false); }
  ITEMS.forEach((k, i) => inst(k, D.items.filter((a) => a[2] === i && !wet(a[0], a[1])).map((a) => [a[0], a[1], a[3]])));
  signs(t, grp, D.poles.filter((p) => p.s.length && !wet(p.x, p.y)));
  S.n++;
}
const topOf = (p, sum) => (p.k === 2 ? 2.0 : 2.35) + Math.max(0.6, sum); // 맨 아래 판이 땅에서 2m 위(사람 머리 위)
function signs(t, grp, L) { // 표지판: 타일마다 판 메시 하나. 앞은 그림, 뒤는 회색(gl_FrontFacing)
  if (!L.length) return;
  if (!matSign) { matSign = new GFX.LMat({ map: S.atlas.t, alphaTest: 0.5, side: THREE.DoubleSide }); matSign.onBeforeCompile = (s) => { s.fragmentShader = s.fragmentShader.replace('#include <alphatest_fragment>', '#include <alphatest_fragment>\n if (!gl_FrontFacing) diffuseColor.rgb = vec3(0.42);'); }; keep.add(matSign); }
  const P = [], N = [], T = [], I = [], uv = S.atlas.uv, ox = t.tx * TS, oy = t.ty * TS;
  for (const p of L) {
    const S1 = p.s.map((s) => [uv[s & 0x7fff], s >> 15]).filter((a) => a[0]), sum = p.sum;
    const z0 = X.H(ox + p.x, oy + p.y), r = p.k === 0 ? 0.19 : p.k === 1 ? 0.12 : 0.06; let top = topOf(p, sum), last = top;
    for (const [u, b] of S1) {
      const w = u[4] / 2, h = u[5], y1 = b ? last : top, y0 = y1 - h; if (!b) { last = top; top = y0 - 0.03; }
      const c = -Math.cos(p.h) * (b ? -1 : 1), s = -Math.sin(p.h) * (b ? -1 : 1), cx = p.x + c * r, cy = p.y + s * r, ax = -s * w, ay = c * w, n = P.length / 3; // 앞면 법선 (c, s) = 오는 차 쪽. 보는 사람의 오른쪽 = (-s, c)
      P.push(cx - ax, z0 + y1, -(cy - ay), cx + ax, z0 + y1, -(cy + ay), cx + ax, z0 + y0, -(cy + ay), cx - ax, z0 + y0, -(cy - ay)); for (let i = 0; i < 4; i++) N.push(c, 0, -s); T.push(u[0], u[1], u[2], u[1], u[2], u[3], u[0], u[3]); I.push(n, n + 2, n + 1, n, n + 3, n + 2);
    }
  }
  const g = new THREE.BufferGeometry(); g.setAttribute('position', new THREE.Float32BufferAttribute(P, 3)); g.setAttribute('normal', new THREE.Float32BufferAttribute(N, 3)); g.setAttribute('uv', new THREE.Float32BufferAttribute(T, 2)); g.setIndex(I); g.computeBoundingSphere();
  const m = new THREE.Mesh(g, matSign); m.receiveShadow = true; grp.add(m);
}
