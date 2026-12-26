// 실제 가게 간판(data/shops.bin + data/shops/c_*.bin ← tools/build_shops.py, 소상공인시장진흥공단 상가정보).
// 상호·층·건물은 실제 자료, 벽에서의 자리·간판 모양·체인이 아닌 가게의 색은 근사. 로고는 비상업 전제(tools/shop_logos.txt). 플레이어 둘레 250m 칸만 만들고 멀어지면 지운다.
// 한 칸 = 메시 하나(판 → 글자 순서라 멀면 drawRange 로 글자를 뺀다). 글자는 한 장짜리 글자판(R8, 42×42칸)에서 찍어 투명 처리 없이 판 색과 섞는다.
import * as THREE from 'three';
import * as GFX from './gfx.js?v=20261226c';

const mob = matchMedia('(pointer:coarse)').matches, R = mob ? 200 : 420, RT = mob ? 130 : 260, CH = 250, GRID = 42;
export const S = { st: 0, h: null, cells: new Map(), chunks: new Map(), n: 0, ms: 0 };
export const uShop = { value: 0 };
const uLogo = { value: null }, uGly = { value: null }, glyphs = new Map(); let X = null, mat = null, base = null, todo = null, tickN = 0;

const NEU = [['#f3f1ec', '#1c1c1c'], ['#22252a', '#f4f4f2'], ['#3a2a20', '#f3e7d3'], ['#ece6da', '#4a2e1c'], ['#1d2b44', '#ffffff'], ['#f7f7f5', '#7a1f1f'], ['#303a34', '#f2f0e6'], ['#5a5d61', '#ffffff']]; // 체인이 아닌 가게: 색 자료가 없어 흔한 무채색 간판
const rgb = (h) => [parseInt(h.slice(1, 3), 16), parseInt(h.slice(3, 5), 16), parseInt(h.slice(5, 7), 16)];
const NEUC = NEU.map((a) => a.map(rgb)); let BRC = [], LOGO = []; // LOGO: 브랜드 번호 → [u0, v0, u1, v1, 가로/세로] (web/gfx/logos.* ← tools/make_shop_logos.py)

// ---- 유리 안(1층). 업종 번호 = build_shops.py 의 ROOM(실제 자료), 진열·문 자리는 그 업종다운 근사. 형상 없이 셰이더가 유리 뒤 상자 방을 따라가 그린다(그리기 호출 0 추가)
// [벽, 깊이 m, 바닥, 등(0 형광판 1 매입등), 빛 색, 밤 밝기, 안쪽 벽, 가운데, 유리 바로 뒤, 유리 겉]
// 가구: 0 없음 1 진열대 2 카운터·메뉴판 3 탁자 4 옷걸이 5 거울 6 유리 진열장 7 현금인출기 8 세탁기 9 상자 진열 10 소파·접수대 · 유리 겉: 0 없음 1 불투명 띠 2 매물 전단 3 블라인드 4 짙은 막 5 셔터(열린 작업장)
const ROOM = [
  ['#b9b7b0', 5, '#8d8982', 0, '#f4f1e8', 0.35, 0, 10, 0, 3], ['#e4e6e6', 7, '#c9cac8', 0, '#f6fbff', 1.0, 1, 1, 0, 0], ['#b9ada0', 7, '#8b7c6e', 1, '#ffeed8', 0.75, 2, 3, 0, 0], ['#c2b8aa', 7, '#8d8072', 1, '#fff1de', 0.72, 2, 3, 0, 1],
  ['#d8d4cd', 6, '#a89f94', 1, '#fff7ec', 0.72, 4, 4, 0, 0], ['#d6d2cc', 5, '#a7a39d', 0, '#fbf6ec', 0.7, 5, 10, 0, 1], ['#e6e7e7', 5, '#c2c2bf', 0, '#f8fbff', 0.85, 1, 6, 6, 0], ['#cfccc4', 4, '#9c978e', 0, '#f4f3ee', 0.4, 0, 10, 0, 2],
  ['#dcdedf', 6, '#b0b1b1', 0, '#f6faff', 0.6, 10, 7, 0, 1], ['#8e8f8d', 8, '#6d6c69', 0, '#eef4f8', 0.3, 1, 0, 0, 5], ['#cbbda8', 5, '#988a7a', 1, '#ffeed6', 0.8, 1, 6, 6, 0], ['#d3d2cb', 5, '#9a9a94', 0, '#fff4e4', 0.8, 1, 6, 9, 0],
  ['#5a4f49', 6, '#443c37', 1, '#ffdcb8', 0.4, 2, 3, 0, 4], ['#d2d6d8', 5, '#a9adae', 0, '#f4faff', 0.65, 8, 0, 0, 0], ['#c4bfb4', 7, '#96918a', 0, '#f8f4e8', 0.55, 1, 1, 0, 0], ['#dfe0dc', 5, '#b3b0a8', 0, '#faf8f0', 0.45, 0, 10, 0, 1]];
