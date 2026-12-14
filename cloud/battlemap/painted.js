// Painted battle map: a 2.5D three.js scene drawn under the map's SVG layer (tokens, reach, ruler stay in the SVG).
// The ground lies exactly where the flat map's squares are; things with height (walls, roofs, trees) lean up the
// screen a little (an oblique camera), so their fronts show. Ground textures are shaders: nothing is a picture.
// Any failure calls onFail and the page goes back to the classic map.

const CELL = 100;
const NAMES = ['grass', 'floor', 'wood', 'stone', 'street', 'sand', 'mud', 'water', 'roof', 'bush', 'rubble', 'deep', 'wall', 'tree', 'void', 'door', 'opendoor'];
const LEAN = 0.45;                       // how far height leans up the screen (screen units per unit of height)
const WALL_H = 70, ROOF_H = 55, TREE_H = 85;
const MOODS = {
  //        sun colour, sun strength, sun direction (from), sky, ground, sky strength, exposure, torch strength
  //        zen/hor: the sky reflected in water (overhead, low); shade: how dark shadows get
  day:   { sun: 0xfff1dc, si: 2.6, dir: [-0.55, 0.45, 1.0], sky: 0xcfe3ff, gnd: 0x5b4a33, hi: 1.05, exp: 1.0, torch: 0.25, zen: [0.22, 0.36, 0.62], hor: [0.75, 0.85, 0.95], shade: 0.78 },
  dusk:  { sun: 0xffc08a, si: 2.0, dir: [-0.9, 0.3, 0.6], sky: 0xb0a4cc, gnd: 0x4a3a30, hi: 1.0, exp: 1.18, torch: 0.8, zen: [0.20, 0.17, 0.34], hor: [0.85, 0.55, 0.40], shade: 0.75 },
  night: { sun: 0xa8b8ff, si: 0.55, dir: [-0.4, 0.5, 1.0], sky: 0x3a4260, gnd: 0x151418, hi: 0.4, exp: 1.2, torch: 1.4, zen: [0.015, 0.02, 0.05], hor: [0.05, 0.06, 0.11], shade: 0.6 },
  snow:  { sun: 0xf2f6ff, si: 2.0, dir: [-0.5, 0.5, 1.0], sky: 0xe6efff, gnd: 0x8a8f99, hi: 1.1, exp: 0.92, torch: 0.25, zen: [0.40, 0.48, 0.62], hor: [0.80, 0.84, 0.90], shade: 0.7 },
  fog:   { sun: 0xdfe4ea, si: 0.9, dir: [-0.4, 0.5, 1.0], sky: 0xbfc6cc, gnd: 0x55585c, hi: 0.95, exp: 1.0, torch: 0.6, zen: [0.45, 0.48, 0.50], hor: [0.60, 0.62, 0.64], shade: 0.6 },
};

const NOISE = `
float dnH(vec2 p) { p = fract(p * vec2(123.34, 456.21)); p += dot(p, p + 45.32); return fract(p.x * p.y); }
float dnN(vec2 p) { vec2 i = floor(p), f = fract(p); f = f * f * (3.0 - 2.0 * f);
  return mix(mix(dnH(i), dnH(i + vec2(1.0, 0.0)), f.x), mix(dnH(i + vec2(0.0, 1.0)), dnH(i + vec2(1.0, 1.0)), f.x), f.y); }
float dnF(vec2 p) { float a = 0.5, s = 0.0; for (int i = 0; i < 4; i++) { s += a * dnN(p); p = p * 2.03 + 17.1; a *= 0.5; } return s; }
vec2 dnV(vec2 p) { vec2 i = floor(p), f = fract(p); float d1 = 8.0, d2 = 8.0;
  for (int y = -1; y <= 1; y++) for (int x = -1; x <= 1; x++) { vec2 g = vec2(float(x), float(y));
    vec2 o = vec2(dnH(i + g), dnH(i + g + 17.3)); vec2 r = g + o - f; float d = dot(r, r);
    if (d < d1) { d2 = d1; d1 = d; } else if (d < d2) { d2 = d; } }
  return vec2(sqrt(d1), sqrt(d2)); }
`;

