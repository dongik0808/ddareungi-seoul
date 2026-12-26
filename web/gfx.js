// 리마스터 그래픽: 물리 기반 재질 · 하늘 반사(환경광) · 2단 그림자 · AO · 블룸 · 톤매핑 · 잎 카드 나무 · 차/버스/보행자 모형.
// 지도 데이터·형상·색은 그대로 두고 '어떻게 그리나'만 바꾼다. 끄면(설정 '그래픽' 가볍게, 모바일 기본) index.html 의 옛 Lambert 그림 그대로.
// 재질 텍스처(web/gfx/*.webp)는 ambientCG CC0 스캔(tools/make_gfx_tex.py): R,G 노멀 · B 밝기 비율. 색은 타일 데이터 색에 질감만 곱한다.
import * as THREE from 'three';

const q = new URLSearchParams(location.search).get('gfx');
let saved = null; try { saved = JSON.parse(localStorage.getItem('ddr_settings') || '{}').gfx; } catch (e) {}
export const DEFAULT = matchMedia('(pointer:coarse)').matches ? 0 : 1;
export const on = q != null ? q === '1' : (saved ?? DEFAULT) === 1;

// ------------------------------------------------------------------ 재질
export const LMat = !on ? THREE.MeshLambertMaterial : class extends THREE.MeshStandardMaterial { constructor(o) { super(Object.assign({ roughness: 0.82, metalness: 0 }, o)); } };
const U = { uTime: { value: 0 }, uSunV: { value: new THREE.Vector3(0, 1, 0) }, uSunC: { value: new THREE.Color(1, 1, 1) }, uCam: { value: new THREE.Vector3() }, uSunW: { value: new THREE.Vector3(0, 1, 0) }, uWet: { value: 0 } };
const tex = {};
if (on) {
  const px = (c) => { const v = document.createElement('canvas'); v.width = v.height = 4; const g = v.getContext('2d'); g.fillStyle = c; g.fillRect(0, 0, 4, 4); return v; };
  for (const k of ['asphalt', 'paving', 'grass', 'concrete', 'bark', 'leaf']) {
    const t = tex[k] = new THREE.Texture(px(k === 'leaf' ? '#4a6a2c' : '#808080')); t.needsUpdate = true; // 받기 전·실패하면 중간값(질감만 없음)
    const im = new Image(); let tries = 0; im.onload = () => { t.dispose(); t.image = im; t.needsUpdate = true; }; im.onerror = () => { if (tries++ < 3) setTimeout(() => { im.src = src + '?r=' + tries; }, 1500 * tries); }; const src = new URL(`gfx/${k}.webp`, import.meta.url).href; im.crossOrigin = 'anonymous'; im.src = src;
    t.wrapS = t.wrapT = k === 'leaf' ? THREE.ClampToEdgeWrapping : THREE.RepeatWrapping; t.anisotropy = 8;
    if (k === 'leaf') t.colorSpace = THREE.SRGBColorSpace; U['t_' + k] = { value: t };
  }
}
if (on) { // 공용 셰이더 조각: 안개 = 거리 지수(공기 원근), 방향광 = 첫 빛만 계산하되 그림자는 가까운 맵 → 먼 맵(둘째 빛)으로 이어 붙임
  const S = THREE.ShaderChunk;
  S.fog_fragment = 'gl_FragColor.rgb = clamp(gl_FragColor.rgb, 0.0, 40.0);\n#ifdef USE_FOG\n float fogFactor = 1.0 - exp(-pow(max(vFogDepth - 60.0, 0.0) / 6500.0, 1.15));\n gl_FragColor.rgb = mix(gl_FragColor.rgb, fogColor * 0.92, fogFactor);\n#endif';
  const a = S.lights_fragment_begin, i0 = a.indexOf('DirectionalLight directionalLight;'), i1 = a.indexOf('#pragma unroll_loop_start', i0), end = '#pragma unroll_loop_end', i2 = a.indexOf(end, i1) + end.length;
  if (i0 < 0 || i1 < 0 || i2 < i1) throw new Error('three 셰이더 구조가 바뀌었습니다(lights_fragment_begin)');
  S.lights_fragment_begin = a.slice(0, i1) + `
  directionalLight = directionalLights[ 0 ];
  getDirectionalLightInfo( directionalLight, directLight );
  #if defined( USE_SHADOWMAP ) && NUM_DIR_LIGHT_SHADOWS > 1
  if ( directLight.visible && receiveShadow && dot( geometryNormal, directLight.direction ) > -0.02 ) {
    vec3 sc0 = vDirectionalShadowCoord[ 0 ].xyz / vDirectionalShadowCoord[ 0 ].w; vec2 ed = abs( sc0.xy * 2.0 - 1.0 );
    float fk = smoothstep( 0.82, 0.97, max( ed.x, ed.y ) ), s0 = 1.0, s1 = 1.0;
    directionalLightShadow = directionalLightShadows[ 0 ];
    if ( fk < 1.0 ) s0 = getShadow( directionalShadowMap[ 0 ], directionalLightShadow.shadowMapSize, directionalLightShadow.shadowIntensity, directionalLightShadow.shadowBias, directionalLightShadow.shadowRadius, vDirectionalShadowCoord[ 0 ] );
    directionalLightShadow = directionalLightShadows[ 1 ];
    if ( fk > 0.0 ) s1 = getShadow( directionalShadowMap[ 1 ], directionalLightShadow.shadowMapSize, directionalLightShadow.shadowIntensity, directionalLightShadow.shadowBias, directionalLightShadow.shadowRadius, vDirectionalShadowCoord[ 1 ] );
    directLight.color *= mix( s0, s1, fk );
  }
  #endif
  directLight.color *= smoothstep( 0.0, 0.14, dot( geometryNormal, directLight.direction ) ); // 해가 스치는 벽의 그림자 줄무늬를 숨김
  RE_Direct( directLight, geometryPosition, geometryNormal, geometryViewDir, geometryClearcoatNormal, material, reflectedLight );
` + a.slice(i2);
}

const HEAD = `
varying vec3 vGW;
uniform sampler2D t_asphalt, t_paving, t_grass, t_concrete, t_bark; uniform float uTime; uniform vec3 uSunV, uSunC, uCam, uSunW;
float gh(vec2 p){ p = fract(p * vec2(123.34, 456.21)); p += dot(p, p + 45.32); return fract(p.x * p.y); }
float gn(vec2 p){ vec2 i = floor(p), f = fract(p); f = f*f*(3.0-2.0*f); return mix(mix(gh(i), gh(i+vec2(1,0)), f.x), mix(gh(i+vec2(0,1)), gh(i+vec2(1,1)), f.x), f.y); }
float gfb(vec2 p){ return gn(p)*0.5 + gn(p*2.03+7.1)*0.27 + gn(p*4.1+3.7)*0.15 + gn(p*8.3+1.9)*0.08; }
vec3 gN = vec3(0.0); float gR = -1.0, gSp = 0.0, gWin = 0.0; vec2 gPane = vec2(0.0);
`;
// 조각 공통 뼈대: 월드 좌표 vGW, 색(after color/map) → 거칠기 → 노멀 → 반사율
function patch(mat, body, opt = {}) {
  if (!on) return mat;
  const prev = mat.onBeforeCompile;
  mat.onBeforeCompile = (sh, r) => {
    if (prev) prev.call(mat, sh, r);
    Object.assign(sh.uniforms, U);
    sh.vertexShader = sh.vertexShader.replace('#include <common>', '#include <common>\nvarying vec3 vGW;' + (opt.vHead || '')).replace('#include <project_vertex>', (opt.vert || '') + `
      { vec4 gw = vec4(transformed, 1.0);
      #ifdef USE_INSTANCING
        gw = instanceMatrix * gw;
      #endif
        vGW = (modelMatrix * gw).xyz; }
      #include <project_vertex>` + (opt.pull ? `\n gl_Position = projectionMatrix * vec4(mvPosition.xyz * ${opt.pull}, 1.0);` : ''));
    if (opt.vNor) sh.vertexShader = sh.vertexShader.replace('#include <beginnormal_vertex>', '#include <beginnormal_vertex>\n' + opt.vNor);
    sh.fragmentShader = sh.fragmentShader.replace('#include <common>', '#include <common>\n' + HEAD + (opt.fHead || ''))
      .replace('#include <roughnessmap_fragment>', body + '\n#include <roughnessmap_fragment>\nif (gR >= 0.0) roughnessFactor = gR;')
      .replace('#include <normal_fragment_maps>', '#include <normal_fragment_maps>\nnormal = normalize(normal + (viewMatrix * vec4(gN, 0.0)).xyz);' + (opt.nor || ''))
      .replace('#include <lights_physical_fragment>', '#include <lights_physical_fragment>\nmaterial.specularColor = mix(material.specularColor, vec3(gSp), step(0.001, gSp));');
  };
  const key = opt.key || body.length + ':' + body.slice(0, 40); mat.customProgramCacheKey = () => 'gfx' + key;
  return mat;
}
// 세계 좌표 질감: 가까이는 원래 크기, 멀리는 큰 무늬(반복이 안 보이게 두 크기를 섞음)
const DET = `
vec3 gdet(sampler2D t, vec2 p, float s){ vec3 a = texture2D(t, p / s).xyz, b = texture2D(t, (mat2(0.8, 0.6, -0.6, 0.8) * p) / (s * 4.7)).xyz; return vec3((a.xy - 0.5) * 2.0, a.z * 1.35 + b.z * 0.65); }`;

export function road(mat) { return patch(mat, `
  { vec2 P = vGW.xz; vec3 c = diffuseColor.rgb; float fd = 1.0 - smoothstep(30.0, 160.0, length(vGW - uCam));
    float warm = smoothstep(0.035, 0.09, c.r - c.b);
    vec3 da = gdet(t_asphalt, P, 3.2); float big = gfb(P * 0.045), mid = gfb(P * 0.35 + 9.0);
    vec3 asp = c * vec3(0.63, 0.62, 0.60) * (0.80 + 0.42 * big) * mix(1.0, da.z, 0.75);
    float pt = step(0.80, gh(floor(P / vec2(7.0, 9.0)) + 3.0)) * step(0.45, gn(floor(P / vec2(7.0, 9.0)) * 3.1)); // 덧씌운 포장 조각
    asp *= 1.0 - 0.16 * pt;
    float cr = abs(gfb(P * 0.21 + 20.0) - 0.5); asp *= 1.0 - 0.16 * (1.0 - smoothstep(0.0, 0.0035 + 0.003 * mid, cr)) * step(0.52, gfb(P * 0.02 + 4.0)) * fd; // 균열
    vec3 dp = gdet(t_paving, P, 2.0); vec3 pav = c * vec3(0.52, 0.52, 0.51) * (0.84 + 0.32 * big) * dp.z;
    diffuseColor.rgb = mix(asp, pav, warm); gR = mix(0.88 - 0.16 * mid, 0.86, warm);
    vec2 n = mix(da.xy * 0.55, dp.xy * 0.75, warm) * fd; gN = vec3(n.x, 0.0, -n.y); }`, { fHead: DET, key: 'road', pull: 0.9993 }); }
