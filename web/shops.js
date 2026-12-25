// 실제 가게 간판(data/shops.bin + data/shops/c_*.bin ← tools/build_shops.py, 소상공인시장진흥공단 상가정보).
// 상호·층·건물은 실제 자료, 벽에서의 자리·간판 모양·체인이 아닌 가게의 색은 근사. 로고는 비상업 전제(tools/shop_logos.txt). 플레이어 둘레 250m 칸만 만들고 멀어지면 지운다.
// 한 칸 = 메시 하나(판 → 글자 순서라 멀면 drawRange 로 글자를 뺀다). 글자는 한 장짜리 글자판(R8, 42×42칸)에서 찍어 투명 처리 없이 판 색과 섞는다.
import * as THREE from 'three';
import * as GFX from './gfx.js?v=20261225c';

const mob = matchMedia('(pointer:coarse)').matches, R = mob ? 200 : 420, RT = mob ? 130 : 260, CH = 250, GRID = 42;
export const S = { st: 0, h: null, cells: new Map(), chunks: new Map(), n: 0, ms: 0 };
export const uShop = { value: 0 };
const uLogo = { value: null }, uGly = { value: null }, glyphs = new Map(); let X = null, mat = null, base = null, todo = null, tickN = 0;

const NEU = [['#f3f1ec', '#1c1c1c'], ['#22252a', '#f4f4f2'], ['#3a2a20', '#f3e7d3'], ['#ece6da', '#4a2e1c'], ['#1d2b44', '#ffffff'], ['#f7f7f5', '#7a1f1f'], ['#303a34', '#f2f0e6'], ['#5a5d61', '#ffffff']]; // 체인이 아닌 가게: 색 자료가 없어 흔한 무채색 간판
const rgb = (h) => [parseInt(h.slice(1, 3), 16), parseInt(h.slice(3, 5), 16), parseInt(h.slice(5, 7), 16)];
const NEUC = NEU.map((a) => a.map(rgb)); let BRC = [], LOGO = []; // LOGO: 브랜드 번호 → [u0, v0, u1, v1, 가로/세로] (web/gfx/logos.* ← tools/make_shop_logos.py)

function material(uNight) {
  const m = new GFX.LMat({ color: 0xffffff });
  m.onBeforeCompile = (sh) => {
    sh.uniforms.uGly = uGly; sh.uniforms.uLogo = uLogo; sh.uniforms.uNight = uNight;
    sh.vertexShader = sh.vertexShader.replace('#include <common>', '#include <common>\nattribute vec3 bg; attribute vec4 fg; attribute vec2 guv; varying vec3 vBg; varying vec4 vFg; varying vec2 vGv;')
      .replace('#include <begin_vertex>', '#include <begin_vertex>\nvBg = pow(bg, vec3(2.2)); vFg = vec4(pow(fg.rgb, vec3(2.2)), fg.a); vGv = guv;');
    sh.fragmentShader = sh.fragmentShader.replace('#include <common>', '#include <common>\nuniform sampler2D uGly, uLogo; uniform float uNight; varying vec3 vBg; varying vec4 vFg; varying vec2 vGv;')
      .replace('#include <color_fragment>', `#include <color_fragment>
  float gls = step(0.9, vFg.a), lgo = step(0.7, vFg.a) * (1.0 - gls), ga = texture2D(uGly, vGv).r * (1.0 - step(0.7, vFg.a)); vec3 sg = mix(mix(vBg, vFg.rgb, ga), pow(texture2D(uLogo, vGv).rgb, vec3(2.2)), lgo);
  if (gls > 0.5) { vec2 q = vGv * 16.0; float w = fwidth(q.x) + 0.001, fr = max(1.0 - smoothstep(0.03, 0.03 + w, abs(fract(q.x / 1.5) - 0.5) * 1.5 - 0.0), 1.0 - smoothstep(0.05, 0.05 + w, abs(q.y - 2.1))); sg = mix(vec3(0.045, 0.05, 0.055) + vec3(0.05, 0.042, 0.03) * smoothstep(0.6, 2.4, q.y), vec3(0.13), fr * 0.8); }
  diffuseColor.rgb = sg * 0.92;`)
      .replace('#include <roughnessmap_fragment>', '#include <roughnessmap_fragment>\nroughnessFactor = mix(0.55, 0.12, gls);')
      .replace('#include <emissivemap_fragment>', '#include <emissivemap_fragment>\ntotalEmissiveRadiance += uNight * mix(sg * (0.35 + 0.5 * ga) * step(0.25, vFg.a), vec3(0.42, 0.33, 0.21) * smoothstep(-0.02, 0.18, vGv.y), gls);');
  };
  m.customProgramCacheKey = () => 'shops'; return m;
}

