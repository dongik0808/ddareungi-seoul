// 신호등·횡단보도(data/signal/* ← tools/build_signals.py, 서울): 위치·팔 방향과 길이·등 종류·횡단보도 무늬는 실제 자료, 신호 시간은 공개 자료가 없어 근사.
// 자료가 없는 곳(서울 밖)은 index.html detectSignals 가 만든 교차로를 같은 모형으로 그린다. 정지선(stops)은 여기 한 격자(GRID)에 모아 차·버스·신호 위반이 같이 쓴다.
import * as THREE from 'three';
import * as GFX from './gfx.js?v=20261226c';

const TS = 1000, CELL = 64, GRID = new Map(), packs = new Map(); let X = null, META = null, ready = null;
export const init = (h) => { X = h; return (ready = (async () => { try { META = await (await fetch('data/signal/meta.json')).json(); META.has = new Set(META.packs); } catch (e) { META = null; } })()); };
export async function pack(px, py) {
  const k = px + '_' + py; await ready; if (!META || !META.has.has(k)) return null;
  if (!packs.has(k)) packs.set(k, X.fetchBin(`data/signal/p_${k}.bin`).then(parse).catch((e) => { console.warn('signal', e.message); packs.delete(k); return null; }));
  return packs.get(k);
}
function parse(buf) {
  const d = new DataView(buf), M = new Map(); let o = 2; const u8 = () => d.getUint8(o++), u16 = () => { o += 2; return d.getUint16(o - 2, true); }, i16 = () => { o += 2; return d.getInt16(o - 2, true); }, i32 = () => { o += 4; return d.getInt32(o - 4, true); };
  const Z = () => { const v = i16(); return v === 0x7fff ? null : v / 10; };
  for (let n = d.getUint16(0, true); n > 0; n--) {
    const key = i16() + '_' + i16(), T = { cov: u8(), bits: null, ctl: [], cw: [], stop: [], pole: [], head: [], ped: [] }; if (T.cov === 2) { T.bits = new Uint8Array(buf.slice(o, o + 32)); o += 32; }
    const [a, b, c, e, f, g] = [u16(), u16(), u16(), u16(), u16(), u16()];
    for (let i = 0; i < a; i++) T.ctl.push([i32() / 10, i32() / 10, u8()]);
    for (let i = 0; i < b; i++) T.cw.push({ x: u16() / 20, y: u16() / 20, a: i16() / 1e4, hw: u8() / 10, cls: u8(), z: Z(), k: u8() });
    for (let i = 0; i < c; i++) T.stop.push({ x: u16() / 20, y: u16() / 20, d: i16() / 1e4, hw: u8() / 10, cls: u8(), z: Z(), id: u16(), f: u8() });
    for (let i = 0; i < e; i++) T.pole.push([u16() / 20, u16() / 20]);
    for (let i = 0; i < f; i++) { const h = { p: u16(), arm: i16() / 1e4, len: u8() / 10, k: u8() }, m = u8(); h.n = m & 15; h.b = m >> 4; h.d = i16() / 1e4; h.id = u16(); h.f = u8(); T.head.push(h); }
    for (let i = 0; i < g; i++) T.ped.push({ p: u16(), d: i16() / 1e4, id: u16(), f: u8() });
    M.set(key, T);
  }
  return M;
}
export const covered = (sg, x, y) => !!sg && (sg.cov === 1 || !!(sg.bits[(Math.floor(y / 62.5) & 15) * 2 + ((Math.floor(x / 62.5) & 15) >> 3)] >> (Math.floor(x / 62.5) & 7) & 1)); // 이 점이 실제 자료가 있는 곳인가(타일 안 좌표)