export function mark(mat) { return patch(mat, `
  { vec2 P = vGW.xz; float w = gfb(P * 1.7) * 0.6 + texture2D(t_asphalt, P / 2.1).z * 0.5; diffuseColor.rgb *= 0.74 * mix(0.70, 1.0, smoothstep(0.36, 0.52, w)); gR = 0.72; }`, { key: 'mark', pull: 0.9984 }); }
export function ground(mat) { return patch(mat, `
  { vec2 P = vGW.xz; vec3 c = diffuseColor.rgb; float dist = length(vGW - uCam), fd = 1.0 - smoothstep(30.0, 170.0, dist);
    float gr = smoothstep(0.035, 0.12, c.g - max(c.r, c.b)), wa = smoothstep(0.05, 0.14, c.b - c.r) * (1.0 - gr);
    float big = gfb(P * 0.03), mid = gfb(P * 0.22);
    vec3 dg = gdet(t_grass, P, 3.4), dp = gdet(t_paving, P, 2.0), dc = gdet(t_concrete, P, 5.0);
    float L = dot(c, vec3(0.3, 0.59, 0.11));
    vec3 grass = mix(vec3(0.095, 0.160, 0.038), vec3(0.170, 0.205, 0.062), clamp(mid * 0.9 + big * 0.5 - 0.2, 0.0, 1.0)) * (0.55 + L * 1.05) * mix(1.0, dg.z, 0.85);
    vec3 pav = c * vec3(0.485, 0.48, 0.47) * (0.80 + 0.36 * big) * mix(dc.z, dp.z, smoothstep(0.30, 0.42, L) * (1.0 - smoothstep(120.0, 300.0, dist)));
    diffuseColor.rgb = mix(pav, grass, gr); gR = mix(0.88, 0.95, gr);
    vec2 n = mix(mix(dc.xy * 0.3, dp.xy * 0.7, smoothstep(0.30, 0.42, L)), dg.xy * 0.9, gr) * fd; gN = vec3(n.x, 0.0, -n.y);
    if (wa > 0.01) { // 물: 짙은 색 + 하늘 반사 + 잔물결
      float t = uTime; vec2 w1 = P * 0.22 + vec2(t * 0.25, t * 0.11), w2 = P * 0.75 - vec2(t * 0.33, -t * 0.21); float e = 0.35;
      vec2 g1 = vec2(gn(w1 + vec2(e, 0.0)) - gn(w1 - vec2(e, 0.0)), gn(w1 + vec2(0.0, e)) - gn(w1 - vec2(0.0, e))), g2 = vec2(gn(w2 + vec2(e, 0.0)) - gn(w2 - vec2(e, 0.0)), gn(w2 + vec2(0.0, e)) - gn(w2 - vec2(0.0, e)));
      vec2 wn = (g1 * 0.10 + g2 * 0.09) / (1.0 + dist * 0.004); gN = mix(gN, vec3(wn.x, 0.0, wn.y), wa);
      diffuseColor.rgb = mix(diffuseColor.rgb, vec3(0.028, 0.055, 0.058) * (0.8 + 0.4 * big), wa); gR = mix(gR, 0.09 + 0.10 * smoothstep(100.0, 1500.0, dist), wa); gSp = 0.03 * wa; } }`, { fHead: DET, key: 'ground' }); }

// 건물: 외벽 무늬(FACADE_GLSL)의 창 영역을 유리(반사·블라인드·칸마다 조금 다른 각도)로, 벽은 콘크리트 질감·빗물 얼룩
export function facade(src) {
  if (!on) return src;
  const rep = (s, a, b) => { if (!s.includes(a)) throw new Error('외벽 셰이더 구조가 바뀌었습니다: ' + a.slice(0, 50)); return s.replace(a, b); };
  src = rep(src, 'float near = 1.0 - smoothstep(220.0, 800.0, vDep)', 'float near = 1.0 - smoothstep(0.22, 0.75, max(fwidth(vWin.x), fwidth(vWin.y)) * 0.4)');
  src = rep(src, 'c = mix(c, sc, signB);', 'c = mix(c, sc * 0.8, signB); gWin = glassB;');
  // 창 불빛: 칸마다 밝기·색이 다르고 천장 쪽이 밝다. 가게 유리는 낮엔 빛을 덜 내고 밤엔 안쪽 무늬가 비친다
  src = rep(src, 'totalEmissiveRadiance += wcol * uNight * (wm * lit * 0.72 * near', 'float wh = gh(wc + seed * 53.0), wy = fract(y / (typ < 1.5 ? 3.0 : typ < 2.5 ? 4.0 : typ < 4.5 ? 2.85 : 3.7));\n      totalEmissiveRadiance += mix(wcol, vec3(1.0, 0.74, 0.44), step(0.45, wh) * 0.75) * uNight * (wm * lit * (0.10 + 0.50 * wh * wh) * (0.55 + 0.75 * smoothstep(0.3, 0.8, wy)) * (0.75 + 0.5 * gn(vec2(u * 1.3, y * 1.7))) * near');
  src = rep(src, 'totalEmissiveRadiance += (sc * 0.35 * signB * (1.0 + 1.6 * uNight) + vec3(0.10, 0.09, 0.07) * glassB * (1.0 + 5.0 * uNight)) * near;', 'totalEmissiveRadiance += (sc * signB * (0.05 + 0.62 * uNight) + vec3(1.0, 0.86, 0.62) * glassB * (0.012 + 0.34 * uNight * (0.25 + 0.75 * h) * (0.45 + 0.5 * gn(vec2(u * 0.7, y * 0.5))) * smoothstep(-0.8, 2.6, y)) * (1.0 - 0.72 * uShop)) * near;');
  src = rep(src, 'c *= 0.72 + 0.28 * smoothstep(-1.0, 6.0, y);', 'c *= 0.86 + 0.14 * smoothstep(-1.0, 6.0, y);');
  src = rep(src, 'wm = win; wc = vec2(floor(u / max(bw, 3.0)), fi);', 'if (zone < 0.5 && x1 - x0 < 0.97) { gRect = grect(u, y, bw, fh, vec4(x0, x1, F3.z, F3.w)); gDep = 0.18; } wm = win; wc = vec2(floor(u / max(bw, 3.0)), fi);');
  return rep(src, 'diffuseColor.rgb = mix(base, c, near);', `
    float FH = typ < 1.5 ? 3.0 : typ < 2.5 ? 4.0 : typ < 3.5 ? 2.9 : typ < 4.5 ? 2.8 : typ < 5.5 ? 3.6 : typ < 6.5 ? 3.8 : 7.0;
    float shp = gWin; gWin = max(gWin, wm); vec2 cell = wc + seed * 31.0; float h1 = gh(cell), h2 = gh(cell + 7.7), fyy = fract(y / FH);
    vec3 dcw = texture2D(t_concrete, vec2(u, y) / 6.0).xyz, dc2 = texture2D(t_concrete, vec2(u + seed * 40.0, y * 0.22) / 9.0).xyz;
    float wallK = 0.80 * (0.72 + dcw.z * 0.56) * (0.80 + dc2.z * 0.40);
    vec3 wall = c * mix(1.0, wallK, 1.0) * (1.0 - 0.10 * smoothstep(0.75, 1.0, fract(y / FH)) * fl);
    // 유리 안: 어두운 실내, 일부 칸은 블라인드·커튼, 천장등이 비치는 칸
    float blind = step(1.0 - h1 * 0.75, fyy) * step(0.42, h2), bl = 0.75 + 0.25 * step(0.5, fract(y * 9.0)) * fl;
    vec3 gcol = mix(c * 0.30 + vec3(0.010, 0.014, 0.018), vec3(0.30, 0.29, 0.26) * bl * (0.7 + 0.5 * h1), blind * 0.62 * (1.0 - shp));
    gcol += vec3(0.10, 0.09, 0.07) * step(0.86, h2) * smoothstep(0.55, 0.8, fyy) * (1.0 - shp);
    if (shp > 0.5) { // 가게 안: 어두운 안쪽, 천장 쪽 조명, 진열대 윤곽
      float sg = floor(u / 6.5), hh = gh(vec2(sg, seed * 77.0)), sx = fract(u / 6.5), it = gn(vec2(u * 1.3, y * 0.7) + sg * 5.0);
      gcol = mix(vec3(0.035, 0.036, 0.038), vec3(0.20, 0.165, 0.12), smoothstep(0.8, 3.0, y) * (0.35 + 0.65 * hh)) * (0.6 + 0.6 * gn(vec2(u * 0.9, y * 1.3) + sg));
      gcol += vec3(0.05, 0.042, 0.032) * smoothstep(0.35, 0.75, it) * smoothstep(1.6, 0.6, y);
      float fr = max(step(abs(fract(sx * 3.0) - 0.5), 0.012), step(abs(y - 2.35), 0.03)); gcol = mix(gcol, vec3(0.09), fr * fl); gWin *= 1.0 - 0.7 * fr * fl; }
    if (sid < -0.5) { if (typ < 1.5) { gRect = grect(u, y, 3.4, 3.0, vec4(0.2, 0.8, 0.36, 0.8)); gDep = 0.16; }
      else if (typ > 2.5 && typ < 3.5) { gRect = grect(u, y, 7.2, 2.9, shop > 2.5 ? vec4(0.0, 0.92, 0.16, 0.92) : shop > 0.5 && shop < 1.5 ? vec4(0.0, 0.92, 0.38, 0.80) : vec4(0.0, 0.92, 0.32, 0.86)); gDep = 0.20; }
      else if (typ > 3.5 && typ < 4.5) { gRect = grect(u, y, 3.3, 2.8, vec4(0.28, 0.72, 0.36, 0.78)); gDep = 0.16; }
      else if (typ > 4.5 && typ < 5.5) { gRect = grect(u, y, 2.4, 3.6, vec4(0.0, 0.95, 0.28, 0.86)); gDep = 0.12; } else if (typ > 5.5 && typ < 6.5) { gRect = grect(u, y, 9.0, 3.8, vec4(0.06, 1.0, 0.32, 0.78)); gDep = 0.16; } }
    float dW = (1.0 - smoothstep(0.018, 0.06, max(fwidth(vWin.x), fwidth(vWin.y)))) * step(0.5, wm) * step(shp, 0.5) * step(0.01, gDep) * step(0.0, min(min(gRect.x, gRect.y), min(gRect.z, gRect.w)));
    if (shp > 0.5) gcol *= 1.0 - 0.6 * smoothstep(gf - 1.75, gf - 1.0, y); // 간판 밑 그늘
    c = mix(wall, gcol, gWin);
    if (dW > 0.0) { vec3 px = dFdx(vGW), py = dFdy(vGW), N = normalize(cross(px, py)), V = normalize(uCam - vGW); if (dot(N, V) < 0.0) N = -N; vec3 Hh = normalize(vec3(N.z, 0.0, -N.x)); if (dot(px, Hh) * dFdx(vWin.x) + dot(py, Hh) * dFdy(vWin.x) < 0.0) Hh = -Hh;
      float vn = max(dot(V, N), 0.12), ou = -dot(V, Hh) / vn * gDep, oy = -V.y / vn * gDep; vec4 q = gRect + vec4(ou, -ou, oy, -oy); float mn = min(min(q.x, q.y), min(q.z, q.w));
      float ln = dot(uSunW, N), sh = 0.0; if (ln > 0.03) { float su = dot(uSunW, Hh) / ln * gDep, sy = uSunW.y / ln * gDep; vec4 qs = q + vec4(su, -su, sy, -sy); sh = 1.0 - smoothstep(-0.02, 0.03, min(min(qs.x, qs.y), min(qs.z, qs.w))); }
      vec3 gc; float gw = 1.0; if (mn < 0.0) { gc = wall * (q.z < 0.0 ? 1.0 : q.w < 0.0 ? 0.42 : 0.66); gw = 0.0; } // 창턱·창 윗면·옆면
      else if (mn < 0.055) { gc = (shop < 1.5 && typ > 2.5 && typ < 4.5 ? vec3(0.50, 0.50, 0.49) : vec3(0.060, 0.062, 0.066)) * (1.0 - 0.5 * sh); gw = 0.0; } // 창틀
      else gc = gcol * (1.0 - 0.45 * sh) * (0.72 + 0.28 * smoothstep(0.05, 0.35, mn));
      c = mix(c, gc, dW); gWin = mix(gWin, gw, dW); }
    gPane = (vec2(h1, h2) - 0.5) * vec2(0.022, 0.016) * gWin;
    gR = mix(0.86, 0.045 + 0.05 * h2, gWin * near + (1.0 - near) * 0.35); gSp = mix(0.04, typ > 1.5 && typ < 2.5 || sid > -0.5 ? 0.24 : 0.13, gWin * near + (1.0 - near) * 0.35);
    gN = vec3(0.0); gWall = vec2(dcw.x - 0.5, dcw.y - 0.5) * 0.5 * (1.0 - gWin) * fl;
    diffuseColor.rgb = mix(base * 0.52, c, near);`);
}
export function building(mat) { return patch(mat, `
  if (vWin.z < 1.0 && vWin.x > -0.5) { vec2 P = vGW.xz; float k = 0.74 * (0.62 + 0.76 * texture2D(t_concrete, P / 5.0).z) * (0.82 + 0.36 * gfb(P * 0.25)); diffuseColor.rgb *= k; gR = 0.92; }`,
  { key: 'bld', fHead: 'vec2 gWall = vec2(0.0); vec4 gRect = vec4(9.0); float gDep = 0.0;\nvec4 grect(float u, float y, float W, float H, vec4 b){ float a = fract(u / W), v = fract(y / H); return vec4((a - b.x) * W, (b.y - a) * W, (v - b.z) * H, (b.w - v) * H); }', nor: `
  { vec3 upV = (viewMatrix * vec4(0.0, 1.0, 0.0, 0.0)).xyz; vec3 tv = cross(upV, normal); if (dot(tv, tv) > 0.01) { tv = normalize(tv); normal = normalize(normal + tv * (gPane.x + gWall.x) + upV * (gPane.y + gWall.y)); } }` }); }