// 글자판: 자료에 나오는 글자를 미리 몇 프레임에 나눠 그리고 한 번만 올린다
function glyphJob(chars) {
  const cell = mob ? 24 : 48, W = GRID * cell, cv = document.createElement('canvas'); cv.width = cv.height = W; const g = cv.getContext('2d', { willReadFrequently: true });
  g.fillStyle = '#fff'; g.textBaseline = 'alphabetic'; g.font = `800 ${cell * 0.8}px Pretendard, sans-serif`; const L = [...chars]; let i = 0;
  return () => {
    for (const e = Math.min(L.length, i + 90); i < e; i++) {
      const c = L[i], n = i + 1, x = (n % GRID) * cell, y = Math.floor(n / GRID) * cell, w = Math.min(cell - 3, g.measureText(c).width); // 0번 칸은 빈칸(판)
      g.fillText(c, x + 1.5, y + cell * 0.8, cell - 3); glyphs.set(c, [x / W, (x + w + 3) / W, (y + 0.5) / W, (y + cell - 0.5) / W, (w + 1) / cell]);
    }
    if (i < L.length) return false;
    const d = g.getImageData(0, 0, W, W).data, a = new Uint8Array(W * W); for (let k = 0, j = 3; k < a.length; k++, j += 4) a[k] = d[j]; cv.width = 0;
    const t = new THREE.DataTexture(a, W, W, THREE.RedFormat); t.minFilter = THREE.LinearMipmapLinearFilter; t.magFilter = THREE.LinearFilter; t.generateMipmaps = true; t.anisotropy = mob ? 2 : 8; t.unpackAlignment = 1; t.needsUpdate = true; t.onUpdate = () => { t.image.data = null; t.onUpdate = null; };
    uGly.value = t; X.renderer.initTexture(t); return true;
  };
}

export function init(ctx) { // ctx: scene, renderer, fetchBin, tiles, H, uNight, settings
  X = ctx; mat = material(ctx.uNight); const t = new THREE.DataTexture(new Uint8Array([255]), 1, 1, THREE.RedFormat); t.needsUpdate = true; uGly.value = t; uLogo.value = t;
  base = new THREE.Mesh(geo(new Buf(1), 0), mat); base.visible = false; base.receiveShadow = true; ctx.scene.add(base); // 셰이더를 다른 재질과 함께 미리 준비
}
async function logos() { // 로고판(없거나 못 받으면 글씨 간판)
  try {
    const V = '?v=20261225a', G = await (await fetch(new URL('gfx/logos.json' + V, import.meta.url))).json(), im = new Image(); im.src = new URL('gfx/logos.webp' + V, import.meta.url); await im.decode();
    const t = new THREE.Texture(im); t.flipY = false; t.colorSpace = THREE.NoColorSpace; t.anisotropy = mob ? 2 : 8; t.needsUpdate = true; X.renderer.initTexture(t); uLogo.value = t; return G;
  } catch (e) { console.warn('간판 로고 없음', e.message); return null; }
}
function logo(B, q, cx, cy, cz, rx, rz, nx, nz, maxH, maxW) { const h = Math.min(maxH, maxW / q[4]), w = h * q[4] / 2, y0 = cy - h / 2, y1 = cy + h / 2; B.quad([cx - rx * w, y0, cz - rz * w, cx + rx * w, y0, cz + rz * w, cx + rx * w, y1, cz + rz * w, cx - rx * w, y1, cz - rz * w], nx, 0, nz, [0, 0, 0], [0, 0, 0], 204, q[0], q[3], q[2], q[1]); }
function load() {
  S.st = 1;
  Promise.all([X.fetchBin('data/shops.bin'), logos()]).then(([b, G]) => { S.h = JSON.parse(new TextDecoder().decode(b)); S.set = new Set(S.h.cells.map((c) => c.join())); BRC = S.h.brands.map(([, b, f]) => [rgb(b), rgb(f)]); if (G) S.h.brands.forEach(([n], i) => { const q = G.logos[n]; if (q) { BRC[i][0] = rgb(q[4]); LOGO[i] = [q[0] / G.w, q[1] / G.h, (q[0] + q[2]) / G.w, (q[1] + q[3]) / G.h, q[2] / q[3]]; } }); todo = glyphJob(S.h.chars); S.st = 2; })
    .catch((e) => { S.st = -1; console.warn('가게 간판 자료 없음', e.message); });
}
function cell(cx, cy) {
  const k = cx + ',' + cy; let c = S.cells.get(k); if (c) return c.ix ? c : null; if (!S.set.has(k)) return null;
  c = { ix: null }; S.cells.set(k, c);
  X.fetchBin(`data/shops/c_${cx}_${cy}.bin`).then((buf) => {
    const dv = new DataView(buf), n = dv.getUint32(0, true), nm = new TextDecoder().decode(new Uint8Array(buf, 4 + n * 12)).split('\n'), ix = new Map();
    c.dv = dv; c.nm = nm; c.x0 = cx * S.h.cell; c.y0 = cy * S.h.cell; c.cx = cx; c.cy = cy;
    for (let i = 0; i < n; i++) { const o = 4 + i * 12, q = Math.floor((c.x0 + dv.getInt16(o, true) / 10) / CH) + ',' + Math.floor((c.y0 + dv.getInt16(o + 2, true) / 10) / CH); const a = ix.get(q); if (a) a.push(i); else ix.set(q, [i]); }
    c.ix = ix;
  }).catch((e) => { console.warn(e.message); setTimeout(() => S.cells.delete(k), 15000); });
  return null;
}