const GROUND = `
uniform sampler2D uMap; uniform sampler2D uField; uniform vec2 uSize; uniform float uTime; uniform float uSnow;
varying vec2 vP;
vec2 gRip;
float dnT(vec2 c) {
  if (c.x < 0.0 || c.y < 0.0 || c.x >= uSize.x || c.y >= uSize.y) return 14.0;
  return floor(texture2D(uMap, (c + 0.5) / uSize).r * 255.0 / 10.0 + 0.5);
}
// the field (r water, g depth, b sand, a mud), blended smoothly between square centres so shores curve
vec4 dnS(vec2 p) {
  vec2 g = p / ${CELL}.0 - 0.5, i = floor(g), f = g - i; f = f * f * (3.0 - 2.0 * f);
  ivec2 m = ivec2(uSize) - 1, a = clamp(ivec2(i), ivec2(0), m), b = clamp(ivec2(i) + 1, ivec2(0), m);
  vec4 c00 = texelFetch(uField, a, 0), c10 = texelFetch(uField, ivec2(b.x, a.y), 0);
  vec4 c01 = texelFetch(uField, ivec2(a.x, b.y), 0), c11 = texelFetch(uField, b, 0);
  return mix(mix(c00, c10, f.x), mix(c01, c11, f.x), f.y);
}
bool dnNat(float i) { return i < 0.5 || abs(i - 5.0) < 0.5 || abs(i - 6.0) < 0.5 || abs(i - 7.0) < 0.5 || abs(i - 9.0) < 0.5 || abs(i - 11.0) < 0.5 || abs(i - 13.0) < 0.5; }
bool dnTall(float i) { return abs(i - 12.0) < 0.5 || abs(i - 8.0) < 0.5; }
vec3 dnTiles(vec2 p, float size, vec3 a, vec3 b, vec3 mortar) {
  vec2 q = p / size; q.x += 0.5 * mod(floor(q.y), 2.0);
  vec2 g = fract(q); float e = min(min(g.x, 1.0 - g.x), min(g.y, 1.0 - g.y));
  vec3 t = mix(a, b, dnH(floor(q))) * (0.88 + 0.18 * dnN(p * 0.2));
  t *= 0.92 + 0.1 * smoothstep(0.1, 0.4, e);                       // worn, slightly domed stones
  return mix(mortar, t, smoothstep(0.02, 0.07, e));
}
vec3 dnGrass(vec2 p) {
  vec3 c = mix(vec3(0.24, 0.42, 0.17), vec3(0.42, 0.58, 0.24), dnF(p * 0.012));
  c = mix(c, vec3(0.46, 0.50, 0.24), smoothstep(0.55, 0.8, dnF(p * 0.007 + 13.0)) * 0.5);   // drier patches
  c *= 0.86 + 0.28 * dnN(p * 0.35);
  c *= 0.93 + 0.14 * dnN(vec2(p.x * 0.9, p.y * 0.22));                                        // blades
  c = mix(c, vec3(0.19, 0.33, 0.13), smoothstep(0.62, 0.78, dnF(p * 0.03 + 5.0)) * 0.6);
  vec2 fv = dnV(p * 0.11); float fh = dnH(floor(p * 0.11) + 3.1);                             // a few flowers
  if (fh > 0.94) c = mix(c, fh > 0.97 ? vec3(0.95, 0.88, 0.45) : vec3(0.92, 0.92, 0.95), 1.0 - smoothstep(0.06, 0.11, fv.x));
  return c;
}
vec3 dnSand(vec2 p) {
  vec3 c = mix(vec3(0.70, 0.60, 0.42), vec3(0.84, 0.75, 0.54), dnF(p * 0.02)) * (0.9 + 0.14 * dnF(p * 0.07));
  c *= 0.95 + 0.07 * sin(p.y * 0.16 + p.x * 0.04 + dnF(p * 0.01) * 7.0);          // wind ripples
  c *= 0.9 + 0.12 * dnH(floor(p * 0.6));                                           // grain
  vec2 pv = dnV(p * 0.12); float ph = dnH(floor(p * 0.12) + 9.7);                  // scattered pebbles
  if (ph > 0.8) c = mix(c, vec3(0.45, 0.42, 0.38) * (0.8 + 0.4 * ph), (1.0 - smoothstep(0.12, 0.2, pv.x)) * 0.85);
  return c;
}
vec3 dnWater(vec2 p, float e, float dep, out float wet) {
  float t = uTime, n = dnF(p * 0.006 + vec2(t * 0.02, t * 0.013));
  float dp = clamp(dep + smoothstep(0.0, 0.45, e) * 0.3, 0.0, 1.0);
  vec3 bed = dnSand(p) * (0.75 + 0.35 * dnF(p * 0.05 + 7.0));                     // the bottom, seen in the shallows
  vec3 col = mix(bed * vec3(0.55, 0.85, 0.85), vec3(0.16, 0.48, 0.50), 0.5);
  col = mix(col, vec3(0.07, 0.30, 0.42), smoothstep(0.05, 0.5, dp));
  col = mix(col, vec3(0.02, 0.09, 0.20), smoothstep(0.45, 1.0, dp));
  col *= 0.95 + 0.1 * n;
  float sh = 1.0 - smoothstep(0.0, 0.4, dp);                                    // light dancing on the bottom, in the shallows
  if (sh > 0.0) {
    vec2 cv = dnV(p * 0.016 + vec2(t * 0.08, t * 0.05) + (vec2(dnN(p * 0.01 + t * 0.1), dnN(p * 0.01 + 5.0)) - 0.5) * 2.0);
    col += vec3(0.55, 0.75, 0.68) * (1.0 - smoothstep(0.0, 0.05, cv.y - cv.x)) * 0.09 * sh;
  }
  vec2 gr = vec2(0.0);                                                           // a few travelling ripples
  gr += 1.00 * cos(dot(p, vec2(0.8, 0.6)) * 0.045 + t * 1.3 + n * 6.0) * vec2(0.8, 0.6);
  gr += 0.60 * cos(dot(p, vec2(-0.5, 0.85)) * 0.07 + t * 1.7 + n * 5.0) * vec2(-0.5, 0.85);
  gr += 0.35 * cos(dot(p, vec2(0.95, -0.3)) * 0.11 - t * 2.3 + n * 4.0) * vec2(0.95, -0.3);
  gr += 0.20 * cos(dot(p, vec2(-0.2, -0.98)) * 0.17 + t * 2.9 + n * 3.0) * vec2(-0.2, -0.98);
  gRip = gr * 0.16;
  float fn = dnN(p * 0.07 + t * 0.3);                                            // foam: a broken line on the shore,
  float edge = 1.0 - smoothstep(0.0, 0.03 + 0.04 * fn, e);                         // and soft lines lapping in
  float lap = smoothstep(0.7, 1.0, sin(e * 75.0 - t * 1.8 + fn * 3.0)) * (1.0 - smoothstep(0.03, 0.17, e))
            * smoothstep(0.3, 0.7, dnN(p * 0.035 - t * 0.15));
  float foam = clamp(edge * 0.9 + lap * 0.55, 0.0, 1.0);
  col = mix(col, vec3(0.88, 0.93, 0.95), foam);
  wet = 1.0 - foam;
  if (uSnow > 0.0) {                                                             // a rim of ice in the cold
    float ice = (1.0 - smoothstep(0.06, 0.15, e + (fn - 0.5) * 0.06)) * uSnow;
    col = mix(col * vec3(0.85, 0.92, 1.0), vec3(0.78, 0.86, 0.93), ice);
    wet = max(wet * (1.0 - ice), ice * 0.6); gRip *= 1.0 - ice;
  }
  return col;
}
vec4 dnTerrain(vec2 p) {
  vec2 c0 = floor(p / ${CELL}.0);
  float id = dnT(c0);
  if (abs(id - 14.0) < 0.5) return vec4(0.05, 0.04, 0.03, 0.0);
  vec2 f = p - c0 * ${CELL}.0;
  vec3 col; float wet = 0.0; gRip = vec2(0.0);
  if (dnNat(id)) {                                     // natural ground: shapes follow the smooth field, not the squares
    vec2 q = p + (vec2(dnF(p * 0.013), dnF(p * 0.013 + 31.7)) - 0.5) * 44.0;
    vec4 s = dnS(q);
    float w = s.r + (dnN(p * 0.05) - 0.5) * 0.12;
    if (w > 0.5) col = dnWater(p, w - 0.5, s.g, wet);
    else {
      float k = (dnN(p * 0.04 + 3.0) - 0.5) * 0.2;       // grass gives way to sand and mud over a short, ragged edge
      float ks = smoothstep(0.44, 0.56, s.b + k + (dnN(p * 0.3) - 0.5) * 0.08);
      float km = smoothstep(0.44, 0.56, s.a + k + (dnN(p * 0.3 + 4.0) - 0.5) * 0.08);
      col = dnGrass(p);
      if (ks > 0.0) col = mix(col, dnSand(p), ks);
      if (km > 0.0) {
        vec3 m = vec3(0.37, 0.29, 0.18) * (0.85 + 0.25 * dnF(p * 0.03));
        float pud = smoothstep(0.58, 0.64, dnF(p * 0.015 + 9.0)) * step(0.99, km);
        vec3 pc = uSnow > 0.0 ? vec3(0.60, 0.66, 0.72) : vec3(0.22, 0.20, 0.16);
        col = mix(col, mix(m, pc, pud), km); wet = pud * 0.7;
      }
      float bank = smoothstep(0.3, 0.5, w);           // damp, darker ground right by the water
      col *= mix(1.0, 0.6, bank * 0.85); wet = max(wet, bank * 0.3);
    }
  }
  else if (abs(id - 1.0) < 0.5 || id > 14.5) col = dnTiles(p, 50.0, vec3(0.50, 0.42, 0.32), vec3(0.62, 0.51, 0.38), vec3(0.22, 0.18, 0.14));
  else if (abs(id - 2.0) < 0.5) {
    float row = floor(p.y / 20.0), off = dnH(vec2(row, 3.0)) * 200.0, seg = floor((p.x + off) / 160.0);
    vec3 pl = mix(vec3(0.46, 0.30, 0.17), vec3(0.62, 0.42, 0.25), dnH(vec2(row, seg)));
    pl *= 0.84 + 0.26 * dnN(vec2((p.x + off) * 0.03, p.y * 0.9));
    float seam = smoothstep(0.0, 1.6, mod(p.y, 20.0)) * smoothstep(0.0, 1.6, mod(p.x + off, 160.0));
    col = pl * mix(0.45, 1.0, seam);
    vec2 nl = vec2(mod(p.x + off, 160.0), mod(p.y, 20.0));                        // nail heads
    col *= 1.0 - 0.5 * (1.0 - smoothstep(1.2, 2.2, length(nl - vec2(8.0, 10.0))));
  }
  else if (abs(id - 3.0) < 0.5) col = dnTiles(p, 33.0, vec3(0.48, 0.48, 0.46), vec3(0.62, 0.61, 0.58), vec3(0.24, 0.23, 0.22));
  else if (abs(id - 4.0) < 0.5) {
    vec2 v = dnV(p * 0.05);
    vec3 cob = mix(vec3(0.40, 0.37, 0.33), vec3(0.58, 0.53, 0.47), dnN(p * 0.05)) * (0.85 + 0.3 * dnN(p * 0.4));
    cob *= 0.9 + 0.15 * smoothstep(0.0, 0.4, v.y - v.x);
    col = mix(vec3(0.20, 0.18, 0.16), cob, smoothstep(0.04, 0.14, v.y - v.x));
  }
  else if (abs(id - 10.0) < 0.5) col = mix(dnGrass(p) * 0.8, vec3(0.42, 0.39, 0.35) * (0.85 + 0.3 * dnF(p * 0.05)), 0.8);
  else col = vec3(0.16, 0.15, 0.14);
  if (!dnTall(id)) {                                  // a little darkness at the foot of walls and houses
    float dw = 100.0;
    if (dnTall(dnT(c0 + vec2(-1.0, 0.0)))) dw = min(dw, f.x);
    if (dnTall(dnT(c0 + vec2(1.0, 0.0)))) dw = min(dw, 100.0 - f.x);
    if (dnTall(dnT(c0 + vec2(0.0, -1.0)))) dw = min(dw, f.y);
    if (dnTall(dnT(c0 + vec2(0.0, 1.0)))) dw = min(dw, 100.0 - f.y);
    col *= mix(0.55, 1.0, smoothstep(0.0, 26.0, dw));
  }
  if (uSnow > 0.0 && wet < 0.5) {                     // open ground lies white; paths, planks and floors stay trodden
    float sn = smoothstep(0.25, 0.5, dnF(p * 0.01) + 0.2);
    if (dnNat(id)) col = mix(col * vec3(0.8, 0.85, 0.8), vec3(0.92, 0.94, 0.98), sn * uSnow * 0.9);
    else col = mix(col, vec3(0.88, 0.90, 0.94), smoothstep(0.55, 0.8, dnF(p * 0.02)) * uSnow * 0.6);
  }
  return vec4(pow(col, vec3(2.2)), wet);
}
`;