export function concrete(mat) { return patch(mat, `
  { vec2 P = abs(vGW.y) > -1.0 ? vec2(vGW.x + vGW.z, vGW.y) : vGW.xz; diffuseColor.rgb *= 0.72 * (0.6 + 0.8 * texture2D(t_concrete, P / 6.0).z) * (0.8 + 0.4 * gfb(vec2(P.x * 0.6, P.y * 0.12))); gR = 0.9; }`, { key: 'conc' }); }

export function soft(mat) { // 조명 없는 지하에서 둥근 몸이 입체로 보이게(두 모드 공용)
  mat.onBeforeCompile = (sh) => { sh.vertexShader = sh.vertexShader.replace('#include <common>', '#include <common>\nvarying vec3 vNW;').replace('#include <project_vertex>', 'vNW = mat3(modelMatrix) * normal;\n#include <project_vertex>'); sh.fragmentShader = sh.fragmentShader.replace('#include <common>', '#include <common>\nvarying vec3 vNW;').replace('#include <color_fragment>', '#include <color_fragment>\n { vec3 n = normalize(vNW); diffuseColor.rgb *= 0.42 + 0.50 * smoothstep(-0.9, 1.0, n.y) + 0.10 * abs(n.x); }'); };
  mat.customProgramCacheKey = () => 'gfxsoft'; return mat;
}
export function station(mat) {
  if (!on) return mat;
  mat.onBeforeCompile = (sh) => { Object.assign(sh.uniforms, U);
    sh.vertexShader = sh.vertexShader.replace('#include <common>', '#include <common>\nvarying vec3 vGW, vLP;').replace('#include <project_vertex>', 'vLP = position; vGW = (modelMatrix * vec4(transformed, 1.0)).xyz;\n#include <project_vertex>');
    sh.fragmentShader = sh.fragmentShader.replace('#include <common>', '#include <common>\n' + HEAD + 'varying vec3 vLP;').replace('#include <color_fragment>', `#include <color_fragment>
      { vec3 px = dFdx(vGW), py = dFdy(vGW), V = normalize(uCam - vGW), N = normalize(cross(px, py)); if (dot(N, V) < 0.0) N = -N; float d = length(uCam - vGW), aw = max(length(px), length(py)), k = 1.0 - smoothstep(0.012, 0.05, aw); vec3 c = diffuseColor.rgb; float lum = dot(c, vec3(0.3, 0.59, 0.11)), sat = max(c.r, max(c.g, c.b)) - min(c.r, min(c.g, c.b));
        if (N.y > 0.7) { vec2 q = vLP.xz / 0.6, f = abs(fract(q) - 0.5); float ln = 1.0 - smoothstep(0.488 - aw, 0.494, max(f.x, f.y)); vec2 id = floor(q); // 바닥: 60cm 화강석 타일 + 천장 등 비침
          float g = texture2D(t_concrete, vLP.xz * 0.9).z + (gn(vLP.xz * 38.0) - 0.5) * 0.22 * k; if (sat < 0.12) c *= mix(1.0, (0.94 + 0.12 * gh(id)) * mix(0.72, 1.0, ln) * (0.6 + 0.8 * g), 0.4 + 0.6 * k);
          float fr = pow(1.0 - max(dot(N, V), 0.0), 4.0); vec3 rp = vLP + reflect(-V, N) * (2.7 / max(V.y, 0.08)); float lamp = smoothstep(0.30, 0.42, abs(fract(rp.x / 4.0) - 0.5)) * 0.5 + 0.5; c = c * 0.86 + vec3(0.95, 0.97, 1.0) * (0.035 + 0.40 * fr) * lamp * (1.0 - smoothstep(20.0, 60.0, d)); }
        else if (N.y < -0.7) { vec2 f = abs(fract(vLP.xz / vec2(1.2, 0.6)) - 0.5) * vec2(1.2, 0.6); if (lum < 0.97) c *= 0.90 * mix(1.0, 0.86 + 0.14 * step(max(f.x - 0.592, f.y - 0.292), 0.0), k); else c *= 2.6; } // 천장: 흡음 패널 줄눈, 등은 밝게
        else { float hz = abs(N.x) > abs(N.z) ? vLP.z : vLP.x; vec2 q = vec2(hz / 0.6, vLP.y / 0.3), f = abs(fract(q) - 0.5); float ln = 1.0 - smoothstep(0.480 - aw * 2.0, 0.492, max(f.x, f.y)); if (sat < 0.10 && lum > 0.45) c *= mix(1.0, mix(0.80, 1.0, ln) * (0.95 + 0.10 * gh(floor(q))), k); c *= 0.80 + 0.14 * abs(N.x); float fr = pow(1.0 - max(dot(N, V), 0.0), 4.0); c += vec3(0.5) * fr * 0.16; }
        diffuseColor.rgb = c; }`); };
  mat.customProgramCacheKey = () => 'gfxsub'; return mat;
}