// 정점 28바이트: 위치 f32×3 · 법선 i8×4 · 바탕 u8×4 · 글씨 u8×4 · 글자판 좌표 u16×2
class Buf {
  constructor(q) { this.a = new ArrayBuffer(q * 4 * 28); this.f = new Float32Array(this.a); this.b = new Uint8Array(this.a); this.i = new Int8Array(this.a); this.u = new Uint16Array(this.a); this.n = 0; this.cap = q; }
  quad(p, nx, ny, nz, bg, fg, fa, u0, v0, u1, v1) { // p: 왼아래 → 오른아래 → 오른위 → 왼위 (three 좌표)
    if (this.n >= this.cap) { const o = new Uint8Array(this.a), c = this.n; const B2 = new Buf(this.cap * 2); new Uint8Array(B2.a).set(o); Object.assign(this, B2); this.n = c; }
    for (let k = 0; k < 4; k++) {
      const v = this.n * 4 + k, o = v * 7, y = v * 28; this.f[o] = p[k * 3]; this.f[o + 1] = p[k * 3 + 1]; this.f[o + 2] = p[k * 3 + 2];
      this.i[y + 12] = nx * 127; this.i[y + 13] = ny * 127; this.i[y + 14] = nz * 127; this.b.set(bg, y + 16); this.b.set(fg, y + 20); this.b[y + 23] = fa;
      this.u[v * 14 + 12] = (k === 1 || k === 2 ? u1 : u0) * 65535; this.u[v * 14 + 13] = (k > 1 ? v1 : v0) * 65535;
    }
    this.n++;
  }
}
let IDX = null; // 사각형 순번은 모든 칸이 나눠 쓴다
function index(q) { if (!IDX || IDX.count < q * 6) { const n = Math.max(q, 16000), a = new Uint32Array(n * 6); for (let i = 0; i < n; i++) a.set([i * 4, i * 4 + 1, i * 4 + 2, i * 4, i * 4 + 2, i * 4 + 3], i * 6); IDX = new THREE.BufferAttribute(a, 1); } return IDX; }
function geo(B) {
  const g = new THREE.BufferGeometry(), a = B.a, f = B.f;
  const n = Math.max(1, B.n) * 4, pos = new Float32Array(n * 3), nor = new Int8Array(n * 4), bg = new Uint8Array(n * 4), fg = new Uint8Array(n * 4), uv = new Uint16Array(n * 2), i8 = B.i, u8 = B.b, u16 = B.u;
  for (let v = 0; v < n; v++) { for (let k = 0; k < 3; k++) pos[v * 3 + k] = f[v * 7 + k]; for (let k = 0; k < 4; k++) { nor[v * 4 + k] = i8[v * 28 + 12 + k]; bg[v * 4 + k] = u8[v * 28 + 16 + k]; fg[v * 4 + k] = u8[v * 28 + 20 + k]; } uv[v * 2] = u16[v * 14 + 12]; uv[v * 2 + 1] = u16[v * 14 + 13]; }
  g.setAttribute('position', new THREE.BufferAttribute(pos, 3)); g.setAttribute('normal', new THREE.BufferAttribute(nor, 4, true)); g.setAttribute('bg', new THREE.BufferAttribute(bg, 4, true)); g.setAttribute('fg', new THREE.BufferAttribute(fg, 4, true)); g.setAttribute('guv', new THREE.BufferAttribute(uv, 2, true));
  g.setIndex(index(B.n)); g.computeBoundingSphere(); for (const k in g.attributes) g.attributes[k].onUpload(function () { this.array = null; }); return g; // GPU 에 올린 뒤 메모리를 비운다(순번은 공용이라 남긴다)
}