const uRoom = { value: ROOM.flatMap((a) => { const c = (h) => new THREE.Color(h), [w, f, l] = [c(a[0]), c(a[2]), c(a[4])]; return [new THREE.Vector4(w.r, w.g, w.b, a[1]), new THREE.Vector4(f.r, f.g, f.b, a[3]), new THREE.Vector4(l.r, l.g, l.b, a[5]), new THREE.Vector4(a[6], a[7], a[8], a[9])]; }) };
const ROOM_GLSL = `
uniform vec4 uRoom[64]; varying vec3 vRd; varying float vSd;
float sh1(vec2 p){ p = fract(p * vec2(123.34, 456.21)); p += dot(p, p + 45.32); return fract(p.x * p.y); }
float bx(vec2 q, float x0, float x1, float y0, float y1, float e){ vec2 a = smoothstep(vec2(x0, y0) - e, vec2(x0, y0) + e, q) * (1.0 - smoothstep(vec2(x1, y1) - e, vec2(x1, y1) + e, q)); return a.x * a.y; }
float gGood = 0.0; // 0 잡화 1 약·화장품·전자 2 빵
vec3 goods(vec2 q, float s, float k){ // 상품: 같은 물건이 몇 줄씩 이어진다. k = 자세함(멀면 평균색)
  float yy = q.y / 0.36, iy = floor(yy), fy = fract(yy), g = floor((q.x + iy * 0.23) / 0.55), gx = fract((q.x + iy * 0.23) / 0.55) * 0.55, h = sh1(vec2(g + s, iy * 3.1)), h2 = sh1(vec2(g * 1.7 + s, iy)), h3 = sh1(vec2(h, h2)), n = floor(2.0 + 3.0 * h2), f = fract(gx / 0.55 * n), top = 0.34 + 0.46 * h3;
  vec3 hue = 0.5 + 0.5 * cos(6.2832 * ((h < 0.62 ? h * 0.55 : h) - vec3(0.0, 0.33, 0.67))), p; // 포장색은 흰·빨강·노랑이 많고 초록·파랑이 섞인다
  if (gGood > 1.5) p = mix(vec3(0.42, 0.22, 0.09), vec3(0.66, 0.46, 0.24), h) * (0.75 + 0.35 * sin(f * 3.14)); else if (gGood > 0.5) p = mix(vec3(0.72), hue, 0.16 + 0.25 * step(0.8, h2)) * (0.6 + 0.35 * h3); else p = mix(vec3(0.60), hue, 0.42 * step(0.3, h3)) * (0.35 + 0.55 * h2);
  float lb = step(top * 0.35, fy) * step(fy, top * 0.7); p = mix(p, mix(vec3(0.75), p.gbr, 0.4), lb * 0.55 * step(gGood, 1.5)); // 상표 띠
  vec3 a = fy < 0.08 ? vec3(0.60) : fy > top || f < 0.07 ? vec3(0.085) : p; return mix(vec3(0.27, 0.255, 0.24) * (0.75 + 0.45 * h3), a, k); }
vec4 furn(float t, vec2 q, float W, float H, float s, float k, float e, vec3 br){ // 한 켜(유리와 나란한 판)에 놓인 가구. q = 가게 안 좌표(m)
  if (t < 0.5) return vec4(0.0);
  if (t < 1.5) { float g = 1.0 - smoothstep(0.92, 0.94, fract((q.x + s * 3.0) / 3.1)), top = min(H - 0.5, 1.5 + 0.7 * step(0.5, s)); return vec4(goods(q, s * 40.0, k), g * bx(q, 0.1, W - 0.1, 0.0, top, e)); }
  if (t < 2.5) { float c = bx(q, W * 0.12, W * 0.88, 0.0, 1.08, e), m = bx(q, W * 0.18, W * 0.82, H - 0.95, H - 0.42, e) * step(0.05, fract((q.x + 0.3) / 1.05)); vec2 mq = vec2(q.x * 2.3, q.y * 9.0); // 카운터 + 메뉴판
    vec3 mc = mix(vec3(0.07), vec3(0.85, 0.80, 0.70), 0.35 * step(0.45, fract(mq.y)) * step(0.35, sh1(floor(mq) + s)) * k + 0.12); float ob = bx(q, W * 0.16, W * 0.84, 1.05, 1.16 + 0.38 * sh1(vec2(floor(q.x / 0.42), s)), e) * step(0.45, sh1(vec2(floor(q.x / 0.42), s + 4.0)));
    vec3 cc = mix(vec3(0.36, 0.26, 0.18), br * 0.6 + 0.12, step(0.5, s)) * (0.85 + 0.15 * step(0.04, fract(q.x / 0.6))); cc = mix(cc, vec3(0.72), step(1.03, q.y)); return m > 0.01 ? vec4(mc * 1.5, m) : c > ob ? vec4(cc, c) : vec4(vec3(0.16, 0.16, 0.17), ob); }
  if (t < 3.5) { float p = 1.75, x = fract((q.x + s * 2.0) / p) * p - p * 0.5, a = bx(vec2(x, q.y), -0.42, 0.42, 0.70, 0.745, e), l = bx(vec2(x, q.y), -0.025, 0.025, 0.0, 0.7, e), ch = max(bx(vec2(abs(x), q.y), 0.50, 0.545, 0.0, 0.86, e), bx(vec2(abs(x), q.y), 0.40, 0.72, 0.43, 0.48, e)) ; ch = max(ch, bx(vec2(abs(x), q.y), 0.68, 0.70, 0.0, 0.45, e)); // 탁자와 마주 놓인 의자
    float w = step(0.3, q.x) * step(q.x, W - 0.3); return vec4(mix(vec3(0.13, 0.10, 0.08), vec3(0.50, 0.36, 0.23), a), max(a, max(l, ch)) * w); }
  if (t < 4.5) { float gx = floor((q.x + s) / 2.0), x = fract((q.x + s) / 2.0) * 2.0, id = floor(x / 0.075), b = 0.62 + 0.35 * sh1(vec2(id, gx + s)); // 옷걸이 봉과 옷
    float c = bx(vec2(x, q.y), 0.15, 1.75, b, 1.58, e), bar = max(bx(vec2(x, q.y), 0.1, 1.8, 1.62, 1.66, e), bx(vec2(abs(x - 0.95), q.y), 0.82, 0.86, 0.0, 1.66, e)), h = sh1(vec2(floor(id / 3.0), gx * 3.0 + s));
    vec3 cl = mix(vec3(0.04 + 0.62 * h * h), 0.45 + 0.45 * cos(6.2832 * (h * 2.3 + vec3(0.0, 0.33, 0.67))), 0.05 + 0.20 * step(0.8, sh1(vec2(h, s)))) * mix(0.9, 0.7 + 0.35 * fract(x / 0.075), k); return vec4(c > bar ? cl : vec3(0.25), max(c, bar) * step(0.2, q.x) * step(q.x, W - 0.2)); }
  if (t < 5.5) { float x = fract((q.x + 0.2) / 1.5) * 1.5, m = bx(vec2(x, q.y), 0.35, 1.05, 0.85, 1.95, e), g = bx(vec2(x, q.y), 0.31, 1.09, 0.81, 1.99, e), d = bx(vec2(x, q.y), 0.2, 1.2, 0.68, 0.76, e); return vec4(m > 0.5 ? mix(vec3(0.42, 0.43, 0.43), vec3(0.72, 0.73, 0.72), clamp((q.y - 0.85) + (x - 0.35) * 0.6, 0.0, 1.0)) : g > 0.5 ? vec3(0.95, 0.90, 0.78) : vec3(0.3, 0.25, 0.2), max(g, d)); }
  if (t < 6.5) { float c = bx(q, 0.35, W - 0.35, 0.0, 1.05, e), g = bx(q, 0.4, W - 0.4, 0.42, 1.0, e); return vec4(g > 0.5 ? goods(vec2(q.x, q.y * 1.3), s * 23.0, k) * 1.25 + 0.05 : vec3(0.66, 0.65, 0.63), c); }
  if (t < 7.5) { float x = fract((q.x - 0.2) / 0.92) * 0.92, a = bx(vec2(x, q.y), 0.06, 0.82, 0.0, 1.62, e) * step(0.2, q.x) * step(q.x, min(W * 0.62, 3.9)), sc = bx(vec2(x, q.y), 0.22, 0.62, 1.02, 1.34, e); return vec4(sc > 0.5 ? vec3(0.35, 0.62, 0.95) * 1.4 : mix(vec3(0.66, 0.68, 0.70), br * 0.8 + 0.08, step(1.4, q.y)), a); }
  if (t < 8.5) { float a = bx(q, 0.3, W - 0.3, 0.05, 1.95, e); vec2 f = vec2(fract((q.x - 0.3) / 0.75) * 0.75, fract((q.y - 0.05) / 0.95) * 0.95) - vec2(0.375, 0.44); float d = length(f); return vec4(d < 0.21 ? vec3(0.07, 0.09, 0.11) : d < 0.27 ? vec3(0.55, 0.57, 0.6) : vec3(0.80, 0.81, 0.82) * (0.7 + 0.3 * step(0.02, 0.375 - abs(f.x))), a); }
  if (t < 9.5) { float c = floor(q.x / 0.5), h = sh1(vec2(c, s * 9.0)), hh = 0.38 + 0.42 * sh1(vec2(floor(q.x / 1.5), s)), a = bx(q, 0.2, W - 0.2, 0.0, hh, e); float bl = sh1(floor(q / 0.07) + s); vec3 g = (0.5 + 0.5 * cos(6.2832 * (h * 0.36 - vec3(0.0, 0.33, 0.67)))) * mix(0.55, 0.35 + 0.4 * bl, k); return vec4(q.y > hh - 0.17 ? g : mix(vec3(0.42, 0.31, 0.2), vec3(0.2, 0.32, 0.5), step(0.55, s)), a); }
  float d = bx(q, W * 0.52, W * 0.93, 0.0, 1.0, e), so = max(bx(q, W * 0.08, W * 0.40, 0.18, 0.46, e), bx(q, W * 0.08, W * 0.40, 0.4, 0.82, e)), mo = bx(q, W * 0.70, W * 0.70 + 0.5, 1.03, 1.36, e); return vec4(mo > d ? vec3(0.06) : d > so ? mix(vec3(0.70, 0.68, 0.64), vec3(0.45, 0.33, 0.23), step(0.5, s)) : vec3(0.17, 0.18, 0.20), max(d, max(so, mo)));
}
// 방 하나: rgb = 유리에 보이는 색(스스로 빛나는 값), a 는 안 쓴다. q0 = 유리 위 자리(m), d = 보는 방향(오른쪽, 위, 안쪽)
vec3 inside(vec2 q0, vec3 d, float W, float H, int ty, float s, float e0, vec3 br, vec2 dr){
  vec4 A = uRoom[ty * 4], F = uRoom[ty * 4 + 1], L = uRoom[ty * 4 + 2], K = uRoom[ty * 4 + 3]; float D = A.w, dist = length(d); d /= max(d.z, 0.02 * dist); vec2 i = vec2(d.x > 0.0 ? 1.0 : -1.0, d.y > 0.0 ? 1.0 : -1.0);
  gGood = ty == 10 ? 2.0 : ty == 6 ? 1.0 : 0.0; float ro = 0.7, tx = (i.x > 0.0 ? W + ro - q0.x : -ro - q0.x) / (abs(d.x) < 1e-4 ? 1e-4 * i.x : d.x), Hc = H + 0.15, tyy = (i.y > 0.0 ? Hc - q0.y : -q0.y) / (abs(d.y) < 1e-4 ? 1e-4 * i.y : d.y), t = min(D, min(tx, tyy)); vec3 p = vec3(q0 + d.xy * t, t), c;
  float ez = e0 * (1.0 + t / max(dist, 1.0)), k = 1.0 - smoothstep(0.012, 0.045, ez);
  if (t == tyy && i.y < 0.0) { vec2 g = abs(fract(p.xz / 0.6) - 0.5); c = F.rgb * (1.0 - 0.14 * k * step(0.48, max(g.x, g.y))) * 0.8; c += L.rgb * 0.09 * smoothstep(0.42, 0.1, abs(fract(p.x / 1.8) - 0.5)) * smoothstep(0.5, 0.15, abs(fract(p.z / 1.5) - 0.5)); }
  else if (t == tyy) { vec2 g = F.w < 0.5 ? abs(fract(p.xz / vec2(1.8, 1.5)) - 0.5) * vec2(1.8, 1.5) : vec2(length((fract(p.xz / 1.2) - 0.5) * 1.2)); float lm = F.w < 0.5 ? step(g.x, 0.6) * step(g.y, 0.15) : step(g.x, 0.09); c = mix(A.rgb * 0.72, L.rgb * 3.2, lm); }
  else { c = A.rgb * (0.62 + 0.38 * p.y / Hc) * (t == tx ? 0.80 : 1.0); if (t == D) { vec4 f = furn(K.x, vec2(p.x, p.y), W, H, s, k, max(ez, 0.004), br); c = mix(c, f.rgb * (0.75 + 0.25 * p.y / Hc), f.a); } else if (K.x > 0.5 && K.x < 1.5) { float a = step(p.y, 1.9) * step(0.4, p.z); c = mix(c, goods(vec2(p.z, p.y), s * 11.0, k) * 0.8, a); } }
  { vec3 a = min(vec3(p.x + ro, p.y, D - p.z), vec3(W + ro - p.x, Hc - p.y, 9.0)); a = t == D ? vec3(a.x, a.y, 9.0) : t == tyy ? vec3(a.x, 9.0, a.z) : vec3(9.0, a.y, a.z); c *= 0.68 + 0.32 * smoothstep(0.0, 0.7, min(a.x, min(a.y, a.z))); } c *= 1.0 - 0.055 * t; // 모서리 그늘
#ifndef LITE
  { float z = D * 0.52; if (z < t) { vec4 f = furn(K.y, q0 + d.xy * z, W, H, fract(s * 7.3), 1.0 - smoothstep(0.012, 0.045, e0 * (1.0 + z / max(dist, 1.0))), max(e0 * (1.0 + z / max(dist, 1.0)), 0.004), br); c = mix(c, f.rgb * 0.92, f.a); } }
#endif
  { float z = K.z > 8.5 ? 0.35 : 0.7; if (K.z > 0.5 && z < t) { vec2 q = q0 + d.xy * z; vec4 f = furn(K.z, q, W, H, fract(s * 3.7), 1.0 - smoothstep(0.012, 0.045, e0), max(e0, 0.004), br); c = mix(c, f.rgb, f.a * step(dr.y + 0.1, abs(q.x - dr.x))); } }
  return c * L.rgb;
}
`;
function material(uNight) {
  const m = new GFX.LMat({ color: 0xffffff });
  m.onBeforeCompile = (sh) => {
    sh.uniforms.uGly = uGly; sh.uniforms.uLogo = uLogo; sh.uniforms.uNight = uNight; sh.uniforms.uRoom = uRoom;
    sh.vertexShader = sh.vertexShader.replace('#include <common>', '#include <common>\nattribute vec4 bg; attribute vec4 fg; attribute vec2 guv; varying vec3 vBg; varying vec4 vFg; varying vec2 vGv; varying vec3 vRd; varying float vSd;')
      .replace('#include <begin_vertex>', '#include <begin_vertex>\nvBg = pow(bg.rgb, vec3(2.2)); vFg = vec4(fg.a > 0.9 ? fg.rgb : pow(fg.rgb, vec3(2.2)), fg.a); vGv = guv; vSd = bg.a; { vec3 w = (modelMatrix * vec4(position, 1.0)).xyz - cameraPosition; vRd = vec3(w.x * normal.z - w.z * normal.x, w.y, -dot(w, normal)); }');
    sh.fragmentShader = sh.fragmentShader.replace('#include <common>', '#include <common>\nuniform sampler2D uGly, uLogo; uniform float uNight; varying vec3 vBg; varying vec4 vFg; varying vec2 vGv;' + (mob ? '\n#define LITE' : '') + ROOM_GLSL)
      .replace('#include <color_fragment>', `#include <color_fragment>
  float gls = step(0.9, vFg.a), lgo = step(0.7, vFg.a) * (1.0 - gls), ga = texture2D(uGly, vGv).r * (1.0 - step(0.7, vFg.a)); vec3 sg = mix(mix(vBg, vFg.rgb, ga), pow(texture2D(uLogo, vGv).rgb, vec3(2.2)), lgo);
  vec3 inl = vec3(0.0); float gwin = 0.0;
  if (gls > 0.5) { // 1층 가게 앞: 창틀·문 + 유리 안
    vec2 q = vGv * 16.0; float W = vFg.r * 25.5, H = vFg.g * 10.0, s = vSd, e = max(fwidth(q.x), fwidth(q.y)) * 0.7 + 0.0015; int ty = int(vFg.b * 255.0 + 0.5); vec4 K = uRoom[ty * 4 + 3];
    float two = step(4.2, W) * step(0.3, s), dw = min(two > 0.5 ? 0.92 : 0.48, W * 0.42), dx = clamp(W * (ty == 1 || ty == 8 ? 0.5 : s < 0.45 ? 0.22 : s < 0.75 ? 0.5 : 0.78), dw + 0.12, W - dw - 0.12), dh = min(2.15, H - 0.12), x = q.x - dx, y = q.y;
    float indr = step(abs(x), dw) * step(y, dh), n = max(1.0, floor((W - 2.0 * dw) / 1.9 + 0.5)), side = x < 0.0 ? dx - dw : W - dx - dw, sx = x < 0.0 ? q.x : q.x - dx - dw, sn = max(1.0, floor(side / 1.8 + 0.5)), pw = side / sn, fx = abs(fract(sx / pw - 0.5) - 0.5) * pw;
    float fr = max(1.0 - bx(q, 0.06, W - 0.06, 0.0, H - 0.05, e), 1.0 - smoothstep(0.028 - e, 0.028 + e, abs(y - dh)));
    float o = max(1.0 - smoothstep(0.022 - e, 0.022 + e, fx), 1.0 - smoothstep(0.12 - e, 0.12 + e, y)), dfr = max(1.0 - smoothstep(0.045 - e, 0.045 + e, dw - abs(x)), 1.0 - smoothstep(0.075 - e, 0.075 + e, min(y, dh - y))); dfr = max(dfr, two * (1.0 - smoothstep(0.04 - e, 0.04 + e, abs(x))));
    float hx = two > 0.5 ? abs(abs(x) - 0.11) : abs(x - dw * 0.72), hd = (1.0 - smoothstep(0.016 - e, 0.016 + e, hx)) * step(0.78, y) * step(y, 1.42) * indr;
    fr = max(fr, y < dh ? mix(o, dfr, indr) : (1.0 - smoothstep(0.022 - e, 0.022 + e, fx)) * (1.0 - step(abs(x), dw)));
    vec3 fc = s < 0.42 ? vec3(0.035, 0.036, 0.038) : s < 0.72 ? vec3(0.42, 0.43, 0.44) : vec3(0.11, 0.10, 0.095); float day = 1.0 - uNight, cover = 0.0; vec3 cv = vec3(0.0);
    if (K.w > 4.5) { fr = 1.0 - bx(q, 0.12, W - 0.12, 0.0, H - 0.42, e); fc = vec3(0.36, 0.37, 0.38) * (0.75 + 0.25 * step(0.3, fract(y / 0.09))); hd = 0.0; } // 접어 올린 셔터 밑으로 트인 작업장
    else if (K.w > 3.5) { cover = 0.80; cv = vec3(0.012); }
    else if (K.w > 2.5) { cover = (1.0 - indr) * step(H * 0.30 + 0.5 * s, y); cv = vec3(0.50, 0.49, 0.46) * mix(0.9, 0.72 + 0.28 * step(0.25, fract(y / 0.05)), 1.0 - smoothstep(0.006, 0.02, e)); }
    else if (K.w > 1.5) { vec2 g = vec2(sx / 0.27, (y - 0.75) / 0.36), f = fract(g), id = floor(g); float on = bx(f, 0.09, 0.91, 0.07, 0.93, 0.02) * step(0.75, y) * step(y, min(0.75 + 0.36 * 4.0, H - 0.2)) * step(0.12, sh1(id + s)) * step(id.x, side / 0.27 - 1.0); cover = on * (1.0 - indr); // 매물 전단(글씨는 줄무늬)
      cv = mix(sh1(id * 1.3 + s) < 0.25 ? vec3(0.80, 0.72, 0.28) : vec3(0.74), vec3(0.12, 0.13, 0.30), 0.55 * step(0.5, fract(f.y * 6.0)) * step(0.18, f.x) * step(f.x, 0.4 + 0.5 * sh1(vec2(id.x, floor(f.y * 6.0) + s))) * (1.0 - smoothstep(0.01, 0.03, e)) + 0.10); }
    else if (K.w > 0.5) { cover = 0.55 * step(0.85, y) * step(y, 1.15 + 0.35 * fract(s * 5.0)) * step(0.55, s); cv = mix(vec3(0.52), vBg * 0.8, step(0.6, s)); }
    if (dot(vBg, vec3(1.0)) > 0.0 && vSd > 0.0) { float bd = step(1.0, y) * step(y, 1.05) * (1.0 - cover) * step(K.w, 0.5); cover = max(cover, bd * 0.5); cv = mix(cv, vBg, bd); } // 부딪힘 방지 띠(가게 색)
    fr = max(fr, hd); fc = mix(fc, vec3(0.45), hd); vec3 rm = inside(q, vRd, W, H, ty, s, e, vBg, vec2(dx, dw)); float L = uRoom[ty * 4 + 2].w, top = smoothstep(0.0, 0.5, H - y);
    gwin = (1.0 - fr) * (K.w > 4.5 ? 0.0 : 1.0 - cover * 0.7); inl = rm * (1.0 - fr) * (1.0 - cover) * (0.13 + 0.10 * L + uNight * L * 0.62) * (0.6 + 0.4 * top); inl += cv * cover * (1.0 - fr) * uNight * L * 0.30;
    sg = mix(mix(vec3(0.012), cv, cover), fc, fr) * (0.55 + 0.45 * top); }
  diffuseColor.rgb = sg * 0.92;`)
      .replace('#include <roughnessmap_fragment>', '#include <roughnessmap_fragment>\nroughnessFactor = mix(0.55, 0.07, gwin);')
      .replace('#include <emissivemap_fragment>', '#include <emissivemap_fragment>\ntotalEmissiveRadiance += uNight * mix(sg * (0.35 + 0.5 * ga) * step(0.25, vFg.a), vec3(0.0), gls) + inl;');
  };
  m.customProgramCacheKey = () => 'shops' + (mob ? 1 : 2); return m;
}