// ------------------------------------------------------------------ 하늘·환경 반사
const SKY_FS = `
uniform vec3 top, hor, uSunD, uSunC; uniform float uDay, uTime, uEnv; varying vec3 vP;
float h(vec2 p){ p = fract(p * vec2(123.34, 456.21)); p += dot(p, p + 45.32); return fract(p.x * p.y); }
float n(vec2 p){ vec2 i = floor(p), f = fract(p); f = f*f*(3.0-2.0*f); return mix(mix(h(i), h(i+vec2(1,0)), f.x), mix(h(i+vec2(0,1)), h(i+vec2(1,1)), f.x), f.y); }
float fb(vec2 p){ float a = 0.5, s = 0.0; for (int i = 0; i < 6; i++) { s += a * n(p); p = mat2(1.6, 1.2, -1.2, 1.6) * p + 3.1; a *= 0.5; } return s; }
void main(){ vec3 d = normalize(vP); float y = max(d.y, 0.0), sd = max(dot(d, uSunD), 0.0);
  vec3 c = mix(hor, top * 0.95, pow(clamp(y * 1.7, 0.0, 1.0), 0.55));
  c = mix(c, hor * 1.08, exp(-y * 9.0) * 0.6);
  c += uSunC * (pow(sd, 6.0) * 0.05 + pow(sd, 48.0) * 0.16 + pow(sd, 700.0) * 0.8 * (1.0 - uEnv));
  if (d.y > 0.015) { vec2 p = d.xz / (d.y + 0.14) * 1.15 + uTime * 0.0035; float f = fb(p + fb(p * 0.7) * 0.6), cov = smoothstep(0.50, 0.78, f), f2 = fb(p + uSunD.xz * 0.10 + fb(p * 0.7) * 0.6);
    float lit = clamp(0.62 + (f - f2) * 3.2, 0.25, 1.15); vec3 cl = mix(hor * 0.62, vec3(1.0) * (0.35 + 0.85 * uDay) + uSunC * 0.06, lit) * mix(0.10, 1.0, uDay);
    c = mix(c, cl, cov * smoothstep(0.015, 0.16, d.y) * 0.88); }
  c += uSunC * smoothstep(0.99990, 0.99996, sd) * 30.0 * uDay * (1.0 - uEnv);
  if (uEnv > 0.5) { // 유리·물에 비칠 거리: 지평선 위 건물 띠와 회색 땅(실제 건물 배치가 아니라 반사용 근사)
    float az = atan(d.z, d.x) * 14.0, ht = 0.05 + 0.20 * h(vec2(floor(az), 3.0)) * h(vec2(floor(az * 0.31), 9.0)) * 2.0;
    vec3 b = mix(vec3(0.16, 0.165, 0.17), vec3(0.42, 0.40, 0.37), h(vec2(floor(az), 1.0))) * (0.06 + 0.7 * uDay) * (0.75 + 0.25 * step(0.5, fract(d.y * 60.0)));
    c = mix(c, b, step(d.y, ht) * step(0.0, d.y)); if (d.y < 0.0) c = vec3(0.17, 0.165, 0.155) * (0.04 + 0.85 * uDay); }
  if (uEnv > 0.5) c = mix(vec3(dot(c, vec3(0.3, 0.59, 0.11))), c, 0.36) * vec3(1.05, 1.0, 0.94); // 그늘이 지나치게 파래지지 않게
  gl_FragColor = vec4(c, 1.0); }`;
let skyMat, envScene, envMat, pm, envRT, R, SC, CAM, SUN, SUN2, HEMI, post;
export function init({ renderer, scene, camera, sun, hemi, sky, horizon, shadows }) {
  if (!on) return; R = renderer; SC = scene; CAM = camera; SUN = sun; HEMI = hemi;
  const uni = (env) => ({ top: sky.material.uniforms.top, hor: { value: horizon }, uSunD: { value: new THREE.Vector3(0, 1, 0) }, uSunC: { value: new THREE.Color() }, uDay: { value: 1 }, uTime: U.uTime, uEnv: { value: env } });
  const mk = (env) => new THREE.ShaderMaterial({ side: THREE.BackSide, depthWrite: false, fog: false, uniforms: uni(env), fragmentShader: SKY_FS,
    vertexShader: 'varying vec3 vP; void main(){ vP = position; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0); }' });
  skyMat = mk(0); sky.material = skyMat; envMat = mk(1); envScene = new THREE.Scene(); envScene.add(new THREE.Mesh(new THREE.SphereGeometry(50, 48, 24), envMat)); pm = new THREE.PMREMGenerator(renderer);
  renderer.shadowMap.type = THREE.PCFSoftShadowMap;
  sun.shadow.mapSize.set(4096, 4096); Object.assign(sun.shadow.camera, { left: -120, right: 120, top: 120, bottom: -120 }); sun.shadow.bias = -0.0005; sun.shadow.normalBias = 0.32;
  SUN2 = new THREE.DirectionalLight(0x000000, 0); SUN2.castShadow = shadows; SUN2.shadow.mapSize.set(4096, 4096); SUN2.shadow.autoUpdate = false; SUN2.shadow.needsUpdate = true;
  Object.assign(SUN2.shadow.camera, { left: -1100, right: 1100, top: 1100, bottom: -1100, near: 10, far: 5200 }); SUN2.shadow.bias = -0.0009; SUN2.shadow.normalBias = 2.2; scene.add(SUN2); scene.add(SUN2.target);
  post = makePost(); initTrees(scene);
}
export function setShadows(v) { if (SUN2) SUN2.castShadow = !!v; }
export function tod({ day, night, dusk, dir }) { // applyTOD 뒤에: 빛 세기를 물리 재질에 맞추고 하늘·반사 환경을 다시 굽는다
  if (!on) return;
  SUN.intensity *= night > 0.9 ? 1.0 : 2.05; HEMI.intensity *= 0.10 + 1.5 * night;
  for (const m of [skyMat, envMat]) { m.uniforms.uSunD.value.copy(dir); m.uniforms.uSunC.value.copy(SUN.color).multiplyScalar(SUN.intensity * 0.25 * (1 - night)); m.uniforms.uDay.value = Math.max(day, m === envMat ? 0.07 : 0.03); }
  U.uSunC.value.copy(SUN.color).multiplyScalar(SUN.intensity * 0.2);
  const rt = pm.fromScene(envScene, 0, 0.1, 200); if (envRT) envRT.dispose(); envRT = rt; SC.environment = rt.texture; SC.environmentIntensity = 0.92 + 0.7 * night;
  post.exp = 1.0 + 0.75 * night + 0.55 * dusk; farDirty = true;
}