function text(B, s, cx, cy, cz, rx, rz, nx, nz, hh, maxW, bg, fg) { // 가운데(cx,cy,cz), 오른쪽 방향 (rx,rz), 바깥 법선. hh = 글자 칸 높이
  let W = 0; for (const c of s) W += c === ' ' ? 0.28 : (glyphs.get(c) || [0, 0, 0, 0, 0])[4]; if (!W) return 0; if (W * hh > maxW) hh = maxW / W; let u = -W * hh / 2; const y0 = cy - hh * 0.5, y1 = cy + hh * 0.5;
  for (const c of s) {
    if (c === ' ') { u += 0.28 * hh; continue; } const q = glyphs.get(c); if (!q) continue; const w = q[4] * hh, a = u, b = u + w;
    B.quad([cx + rx * a, y0, cz + rz * a, cx + rx * b, y0, cz + rz * b, cx + rx * b, y1, cz + rz * b, cx + rx * a, y1, cz + rz * a], nx, 0, nz, bg, fg, 128, q[0], q[3], q[1], q[2]); u = b;
  }
  return W * hh;
}
function box(B, cx, cy, cz, rx, rz, nx, nz, w, h, d, bg, fg) { // 벽에서 d 만큼 나온 판(앞·위·아래·양옆)
  const a = -w / 2, b = w / 2, y0 = cy - h / 2, y1 = cy + h / 2, dk = bg.map((v) => v * 0.72), P = (u, y, k) => [cx + rx * u + nx * k, y, cz + rz * u + nz * k], z = 1 / GRID / 2;
  const q = (p, n, c) => B.quad(p.flat(), n[0], n[1], n[2], c, fg, 128, z, z, z, z);
  q([P(a, y0, d), P(b, y0, d), P(b, y1, d), P(a, y1, d)], [nx, 0, nz], bg);
  q([P(b, y0, d), P(b, y0, 0), P(b, y1, 0), P(b, y1, d)], [rx, 0, rz], dk); q([P(a, y0, 0), P(a, y0, d), P(a, y1, d), P(a, y1, 0)], [-rx, 0, -rz], dk);
  q([P(a, y1, d), P(b, y1, d), P(b, y1, 0), P(a, y1, 0)], [0, 1, 0], dk); q([P(a, y0, 0), P(b, y0, 0), P(b, y0, d), P(a, y0, d)], [0, -1, 0], dk);
}