// for walls and roofs: which squares are tall, so a block's top can be outlined where it meets open ground
const BLOCKS = `
uniform sampler2D uMap; uniform vec2 uSize;
float dnB(vec2 c) {
  if (c.x < 0.0 || c.y < 0.0 || c.x >= uSize.x || c.y >= uSize.y) return 0.0;
  float i = floor(texture2D(uMap, (c + 0.5) / uSize).r * 255.0 / 10.0 + 0.5);
  return (abs(i - 12.0) < 0.5 || abs(i - 8.0) < 0.5) ? 1.0 : 0.0;
}
float dnRim(vec2 p) {                                   // distance from p to the edge of the building it sits on
  vec2 c = floor(p / ${CELL}.0), f = p - c * ${CELL}.0; float d = 100.0;
  if (dnB(c + vec2(-1.0, 0.0)) < 0.5) d = min(d, f.x);
  if (dnB(c + vec2(1.0, 0.0)) < 0.5) d = min(d, ${CELL}.0 - f.x);
  if (dnB(c + vec2(0.0, -1.0)) < 0.5) d = min(d, f.y);
  if (dnB(c + vec2(0.0, 1.0)) < 0.5) d = min(d, ${CELL}.0 - f.y);
  return d;
}
`;

export function makePainter(THREE, canvas, onFail) {
  let dead = false;
  const fail = (why) => { if (!dead) { dead = true; try { onFail(why); } catch (_) {} } };
  const renderer = new THREE.WebGLRenderer({ canvas, antialias: true, alpha: false, powerPreference: 'low-power' });
  renderer.setClearColor(0x0d0a07, 1);
  renderer.shadowMap.enabled = true;
  renderer.shadowMap.type = THREE.PCFSoftShadowMap;
  renderer.toneMapping = THREE.ACESFilmicToneMapping;
  canvas.addEventListener('webglcontextlost', (e) => { e.preventDefault(); fail('graphics context lost'); });

  const scene = new THREE.Scene();
  const cam = new THREE.OrthographicCamera(-1, 1, 1, -1, 1, 6000);
  const CAMZ = 3000;
  cam.position.set(0, 0, CAMZ); cam.up.set(0, 1, 0); cam.lookAt(0, 0, 0);
  const hemi = new THREE.HemisphereLight(0xffffff, 0x444444, 1);
  hemi.position.set(0, 0, 1);
  scene.add(hemi);
  const sun = new THREE.DirectionalLight(0xffffff, 2);
  sun.castShadow = true;
  sun.shadow.mapSize.set(2048, 2048);
  sun.shadow.bias = -0.0004; sun.shadow.normalBias = 1.5; sun.shadow.radius = 6;
  scene.add(sun); scene.add(sun.target);

  const time = { value: 0 }, snow = { value: 0 };
  const shared = (shader) => { shader.uniforms.uTime = time; shader.uniforms.uSnow = snow; };

  // ground: one plane, coloured per pixel by the terrain shader
  const mapTex = new THREE.DataTexture(new Uint8Array(4), 1, 1, THREE.RGBAFormat);
  const uSize = { value: new THREE.Vector2(1, 1) }, uMap = { value: mapTex };
  const uField = { value: new THREE.DataTexture(new Uint8Array(4), 1, 1, THREE.RGBAFormat) };
  const uZen = { value: new THREE.Vector3() }, uHor = { value: new THREE.Vector3() };
  const groundMat = new THREE.MeshStandardMaterial({ roughness: 0.92, metalness: 0 });
  groundMat.onBeforeCompile = (sh) => {
    shared(sh); sh.uniforms.uMap = uMap; sh.uniforms.uSize = uSize; sh.uniforms.uField = uField;
    sh.uniforms.uZen = uZen; sh.uniforms.uHor = uHor;
    sh.vertexShader = 'varying vec2 vP;\n' + sh.vertexShader.replace('#include <begin_vertex>',
      '#include <begin_vertex>\n  vec4 dnW = modelMatrix * vec4(transformed, 1.0); vP = vec2(dnW.x, -dnW.y);');
    sh.fragmentShader = sh.fragmentShader
      .replace('#include <common>', '#include <common>\nuniform vec3 uZen; uniform vec3 uHor;\n' + NOISE + GROUND)
      .replace('#include <map_fragment>', 'vec4 dnTg = dnTerrain(vP); diffuseColor.rgb = dnTg.rgb; float dnWetness = dnTg.a;')
      .replace('#include <roughnessmap_fragment>', 'float roughnessFactor = mix(roughness, 0.1, dnWetness);')
      .replace('#include <normal_fragment_maps>', '#include <normal_fragment_maps>\n  normal = normalize(normal + dnWetness * vec3(gRip.x, -gRip.y, 0.0));')
      // wet ground mirrors the sky a little, more where the ripples tilt it
      .replace('#include <opaque_fragment>', `{ float dnTi = clamp((1.0 - normalize(normal).z) * 5.0, 0.0, 1.0);
        outgoingLight += dnWetness * mix(uZen, uHor, dnTi) * (0.14 + 0.3 * dnTi); }
      #include <opaque_fragment>`);
  };
  const ground = new THREE.Mesh(new THREE.PlaneGeometry(1, 1), groundMat);
  ground.receiveShadow = true;
  scene.add(ground);

  // walls and roofs: blocks whose faces get stone, brick or shingle patterns from their position
  function blockMat(kind) {
    const m = new THREE.MeshStandardMaterial({ roughness: 0.95, metalness: 0 });
    m.onBeforeCompile = (sh) => {
      shared(sh);
      sh.vertexShader = 'varying vec3 vW; varying vec3 vN;\n' + sh.vertexShader.replace('#include <begin_vertex>',
        '#include <begin_vertex>\n  mat4 dnM = modelMatrix;\n#ifdef USE_INSTANCING\n  dnM = modelMatrix * instanceMatrix;\n#endif\n' +
        '  vW = (dnM * vec4(transformed, 1.0)).xyz; vN = normalize((dnM * vec4(objectNormal, 0.0)).xyz);');
      const body = kind === 'roof' ? `
        vec2 q = vec2(vW.x / 30.0, (vN.z > 0.5 ? -vW.y : vW.z) / 18.0); q.x += 0.5 * mod(floor(q.y), 2.0);
        vec2 g = fract(q);
        vec3 c = mix(vec3(0.42, 0.18, 0.13), vec3(0.56, 0.25, 0.17), dnH(floor(q))) * mix(0.6, 1.0, g.y);
        c *= mix(0.55, 1.0, smoothstep(0.0, 0.08, min(g.x, 1.0 - g.x)));` : `
        vec2 uv = vN.z > 0.5 ? vec2(vW.x, -vW.y) : vec2(abs(vN.x) > 0.5 ? -vW.y : vW.x, vW.z);
        vec2 q = uv / (vN.z > 0.5 ? vec2(33.0, 33.0) : vec2(28.0, 14.0)); q.x += 0.5 * mod(floor(q.y), 2.0);
        vec2 g = fract(q); float e = min(min(g.x, 1.0 - g.x), min(g.y, 1.0 - g.y));
        vec3 c = mix(vec3(0.36, 0.33, 0.30), vec3(0.50, 0.47, 0.42), dnH(floor(q))) * (0.85 + 0.25 * dnN(uv * 0.15));
        c = mix(vec3(0.15, 0.14, 0.13), c, smoothstep(0.03, 0.09, e));`;
      sh.uniforms.uMap = uMap; sh.uniforms.uSize = uSize;
      sh.fragmentShader = 'varying vec3 vW; varying vec3 vN; uniform float uSnow;\n' + sh.fragmentShader
        .replace('#include <common>', '#include <common>\n' + NOISE + BLOCKS)
        .replace('#include <map_fragment>', '{' + body + `
          if (vN.z > 0.5) {
            float rim = dnRim(vec2(vW.x, -vW.y));
            c *= mix(0.45, 1.0, smoothstep(2.0, 9.0, rim)) * mix(1.12, 1.0, smoothstep(9.0, 16.0, rim));
            c = mix(c, vec3(0.93, 0.95, 0.99), uSnow * 0.8 * smoothstep(12.0, 22.0, rim + 10.0 * dnN(vW.xy * 0.05)));
          } else c *= mix(0.6, 1.0, smoothstep(0.0, 25.0, vW.z));
          diffuseColor.rgb = pow(c, vec3(2.2)); }`);
    };
    return m;
  }
  const wallMat = blockMat('wall'), roofMat = blockMat('roof');
  // doors: upright planks along the door's width (axis 'x' or 'y'), two iron bands, darker edges
  function doorMat(axis) {
    const m = new THREE.MeshStandardMaterial({ roughness: 0.8, metalness: 0 });
    m.onBeforeCompile = (sh) => {
      sh.vertexShader = 'varying vec3 vW; varying vec3 vN;\n' + sh.vertexShader.replace('#include <begin_vertex>',
        '#include <begin_vertex>\n  mat4 dnM = modelMatrix;\n#ifdef USE_INSTANCING\n  dnM = modelMatrix * instanceMatrix;\n#endif\n' +
        '  vW = (dnM * vec4(transformed, 1.0)).xyz; vN = normalize((dnM * vec4(objectNormal, 0.0)).xyz);');
      sh.fragmentShader = 'varying vec3 vW; varying vec3 vN;\n' + sh.fragmentShader
        .replace('#include <common>', '#include <common>\n' + NOISE)
        .replace('#include <map_fragment>', `{
          float a = vW.${axis}, k = floor(a / 13.0);
          vec3 c = mix(vec3(0.50, 0.30, 0.14), vec3(0.66, 0.42, 0.21), dnH(vec2(k, 2.0)));
          c *= 0.82 + 0.25 * dnN(vec2(a * 0.4, vW.z * 0.05) + k);                  // grain
          c *= mix(0.45, 1.0, smoothstep(0.0, 1.4, min(mod(a, 13.0), 13.0 - mod(a, 13.0))));
          float b = mod(a + 0.5, 100.0);
          if ((abs(vN.z) < 0.5 && (abs(vW.z - 14.0) < 3.0 || abs(vW.z - 44.0) < 3.0)) || (vN.z > 0.5 && (abs(b - 30.0) < 2.5 || abs(b - 70.0) < 2.5))) c = vec3(0.16, 0.15, 0.15);
          diffuseColor.rgb = pow(c, vec3(2.2)); }`);
    };
    return m;
  }
  const doorXMat = doorMat('x'), doorYMat = doorMat('y');
  const postMat = new THREE.MeshStandardMaterial({ color: 0x3a2c22, roughness: 0.9 });
  const leafMat = new THREE.MeshStandardMaterial({ roughness: 0.85, metalness: 0 });
  leafMat.onBeforeCompile = (sh) => {
    shared(sh);
    sh.vertexShader = 'varying vec3 vW; varying vec3 vU;\n' + sh.vertexShader.replace('#include <begin_vertex>',
      '#include <begin_vertex>\n  mat4 dnM = modelMatrix;\n#ifdef USE_INSTANCING\n  dnM = modelMatrix * instanceMatrix;\n#endif\n  vW = (dnM * vec4(transformed, 1.0)).xyz; vU = normalize((dnM * vec4(objectNormal, 0.0)).xyz);');
    sh.fragmentShader = 'varying vec3 vW; varying vec3 vU; uniform float uSnow;\n' + sh.fragmentShader
      .replace('#include <common>', '#include <common>\n' + NOISE)
      .replace('#include <color_fragment>', `#include <color_fragment>
  float dnL = dnF(vW.xy * 0.09);                                       // clumps of leaves, sunlit on top
  diffuseColor.rgb *= (0.62 + 0.6 * dnL) * mix(0.55, 1.2, smoothstep(-0.3, 0.9, vU.z));
  diffuseColor.rgb = mix(diffuseColor.rgb, vec3(0.85, 0.88, 0.93), uSnow * smoothstep(0.3, 0.7, vU.z) * smoothstep(0.35, 0.7, dnL) * 0.9);`);
  };
  const trunkMat = new THREE.MeshStandardMaterial({ color: 0x4a3322, roughness: 0.95 });
  const rockMat = new THREE.MeshStandardMaterial({ color: 0x77706a, roughness: 0.9, flatShading: true });
  const flameMat = new THREE.MeshBasicMaterial({ color: 0xffb347 });

  const leafGeo = (() => {                             // one lumpy canopy, reused (each tree turns and sizes it)
    const g = new THREE.IcosahedronGeometry(1, 3), a = g.attributes.position, v = new THREE.Vector3();
    for (let i = 0; i < a.count; i++) {
      v.fromBufferAttribute(a, i);
      const k = 1 + 0.16 * Math.sin(v.x * 5.1 + v.y * 3.7) * Math.cos(v.z * 4.3 + v.x * 2.1) + 0.08 * Math.sin(v.x * 11 + v.z * 9);
      a.setXYZ(i, v.x * k, v.y * k, v.z * k);
    }
    const nr = g.attributes.normal;                    // smooth: each point faces out from the middle
    for (let i = 0; i < a.count; i++) { v.fromBufferAttribute(a, i).normalize(); nr.setXYZ(i, v.x, v.y, v.z); }
    return g;
  })();
  const rockGeo = new THREE.DodecahedronGeometry(1, 0);
  const boxGeo = new THREE.BoxGeometry(CELL, CELL, 1);
  const trunkGeo = new THREE.CylinderGeometry(8, 11, 1, 7);
  trunkGeo.rotateX(Math.PI / 2);
  const flameGeo = new THREE.SphereGeometry(6, 8, 6);

  let things = [], W = 1, H = 1, animated = false, raf = 0, timer = 0, mood = MOODS.day;
  const torches = [], pool = [];
  for (let i = 0; i < 8; i++) {                       // a fixed set of lights, so shaders never rebuild mid-game
    const l = new THREE.PointLight(0xffa24a, 0, 520, 1.2);
    l.castShadow = false; scene.add(l); pool.push(l);
  }
  let flakes = null, fogPlane = null;

  function clearThings() {
    for (const o of things) { scene.remove(o); if (o.isInstancedMesh) o.dispose(); }
    things = [];
    if (flakes) { scene.remove(flakes); flakes.geometry.dispose(); flakes = null; }
    if (fogPlane) { scene.remove(fogPlane); fogPlane.geometry.dispose(); fogPlane = null; }
  }
  // per square: r water, g depth, b sand, a mud. Built squares take the average of the natural ground around
  // them, so water runs under a bridge and sand reaches right up to a road.
  function fieldTex(ids, cols, rows) {
    const wet = (id) => id === 7 || id === 11, nat = (id) => [0, 5, 6, 7, 9, 11, 13].includes(id);
    const at = (x, y) => (x < 0 || y < 0 || x >= cols || y >= rows) ? -1 : ids[y * cols + x];
    const f = new Float32Array(cols * rows * 4);
    for (let y = 0; y < rows; y++) for (let x = 0; x < cols; x++) {
      const id = at(x, y), o = (y * cols + x) * 4;
      if (wet(id)) {
        let d = 4;
        for (let j = -4; j <= 4; j++) for (let i = -4; i <= 4; i++) {
          const n = at(x + i, y + j); if (n >= 0 && !wet(n)) d = Math.min(d, Math.hypot(i, j));
        }
        f[o] = 1; f[o + 1] = Math.min(1, Math.max(0, (d - 1) / 3)); if (id === 11) f[o + 1] = Math.max(f[o + 1], 0.85);
      }
      f[o + 2] = id === 5 ? 1 : 0; f[o + 3] = id === 6 ? 1 : 0;
    }
    for (let y = 0; y < rows; y++) for (let x = 0; x < cols; x++) {
      const id = at(x, y), o = (y * cols + x) * 4;
      if (nat(id)) continue;
      const sum = [0, 0, 0, 0]; let n = 0;
      for (let j = -1; j <= 1; j++) for (let i = -1; i <= 1; i++) {
        const k = at(x + i, y + j); if (k < 0 || !nat(k)) continue;
        const q = ((y + j) * cols + x + i) * 4; for (let c = 0; c < 4; c++) sum[c] += f[q + c]; n++;
      }
      if (n) for (let c = 0; c < 4; c++) f[o + c] = sum[c] / n;
    }
    const data = new Uint8Array(f.length); for (let i = 0; i < f.length; i++) data[i] = Math.round(f[i] * 255);
    const t = new THREE.DataTexture(data, cols, rows, THREE.RGBAFormat); t.needsUpdate = true;
    return t;
  }
  function rnd(seed) { const x = Math.sin(seed * 12.9898) * 43758.5453; return x - Math.floor(x); }
  function inst(geo, mat, list, shadow) {
    if (!list.length) return;
    const m = new THREE.InstancedMesh(geo, mat, list.length);
    list.forEach((mx, i) => m.setMatrixAt(i, mx));
    m.castShadow = shadow; m.receiveShadow = true; scene.add(m); things.push(m);
    return m;
  }
  const mtx = (x, y, z, sx, sy, sz, rz) => new THREE.Matrix4().compose(
    new THREE.Vector3(x, y, z), new THREE.Quaternion().setFromAxisAngle(new THREE.Vector3(0, 0, 1), rz || 0), new THREE.Vector3(sx, sy, sz));

  function setMap(m) {
    clearThings();
    const cols = m.cols, rows = m.rows, data = new Uint8Array(cols * rows * 4);
    const ids = [];
    let water = false;
    for (let y = 0; y < rows; y++) {
      const row = m.grid[y] || '';
      for (let x = 0; x < cols; x++) {
        const ch = x < row.length ? row[x] : '.';
        let id = NAMES.indexOf(m.legend[ch] || 'grass'); if (id < 0) id = 0;
        ids.push(id); data[(y * cols + x) * 4] = id * 10; data[(y * cols + x) * 4 + 3] = 255;
        if (id === 7 || id === 11) water = true;
      }
    }
    const tex = new THREE.DataTexture(data, cols, rows, THREE.RGBAFormat);
    tex.magFilter = tex.minFilter = THREE.NearestFilter; tex.needsUpdate = true;
    if (uMap.value) uMap.value.dispose();
    uMap.value = tex; uSize.value.set(cols, rows);
    uField.value.dispose(); uField.value = fieldTex(ids, cols, rows);
    W = cols * CELL; H = rows * CELL;
    ground.scale.set(W, H, 1); ground.position.set(W / 2, -H / 2, 0);

    const walls = [], roofs = [], leaves = [], trunks = [], rocks = [], doorsX = [], doorsY = [], posts = [];
    const idAt = (x, y) => (x < 0 || y < 0 || x >= cols || y >= rows) ? 14 : ids[y * cols + x];
    const solid = (x, y) => [8, 12, 14].includes(idAt(x, y)), indoor = (x, y) => [1, 2, 3].includes(idAt(x, y));
    const DOOR_H = WALL_H * 0.92;
    ids.forEach((id, i) => {
      const x = i % cols, y = Math.floor(i / cols), cx = x * CELL + 50, cy = -(y * CELL + 50), r = (k) => rnd(i * 7.31 + k);
      if (id === 15 || id === 16) {                     // a door across the gap in its wall, between two posts
        const across = solid(x - 1, y) || solid(x + 1, y) || !(solid(x, y - 1) || solid(x, y + 1));
        const x0 = x * CELL, y0 = -y * CELL;
        if (across) {
          posts.push(mtx(x0 + 6, cy, WALL_H / 2, 0.12, 0.34, WALL_H), mtx(x0 + 94, cy, WALL_H / 2, 0.12, 0.34, WALL_H));
          if (id === 15) doorsX.push(mtx(cx, cy, DOOR_H / 2, 0.76, 0.26, DOOR_H));
          else { const sg = indoor(x, y - 1) && !indoor(x, y + 1) ? 1 : -1;     // swung into the room
                 doorsY.push(mtx(x0 + 20, cy + sg * 43, DOOR_H / 2, 0.16, 0.70, DOOR_H)); }
        } else {
          posts.push(mtx(cx, y0 - 6, WALL_H / 2, 0.34, 0.12, WALL_H), mtx(cx, y0 - 94, WALL_H / 2, 0.34, 0.12, WALL_H));
          if (id === 15) doorsY.push(mtx(cx, cy, DOOR_H / 2, 0.26, 0.76, DOOR_H));
          else { const sg = indoor(x + 1, y) && !indoor(x - 1, y) ? 1 : -1;
                 doorsX.push(mtx(cx + sg * 43, y0 - 20, DOOR_H / 2, 0.70, 0.16, DOOR_H)); }
        }
      }
      else if (id === 12) walls.push(mtx(cx, cy, WALL_H / 2, 1, 1, WALL_H));
      else if (id === 8) roofs.push(mtx(cx, cy, ROOF_H / 2, 1, 1, ROOF_H));
      else if (id === 13) {
        const s = 40 + 8 * r(1);
        trunks.push(mtx(cx, cy, TREE_H * 0.45, 1, 1, TREE_H * 0.9));
        leaves.push(mtx(cx + (r(2) - 0.5) * 8, cy + (r(3) - 0.5) * 8, TREE_H, s, s, s * 0.75, r(4) * 6.28));
      } else if (id === 9) {
        for (let k = 0; k < 3; k++) leaves.push(mtx(cx + (r(k + 5) - 0.5) * 50, cy + (r(k + 9) - 0.5) * 50, 14, 17 + 6 * r(k + 13), 17 + 6 * r(k + 13), 13, r(k) * 6.28));
      } else if (id === 10) {
        for (let k = 0; k < 7; k++) { const s = 6 + 9 * r(k + 20); rocks.push(mtx(cx + (r(k + 30) - 0.5) * 80, cy + (r(k + 40) - 0.5) * 80, s * 0.4, s, s * (0.7 + 0.5 * r(k + 50)), s * 0.7, r(k + 60) * 6.28)); }
      }
    });
    inst(boxGeo, wallMat, walls, true);
    inst(boxGeo, roofMat, roofs, true);
    inst(boxGeo, doorXMat, doorsX, true);
    inst(boxGeo, doorYMat, doorsY, true);
    inst(boxGeo, postMat, posts, true);
    inst(trunkGeo, trunkMat, trunks, true);
    const lm = inst(leafGeo, leafMat, leaves, true);
    if (lm) { const c = new THREE.Color(); leaves.forEach((_, i) => { c.setHSL(0.27 + 0.05 * rnd(i + 3), 0.45, 0.24 + 0.08 * rnd(i + 9)); lm.setColorAt(i, c); }); }
    inst(rockGeo, rockMat, rocks, true);

    torches.length = 0;
    (m.lights || []).forEach((cell, i) => {
      const mm = /^([A-Za-z])(\d+)$/.exec(String(cell)); if (!mm) return;
      const x = mm[1].toUpperCase().charCodeAt(0) - 65, y = +mm[2] - 1;
      const f = new THREE.Mesh(flameGeo, flameMat); f.position.set(x * CELL + 50, -(y * CELL + 50), 40);
      scene.add(f); things.push(f); torches.push({ x: x * CELL + 50, y: -(y * CELL + 50), seed: i * 1.7 });
    });

    mood = MOODS[m.mood] || MOODS.day;
    const d = new THREE.Vector3(mood.dir[0], mood.dir[1], mood.dir[2]).normalize();
    sun.color.setHex(mood.sun); sun.intensity = mood.si;
    sun.shadow.intensity = mood.shade;
    uZen.value.set(...mood.zen); uHor.value.set(...mood.hor);
    hemi.color.setHex(mood.sky); hemi.groundColor.setHex(mood.gnd); hemi.intensity = mood.hi;
    renderer.toneMappingExposure = mood.exp;
    sun.target.position.set(W / 2, -H / 2, 0);
    sun.position.set(W / 2 + d.x * 2500, -H / 2 + d.y * 2500, d.z * 2500);
    const half = Math.max(W, H) * 0.8 + 200, sc = sun.shadow.camera;
    sc.left = -half; sc.right = half; sc.top = half; sc.bottom = -half; sc.near = 10; sc.far = 6000; sc.updateProjectionMatrix();
    snow.value = m.mood === 'snow' ? 1 : 0;

    if (m.mood === 'snow') {
      const n = Math.min(900, cols * rows * 4), p = new Float32Array(n * 3);
      for (let i = 0; i < n; i++) { p[i * 3] = rnd(i) * W; p[i * 3 + 1] = -rnd(i + 0.5) * H; p[i * 3 + 2] = rnd(i + 0.25) * 400; }
      const g = new THREE.BufferGeometry(); g.setAttribute('position', new THREE.BufferAttribute(p, 3));
      flakes = new THREE.Points(g, new THREE.PointsMaterial({ color: 0xffffff, size: 3, sizeAttenuation: false, transparent: true, opacity: 0.85 }));
      scene.add(flakes);
    }
    if (m.mood === 'fog') {
      const g = new THREE.PlaneGeometry(W + 800, H + 800);
      fogPlane = new THREE.Mesh(g, new THREE.ShaderMaterial({
        transparent: true, depthWrite: false, uniforms: { uTime: time },
        vertexShader: 'varying vec2 vP; void main() { vec4 w = modelMatrix * vec4(position, 1.0); vP = w.xy; gl_Position = projectionMatrix * viewMatrix * w; }',
        fragmentShader: NOISE + 'uniform float uTime; varying vec2 vP; void main() { float n = dnF(vP * 0.004 + vec2(uTime * 0.02, uTime * 0.013)); gl_FragColor = vec4(0.82, 0.85, 0.88, smoothstep(0.3, 0.8, n) * 0.55); }',
      }));
      fogPlane.position.set(W / 2, -H / 2, 160); scene.add(fogPlane);
    }
    animated = water || torches.length > 0 || !!flakes || !!fogPlane || m.mood === 'night' || m.mood === 'dusk';
    draw();
  }

  let heroLights = [];
  function setHeroes(list) { heroLights = list || []; draw(); }

  function setView(view, bw, bh) {
    // the same squares as the SVG: screen = world * s + (x, y); three's y points up, the map's down
    cam.left = -view.x / view.s; cam.right = (bw - view.x) / view.s;
    cam.top = view.y / view.s; cam.bottom = -(bh - view.y) / view.s;
    cam.updateProjectionMatrix();
    const shear = new THREE.Matrix4().set(1, 0, 0, 0, 0, 1, LEAN, LEAN * CAMZ, 0, 0, 1, 0, 0, 0, 0, 1);
    cam.projectionMatrix.multiply(shear);
    cam.projectionMatrixInverse.copy(cam.projectionMatrix).invert();
    draw();
  }
  function resize(w, h) {
    const dpr = Math.min(window.devicePixelRatio || 1, 2), budget = 2.2e6;
    renderer.setPixelRatio(Math.min(dpr, Math.sqrt(budget / Math.max(1, w * h))));
    renderer.setSize(w, h, false);
    canvas.style.width = w + 'px'; canvas.style.height = h + 'px';
    draw();
  }

  function frame() {
    raf = 0;
    if (dead) return;
    try {
      const t = performance.now() / 1000;
      time.value = t;
      let li = 0;
      for (const tc of torches) {
        if (li >= pool.length) break;
        const l = pool[li++], fl = 1 + 0.12 * Math.sin(t * 9 + tc.seed) + 0.07 * Math.sin(t * 23 + tc.seed * 3);
        l.position.set(tc.x, tc.y, 60); l.intensity = 900 * mood.torch * fl; l.color.setHex(0xffa24a); l.distance = 520;
      }
      if (mood === MOODS.night || mood === MOODS.dusk) {
        for (const h of heroLights) {
          if (li >= pool.length) break;
          const l = pool[li++]; l.position.set(h[0] * CELL + 50, -(h[1] * CELL + 50), 55);
          l.intensity = 750 * (mood === MOODS.night ? 1 : 0.5); l.color.setHex(0xffdcae); l.distance = 480;
        }
      }
      for (; li < pool.length; li++) pool[li].intensity = 0;
      if (flakes) {
        const a = flakes.geometry.attributes.position;
        for (let i = 0; i < a.count; i++) {
          let z = a.getZ(i) - 2.2, x = a.getX(i) + Math.sin(t + i) * 0.6;
          if (z < 0) { z = 400; }
          a.setXYZ(i, x, a.getY(i), z);
        }
        a.needsUpdate = true;
      }
      renderer.render(scene, cam);
    } catch (e) { fail(e && e.message || String(e)); return; }
    if (animated && !document.hidden && !timer) timer = setTimeout(() => { timer = 0; draw(); }, 40);
  }
  function draw() { if (!raf && !dead) raf = requestAnimationFrame(frame); }
  document.addEventListener('visibilitychange', () => { if (!document.hidden) draw(); });

  function dispose() {
    dead = true; clearThings();
    try { renderer.dispose(); } catch (_) {}
  }
  // a first draw now finds shader problems at once
  try { renderer.compile(scene, cam); } catch (e) { fail(e && e.message || String(e)); }
  return { setMap, setView, resize, setHeroes, dispose, renderer };
}