// ------------------------------------------------------------------ 후처리
export const labelScene = on ? new THREE.Scene() : null;
function makePost() {
  const V = 'varying vec2 vUv; void main(){ vUv = uv; gl_Position = vec4(position.xy, 0.0, 1.0); }', cam = new THREE.OrthographicCamera(-1, 1, 1, -1, 0, 1), sc = new THREE.Scene();
  const tri = new THREE.BufferGeometry(); tri.setAttribute('position', new THREE.Float32BufferAttribute([-1, -1, 0, 3, -1, 0, -1, 3, 0], 3)); tri.setAttribute('uv', new THREE.Float32BufferAttribute([0, 0, 2, 0, 0, 2], 2));
  const quad = new THREE.Mesh(tri); quad.frustumCulled = false; sc.add(quad);
  const M = (f, u, o) => new THREE.ShaderMaterial(Object.assign({ vertexShader: V, fragmentShader: 'varying vec2 vUv;\n' + f, uniforms: u, depthTest: false, depthWrite: false, toneMapped: false }, o));
  const hf = (o) => new THREE.WebGLRenderTarget(4, 4, Object.assign({ type: THREE.HalfFloatType, depthBuffer: false }, o));
  const main = new THREE.WebGLRenderTarget(4, 4, { type: THREE.HalfFloatType, samples: 4, depthTexture: new THREE.DepthTexture(4, 4, THREE.FloatType) });
  const ao = hf({ type: THREE.UnsignedByteType }), ao2 = hf({ type: THREE.UnsignedByteType }), dn = [0, 1, 2, 3, 4].map(() => hf()), up = [0, 1, 2, 3].map(() => hf());
  const mAO = M(`uniform sampler2D tD; uniform mat4 pi; uniform vec2 px; uniform float ps, rad, pwr; uniform float nr, fr;
    float dep(vec2 u){ return textureLod(tD, u, 0.0).r; }
    vec3 vp(vec2 u, float d){ vec4 p = pi * vec4(u * 2.0 - 1.0, d * 2.0 - 1.0, 1.0); return p.xyz / p.w; }
    void main(){ float d = dep(vUv); if (d > 0.99999) { gl_FragColor = vec4(1.0); return; } vec3 P = vp(vUv, d);
      if (-P.z > 420.0) { gl_FragColor = vec4(1.0); return; }
      vec2 ex = vec2(px.x, 0.0), ey = vec2(0.0, px.y); vec3 a = vp(vUv + ex, dep(vUv + ex)) - P, b = P - vp(vUv - ex, dep(vUv - ex)), c = vp(vUv + ey, dep(vUv + ey)) - P, e = P - vp(vUv - ey, dep(vUv - ey));
      vec3 N = normalize(cross(abs(a.z) < abs(b.z) ? a : b, abs(c.z) < abs(e.z) ? c : e));
      vec2 fc = mod(floor(gl_FragCoord.xy), 4.0); float rot = (fc.x * 4.0 + mod(fc.y * 5.0 + fc.x * 3.0, 4.0)) / 16.0 * 6.2832, s = 0.0;
      for (int i = 0; i < 16; i++) { float t = (float(i) + 0.5 + rot * 0.11) / 16.7, rw = mix(0.8, 5.0, mod(float(i), 2.0)) * rad; float an = float(i) * 2.39996 + rot; float r = clamp(rw * ps / -P.z, 0.004, 0.16) * sqrt(t);
        vec2 u = vUv + vec2(cos(an) * px.x / px.y, sin(an)) * r; vec3 v = vp(u, dep(u)) - P; float vv = dot(v, v), vn = dot(v, N) - 0.015 - 0.0025 * -P.z * 0.4; s += max(vn, 0.0) / (vv + 0.12 * rw) * rw * smoothstep(rw * rw * 2.2, 0.0, vv); }
      gl_FragColor = vec4(vec3(mix(clamp(1.0 - s / 16.0 * pwr, 0.0, 1.0), 1.0, smoothstep(200.0, 420.0, -P.z))), 1.0); }`, { tD: { value: main.depthTexture }, pi: { value: null }, px: { value: new THREE.Vector2() }, ps: { value: 1 }, rad: { value: 1 }, pwr: { value: 1.9 }, nr: { value: 0.5 }, fr: { value: 1 } });
  const mBl = M(`uniform sampler2D tA, tD; uniform vec2 px; uniform float nr, fr; float lz(vec2 u){ float d = textureLod(tD, u, 0.0).r * 2.0 - 1.0; return 2.0 * nr * fr / (fr + nr - d * (fr - nr)); }
    void main(){ float z = lz(vUv), s = 0.0, w = 0.0; for (int i = -2; i <= 1; i++) for (int j = -2; j <= 1; j++) { vec2 u = vUv + (vec2(float(i), float(j)) + 0.5) * px; float k = max(0.001, 1.0 - abs(lz(u) - z) / (0.15 + z * 0.03)); s += textureLod(tA, u, 0.0).r * k; w += k; } gl_FragColor = vec4(vec3(s / w), 1.0); }`,
    { tA: { value: ao.texture }, tD: { value: main.depthTexture }, px: { value: new THREE.Vector2() }, nr: { value: 0.5 }, fr: { value: 1 } });
  const mDn = M(`uniform sampler2D t; uniform vec2 px; uniform float first; vec3 s(vec2 o){ vec3 c = min(texture2D(t, vUv + o * px).rgb, vec3(24.0)); if (first > 0.5) { float l = max(c.r, max(c.g, c.b)); c *= smoothstep(0.9, 2.4, l); } return c; }
    void main(){ gl_FragColor = vec4((s(vec2(0.0)) * 4.0 + s(vec2(-1.0, -1.0)) + s(vec2(1.0, -1.0)) + s(vec2(-1.0, 1.0)) + s(vec2(1.0))) / 8.0, 1.0); }`, { t: { value: null }, px: { value: new THREE.Vector2() }, first: { value: 0 } });
  const mUp = M(`uniform sampler2D t, t2; uniform vec2 px; void main(){ vec3 c = vec3(0.0); for (int i = -1; i <= 1; i++) for (int j = -1; j <= 1; j++) c += texture2D(t, vUv + vec2(float(i), float(j)) * px).rgb * (i == 0 ? 2.0 : 1.0) * (j == 0 ? 2.0 : 1.0); gl_FragColor = vec4(c / 16.0 + texture2D(t2, vUv).rgb, 1.0); }`,
    { t: { value: null }, t2: { value: null }, px: { value: new THREE.Vector2() } });
  const mOut = M(`uniform sampler2D tC, tD, tA, tB; uniform float bloom;
    #include <tonemapping_pars_fragment>
    void main(){ vec3 c = texture2D(tC, vUv).rgb; float a = texture2D(tA, vUv).r; c *= mix(vec3(0.10, 0.11, 0.13), vec3(1.0), a); c += texture2D(tB, vUv).rgb * bloom;
      c = AgXToneMapping(c); float l = dot(c, vec3(0.2126, 0.7152, 0.0722)); c = max(mix(vec3(l), c, 1.20), 0.0); c = pow(c / 0.18, vec3(1.14)) * 0.18 * vec3(1.02, 1.0, 0.975);
      vec2 v = vUv - 0.5; c *= 1.0 - dot(v, v) * 0.28; c += (fract(sin(dot(gl_FragCoord.xy, vec2(12.9898, 78.233))) * 43758.5453) - 0.5) / 400.0;
      gl_FragColor = vec4(clamp(c, 0.0, 1.0), 1.0); gl_FragDepth = texture2D(tD, vUv).r;
      #include <colorspace_fragment>
    }`, { tC: { value: main.texture }, tD: { value: main.depthTexture }, tA: { value: ao2.texture }, tB: { value: up[0].texture }, bloom: { value: 0.09 }, toneMappingExposure: { value: 1 } }, { depthTest: true, depthWrite: true, depthFunc: THREE.AlwaysDepth });
  let w = 0, h = 0; const sz = new THREE.Vector2(), P = { exp: 1, main, under: false };
  const pass = (m, rt) => { quad.material = m; R.setRenderTarget(rt); R.render(sc, cam); };
  P.render = () => {
    R.getDrawingBufferSize(sz); if (sz.x !== w || sz.y !== h) { w = sz.x; h = sz.y; main.setSize(w, h); const hw = Math.ceil(w / 2), hh = Math.ceil(h / 2); ao.setSize(hw, hh); ao2.setSize(hw, hh); dn.forEach((r, i) => r.setSize(Math.max(2, w >> (i + 1)), Math.max(2, h >> (i + 1)))); up.forEach((r, i) => r.setSize(Math.max(2, w >> (i + 1)), Math.max(2, h >> (i + 1)))); }
    const ac = R.autoClear, sa = R.shadowMap.autoUpdate; R.setRenderTarget(main); R.render(SC, CAM); R.shadowMap.autoUpdate = false;
    mAO.uniforms.rad.value = P.under ? 0.32 : 1; mAO.uniforms.pwr.value = P.under ? 1.25 : 1.9; mOut.uniforms.bloom.value = P.under ? 0.045 : 0.09; mAO.uniforms.pi.value = CAM.projectionMatrixInverse; mAO.uniforms.px.value.set(1 / ao.width, 1 / ao.height); mAO.uniforms.ps.value = CAM.projectionMatrix.elements[5] * 0.5; pass(mAO, ao);
    mBl.uniforms.px.value.set(1 / ao.width, 1 / ao.height); mBl.uniforms.nr.value = CAM.near; mBl.uniforms.fr.value = CAM.far; pass(mBl, ao2);
    let src = main; dn.forEach((r, i) => { mDn.uniforms.t.value = src.texture; mDn.uniforms.px.value.set(1 / src.width, 1 / src.height); mDn.uniforms.first.value = i ? 0 : 1; pass(mDn, r); src = r; });
    for (let i = 3; i >= 0; i--) { mUp.uniforms.t.value = src.texture; mUp.uniforms.t2.value = dn[i].texture; mUp.uniforms.px.value.set(1 / src.width, 1 / src.height); pass(mUp, up[i]); src = up[i]; }
    mOut.uniforms.toneMappingExposure.value = P.exp; pass(mOut, null);
    R.autoClear = false; R.render(labelScene, CAM); R.autoClear = ac; R.shadowMap.autoUpdate = sa;
  };
  return P;
}
let sx = 1e9, sz = 1e9, fr = 0, warm = 0, farDirty = true, farAt = 0;
export function touch() { farDirty = true; } // 새 타일이 생김 → 먼 그림자 다시
// 셰이더를 한꺼번에(병렬로) 준비한다. 하나씩 기다리면 첫 화면이 몇 초 늦다
export function warmUp() { if (!on || warm) return; warm = 1; const rt = R.getRenderTarget(); R.setRenderTarget(post.main); const done = () => { warm = 2; }; R.compileAsync(SC, CAM).then(done, done); R.setRenderTarget(rt); }
export const ready = () => !on || warm === 2;
export function render(dt, under) { // under: 지하(역 안) — 해·나무 갱신 없이 AO·블룸만
  if (under) { U.uTime.value += dt; U.uCam.value.copy(CAM.position); const e = post.exp; post.exp = 1.12; post.under = true; post.render(); post.under = false; post.exp = e; return; }
  fr++; U.uTime.value += dt; U.uCam.value.copy(CAM.position); U.uSunW.value.copy(SUN.position).sub(SUN.target.position).normalize(); U.uSunV.value.copy(U.uSunW.value).transformDirection(CAM.matrixWorldInverse);
  if (SUN2 && SUN2.castShadow && fr - farAt > 45 && (farDirty || Math.hypot(CAM.position.x - sx, CAM.position.z - sz) > 150)) { farAt = fr; farDirty = false; sx = CAM.position.x; sz = CAM.position.z;
    SUN2.target.position.copy(SUN.target.position); SUN2.position.copy(SUN.position).sub(SUN.target.position).normalize().multiplyScalar(2600).add(SUN2.target.position); SUN2.target.updateMatrixWorld(); SUN2.updateMatrixWorld(); SUN2.shadow.needsUpdate = true; }
  updateTrees(); post.render();
}