// ---- 신호 시간(근사): 두 묶음이 번갈아. 4색등이 있는 교차로는 직진 뒤 좌회전 화살표 단계가 있다(48초), 없으면 36초. 0 초록 1 노랑 2 빨강 3 좌회전 화살표(+빨강)
const sigs = new Map();
export function sigOf(id, left) { const k = id * 2 + (left ? 1 : 0); let s = sigs.get(k); if (!s) { const h = Math.sin(id * 12.9898 + 4.1) * 43758.5453; sigs.set(k, (s = { off: (h - Math.floor(h)) * 48, left: !!left })); } return s; }
export function state(sig, grp, now) {
  const T = sig.left ? 48 : 36; let t = ((now / 1000 + sig.off) % T + T) % T;
  if (sig.left) { t = (t - grp * 24 + 48) % 48; return t < 14 ? 0 : t < 17 ? 1 : t < 22 ? 3 : t < 24 ? 1 : 2; }
  if (grp === 0) return t < 15 ? 0 : t < 18 ? 1 : 2; return t < 19 ? 2 : t < 32 ? 0 : t < 35 ? 1 : 2;
}
export function pedState(sig, grp, now) { // 0 초록 1 깜빡임 2 빨강: 건너는 길(grp)이 멈추고 다른 묶음이 초록일 때만
  const T = sig.left ? 48 : 36, t = ((now / 1000 + sig.off) % T + T) % T, s = sig.left ? (grp ? 1 : 25) : grp ? 1 : 20; return t < s || t >= s + 12 ? 2 : t < s + 6 ? 0 : 1;
}

// ---- 정지선: {x, y, z, ux, uy(차가 오는 쪽), w, sig, grp}
export function addStops(t) { for (const s of t.stops) { const k = Math.floor(s.x / CELL) + ',' + Math.floor(s.y / CELL); let a = GRID.get(k); if (!a) GRID.set(k, (a = [])); a.push(s); s.key = k; } }
export function dropStops(t) { for (const s of t.stops || []) { const a = GRID.get(s.key), i = a ? a.indexOf(s) : -1; if (i >= 0) { a.splice(i, 1); if (!a.length) GRID.delete(s.key); } } }
export function gapTo(x, y, z, h, len, v, now) { // 앞의 빨간 신호 정지선까지 남은 거리(없으면 Infinity)
  const c = Math.cos(h), s = Math.sin(h), cx = Math.floor(x / CELL), cy = Math.floor(y / CELL); let g = Infinity;
  for (let i = -1; i <= 1; i++) for (let j = -1; j <= 1; j++) for (const p of GRID.get((cx + i) + ',' + (cy + j)) || []) {
    if (p.ux * c + p.uy * s > -0.82) continue; const dx = p.x - x, dy = p.y - y, f = dx * c + dy * s; if (f < 0 || f > 62) continue;
    if (Math.abs(dx * p.uy - dy * p.ux) > p.w / 2 + 0.8 + f * 0.06 || (z != null && Math.abs(p.z - z) > 3 + f * 0.08)) continue;
    const d = f - len / 2 - 0.4; if (d < -1.5 || d > g) continue; const st = state(p.sig, p.grp, now); if (st >= 2 || (st === 1 && d > v * 1.2)) g = d;
  }
  return g;
}

// ---- 노면 표시
export function paint(CW, cw, stops, ox, oy) { // CW {pos, col, idx} 에 흰 칠을 더한다
  const { H, RLIFT, WHITE } = X;
  const quad = (o, a0, a1, b0, b1, ca, sa, hA, hB) => { // a = 길 방향, b = 그 오른쪽. hA·hB 는 a0·a1 의 높이
    const n = CW.pos.length / 3; for (const [a, b, h] of [[a0, b0, hA], [a1, b0, hB], [a1, b1, hB], [a0, b1, hA]]) { CW.pos.push(o.x + ca * a + sa * b, h, -(o.y + sa * a - ca * b)); CW.col.push(...WHITE); } CW.idx.push(n, n + 2, n + 1, n, n + 3, n + 2);
  };
  const hgt = (o, ca, sa, a) => (o.z != null ? o.z : H(ox + o.x + ca * a, oy + o.y + sa * a)) + (RLIFT[o.cls] || 0.3) + 0.07;
  for (const o of cw) {
    const ca = Math.cos(o.a), sa = Math.sin(o.a);
    if (o.k === 2) { const L = o.hw * 1.35 + 1; for (const q of [Math.PI / 4, -Math.PI / 4]) { const c = Math.cos(o.a + q), s = Math.sin(o.a + q); for (let a = 2; a + 0.45 <= L; a += 0.9) for (const g of [1, -1]) { const h = hgt(o, c, s, a * g); quad(o, Math.min(a * g, (a + 0.45) * g), Math.max(a * g, (a + 0.45) * g), -1.9, 1.9, c, s, h, h); } } continue; }
    const W = o.hw - 0.3, rows = o.k === 1 ? [[-3.35, -0.12, 0], [0.12, 3.35, 0.45]] : [[-2, 2, 0]]; // 이단 = 두 줄이 반 칸 엇갈림(항공사진)
    for (const [a0, a1, sh] of rows) { const h0 = hgt(o, ca, sa, a0), h1 = hgt(o, ca, sa, a1); for (let b = -W + sh; b + 0.45 <= W + 0.01; b += 0.9) quad(o, a0, a1, b, b + 0.45, ca, sa, h0, h1); }
  }
  for (const s of stops) { const o = { x: s.x - ox, y: s.y - oy }, ca = -s.ux, sa = -s.uy; quad(o, -0.35, 0, s.ow ? -s.w / 2 + 0.2 : 0.1, s.w / 2 - 0.2, ca, sa, s.z, s.z); }
}