function build(key, c, L) { // 칸 하나. 필요한 타일이 아직이면 false
  const t0 = performance.now(), dv = c.dv, J = [];
  for (const i of L) {
    const o = 4 + i * 12, tf = dv.getUint8(o + 9); if (tf === 255) continue; const tl = X.tiles.get((2 * c.cx + (tf & 1)) + '_' + (2 * c.cy + (tf >> 1))) || X.tileAt((2 * c.cx + (tf & 1)) * 1000 + 500, (2 * c.cy + (tf >> 1)) * 1000 + 500);
    if (!tl || tl.state !== 'ready' || !tl.data) return false; const b = tl.data.blds[dv.getUint16(o + 10, true)]; if (b && b.gz !== undefined) J.push([i, o, b]);
  }
  const [qx, qy] = key.split(',').map(Number), ox = qx * CH, oy = qy * CH, B = new Buf(J.length * 7 + 8), T = [], up2 = new Set(); for (const [, o, b] of J) if ((dv.getUint8(o + 7) & 15) === 2) up2.add(b); // 2층 간판이 있는 건물은 튀어나온 간판을 빼서 겹치지 않게
  for (const [i, o, b] of J) {
    const x = c.x0 + dv.getInt16(o, true) / 10, y = c.y0 + dv.getInt16(o + 2, true) / 10, a = dv.getInt16(o + 4, true) / 10000, ww = dv.getUint8(o + 6) / 10, f = dv.getUint8(o + 7) & 15, br = dv.getUint8(o + 8), nm = c.nm[i], ty = b.ty;
    if (f > 1 && ((ty !== 4 && ty !== 5) || mob && f > 3)) continue; // 위층 간판은 상가·상가주택 벽에만
    const rx = Math.cos(a), ry = Math.sin(a), nx = ry, ny = -rx, px = x - ox, pz = -(y - oy), hl = X.H(x + nx * 0.6, y + ny * 0.6), gf = Math.min(ty === 4 || ty === 3 ? 3.3 : ty === 5 ? 4.3 : 3.6, b.h - 0.05), FH = ty === 4 ? 2.8 : 3.6;
    const [bg, fg] = br ? BRC[br - 1] : NEUC[hash(nm) % NEUC.length]; let cy, h, w;
    if (f === 1) { h = Math.min(0.9, gf * 0.3); cy = b.gz + gf - h / 2 - 0.06; if (cy - h / 2 < hl + 2.2) cy = Math.min(hl + 2.2 + h / 2, b.gz + b.h - h / 2); w = ww; }
    else { h = 0.74; cy = Math.max(b.gz + (f - 1) * FH + 0.3, b.gz + gf + 0.45); if (cy + 0.5 > b.gz + b.h || cy - hl < 2.6) continue; let W = 0; for (const ch of nm) W += ch === ' ' ? 0.28 : 0.8; w = Math.min(ww, W * 0.56 + 0.5); }
    const d = 0.2, n3 = -ny; // three 의 z = -y
    box(B, px, cy, pz, rx, -ry, nx, n3, w, h, d, bg, fg); const lg = br && LOGO[br - 1];
    if (lg) logo(B, lg, px + nx * (d + 0.025), cy, pz + n3 * (d + 0.025), rx, -ry, nx, n3, h * 0.84, w * 0.88); else T.push([nm, px + nx * (d + 0.025), cy, pz + n3 * (d + 0.025), rx, -ry, nx, n3, h * 0.72, w * 0.88, bg, fg]);
    if (f === 1 && ty !== 5 && !(ty === 4 && b.shop)) { // 외벽 셰이더가 진열창을 안 그리는 건물: 간판 밑 유리
      const g0 = hl + 0.15, g1 = cy - h / 2, a0 = -w / 2 + 0.15, a1 = w / 2 - 0.15, k = 0.05; if (g1 - g0 > 1.4) B.quad([px + rx * a0 + nx * k, g0, pz - ry * a0 + n3 * k, px + rx * a1 + nx * k, g0, pz - ry * a1 + n3 * k, px + rx * a1 + nx * k, g1, pz - ry * a1 + n3 * k, px + rx * a0 + nx * k, g1, pz - ry * a0 + n3 * k], nx, 0, n3, bg, fg, 255, 0, 0, (a1 - a0) / 16, (g1 - g0) / 16);
    }
    if (br && f === 1 && !mob && b.h > gf + 1.3 && !up2.has(b)) { // 체인: 벽에서 튀어나온 작은 간판(길을 따라 달리며 보인다)
      const e = w / 2 - 0.1, bx = px + rx * e, bz = pz - ry * e, by = cy + h / 2 + 0.55, s = nm.split(' ')[0].slice(0, 10); // 판의 폭 방향 = 벽 바깥, 두께 방향 = 벽 따라
      box(B, bx + nx * 0.62 - rx * 0.07, by, bz + n3 * 0.62 + ry * 0.07, -nx, -n3, rx, -ry, 0.84, 0.84, 0.14, bg, fg); box(B, bx + nx * 0.62 + rx * 0.07, by, bz + n3 * 0.62 - ry * 0.07, nx, n3, -rx, ry, 0.84, 0.84, 0.14, bg, fg);
      if (lg) { logo(B, lg, bx + nx * 0.62 + rx * 0.09, by, bz + n3 * 0.62 - ry * 0.09, -nx, -n3, rx, -ry, 0.7, 0.76); logo(B, lg, bx + nx * 0.62 - rx * 0.09, by, bz + n3 * 0.62 + ry * 0.09, nx, n3, -rx, ry, 0.7, 0.76); }
      else T.push([s, bx + nx * 0.62 + rx * 0.09, by, bz + n3 * 0.62 - ry * 0.09, -nx, -n3, rx, -ry, 0.42, 0.72, bg, fg], [s, bx + nx * 0.62 - rx * 0.09, by, bz + n3 * 0.62 + ry * 0.09, nx, n3, -rx, ry, 0.42, 0.72, bg, fg]);
    }
  }
  const nb = B.n; for (const t of T) text(B, ...t);
  const m = B.n ? new THREE.Mesh(geo(B), mat) : null;
  if (m) { m.position.set(ox, 0, -oy); m.matrixAutoUpdate = false; m.updateMatrix(); m.receiveShadow = true; m.geometry.setDrawRange(0, B.n * 6); X.scene.add(m); }
  S.chunks.set(key, { m, nb, n: B.n, x: ox, y: oy, c: J.length }); S.ms = Math.max(S.ms, performance.now() - t0); return true;
}
const hash = (s) => { let h = 7; for (let i = 0; i < s.length; i++) h = (h * 31 + s.charCodeAt(i)) >>> 0; return (h ^ (h >>> 9)) >>> 0; };
function drop(k) { const q = S.chunks.get(k); if (q.m) { X.scene.remove(q.m); q.m.geometry.index = null; q.m.geometry.dispose(); } S.chunks.delete(k); }