// ------------------------------------------------------------------ 나무: 130m 안은 잎 뭉치 카드 + 굵은 가지, 밖은 울퉁불퉁한 수관 덩어리(가까운 것은 셰이더에서 접음)
const foldGL = (d) => `{ vec3 ip = (modelMatrix * vec4(instanceMatrix[3].xyz, 1.0)).xyz; if (distance(ip.xz, uCam.xz) < ${d}.0) transformed *= 0.0; }`;
export const CAR_NEAR = 60;
const NEAR = 130, NMAX = 700, CMAX = 320; let TR = null;
const rng = (s) => () => { s = (s * 1664525 + 1013904223) | 0; return (s >>> 0) / 4294967296; };
function cardCrown(cone, cnt, seed) {
  const r = rng(seed), P = [], N = [], T = [], I = [], X = new THREE.Vector3(), Y = new THREE.Vector3(), Z = new THREE.Vector3();
  for (let k = 0; k < cnt; k++) {
    let x, y, z, s, nx, ny, nz; const th = k * 2.39996 + r() * 0.5;
    if (cone) { const t = Math.pow(r(), 0.75); y = -0.95 + t * 2.1; const rad = (1 - t) * 0.78 * (0.55 + 0.45 * r()); x = Math.cos(th) * rad; z = Math.sin(th) * rad; s = 0.30 + 0.34 * (1 - t); nx = x * 1.2; ny = 0.45; nz = z * 1.2; }
    else { const v = 1 - 2 * (k + 0.5) / cnt, rr = Math.sqrt(1 - v * v), rad = 0.58 + 0.34 * Math.pow(r(), 0.5) + 0.10 * Math.sin(th * 3.0 + v * 5.0); x = Math.cos(th) * rr * rad; y = v * rad * 0.94 + 0.04; z = Math.sin(th) * rr * rad; s = 0.30 + r() * 0.18; nx = x; ny = y + 0.28; nz = z; }
    const nl = Math.hypot(nx, ny, nz) || 1; Z.set(nx / nl + (r() - 0.5) * 1.1, ny / nl * 0.8 + (r() - 0.5) * 0.9, nz / nl + (r() - 0.5) * 1.1).normalize(); X.set(r() - 0.5, r() - 0.5, r() - 0.5).cross(Z).normalize(); Y.crossVectors(Z, X);
    const b = P.length / 3; for (const [a, c] of [[-1, -1], [1, -1], [1, 1], [-1, 1]]) { P.push(x + (X.x * a + Y.x * c) * s, y + (X.y * a + Y.y * c) * s, z + (X.z * a + Y.z * c) * s); N.push(nx / nl, ny / nl, nz / nl); T.push((a + 1) / 2, (c + 1) / 2); } I.push(b, b + 1, b + 2, b, b + 2, b + 3);
  }
  const g = new THREE.BufferGeometry(); g.setAttribute('position', new THREE.Float32BufferAttribute(P, 3)); g.setAttribute('normal', new THREE.Float32BufferAttribute(N, 3)); g.setAttribute('uv', new THREE.Float32BufferAttribute(T, 2)); g.setIndex(I); return g;
}
function trunkGeo() { // 줄기(높이 1) + 위로 벌어지는 가지 5개
  const P = [], N = [], T = [], I = [], tube = (a, b, r0, r1, n) => { const d = b.clone().sub(a).normalize(), X = new THREE.Vector3(1, 0, 0.3).cross(d).normalize(), Y = new THREE.Vector3().crossVectors(d, X), o = P.length / 3;
    for (let e = 0; e < 2; e++) for (let i = 0; i <= n; i++) { const t = i / n * 6.28318, c = Math.cos(t), s = Math.sin(t), rr = e ? r1 : r0, p = e ? b : a; P.push(p.x + (X.x * c + Y.x * s) * rr, p.y + (X.y * c + Y.y * s) * rr, p.z + (X.z * c + Y.z * s) * rr); N.push(X.x * c + Y.x * s, X.y * c + Y.y * s, X.z * c + Y.z * s); T.push(i / n, e); }
    for (let i = 0; i < n; i++) I.push(o + i, o + i + n + 1, o + i + 1, o + i + 1, o + i + n + 1, o + i + n + 2); };
  const v = (x, y, z) => new THREE.Vector3(x, y, z); tube(v(0, -0.12, 0), v(0.03, 0.75, 0), 0.155, 0.105, 9); tube(v(0.03, 0.75, 0), v(0, 1.5, 0.05), 0.105, 0.045, 7);
  for (let k = 0; k < 5; k++) { const a = k * 1.257 + 0.4, y = 0.70 + k * 0.09; tube(v(0.02, y, 0), v(Math.cos(a) * 1.15, y + 0.62, Math.sin(a) * 1.15), 0.06, 0.022, 5); }
  const g = new THREE.BufferGeometry(); g.setAttribute('position', new THREE.Float32BufferAttribute(P, 3)); g.setAttribute('normal', new THREE.Float32BufferAttribute(N, 3)); g.setAttribute('uv', new THREE.Float32BufferAttribute(T, 2)); g.setIndex(I); return g;
}
export let geoFarRound = null, geoFarCone = null, matFar = null, matFarTrunk = null, depthFar = null, depthCar = null, crownLow = null;
if (on) {
  geoFarRound = new THREE.IcosahedronGeometry(1, 2); { const p = geoFarRound.attributes.position; for (let i = 0; i < p.count; i++) { const x = p.getX(i), y = p.getY(i), z = p.getZ(i), k = 0.93 + 0.13 * Math.sin(x * 4.1 + y * 2.3) * Math.sin(z * 4.7 + 1.0) + 0.08 * Math.sin(y * 6.0 + z * 3.0); p.setXYZ(i, x * k, y * k, z * k); } }
  { const lump = (g) => { const p = g.attributes.position; for (let i = 0; i < p.count; i++) { const x = p.getX(i), y = p.getY(i), z = p.getZ(i), k = 0.95 + 0.13 * Math.sin(x * 4.1 + y * 2.3) * Math.sin(z * 4.7 + 1.0); p.setXYZ(i, x * k, y * k, z * k); } return g; }; crownLow = { round: [geoFarRound, lump(new THREE.IcosahedronGeometry(1, 1)), new THREE.IcosahedronGeometry(1, 0)], cone: [null, new THREE.ConeGeometry(0.95, 2.4, 6).translate(0, 0.3, 0), new THREE.ConeGeometry(0.95, 2.4, 4).translate(0, 0.3, 0)] }; }
  geoFarCone = crownLow.cone[0] = new THREE.ConeGeometry(0.95, 2.4, 9, 4).translate(0, 0.3, 0);
  const fold = foldGL(NEAR), vh = '\nuniform vec3 uCam;';
  matFar = patch(new THREE.MeshStandardMaterial({ roughness: 0.95 }), `
    { vec3 P = vGW; float a = gfb(P.xz * 1.3 + P.y * 1.1), b = gfb(P.xy * 2.6 + P.z * 1.7); diffuseColor.rgb *= vec3(0.62, 0.66, 0.42) * (0.35 + 1.25 * a) * (0.72 + 0.56 * b); vec3 V = normalize(uCam - P), Nn = normalize(cross(dFdx(P), dFdy(P)));
      if (abs(dot(V, Nn)) < 0.55 * b + 0.05 && length(uCam - P) < 500.0) discard; gN = vec3(a - 0.5, b - 0.45, gn(P.zy * 2.0) - 0.5) * 1.3; gR = 0.95; }`, { vHead: vh, vert: fold, key: 'far' });
  matFarTrunk = patch(new THREE.MeshStandardMaterial({ color: 0x5a4a3a, roughness: 0.95 }), '', { vHead: vh, vert: fold, key: 'fart' });
  depthFar = patch(new THREE.MeshDepthMaterial({ depthPacking: THREE.RGBADepthPacking }), '', { vHead: vh, vert: fold, key: 'fard' });
  depthCar = patch(new THREE.MeshDepthMaterial({ depthPacking: THREE.RGBADepthPacking }), '', { vHead: vh, vert: foldGL(CAR_NEAR), key: 'carfd' }); // 접은 나무는 그림자도 접는다
}
function initTrees(scene) {
  const wind = '{ float wt = uTime * 1.3 + instanceMatrix[3].x * 0.3 + instanceMatrix[3].z * 0.2; transformed.x += sin(wt + position.y * 2.0) * 0.018; transformed.z += cos(wt * 0.8 + position.x * 3.0) * 0.014; }';
  const leaf = patch(new THREE.MeshStandardMaterial({ map: tex.leaf, alphaTest: 0.42, side: THREE.DoubleSide, roughness: 0.62, alphaToCoverage: true }), `
    { diffuseColor.rgb *= vec3(0.92, 0.95, 0.80); float th = pow(max(dot(normalize(-vViewPosition), uSunV), 0.0), 2.0); totalEmissiveRadiance += diffuseColor.rgb * vec3(1.1, 1.25, 0.45) * uSunC * (0.10 + 0.55 * th); gR = 0.62; gSp = 0.03; }`,
  { vHead: '\nuniform float uTime;', vert: wind, nor: '\nnormal = normalize(vNormal);', key: 'leaf' });
  const bark = patch(new THREE.MeshStandardMaterial({ color: 0x8a7a68, roughness: 0.95 }), '{ vec3 b = texture2D(t_bark, vec2(vGW.x + vGW.z, vGW.y * 0.6) * 0.9).xyz; diffuseColor.rgb *= 0.25 + b.z * 1.3; gN = vec3(b.x - 0.5, 0.0, b.y - 0.5); }', { key: 'bark' });
  const im = (g, m) => { const o = new THREE.InstancedMesh(g, m, NMAX); o.count = 0; o.frustumCulled = false; o.castShadow = o.receiveShadow = true; scene.add(o); return o; };
  TR = { round: im(cardCrown(false, 150, 11), leaf), cone: im(cardCrown(true, 120, 5), leaf), trunk: im(trunkGeo(), bark), x: 1e9, z: 1e9, lists: new Map(), cars: new Map(), car: null, dirty: true };
}
export function initParked(geo, mat) { if (!TR) return; const o = TR.car = new THREE.InstancedMesh(geo, mat, CMAX); o.count = 0; o.frustumCulled = false; o.castShadow = o.receiveShadow = true; o.setColorAt(0, new THREE.Color(1, 1, 1)); SC.add(o); }
export function setParked(key, list) { if (!TR) return; if (list) TR.cars.set(key, list); else TR.cars.delete(key); TR.dirty = true; } // list: [x, 높이, z, 방향, 색]
export function setTrees(key, list) { if (!TR) return; if (list) TR.lists.set(key, list); else TR.lists.delete(key); TR.dirty = true; } // list: [x, y(높이), z, 줄기 높이, 수관 반지름, 원뿔?, 색 r,g,b, 수관 세로 비율(없으면 1)] 월드 좌표
const _m = new THREE.Matrix4(), _q = new THREE.Quaternion(), _p = new THREE.Vector3(), _s = new THREE.Vector3(), _c = new THREE.Color(), _g = new THREE.Color(0.85, 0.85, 0.85), UP = new THREE.Vector3(0, 1, 0);
function updateTrees() {
  const cx = CAM.position.x, cz = CAM.position.z; if (!TR.dirty && Math.hypot(cx - TR.x, cz - TR.z) < 1.5) return; TR.x = cx; TR.z = cz; TR.dirty = false;
  let a = 0, b = 0, t = 0;
  for (const L of TR.lists.values()) { if (cx < L.x0 - NEAR || cx > L.x1 + NEAR || cz < L.z0 - NEAR || cz > L.z1 + NEAR) continue;
    for (const e of L) { if (t >= NMAX) break; const d = Math.hypot(e[0] - cx, e[2] - cz); if (d >= NEAR) continue; const h = Math.abs(Math.sin(e[0] * 12.9 + e[2] * 78.2)) * 43758.5 % 1, cr = e[4], sv = cr * (e[9] || 1);
      _q.setFromAxisAngle(UP, h * 6.283); _m.compose(_p.set(e[0], e[1] - 0.1, e[2]), _q, _s.set(cr * 0.62, e[3] + 0.35, cr * 0.62)); TR.trunk.setMatrixAt(t++, _m); _c.setRGB(e[6], e[7], e[8]).multiplyScalar(2.2).lerp(_g, 0.55);
      if (e[5]) { _m.compose(_p.set(e[0], e[1] + e[3] + sv * 0.7, e[2]), _q, _s.set(cr * 0.95, sv * 1.25, cr * 0.95)); _c.multiplyScalar(0.62); TR.cone.setMatrixAt(b, _m); TR.cone.setColorAt(b++, _c); }
      else { _m.compose(_p.set(e[0], e[1] + e[3] + sv * 0.72, e[2]), _q, _s.set(cr * 1.05, sv * (0.95 + h * 0.3), cr * 1.05)); TR.round.setMatrixAt(a, _m); TR.round.setColorAt(a++, _c); } } }
  if (TR.car) { let n = 0; for (const L of TR.cars.values()) { if (cx < L.x0 - CAR_NEAR || cx > L.x1 + CAR_NEAR || cz < L.z0 - CAR_NEAR || cz > L.z1 + CAR_NEAR) continue;
    for (const e of L) if (n < CMAX && Math.hypot(e[0] - cx, e[2] - cz) < CAR_NEAR) { _m.compose(_p.set(e[0], e[1], e[2]), _q.setFromAxisAngle(UP, e[3]), _s.set(1, 1, 1)); TR.car.setMatrixAt(n, _m); TR.car.setColorAt(n++, e[4]); } }
    TR.car.count = n; TR.car.instanceMatrix.needsUpdate = TR.car.instanceColor.needsUpdate = true; }
  for (const [o, n] of [[TR.round, a], [TR.cone, b], [TR.trunk, t]]) { o.count = n; o.instanceMatrix.needsUpdate = true; if (o.instanceColor) o.instanceColor.needsUpdate = true; }
}