// ---- 기둥·팔·등. heads: {x, y, arm, len, k, n, b, d, sig, grp}, peds: {x, y, d, sig, grp} (세계 좌표)
const LAMPS = { 1: 2, 2: 3, 3: 4, 5: 3, 22: 3 }, ON = { r: new THREE.Color(0xff3b30), y: new THREE.Color(0xffc21a), g: new THREE.Color(0x22e27a) }, OFF = new THREE.Color(0x2a2d30);
let G = null, matArrow = null;
function shapes() { // 공유 형상
  const box = (w, h, d, x = 0, y = 0, z = 0) => new THREE.BoxGeometry(w, h, d).translate(x, y, z), s = new THREE.Shape(); s.moveTo(-0.11, 0); s.lineTo(0, 0.1); s.lineTo(0, 0.04); s.lineTo(0.11, 0.04); s.lineTo(0.11, -0.04); s.lineTo(0, -0.04); s.lineTo(0, -0.1); s.closePath();
  G = { pole: new THREE.CylinderGeometry(0.11, 0.13, 5.9, 6).translate(0, 2.95, 0), low: new THREE.CylinderGeometry(0.055, 0.065, 3.3, 6).translate(0, 1.65, 0), arm: box(0.12, 0.12, 1, 0, 0, -0.5), head: box(0.3, 0.4, 0.44), lamp: new THREE.CylinderGeometry(0.135, 0.135, 0.05, 12).rotateZ(Math.PI / 2), arrow: new THREE.ShapeGeometry(s).rotateY(-Math.PI / 2), ped: box(0.2, 0.74, 0.36), sq: box(0.03, 0.26, 0.26), aux: box(0.18, 0.78, 0.27) };
  for (const g of Object.values(G)) X.shared.add(g); matArrow = new THREE.MeshBasicMaterial({ color: 0xffffff, side: THREE.DoubleSide });
}
export function build(t, grp, poles, heads, peds) {
  t.sigUp = null; if (!heads.length && !peds.length) return; if (!G) shapes(); const ox = t.tx * TS, oy = t.ty * TS, { matPole, matHead, matLamp, H } = X;
  const Y = new THREE.Vector3(0, 1, 0), at = (x, y, z, h, sx = 1, sy = 1, sz = 1) => new THREE.Matrix4().compose(new THREE.Vector3(x - ox, z, -(y - oy)), new THREE.Quaternion().setFromAxisAngle(Y, h), new THREE.Vector3(sx, sy, sz)), mul = (B, x, y, z, sx = 1, sy = 1, sz = 1) => B.clone().multiply(new THREE.Matrix4().makeTranslation(x, y, z)).multiply(new THREE.Matrix4().makeScale(sx, sy, sz));
  const inst = (g, m, L, sh) => { if (!L.length) return null; const o = new THREE.InstancedMesh(g, m, L.length); L.forEach((M, i) => o.setMatrixAt(i, M)); o.castShadow = !!sh; o.receiveShadow = !!sh; o.computeBoundingSphere(); grp.add(o); return o; };
  const PO = [], LO = [], AR = [], HD = [], PB = [], AX = [], RL = [], AW = [], SQ = [], W = []; // W: 바뀌는 등 [종류, 신호, 묶음, 첫 등 번호…]
  for (const p of poles) (p.tall ? PO : LO).push(at(p.x, p.y, H(p.x, p.y), 0));
  for (const h of heads) {
    const z = H(h.x, h.y), N = LAMPS[h.k] || 3;
    if (h.k === 5) { const B = at(h.x, h.y, z, h.d); AX.push(mul(B, -0.2, 3.1, 0)); const w = { k: 5, sig: h.sig, grp: h.grp, i: RL.length, st: -1 }; for (let j = 0; j < 3; j++) RL.push(mul(B, -0.31, 3.35 - j * 0.25, 0, 1, 0.72, 0.72)); W.push(w); continue; } // 차량 보조등(세로, 기둥에)
    if (h.len > 0.3) AR.push(at(h.x, h.y, z + 5.55, h.arm - Math.PI / 2, 1, 1, h.len));
    const gap = N * 0.44 + 0.75, cnt = Math.max(1, Math.min(h.n, 1 + Math.floor(Math.max(0, h.len - 1.6) / gap))), back = Math.min(h.b, cnt);
    for (let q = 0; q < cnt + back; q++) {
      const rev = q >= cnt, r = Math.max(0.45, h.len - 0.2 - (rev ? q - cnt : q) * gap), x = h.x + Math.cos(h.arm) * r, y = h.y + Math.sin(h.arm) * r, B = at(x, y, z + 5.55, h.d + (rev ? Math.PI : 0)), dx = rev ? -0.24 : back ? -0.08 : 0; HD.push(mul(B, dx, 0, 0, 1, 1, N));
      const w = { k: h.k, sig: h.sig, grp: h.grp, i: RL.length, a: -1, st: -1 }; let j = 0; for (let e = 0; e < N; e++) { const zz = (e - (N - 1) / 2) * 0.42; if (h.k === 3 && e === 2) { w.a = AW.length; AW.push(mul(B, dx - 0.18, 0, zz)); } else { RL.push(mul(B, dx - 0.17, 0, zz)); j++; } } W.push(w); // 운전자가 볼 때 왼쪽부터 빨강·노랑·(화살표)·초록
    }
  }
  for (const p of peds) { const B = at(p.x, p.y, H(p.x, p.y), p.d + Math.PI); PB.push(mul(B, -0.2, 2.75, 0)); W.push({ k: 7, sig: p.sig, grp: p.grp, i: SQ.length, st: -1 }); SQ.push(mul(B, -0.31, 2.92, 0), mul(B, -0.31, 2.58, 0)); }
  inst(G.pole, matPole, PO, 1); inst(G.low, matPole, LO, 1); inst(G.arm, matPole, AR, 1); inst(G.head, matHead, HD, 1); inst(G.ped, matHead, PB); inst(G.aux, matHead, AX);
  const L = inst(G.lamp, matLamp, RL), A = inst(G.arrow, matArrow, AW), S = inst(G.sq, matLamp, SQ); for (const [o, n] of [[L, RL.length], [A, AW.length], [S, SQ.length]]) if (o) for (let i = 0; i < n; i++) o.setColorAt(i, OFF);
  t.sigUp = (now) => {
    const bl = Math.floor(now / 500) & 1; let ch = 0;
    for (const w of W) {
      const st = w.k === 1 ? bl : w.k === 7 ? (() => { const s = pedState(w.sig, w.grp, now); return s === 1 ? 1 + bl * 2 : s; })() : state(w.sig, w.grp, now); if (st === w.st) continue; w.st = st;
      if (w.k === 7) { S.setColorAt(w.i, st === 2 ? ON.r : OFF); S.setColorAt(w.i + 1, st < 2 ? ON.g : OFF); ch |= 4; continue; } // 3 = 깜빡임의 꺼진 순간
      ch |= 1; if (w.k === 1) { L.setColorAt(w.i, st ? ON.y : OFF); L.setColorAt(w.i + 1, st ? OFF : ON.y); continue; }
      L.setColorAt(w.i, st >= 2 ? ON.r : OFF); L.setColorAt(w.i + 1, st === 1 ? ON.y : OFF); L.setColorAt(w.i + 2, st === 0 ? ON.g : OFF); if (w.a >= 0) { A.setColorAt(w.a, st === 3 ? ON.g : OFF); ch |= 2; }
    }
    if (ch & 1) L.instanceColor.needsUpdate = true; if (ch & 2 && A) A.instanceColor.needsUpdate = true; if (ch & 4) S.instanceColor.needsUpdate = true;
  };
}