// 밤에 가게 앞 보도로 새는 불빛(PC 만): 칸마다 가산 혼합 판 한 묶음. 밝기·색은 그 가게 방(ROOM)의 등
let matSpill = null;
const spillMat = (uNight) => new THREE.ShaderMaterial({ uniforms: { uNight }, side: THREE.DoubleSide, transparent: true, blending: THREE.AdditiveBlending, depthWrite: false, polygonOffset: true, polygonOffsetFactor: -4, polygonOffsetUnits: -8,
  vertexShader: 'attribute vec3 lc; attribute vec2 luv; varying vec3 vC; varying vec2 vU; void main(){ vC = lc; vU = luv; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0); }',
  fragmentShader: 'uniform float uNight; varying vec3 vC; varying vec2 vU; void main(){ float a = 1.0 - vU.y, s = 0.10 + 0.22 * vU.y, x = smoothstep(0.0, s, vU.x) * smoothstep(0.0, s, 1.0 - vU.x); gl_FragColor = vec4(vC * uNight * a * a * x, 1.0);\n#include <colorspace_fragment>\n}' });
function spill(P, ox, oy) {
  const n = P.length, pos = new Float32Array(n * 12), lc = new Float32Array(n * 12), uv = new Float32Array(n * 8), U = [0, 0, 1, 0, 1, 1, 0, 1];
  P.forEach(([x, y, rx, ry, nx, ny, w, ty], i) => { const L = uRoom.value[ty * 4 + 2], h = w / 2 + 0.9; for (let k = 0; k < 4; k++) { const a = U[k * 2] ? h : -h, d = U[k * 2 + 1] ? 3.6 : 0.12, X = x + rx * a + nx * d, Y = y + ry * a + ny * d; pos.set([X - ox, X_H(X, Y) + 0.04, -(Y - oy)], i * 12 + k * 3); const q = L.w * 0.17; lc.set([L.x * q, L.y * q, L.z * q], i * 12 + k * 3); uv.set([U[k * 2], U[k * 2 + 1]], i * 8 + k * 2); } });
  const g = new THREE.BufferGeometry(); g.setAttribute('position', new THREE.BufferAttribute(pos, 3)); g.setAttribute('lc', new THREE.BufferAttribute(lc, 3)); g.setAttribute('luv', new THREE.BufferAttribute(uv, 2)); g.setIndex(index(n)); g.setDrawRange(0, n * 6); g.computeBoundingSphere(); for (const k in g.attributes) g.attributes[k].onUpload(function () { this.array = null; });
  const m = new THREE.Mesh(g, matSpill); m.position.set(ox, 0, -oy); m.matrixAutoUpdate = false; m.updateMatrix(); m.renderOrder = 3; m.visible = false; X.scene.add(m); return m;
}
const X_H = (x, y) => X.H(x, y);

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
  X = ctx; mat = material(ctx.uNight); matSpill = spillMat(ctx.uNight); const t = new THREE.DataTexture(new Uint8Array([255]), 1, 1, THREE.RedFormat); t.needsUpdate = true; uGly.value = t; uLogo.value = t;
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