// ------------------------------------------------------------------ 차·버스·보행자 모형(특정 차종이 아닌 일반형). 속성 part: 0 도장 1 유리 2 타이어 3 휠 4 검은 플라스틱 5 후미등 6 전조등 7 번호판
class Bld {
  constructor() { this.p = []; this.n = []; this.k = []; this.i = []; }
  grid(rows, part) { // rows[j][i] = [x,y,z] 격자 면(부드러운 법선)
    const o = this.p.length / 3, R_ = rows.length, C_ = rows[0].length, g = new THREE.BufferGeometry(), P = rows.flat(2), I = [];
    for (let j = 0; j < R_ - 1; j++) for (let i = 0; i < C_ - 1; i++) { const a = j * C_ + i, b = a + 1, c = a + C_, d = c + 1; I.push(a, b, c, b, d, c); }
    g.setAttribute('position', new THREE.Float32BufferAttribute(P, 3)); g.setIndex(I); g.computeVertexNormals(); this.p.push(...P); this.n.push(...g.attributes.normal.array); for (let v = 0; v < P.length / 3; v++) this.k.push(part); for (const v of I) this.i.push(o + v);
  }
  geo(g, part) { const o = this.p.length / 3; this.p.push(...g.attributes.position.array); this.n.push(...g.attributes.normal.array); for (let v = 0; v < g.attributes.position.count; v++) this.k.push(part); for (const v of g.index.array) this.i.push(o + v); }
  quad(a, b, c, d, part) { this.grid([[a, b], [d, c]], part); }
  box(w, h, d, x, y, z, part) { this.geo(new THREE.BoxGeometry(w, h, d).translate(x, y, z), part); }
  wheel(x, z, r, sg) { const c = (rr, w, part, seg, zz) => this.geo(new THREE.CylinderGeometry(rr, rr, w, seg).rotateX(Math.PI / 2).translate(x, r, zz), part); c(r * 1.17, 0.02, 4, 22, z + sg * 0.012); c(r, 0.24, 2, 22, z - sg * 0.09); c(r * 0.68, 0.03, 3, 18, z + sg * 0.032); for (let k = 0; k < 5; k++) { const a = k * 1.2566; this.geo(new THREE.BoxGeometry(r * 0.36, r * 0.15, 0.02).rotateZ(a).translate(x + Math.cos(a) * r * 0.36, r + Math.sin(a) * r * 0.36, z + sg * 0.050), 4); } }
  out() { const g = new THREE.BufferGeometry(); g.setAttribute('position', new THREE.Float32BufferAttribute(this.p, 3)); g.setAttribute('normal', new THREE.Float32BufferAttribute(this.n, 3)); g.setAttribute('part', new THREE.Float32BufferAttribute(this.k, 1)); g.setAttribute('color', new THREE.Float32BufferAttribute(new Float32Array(this.p.length).fill(1), 3)); g.setIndex(this.i); return g; }
}
const spl = (T, x) => { let i = 0; while (i < T.length - 2 && x > T[i + 1][0]) i++; const [a, ...A] = T[i], [b, ...B] = T[i + 1], f = Math.min(1, Math.max(0, (x - a) / (b - a))), s = f * f * (3 - 2 * f); return A.map((v, k) => v + (B[k] - v) * (0.4 * f + 0.6 * s)); };
function carBld(suv, low) { // low: 60m 밖 차(약 1/12 삼각형)
  const B = new Bld(), dy = suv ? 0.10 : 0, W = suv ? 0.93 : 0.91;
  // 차체 아래: [x, 반폭, 바닥, 윗면]
  const T = suv ? [[-2.28, 0.70, 0.52, 0.86], [-2.20, 0.84, 0.34, 1.02], [-1.9, 0.92, 0.27, 1.06], [-0.6, W, 0.25, 1.05], [0.9, W, 0.25, 1.07], [1.7, 0.90, 0.27, 1.00], [2.12, 0.84, 0.32, 0.88], [2.28, 0.68, 0.48, 0.72]]
    : [[-2.30, 0.68, 0.50, 0.80], [-2.22, 0.82, 0.34, 0.93], [-1.8, 0.89, 0.25, 0.98], [-0.6, W, 0.22, 0.94], [0.9, W, 0.22, 0.95], [1.6, 0.88, 0.24, 0.87], [2.12, 0.82, 0.30, 0.74], [2.30, 0.66, 0.44, 0.60]];
  const NR = low ? 9 : 34, rows = []; for (let i = 0; i <= NR; i++) { const x = T[0][0] + (T[T.length - 1][0] - T[0][0]) * i / NR, [w, b, t] = spl(T, x), h = t - b, full = [[0, b], [w * 0.84, b], [w * 0.955, b + h * 0.10], [w * 0.985, b + h * 0.34], [w, b + h * 0.58], [w * 0.985, b + h * 0.76], [w * 0.945, b + h * 0.90], [w * 0.84, t - 0.012], [w * 0.55, t + 0.022], [0, t + 0.032]], half = low ? [0, 2, 4, 7, 9].map((k) => full[k]) : full;
    rows.push([...half.slice().reverse().map(([z, y]) => [x, y, z]), ...half.slice(1).map(([z, y]) => [x, y, -z])]); }
  B.grid(rows, 0);
  for (const e of [0, NR]) { const r = rows[e], c = [r[0][0] + (e ? 0.02 : -0.02), 0.62 + dy, 0]; for (let i = 0; i < r.length - 1; i++) { const a = r[i], b = r[i + 1]; if (e) B.quad(c, b, a, c, 0); else B.quad(c, a, b, c, 0); } }
  // 온실(유리): 뒷유리 아래 → 지붕 뒤 → 지붕 앞 → 앞유리 아래
  const x = suv ? [-2.08, -1.72, 0.20, 1.02] : [-1.82, -1.02, 0.16, 1.08], yb = (suv ? 1.03 : 0.93), yt = suv ? [1.64, 1.68] : [1.40, 1.44], zb = W * 0.86, zt = W * 0.66;
  const RN = low ? 1 : 8, CN = low ? 1 : 4, rf = []; for (let i = 0; i <= RN; i++) { const f = i / RN, X = x[1] + (x[2] - x[1]) * f, Y = yt[0] + (yt[1] - yt[0]) * f + 0.035 * Math.sin(f * Math.PI); rf.push((low ? [-1, 0, 1] : [-1, -0.86, -0.5, 0, 0.5, 0.86, 1]).reverse().map((k) => [X, Y - (Math.abs(k) > 0.99 ? 0.045 : Math.abs(k) > 0.8 ? 0.008 : 0) + 0.02 * (1 - k * k), k * zt])); } B.grid(rf, 0);
  const curve = (xa, ya, za, xb, yb_, zb_, part) => { const G = []; for (let j = 0; j <= CN; j++) { const f = j / CN, X = xa + (xb - xa) * f, Y = ya + (yb_ - ya) * f + 0.04 * Math.sin(f * Math.PI), Z = za + (zb_ - za) * f; G.push((low ? [1, -1] : [1, 0.5, 0, -0.5, -1]).map((k) => [X + (1 - k * k) * 0.07 * Math.sign(xa - xb) * -1 * (xa > 0 ? -1 : -1) * 0.0, Y, k * Z])); } B.grid(G, part); };
  curve(x[0], yb, zb * 0.93, x[1], yt[0] - 0.01, zt * 0.97, 1); curve(x[2], yt[1] - 0.01, zt * 0.97, x[3], yb - 0.01, zb * 0.95, 1);
  for (const s of [1, -1]) { const a = [x[0], yb, s * zb * 0.93], b = [x[3], yb, s * zb * 0.95], c = [x[2], yt[1] - 0.045, s * zt], d = [x[1], yt[0] - 0.045, s * zt], m = [(a[0] + b[0]) / 2, yb, s * zb];
    if (s > 0) { B.quad(a, m, [m[0], (c[1] + d[1]) / 2, s * zt], d, 1); B.quad(m, b, c, [m[0], (c[1] + d[1]) / 2, s * zt], 1); } else { B.quad(m, a, d, [m[0], (c[1] + d[1]) / 2, s * zt], 1); B.quad(b, m, [m[0], (c[1] + d[1]) / 2, s * zt], c, 1); }
    if (low) { for (const wx of [-1.38, 1.40]) { const rr = suv ? 0.36 : 0.33; B.geo(new THREE.CylinderGeometry(rr, rr, 0.26, 8).rotateX(Math.PI / 2).translate(wx, rr, s * (W - 0.1)), 2); B.geo(new THREE.CircleGeometry(rr * 0.66, 6).rotateY(s > 0 ? 0 : Math.PI).translate(wx, rr, s * (W + 0.034)), 3); }
      B.box(0.16, 0.12, 0.40, 2.16, 0.66 + dy * 1.6, s * 0.60, 6); B.box(0.10, 0.13, 0.42, -2.235, 0.77 + dy * 1.5, s * 0.58, 5); continue; }
    const pil = (p, r, w, part) => { const o = s * 0.012, q1 = [p[0] - w, p[1], p[2] + o], q2 = [p[0] + w, p[1], p[2] + o], q3 = [r[0] + w, r[1], r[2] + o], q4 = [r[0] - w, r[1], r[2] + o]; if (s > 0) B.quad(q1, q2, q3, q4, part); else B.quad(q2, q1, q4, q3, part); };
    pil(b, c, 0.045, 0); pil([m[0] - 0.05, yb, s * zb], [m[0] - 0.05, (c[1] + d[1]) / 2, s * zt], 0.045, 4); pil(a, d, suv ? 0.07 : 0.11, 0); pil(suv ? [-1.15, yb, s * zb] : [m[0] - 0.05, yb, s * zb], suv ? [-1.1, yt[0] - 0.045, s * zt] : [m[0] - 0.05, (c[1] + d[1]) / 2, s * zt], 0.045, 4); // 두 차형의 꼭짓점 수를 맞춘다
    for (const wx of [-1.38, 1.40]) B.wheel(wx, s * (W - 0.035), suv ? 0.36 : 0.33, s);
    B.box(0.17, 0.11, 0.20, 0.92, yb + 0.06, s * (W + 0.06), 0); // 사이드미러
    B.box(1.55 + 0.7, 0.05, 0.012, 0, 0.27 + dy, s * (W - 0.004), 4); for (const dx of [-0.75, 0.28]) B.box(0.16, 0.025, 0.012, dx, 0.78 + dy * 1.4, s * (W - 0.004), 3);
    for (const dx of [-1.02, 0.02, 0.98]) B.box(0.010, 0.50, 0.008, dx, 0.60 + dy, s * (W - 0.001), 4); // 문 틈
    B.box(0.16, 0.12, 0.40, 2.16, 0.66 + dy * 1.6, s * 0.60, 6); B.box(0.10, 0.13, 0.42, -2.235, 0.77 + dy * 1.5, s * 0.58, 5); }
  if (low) return B;
  B.box(0.06, 0.17, 0.86, 2.27, 0.60 + dy, 0, 4); B.box(0.08, 0.10, 1.30, 2.22, 0.36 + dy, 0, 4); B.box(0.06, 0.12, 0.44, 2.305, 0.45 + dy, 0, 7); B.box(0.05, 0.12, 0.44, -2.315, 0.62 + dy, 0, 7); B.box(0.08, 0.13, 1.35, -2.235, 0.38 + dy, 0, 4);
  return B;
}
export function carGeo(low) { // 승용차 + 같은 구조의 SUV 를 alt 속성으로(어느 쪽인지는 도장 색으로 갈림)
  const a = carBld(false, low).out(), s = carBld(true, low).out(), n = a.attributes.position.count, ns = s.attributes.position.count; if (n !== ns) { const pad = Math.max(n, ns); console.warn('car verts', n, ns, pad); return a; }
  a.setAttribute('altP', s.attributes.position); a.setAttribute('altN', s.attributes.normal); return a;
}
export function busGeo() {
  const B = new Bld(), L = 5.5, W = 1.24, H = 3.05, ring = (x, k) => { const w = W * k, t = 0.36 + (H - 0.36) * (0.5 + k * 0.5), r = 0.20, o = []; const pt = [[0, t], [w - r * 1.6, t], [w - r * 0.5, t - r * 0.16], [w - r * 0.08, t - r * 0.7], [w, t - r * 1.7], [w, 0.55], [w * 0.98, 0.36], [0, 0.34]]; for (const [z, y] of pt) o.push([x, y, z]); for (const [z, y] of pt.slice(0, -1).reverse()) o.push([x, y, -z]); return o; };
  B.grid([ring(-L, 0.95), ring(-L + 0.10, 0.992), ring(-L + 0.3, 1), ring(0, 1), ring(L - 0.3, 1), ring(L - 0.10, 0.992), ring(L, 0.95)], 0);
  for (const e of [-1, 1]) { const r = ring(e * L, 0.95), c = [e * (L + 0.03), 1.6, 0]; for (let i = 0; i < r.length - 1; i++) if (e > 0) B.quad(c, r[i + 1], r[i], c, 0); else B.quad(c, r[i], r[i + 1], c, 0); }
  for (const s of [1, -1]) { B.box(L * 2 - 0.9, 1.02, 0.012, 0, 2.02, s * (W + 0.002), 1); for (let k = -4; k <= 4; k++) B.box(0.055, 1.02, 0.016, k * 1.12, 2.02, s * (W + 0.003), 4); B.box(L * 2 - 0.5, 0.10, 0.014, 0, 0.48, s * (W + 0.002), 4); for (const wx of [-2.9, 3.35]) B.wheel(wx, s * (W - 0.02), 0.48, s);
    B.box(0.10, 0.16, 0.40, L + 0.02, 0.80, s * 0.86, 6); B.box(0.06, 0.34, 0.16, -L - 0.03, 1.02, s * 0.98, 5); B.box(0.10, 0.46, 0.16, L + 0.12, 2.25, s * (W + 0.14), 4); }
  for (const dx of [3.95 + 0.42, -0.35]) { B.box(1.18, 2.02, 0.016, dx, 1.50, -(W + 0.006), 1); for (const k of [-0.59, 0, 0.59]) B.box(0.05, 2.02, 0.024, dx + k, 1.50, -(W + 0.008), 4); }
  B.box(0.03, 1.28, 2.10, L + 0.018, 1.72, 0, 1); B.box(0.05, 0.30, 1.80, L + 0.022, 2.62, 0, 4); B.box(0.055, 0.20, 1.45, L + 0.024, 2.62, 0, 8); B.box(0.03, 0.85, 1.80, -L - 0.022, 2.12, 0, 1); B.box(2.6, 0.22, 1.7, -1.4, H + 0.09, 0, 3); B.box(0.05, 0.14, 0.5, L + 0.03, 0.52, 0, 7);
  return B.out();
}
export function vehicle(mat, fold) { // fold: 이 거리 안에서는 접는다(가까운 차는 자세한 모형이 따로 그림)
  if (!on) return mat; mat.roughness = 0.34; mat.side = THREE.DoubleSide;
  return patch(mat, `
  { int k = int(vPart + 0.5); vec3 c = diffuseColor.rgb; gR = 0.26; gSp = 0.075;
    if (k == 0) { c = c * 0.86 + 0.006; c *= 0.93 + 0.07 * gn(vGW.xz * 3.0 + vGW.y * 5.0); }
    else if (k == 1) { c = vec3(0.012, 0.015, 0.018); gR = 0.04; gSp = 0.11; } else if (k == 2) { c = vec3(0.022); gR = 0.92; gSp = 0.03; } else if (k == 3) { c = vec3(0.42, 0.43, 0.45); gR = 0.32; gSp = 0.45; }
    else if (k == 4) { c = vec3(0.020, 0.021, 0.023); gR = 0.55; gSp = 0.04; } else if (k == 5) { c = vec3(0.34, 0.012, 0.010); gR = 0.15; } else if (k == 6) { c = vec3(0.72, 0.74, 0.76); gR = 0.08; gSp = 0.2; }
    else if (k == 7) { c = vec3(0.72); gR = 0.5; } else if (k == 8) { c = vec3(0.02); totalEmissiveRadiance += vec3(1.3, 0.55, 0.08) * step(0.35, gh(floor(vGW.zy * vec2(16.0, 14.0)))); }
    diffuseColor.rgb = c; }`, { vHead: '\nattribute float part; attribute vec3 altP, altN; varying float vPart;' + (fold ? 'uniform vec3 uCam;' : ''), fHead: 'varying float vPart;', key: fold ? 'vehf' : 'veh',
    vNor: '\n#ifdef USE_INSTANCING_COLOR\n if (dot(altN, altN) > 0.5 && fract(dot(instanceColor, vec3(3.71, 5.13, 9.27))) > 0.55) objectNormal = altN;\n#endif\n',
    vert: 'vPart = part;\n#ifdef USE_INSTANCING_COLOR\n if (dot(altN, altN) > 0.5 && fract(dot(instanceColor, vec3(3.71, 5.13, 9.27))) > 0.55) transformed = altP;\n#endif\n' + (fold ? foldGL(fold) : '') });
}
export function pedGeo() { // 옷 = 도장색(part 0), 바지 1, 피부 2, 머리카락 3, 신발 4. swing: 팔다리 흔들기
  const B = new Bld(), sw = [], cap = (r, h, x, y, z, part, s, sx = 1, sz = 1) => { const n = B.k.length; B.geo(new THREE.CapsuleGeometry(r, h, 4, 10).scale(sx, 1, sz).translate(x, y, z), part); for (let i = n; i < B.k.length; i++) sw.push(s); };
  cap(0.155, 0.36, 0, 1.20, 0, 0, 0, 0.78, 1.18); cap(0.135, 0.10, 0, 0.94, 0, 1, 0, 0.85, 1.15); cap(0.05, 0.08, 0.01, 1.49, 0, 2, 0); cap(0.092, 0.06, 0.02, 1.615, 0, 2, 0, 1.05, 0.9); cap(0.101, 0.05, -0.012, 1.652, 0, 3, 0, 1.06, 0.95);
  for (const s of [1, -1]) { cap(0.072, 0.68, 0, 0.49, s * 0.092, 1, s); cap(0.045, 0.13, 0.05, 0.05, s * 0.092, 4, s, 2.0, 1.0); cap(0.048, 0.46, 0, 1.17, s * 0.235, 0, -s * 0.8); cap(0.040, 0.05, 0.0, 0.88, s * 0.24, 2, -s * 0.8); }
  const g = B.out(); g.setAttribute('swing', new THREE.Float32BufferAttribute(sw, 1)); return g;
}
export function person(mat) { return patch(mat, `
  { int k = int(vPart + 0.5); vec3 c = diffuseColor.rgb * 0.8; float h = vRnd; if (k == 1) c = h < 0.4 ? vec3(0.03, 0.035, 0.05) : h < 0.7 ? vec3(0.05, 0.08, 0.15) : vec3(0.30, 0.26, 0.20); else if (k == 2) c = vec3(0.60, 0.38, 0.27); else if (k == 3) c = vec3(0.018, 0.014, 0.012); else if (k == 4) c = h < 0.5 ? vec3(0.6) : vec3(0.03); diffuseColor.rgb = c; gR = 0.85; }`,
  { vHead: '\nattribute float part, swing; varying float vPart, vRnd; uniform float uTime;', fHead: 'varying float vPart, vRnd;', key: 'ped',
    vert: `vPart = part; vRnd = fract(float(gl_InstanceID) * 0.618); { float pv = abs(swing) > 0.9 ? 0.90 : 1.42, a = sin(uTime * 6.2 + float(gl_InstanceID) * 1.7) * 0.45 * swing; if (abs(swing) > 0.01) { float dy = position.y - pv; transformed.x = position.x * cos(a) - dy * sin(a); transformed.y = pv + position.x * sin(a) + dy * cos(a); } }` }); }