export function update(x, y, z) { // 프레임마다. 새 칸은 한 프레임에 하나
  if (X.settings.shops === 0) { if (S.chunks.size) for (const k of [...S.chunks.keys()]) drop(k); uShop.value = 0; return; }
  if (!S.st) return load(); if (S.st !== 2) return; uShop.value = 1;
  if (todo) { if (todo()) todo = null; return; }
  if (++tickN % 4) return; const far = (ax, ay) => Math.hypot(Math.max(ax - x, 0, x - ax - CH), Math.max(ay - y, 0, y - ay - CH), Math.max(0, z - 60));
  for (const [k, q] of S.chunks) { const d = far(q.x, q.y); if (d > R + 160) { drop(k); continue; } if (q.m) { q.m.visible = d < R + 60; q.m.geometry.setDrawRange(0, (d < RT ? q.n : q.nb) * 6); } }
  const W = []; for (let i = Math.floor((x - R) / CH); i <= (x + R) / CH; i++) for (let j = Math.floor((y - R) / CH); j <= (y + R) / CH; j++) { const d = far(i * CH, j * CH), k = i + ',' + j; if (d < R && !S.chunks.has(k)) W.push([d, k, i, j]); }
  W.sort((a, b) => a[0] - b[0]);
  for (const [, k, i, j] of W) { const cx = Math.floor(i * CH / S.h.cell), cy = Math.floor(j * CH / S.h.cell), c = cell(cx, cy); if (!c) { if (!S.set.has(cx + ',' + cy)) S.chunks.set(k, { m: null, x: i * CH, y: j * CH, n: 0, nb: 0, c: 0 }); continue; }
    const L = c.ix.get(k); if (!L) { S.chunks.set(k, { m: null, x: i * CH, y: j * CH, n: 0, nb: 0, c: 0 }); continue; } if (build(k, c, L)) return; }
  if (S.cells.size > 12) for (const [k, c] of S.cells) if (c.ix && Math.hypot(c.x0 + 1000 - x, c.y0 + 1000 - y) > 4000) S.cells.delete(k);
}