const textW = (s) => { let W = 0; for (const c of s) W += c === ' ' ? 0.28 : (glyphs.get(c) || [0, 0, 0, 0, 0])[4]; return W; };
function text(B, s, cx, cy, cz, rx, rz, nx, nz, hh, maxW, bg, fg) { // 가운데(cx,cy,cz), 오른쪽 방향 (rx,rz), 바깥 법선. hh = 글자 칸 높이
  const W = textW(s); if (!W) return 0; if (W * hh > maxW) hh = maxW / W; let u = -W * hh / 2; const y0 = cy - hh * 0.5, y1 = cy + hh * 0.5;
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
  const [qx, qy] = key.split(',').map(Number), ox = qx * CH, oy = qy * CH, B = new Buf(J.length * 7 + 8), T = [], SP = [], BX = [], up2 = new Set(); for (const [, o, b] of J) if ((dv.getUint8(o + 7) & 15) === 2) up2.add(b); // 2층 간판이 있는 건물은 튀어나온 간판을 빼서 겹치지 않게
  for (const [i, o, b] of J) {
    const x = c.x0 + dv.getInt16(o, true) / 10, y = c.y0 + dv.getInt16(o + 2, true) / 10, a = dv.getInt16(o + 4, true) / 10000, ww = dv.getUint8(o + 6) / 10, f = dv.getUint8(o + 7) & 15, br = dv.getUint8(o + 8), nm = c.nm[i], ty = b.ty;
    if (f > 1 && ((ty !== 4 && ty !== 5) || mob && f > 3)) continue; // 위층 간판은 상가·상가주택 벽에만
    const rx = Math.cos(a), ry = Math.sin(a), nx = ry, ny = -rx, px = x - ox, pz = -(y - oy), hl = X.H(x + nx * 0.6, y + ny * 0.6), gf = Math.min(ty === 4 || ty === 3 ? 3.3 : ty === 5 ? 4.3 : 3.6, b.h - 0.05), FH = ty === 4 ? 2.8 : 3.6;
    const [bg, fg] = br ? BRC[br - 1] : NEUC[hash(nm) % NEUC.length]; let cy, h, w;
    if (f === 1) { h = Math.min(0.9, gf * 0.3); cy = b.gz + gf - h / 2 - 0.06; if (cy - h / 2 < hl + 2.2) cy = Math.min(hl + 2.2 + h / 2, b.gz + b.h - h / 2); w = ww; }
    else { h = 0.74; cy = Math.max(b.gz + (f - 1) * FH + 0.3, b.gz + gf + 0.45); if (cy + 0.5 > b.gz + b.h || cy - hl < 2.6) continue; let W = 0; for (const ch of nm) W += ch === ' ' ? 0.28 : 0.8; w = Math.min(ww, W * 0.56 + 0.5); }
    const d = 0.2, n3 = -ny; // three 의 z = -y
    box(B, px, cy, pz, rx, -ry, nx, n3, w, h, d, bg, fg); const lg = br && LOGO[br - 1];
    { const mh = h * (lg ? 0.84 : 0.72), mw = w * 0.88, tw = lg ? Math.min(mh * lg[4], mw) : Math.min(textW(nm) * mh, mw); BX.push([x + nx * d, y + ny * d, cy - h / 2, cy + h / 2, tw / 2 + 0.15, rx, ry, nx, ny]); } // 글씨·로고 자리(이름표가 비킬 곳)
    if (lg) logo(B, lg, px + nx * (d + 0.025), cy, pz + n3 * (d + 0.025), rx, -ry, nx, n3, h * 0.84, w * 0.88); else T.push([nm, px + nx * (d + 0.025), cy, pz + n3 * (d + 0.025), rx, -ry, nx, n3, h * 0.72, w * 0.88, bg, fg]);
    if (f === 1) { // 간판 밑 가게 앞면(창틀·문·유리 안). 자리 폭·높이·업종은 색 칸에 적어 셰이더로 넘긴다
      const g0 = hl, g1 = cy - h / 2, a0 = -w / 2 + 0.05, a1 = w / 2 - 0.05, k = 0.07; if (g1 - g0 > 1.8 && !mob) SP.push([x, y, rx, ry, nx, ny, w, dv.getUint8(o + 7) >> 4]); if (g1 - g0 > 1.8) B.quad([px + rx * a0 + nx * k, g0, pz - ry * a0 + n3 * k, px + rx * a1 + nx * k, g0, pz - ry * a1 + n3 * k, px + rx * a1 + nx * k, g1, pz - ry * a1 + n3 * k, px + rx * a0 + nx * k, g1, pz - ry * a0 + n3 * k], nx, 0, n3, [bg[0], bg[1], bg[2], 1 + hash(nm + i) % 254], [(a1 - a0) * 10, (g1 - g0) * 25.5, dv.getUint8(o + 7) >> 4], 255, 0, 0, (a1 - a0) / 16, (g1 - g0) / 16);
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
  S.chunks.set(key, { m, bx: BX, sp: SP.length ? spill(SP, ox, oy) : null, nb, n: B.n, x: ox, y: oy, c: J.length }); S.ms = Math.max(S.ms, performance.now() - t0); return true;
}
const hash = (s) => { let h = 7; for (let i = 0; i < s.length; i++) h = (h * 31 + s.charCodeAt(i)) >>> 0; return (h ^ (h >>> 9)) >>> 0; };
function drop(k) { const q = S.chunks.get(k); for (const m of [q.m, q.sp]) if (m) { X.scene.remove(m); m.geometry.index = null; m.geometry.dispose(); } S.chunks.delete(k); }

export function near(x, y, r) { // (x, y) 둘레 r m 안에서 앞면이 보이는 간판 자리 [x, y, 아래, 위, 반폭, 폭 방향 x, y, 바깥 x, y]
  const o = []; if (!uShop.value) return o;
  for (const q of S.chunks.values()) if (q.bx && x > q.x - r && x < q.x + CH + r && y > q.y - r && y < q.y + CH + r) for (const b of q.bx) { const dx = x - b[0], dy = y - b[1]; if (dx * dx + dy * dy < r * r && dx * b[7] + dy * b[8] > 0.5) o.push(b); }
  return o;
}
export function update(x, y, z) { // 프레임마다. 새 칸은 한 프레임에 하나
  if (X.settings.shops === 0) { if (S.chunks.size) for (const k of [...S.chunks.keys()]) drop(k); uShop.value = 0; return; }
  if (!S.st) return load(); if (S.st !== 2) return; uShop.value = 1;
  if (todo) { if (todo()) todo = null; return; }
  if (++tickN % 4) return; const far = (ax, ay) => Math.hypot(Math.max(ax - x, 0, x - ax - CH), Math.max(ay - y, 0, y - ay - CH), Math.max(0, z - 60));
  for (const [k, q] of S.chunks) { const d = far(q.x, q.y); if (d > R + 160) { drop(k); continue; } if (q.sp) q.sp.visible = d < 220 && X.uNight.value > 0.03; if (q.m) { q.m.visible = d < R + 60; q.m.geometry.setDrawRange(0, (d < RT ? q.n : q.nb) * 6); } }
  const W = []; for (let i = Math.floor((x - R) / CH); i <= (x + R) / CH; i++) for (let j = Math.floor((y - R) / CH); j <= (y + R) / CH; j++) { const d = far(i * CH, j * CH), k = i + ',' + j; if (d < R && !S.chunks.has(k)) W.push([d, k, i, j]); }
  W.sort((a, b) => a[0] - b[0]);
  for (const [, k, i, j] of W) { const cx = Math.floor(i * CH / S.h.cell), cy = Math.floor(j * CH / S.h.cell), c = cell(cx, cy); if (!c) { if (!S.set.has(cx + ',' + cy)) S.chunks.set(k, { m: null, x: i * CH, y: j * CH, n: 0, nb: 0, c: 0 }); continue; }
    const L = c.ix.get(k); if (!L) { S.chunks.set(k, { m: null, x: i * CH, y: j * CH, n: 0, nb: 0, c: 0 }); continue; } if (build(k, c, L)) return; }
  if (S.cells.size > 12) for (const [k, c] of S.cells) if (c.ix && Math.hypot(c.x0 + 1000 - x, c.y0 + 1000 - y) > 4000) S.cells.delete(k);
}
