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

// The finishing pass per mood: bloom (how much, from how bright), colour in the shadows and in the lights, saturation,
// contrast, how dark the corners go; and the air: cloud shadows, drifting motes, fireflies, ground mist.
const LOOK = {
  day:   { bloom: 0.55, thr: 1.05, lo: [0.96, 0.99, 1.06], hi: [1.05, 1.01, 0.94], sat: 1.02, con: 1.02, vig: 0.20, cloud: 0.26, motes: 1, flies: 0, mist: 0 },
  dusk:  { bloom: 0.85, thr: 0.85, lo: [0.86, 0.84, 1.10], hi: [1.12, 0.98, 0.84], sat: 1.08, con: 1.08, vig: 0.34, cloud: 0.14, motes: 0.4, flies: 0.7, mist: 0.10 },
  night: { bloom: 1.10, thr: 0.60, lo: [0.80, 0.90, 1.18], hi: [1.06, 1.00, 0.92], sat: 0.90, con: 1.10, vig: 0.50, cloud: 0, motes: 0, flies: 1, mist: 0.13 },
  snow:  { bloom: 0.75, thr: 1.00, lo: [0.92, 0.98, 1.10], hi: [1.00, 1.01, 1.03], sat: 0.88, con: 1.02, vig: 0.20, cloud: 0.16, motes: 0, flies: 0, mist: 0 },
  fog:   { bloom: 0.60, thr: 0.90, lo: [1.00, 1.02, 1.04], hi: [1.00, 1.00, 1.00], sat: 0.70, con: 0.90, vig: 0.30, cloud: 0, motes: 0, flies: 0, mist: 0 },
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
uniform vec4 uDrops[12]; uniform float uBed; uniform float uCloud;
varying vec2 vP;
vec2 gRip; float gRing;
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
// Water is two things. The ground is really cut down into a bed (banks slope under, the middle is deep), painted as
// wet sand and stones with light dancing on it. Over it lies the surface, a separate clear sheet: thin and
// see-through at the edge, dark and mirror-like over the deep, with ripples, foam and glints.
vec4 dnSq(vec2 p, out float w) {                      // the smooth field at a point, with the shore's ragged wobble
  vec2 q = p + (vec2(dnF(p * 0.013), dnF(p * 0.013 + 31.7)) - 0.5) * 44.0;
  vec4 s = dnS(q); w = s.r + (dnN(p * 0.05) - 0.5) * 0.12; return s;
}
float dnBedDrop(vec2 p) {                             // how far the ground is cut down here (0 on dry land)
  if (!dnNat(dnT(floor(p / ${CELL}.0)))) return 0.0;
  float w; vec4 s = dnSq(p, w);
  float dp = clamp(s.g + smoothstep(0.5, 0.95, w) * 0.3, 0.0, 1.0);
  return 10.0 * smoothstep(0.26, 0.46, w) + (6.0 + 36.0 * dp) * smoothstep(0.46, 0.76, w);
}
vec3 dnBedCol(vec2 p, float e, float dep) {
  float t = uTime, dp = clamp(dep + smoothstep(0.0, 0.45, e) * 0.3, 0.0, 1.0);
  vec3 bed = dnSand(p) * (0.7 + 0.4 * dnF(p * 0.05 + 7.0));
  vec2 sv = dnV(p * 0.045); float sh2 = dnH(floor(p * 0.045) + 2.3);              // stones on the bottom
  if (sh2 > 0.55) bed = mix(bed, vec3(0.34, 0.36, 0.36) * (0.7 + 0.6 * sh2), 1.0 - smoothstep(0.18, 0.3, sv.x));
  bed *= mix(vec3(0.80, 0.95, 0.90), vec3(0.10, 0.26, 0.36), smoothstep(0.0, 0.85, dp));   // less light reaches the deep
  float sh = 1.0 - smoothstep(0.0, 0.6, dp);                                    // light dancing on the bottom, in the shallows
  if (sh > 0.0) {
    vec2 cv = dnV(p * 0.016 + vec2(t * 0.08, t * 0.05) + (vec2(dnN(p * 0.01 + t * 0.1), dnN(p * 0.01 + 5.0)) - 0.5) * 2.0);
    bed += vec3(0.75, 0.95, 0.85) * (1.0 - smoothstep(0.0, 0.07, cv.y - cv.x)) * 0.22 * sh;
  }
  return bed;
}
float gAlpha;
vec3 dnWater(vec2 p, float e, float dep, out float wet) {
  float t = uTime, n = dnF(p * 0.006 + vec2(t * 0.02, t * 0.013));
  float dp = clamp(dep + smoothstep(0.0, 0.45, e) * 0.3, 0.0, 1.0);
  vec3 col = mix(vec3(0.20, 0.52, 0.52), vec3(0.06, 0.28, 0.42), smoothstep(0.05, 0.5, dp));
  col = mix(col, vec3(0.02, 0.09, 0.20), smoothstep(0.45, 1.0, dp));
  col *= 0.95 + 0.1 * n;
  gAlpha = mix(0.14, 0.88, smoothstep(0.0, 0.8, dp) * smoothstep(0.0, 0.2, e + dp * 0.3));
  vec2 gr = vec2(0.0);                                                           // a few travelling ripples
  gr += 1.00 * cos(dot(p, vec2(0.8, 0.6)) * 0.045 + t * 1.3 + n * 6.0) * vec2(0.8, 0.6);
  gr += 0.60 * cos(dot(p, vec2(-0.5, 0.85)) * 0.07 + t * 1.7 + n * 5.0) * vec2(-0.5, 0.85);
  gr += 0.35 * cos(dot(p, vec2(0.95, -0.3)) * 0.11 - t * 2.3 + n * 4.0) * vec2(0.95, -0.3);
  gr += 0.20 * cos(dot(p, vec2(-0.2, -0.98)) * 0.17 + t * 2.9 + n * 3.0) * vec2(-0.2, -0.98);
  gRing = 0.0;                                                                   // rings spreading from where something
  for (int i = 0; i < 12; i++) {                                                 // stepped, landed or struck the water
    vec4 d = uDrops[i]; float age = uTime - d.z;
    if (d.w <= 0.0 || age <= 0.0 || age > 4.0) continue;
    vec2 o = p - d.xy; float r = length(o) + 0.001, front = age * 130.0, w = 26.0 + age * 14.0;
    float env = exp(-(r - front) * (r - front) / (w * w)) * d.w * (1.0 - age / 4.0) / (1.0 + front * 0.006);
    float ring = cos((r - front) * 0.11) * env;
    gr += (o / r) * ring * 7.0; gRing += max(ring, 0.0);
  }
  gRip = gr * 0.16;
  float fn = dnN(p * 0.07 + t * 0.3);                                            // foam: a broken line on the shore,
  float edge = 1.0 - smoothstep(0.0, 0.03 + 0.04 * fn, e);                         // and soft lines lapping in
  float lap = smoothstep(0.7, 1.0, sin(e * 75.0 - t * 1.8 + fn * 3.0)) * (1.0 - smoothstep(0.03, 0.17, e))
            * smoothstep(0.3, 0.7, dnN(p * 0.035 - t * 0.15));
  float foam = clamp(edge * 0.9 + lap * 0.55, 0.0, 1.0);
  col = mix(col, vec3(0.88, 0.93, 0.95), foam); gAlpha = max(gAlpha, foam * 0.95);
  col += vec3(0.5, 0.6, 0.6) * gRing * 0.07 * (1.0 - foam);                        // the crest of a ring catches the light
  wet = 1.0 - foam;
  if (uSnow > 0.0) {                                                             // a rim of ice in the cold
    float ice = (1.0 - smoothstep(0.06, 0.15, e + (fn - 0.5) * 0.06)) * uSnow;
    col = mix(col * vec3(0.85, 0.92, 1.0), vec3(0.78, 0.86, 0.93), ice);
    wet = max(wet * (1.0 - ice), ice * 0.6); gRip *= 1.0 - ice; gAlpha = max(gAlpha, ice * 0.9);
  }
  return col;
}
vec4 dnTerrain(vec2 p) {
  vec2 c0 = floor(p / ${CELL}.0);
  float id = dnT(c0);
  if (abs(id - 14.0) < 0.5) return vec4(0.05, 0.04, 0.03, 0.0);
  vec2 f = p - c0 * ${CELL}.0;
  vec3 col; float wet = 0.0; gRip = vec2(0.0); gRing = 0.0;
  if (dnNat(id)) {                                     // natural ground: shapes follow the smooth field, not the squares
    float w; vec4 s = dnSq(p, w);
    if (w > 0.44) { col = dnBedCol(p, w - 0.44, s.g); wet = 0.25; }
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
      float bank = smoothstep(0.22, 0.44, w);           // damp, darker ground right by the water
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
  cam.layers.enable(1);                                 // layer 1: things that lie on or glow over the ground, and are not mirrored in water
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
  // water: what stands beside it, drawn upside down into a picture the water then shows; and up to twelve rings
  const DROPS = 12;
  const uDrops = { value: Array.from({ length: DROPS }, () => new THREE.Vector4(0, 0, -99, 0)) };
  const uRes = { value: new THREE.Vector2(1, 1) }, uMirror = { value: 0 }, uGlint = { value: new THREE.Vector3() };
  let mirror = null, mirrorBad = false, dropAt = 0, hasWater = false, mapIds = [], mapCols = 0, mapRows = 0;
  const uRefl = { value: null }, uBed = { value: 0 }, uCloud = { value: 0 };
  const mirrorCam = new THREE.OrthographicCamera(-1, 1, 1, -1, 1, 6000);
  const FLIP_Z = new THREE.Matrix4().makeScale(1, 1, -1), FLIP_X = new THREE.Matrix4().makeScale(-1, 1, 1);
  function sizeMirror() {
    const b = renderer.getDrawingBufferSize(new THREE.Vector2());
    uRes.value.copy(b);
    const w = Math.max(2, Math.round(b.x / 2)), h = Math.max(2, Math.round(b.y / 2));
    if (!mirror) {
      mirror = new THREE.WebGLRenderTarget(w, h, { depthBuffer: true });
      mirror.texture.colorSpace = THREE.SRGBColorSpace; uRefl.value = mirror.texture;
    } else mirror.setSize(w, h);
  }
  const wetAt = (wx, wy) => { const x = Math.floor(wx / CELL), y = Math.floor(wy / CELL), id = (x < 0 || y < 0 || x >= mapCols || y >= mapRows) ? -1 : mapIds[y * mapCols + x]; return id === 7 || id === 11; };
  // a ring on the water at a map point (y down, as the map counts), if there is water there
  function splash(wx, wy, strength) {
    if (!hasWater || !wetAt(wx, wy)) return false;
    uDrops.value[dropAt].set(wx, wy, performance.now() / 1000, strength || 1); dropAt = (dropAt + 1) % DROPS;
    draw(); return true;
  }
  const groundMat = new THREE.MeshStandardMaterial({ roughness: 0.92, metalness: 0 });
  groundMat.onBeforeCompile = (sh) => {
    shared(sh); sh.uniforms.uMap = uMap; sh.uniforms.uSize = uSize; sh.uniforms.uField = uField;
    sh.uniforms.uZen = uZen; sh.uniforms.uHor = uHor; sh.uniforms.uBed = uBed; sh.uniforms.uCloud = uCloud;
    sh.uniforms.uDrops = uDrops; sh.uniforms.uRefl = uRefl; sh.uniforms.uRes = uRes; sh.uniforms.uMirror = uMirror; sh.uniforms.uGlint = uGlint;
    // the bed is cut in the vertex shader from the very field the colours use, so shore and slope agree exactly
    sh.vertexShader = 'varying vec3 vHill; float dnDrop; vec2 dnFlatN;\n' + NOISE + GROUND + sh.vertexShader
      .replace('#include <beginnormal_vertex>', `#include <beginnormal_vertex>
  { vec4 dnQ = vec4(position, 1.0);
  #ifdef USE_INSTANCING
    dnQ = instanceMatrix * dnQ;
  #endif
    dnQ = modelMatrix * dnQ; vec2 dnP = vec2(dnQ.x, -dnQ.y); dnFlatN = objectNormal.xy;
    dnDrop = uBed > 0.5 ? dnBedDrop(dnP) : 0.0;
    if (uBed > 0.5) { float dnX = dnBedDrop(dnP + vec2(7.0, 0.0)), dnY = dnBedDrop(dnP + vec2(0.0, 7.0));
      objectNormal = normalize(objectNormal + vec3((dnX - dnDrop) / 7.0, -(dnY - dnDrop) / 7.0, 0.0)); } }`)
      .replace('#include <begin_vertex>',
      '#include <begin_vertex>\n  transformed.z -= dnDrop;\n  vec4 dnW = vec4(transformed, 1.0);\n  #ifdef USE_INSTANCING\n  dnW = instanceMatrix * dnW;\n  #endif\n  dnW = modelMatrix * dnW; vP = vec2(dnW.x, -dnW.y); vHill = vec3(max(dnW.z + dnDrop, 0.0), dnFlatN);');
    sh.fragmentShader = sh.fragmentShader
      .replace('#include <common>', '#include <common>\nuniform vec3 uZen; uniform vec3 uHor; uniform sampler2D uRefl; uniform vec2 uRes; uniform float uMirror; uniform vec3 uGlint; varying vec3 vHill;\n' + NOISE + GROUND)
      .replace('#include <map_fragment>', 'vec4 dnTg = dnTerrain(vP); diffuseColor.rgb = dnTg.rgb; float dnWetness = dnTg.a;')
      .replace('#include <roughnessmap_fragment>', 'float roughnessFactor = mix(roughness, 0.1, dnWetness);')
      .replace('#include <normal_fragment_maps>', '#include <normal_fragment_maps>\n  normal = normalize(normal + dnWetness * vec3(gRip.x, -gRip.y, 0.0));')
      // wet ground mirrors the sky a little, more where the ripples tilt it
      // Open water also mirrors what stands beside it (trees, walls, pieces, fire), bent by the ripples, and
      // sparkles where the sun catches it.
      // a hill reads from above by its shading: slopes facing away from the light darken, high ground is a touch
      // paler, and a faint line marks each 5 ft step up
      .replace('#include <opaque_fragment>', `{ float dnLv = vHill.x / 45.0, dnSt = length(vHill.yz);
        outgoingLight *= (1.0 + 0.05 * dnLv) * clamp(1.0 - 0.6 * dnSt + 1.9 * dot(vHill.yz, vec2(-0.6, 0.8)), 0.5, 1.4);
        float dnCl = 1.0 - smoothstep(0.0, fwidth(dnLv) * 1.6 + 0.0001, abs(fract(dnLv) - 0.5));
        outgoingLight *= 1.0 - 0.42 * dnCl * step(0.02, dnSt);
        // clouds passing overhead: broad soft shadows sliding across the land
        if (uCloud > 0.0) outgoingLight *= 1.0 - uCloud * smoothstep(0.46, 0.68, dnF(vP * 0.0017 + uTime * vec2(0.011, 0.006))); }
      { float dnTi = clamp((1.0 - normalize(normal).z) * 5.0, 0.0, 1.0);
        outgoingLight += dnWetness * mix(uZen, uHor, dnTi) * (0.14 + 0.3 * dnTi);
}
      #include <opaque_fragment>`);
  };
  // The finishing pass. The scene is drawn into a picture that keeps brightness above white; what is brighter than a
  // threshold (fire, spells, glints, lit windows) is blurred and laid back over it as glow; then the mood's colour,
  // darker corners and a little grain, and only then is it squeezed into what a screen can show.
  let post = null, postBad = false;
  let engine = null, engineState = '', engineWant = false, frameDt = 0.016, bodies = [];      // the spell engine (see setFx)
  const postCam = new THREE.OrthographicCamera(-1, 1, 1, -1, 0, 1), postTri = new THREE.BufferGeometry();
  postTri.setAttribute('position', new THREE.Float32BufferAttribute([-1, -1, 0, 3, -1, 0, -1, 3, 0], 3));
  const POST_VS = 'varying vec2 vUv; void main() { vUv = position.xy * 0.5 + 0.5; gl_Position = vec4(position.xy, 0.0, 1.0); }';
  const fxPass = (fs, uniforms) => new THREE.ShaderMaterial({ uniforms, vertexShader: POST_VS, fragmentShader: fs, depthTest: false, depthWrite: false, toneMapped: true });
  const pU = { tex: { value: null }, b1: { value: null }, b2: { value: null }, px: { value: new THREE.Vector2() }, dir: { value: new THREE.Vector2() },
    thr: { value: 1 }, amt: { value: 0.6 }, lo: { value: new THREE.Vector3(1, 1, 1) }, hi: { value: new THREE.Vector3(1, 1, 1) }, sat: { value: 1 }, con: { value: 1 }, vig: { value: 0.2 }, uTime: time, gain: { value: 1 }, flash: { value: 0 } };
  const brightMat = fxPass('uniform sampler2D tex; uniform vec2 px; uniform float thr; uniform float gain; varying vec2 vUv; void main() { vec3 c = (texture2D(tex, vUv + px * vec2(-1.0, -1.0)).rgb + texture2D(tex, vUv + px * vec2(1.0, -1.0)).rgb + texture2D(tex, vUv + px * vec2(-1.0, 1.0)).rgb + texture2D(tex, vUv + px * vec2(1.0, 1.0)).rgb) * 0.25 * gain; c = min(c, vec3(5.0)); float l = max(c.r, max(c.g, c.b)); gl_FragColor = vec4(c * smoothstep(thr, thr + 0.9, l), 1.0); }', pU);
  const blurMat = fxPass('uniform sampler2D tex; uniform vec2 dir; varying vec2 vUv; void main() { vec3 c = texture2D(tex, vUv).rgb * 0.227; c += (texture2D(tex, vUv + dir * 1.385).rgb + texture2D(tex, vUv - dir * 1.385).rgb) * 0.316; c += (texture2D(tex, vUv + dir * 3.231).rgb + texture2D(tex, vUv - dir * 3.231).rgb) * 0.0703; gl_FragColor = vec4(c, 1.0); }', pU);
  const copyMat = fxPass('uniform sampler2D tex; varying vec2 vUv; void main() { gl_FragColor = vec4(texture2D(tex, vUv).rgb, 1.0); }', pU);
  const finalMat = fxPass(`uniform sampler2D tex; uniform sampler2D b1; uniform sampler2D b2; uniform float amt; uniform vec3 lo; uniform vec3 hi; uniform float sat; uniform float con; uniform float vig; uniform float uTime; uniform float gain; uniform float flash; varying vec2 vUv;
    void main() {
      vec3 c = texture2D(tex, vUv).rgb * gain * (1.0 + flash) + (texture2D(b1, vUv).rgb * 0.6 + texture2D(b2, vUv).rgb * 0.9) * amt;
      float l = dot(c, vec3(0.2126, 0.7152, 0.0722));
      c *= mix(lo, hi, smoothstep(0.02, 0.6, l));                               // cool shadows, warm lights (or the mood's own pair)
      c = mix(vec3(l), c, sat);
      c = max(vec3(0.0), mix(c, (c - 0.18) * con + 0.18, smoothstep(0.0, 0.06, l)));     // leave the page's own dark surround alone
      vec2 q = vUv - 0.5; c *= 1.0 - vig * smoothstep(0.25, 0.95, dot(q, q) * 2.2);
      float g = fract(sin(dot(gl_FragCoord.xy + fract(uTime) * 61.0, vec2(12.9898, 78.233))) * 43758.5453);
      c *= 0.985 + 0.03 * g;
      gl_FragColor = vec4(c, 1.0);
      #include <tonemapping_fragment>
      #include <colorspace_fragment>
    }`, pU);
  const postQuad = new THREE.Mesh(postTri, copyMat); postQuad.frustumCulled = false;
  const postScene = new THREE.Scene(); postScene.add(postQuad);
  function sizePost() {
    if (postBad) return;
    try {
      const gl = renderer.getContext();
      if (!gl.getExtension('EXT_color_buffer_float') && !gl.getExtension('EXT_color_buffer_half_float')) { postBad = true; return; }
      const b = renderer.getDrawingBufferSize(new THREE.Vector2()), w = Math.max(4, b.x), h = Math.max(4, b.y);
      const half = (ww, hh) => new THREE.WebGLRenderTarget(Math.max(2, Math.round(ww)), Math.max(2, Math.round(hh)), { type: THREE.HalfFloatType, depthBuffer: false });
      if (post) { post.scene.dispose(); post.a1.dispose(); post.b1.dispose(); post.a2.dispose(); post.b2.dispose(); }
      const keep = engineWant ? { depthTexture: new THREE.DepthTexture(w, h, THREE.FloatType) } : {};       // the spell engine reads the map's depth
      post = { scene: new THREE.WebGLRenderTarget(w, h, { type: THREE.HalfFloatType, samples: 4, depthBuffer: true, ...keep }), a1: half(w / 4, h / 4), b1: half(w / 4, h / 4), a2: half(w / 8, h / 8), b2: half(w / 8, h / 8), w, h };
    } catch (e) { postBad = true; post = null; }
    engineSync();
  }
  const pass = (mat, src, dst) => { postQuad.material = mat; pU.tex.value = src; renderer.setRenderTarget(dst); renderer.render(postScene, postCam); };
  function present() {                    // draw the scene through the finishing pass (or straight, where that can't be done)
    if (!post || postBad) { renderer.setRenderTarget(null); renderer.render(scene, cam); return; }
    try {
      renderer.setRenderTarget(post.scene); renderer.clear(); renderer.render(scene, cam);
      let pic = post.scene.texture; pU.gain.value = 1; pU.flash.value = 0;
      if (engine && post.scene.depthTexture) {          // spells drawn into the picture by the engine, while any are in the air
        try { const out = engine.frame(frameDt, pic, post.scene.depthTexture); if (out) { pic = out; pU.gain.value = engine.gain; pU.flash.value = engine.flash * 0.5; } }
        catch (e) { engineOff(e); }
      }
      pU.px.value.set(1 / post.w, 1 / post.h); pass(brightMat, pic, post.a1);
      pU.dir.value.set(4 / post.w, 0); pass(blurMat, post.a1.texture, post.b1);
      pU.dir.value.set(0, 4 / post.h); pass(blurMat, post.b1.texture, post.a1);
      pass(copyMat, post.a1.texture, post.a2);
      pU.dir.value.set(8 / post.w, 0); pass(blurMat, post.a2.texture, post.b2);
      pU.dir.value.set(0, 8 / post.h); pass(blurMat, post.b2.texture, post.a2);
      pU.dir.value.set(8 / post.w, 0); pass(blurMat, post.a2.texture, post.b2);
      pU.dir.value.set(0, 8 / post.h); pass(blurMat, post.b2.texture, post.a2);
      pU.b1.value = post.a1.texture; pU.b2.value = post.a2.texture; pass(finalMat, pic, null);
    } catch (e) { postBad = true; renderer.setRenderTarget(null); renderer.render(scene, cam); }
  }
  // the air: motes drifting in daylight, fireflies after dusk. Points that move by themselves in the shader.
  let air = null;
  function makeAir(n, col, size, blink, height) {
    const p = new Float32Array(n * 3), sd = new Float32Array(n);
    for (let i = 0; i < n; i++) { p[i * 3] = rnd(i * 1.3) * W; p[i * 3 + 1] = -rnd(i * 2.7 + 0.5) * H; p[i * 3 + 2] = 12 + rnd(i * 0.77) * height; sd[i] = rnd(i * 9.1) * 100; }
    const g = new THREE.BufferGeometry(); g.setAttribute('position', new THREE.BufferAttribute(p, 3)); g.setAttribute('aSeed', new THREE.BufferAttribute(sd, 1));
    const m = new THREE.Points(g, new THREE.ShaderMaterial({ transparent: true, depthWrite: false, blending: THREE.AdditiveBlending,
      uniforms: { uTime: time, uCol: { value: new THREE.Color(col) }, uSize: { value: size * renderer.getPixelRatio() }, uBlink: { value: blink } },
      vertexShader: `attribute float aSeed; uniform float uTime; uniform float uSize; uniform float uBlink; varying float vA;
        void main() { vec3 q = position; float t = uTime * 0.25 + aSeed;
          q.x += sin(t * 1.3 + aSeed) * 34.0 + sin(t * 0.37) * 60.0; q.y += cos(t * 1.1 + aSeed * 2.0) * 30.0 + cos(t * 0.29 + aSeed) * 50.0; q.z += sin(t * 1.7 + aSeed * 3.0) * 10.0;
          vA = mix(0.55 + 0.45 * sin(t * 2.0 + aSeed * 5.0), pow(max(0.0, sin(uTime * (0.5 + fract(aSeed) * 0.8) + aSeed)), 6.0), uBlink);
          gl_Position = projectionMatrix * modelViewMatrix * vec4(q, 1.0); gl_PointSize = uSize * (0.6 + 0.8 * fract(aSeed * 3.7)); }`,
      fragmentShader: 'uniform vec3 uCol; varying float vA; void main() { float d = length(gl_PointCoord - 0.5); float a = smoothstep(0.5, 0.0, d); gl_FragColor = vec4(uCol * a * a * vA, 1.0); }' }));
    m.frustumCulled = false; m.layers.set(1); return m;
  }
  const ground = new THREE.Mesh(new THREE.PlaneGeometry(1, 1), groundMat);
  ground.receiveShadow = true;
  scene.add(ground);
  // the water's surface: one clear sheet just under ground level; the banks rise through it, the bed lies below it
  const SURF = -7;
  const waterMat = new THREE.MeshStandardMaterial({ roughness: 0.08, metalness: 0, transparent: true, depthWrite: false });
  waterMat.onBeforeCompile = (sh) => {
    shared(sh); sh.uniforms.uMap = uMap; sh.uniforms.uSize = uSize; sh.uniforms.uField = uField; sh.uniforms.uBed = uBed;
    sh.uniforms.uZen = uZen; sh.uniforms.uHor = uHor;
    sh.uniforms.uDrops = uDrops; sh.uniforms.uRefl = uRefl; sh.uniforms.uRes = uRes; sh.uniforms.uMirror = uMirror; sh.uniforms.uGlint = uGlint;
    sh.vertexShader = 'varying vec2 vP;\n' + sh.vertexShader.replace('#include <begin_vertex>', '#include <begin_vertex>\n  vec4 dnW = modelMatrix * vec4(transformed, 1.0); vP = vec2(dnW.x, -dnW.y);');
    sh.fragmentShader = sh.fragmentShader
      .replace('#include <common>', '#include <common>\nuniform vec3 uZen; uniform vec3 uHor; uniform sampler2D uRefl; uniform vec2 uRes; uniform float uMirror; uniform vec3 uGlint;\n' + NOISE + GROUND)
      .replace('#include <map_fragment>', `float dnWetness = 0.0; gRip = vec2(0.0); gRing = 0.0; gAlpha = 0.0;
        { float dnWv; vec4 dnSv = dnSq(vP, dnWv);
          if (!dnNat(dnT(floor(vP / ${CELL}.0))) || dnWv < 0.40) discard;
          vec3 dnC = dnWater(vP, max(dnWv - 0.44, 0.0), dnSv.g, dnWetness); diffuseColor = vec4(pow(dnC, vec3(2.2)), gAlpha); }`)
      .replace('#include <roughnessmap_fragment>', 'float roughnessFactor = mix(0.55, 0.24, dnWetness);')
      .replace('#include <normal_fragment_maps>', '#include <normal_fragment_maps>\n  normal = normalize(normal + dnWetness * 1.5 * vec3(gRip.x, -gRip.y, 0.0));')
      // the surface mirrors the sky, more at a glancing angle and where ripples tilt it; open water also mirrors what
      // stands beside it (trees, walls, pieces, fire), and sparkles where the sun catches it
      .replace('#include <opaque_fragment>', `{ float dnTi = clamp((1.0 - normalize(normal).z) * 5.0, 0.0, 1.0);
        vec3 dnSky = mix(uZen, uHor, dnTi) * (0.10 + 0.45 * dnTi) * dnWetness;
        outgoingLight += dnSky; diffuseColor.a = min(1.0, diffuseColor.a + dot(dnSky, vec3(0.5)));
        float dnOpen = smoothstep(0.6, 0.95, dnWetness);
        if (dnOpen > 0.0) {
          float dnSeen = 0.0;
          if (uMirror > 0.5) {
            vec2 dnUv = gl_FragCoord.xy / uRes; dnUv.x = 1.0 - dnUv.x;
            vec4 dnRf = texture2D(uRefl, dnUv + gRip * vec2(-0.05, 0.05));
            dnSeen = dnRf.a * dnOpen;
            outgoingLight = mix(outgoingLight, min(dnRf.rgb, vec3(1.0)) * 0.85 + outgoingLight * 0.25, dnSeen * 0.72); diffuseColor.a = max(diffuseColor.a, dnSeen * 0.9);
          }
          float dnSp = dnN(vec2(vP.x * 0.05, vP.y * 0.11) + gRip * 6.0 + uTime * vec2(0.35, 0.22)) * dnN(vec2(vP.x * 0.07, vP.y * 0.14) - gRip * 5.0 - uTime * vec2(0.3, 0.4) + 9.0);
          float dnBand = smoothstep(0.35, 0.7, dnF(vP * 0.004 + vec2(uTime * 0.015, 0.0)));
          float dnGl = smoothstep(0.5, 0.8, dnSp) * dnOpen * (1.0 - dnSeen) * (0.08 + 0.92 * dnBand) * 0.2; outgoingLight += uGlint * dnGl; diffuseColor.a = min(1.0, diffuseColor.a + dnGl);
        } }
      #include <opaque_fragment>`);
  };
  const waterSheet = new THREE.Mesh(new THREE.PlaneGeometry(1, 1), waterMat);
  waterSheet.receiveShadow = true; waterSheet.renderOrder = -1; waterSheet.visible = false; scene.add(waterSheet);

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

  let things = [], W = 1, H = 1, animated = false, ambient = false, raf = 0, timer = 0, mood = MOODS.day;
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
    if (air) { for (const a of air) { scene.remove(a); a.geometry.dispose(); a.material.dispose(); } air = null; }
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
  const dnPatch = (x, y) => { const h = (a, b) => rnd(a * 7.13 + b * 3.71 + 0.5); const i = Math.floor(x / 4), j = Math.floor(y / 4), fx = x / 4 - i, fy = y / 4 - j;
    return (h(i, j) * (1 - fx) + h(i + 1, j) * fx) * (1 - fy) + (h(i, j + 1) * (1 - fx) + h(i + 1, j + 1) * fx) * fy; };   // slow noise over the squares
  // raised ground (a ledge, a balcony, a rooftop): the map gives each square a level, 5 ft a step. It is drawn as
  // a block with the ground's own surface on top, and everything standing there is lifted with it.
  const LEDGE = 45;
  let mapHigh = [], skirt = null;
  const hz = (x, y) => { x = Math.floor(x); y = Math.floor(y); return (x < 0 || y < 0 || x >= mapCols || y >= mapRows) ? 0 : LEDGE * Math.min(4, mapHigh[y * mapCols + x] || 0); };
  // Open ground rises and falls smoothly: the height at a point is blended between the levels of the four nearest
  // square centres, so a hill is a slope and each square's centre still sits exactly at its own level. Built
  // floors (boards, flagstones) stay flat blocks: a balcony or a dais has an edge.
  const builtAt = (x, y) => { x = Math.floor(x); y = Math.floor(y); if (x < 0 || y < 0 || x >= mapCols || y >= mapRows) return false; const id = mapIds[y * mapCols + x]; return id === 1 || id === 2 || id === 3; };
  const hzc = (x, y) => hz(Math.max(0, Math.min(mapCols - 1, x)), Math.max(0, Math.min(mapRows - 1, y)));
  const slopeAt = (wx, wy) => {
    const u = wx / CELL - 0.5, v = -wy / CELL - 0.5, x0 = Math.floor(u), y0 = Math.floor(v);
    let fx = u - x0, fy = v - y0; fx = fx * fx * (3 - 2 * fx); fy = fy * fy * (3 - 2 * fy);
    const a = hzc(x0, y0), b = hzc(x0 + 1, y0), c = hzc(x0, y0 + 1), d = hzc(x0 + 1, y0 + 1);
    return (a + (b - a) * fx) * (1 - fy) + (c + (d - c) * fx) * fy;
  };
  const hzAt = (wx, wy) => builtAt(wx / CELL, -wy / CELL) ? hz(wx / CELL, -wy / CELL) : slopeAt(wx, wy) - (wetAt(wx, -wy) ? 9 : 0);     // wading: a piece in the water stands on the bed's edge, its foot under the surface
  const earthMat = new THREE.MeshStandardMaterial({ color: 0x8a745c, roughness: 0.95, emissive: 0x8a745c, emissiveIntensity: 0.3 }), ledgeGeo = new THREE.BoxGeometry(CELL, CELL, 1);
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

  // ── stylised fire: one reusable piece for torches, campfires, braziers and fire spells ──────────────
  // Three or four jagged cones nested inside each other (yellow in the middle, deep red outside), wobbled and
  // stretched upwards by a little noise in the vertex shader: flames that lick, with no simulation.
  const FIRE_VS = NOISE + `
    uniform float uTime; uniform float uSeed; varying float vH;
    void main() {
      vec3 p = position; vH = clamp(p.z / 1.0, 0.0, 1.0);
      float n = dnN(vec2(p.x * 3.0 + uSeed, uTime * 3.2 - p.z * 2.5));
      float m = dnN(vec2(p.y * 3.0 - uSeed, uTime * 2.7 - p.z * 2.1));
      p.x += (n - 0.5) * 0.55 * vH; p.y += (m - 0.5) * 0.55 * vH;
      p.z *= 0.8 + 0.45 * dnN(vec2(uSeed, uTime * 4.0));
      gl_Position = projectionMatrix * modelViewMatrix * vec4(p, 1.0);
    }`;
  const FIRE_FS = `uniform vec3 uColor; uniform float uAlpha; varying float vH;
    void main() { gl_FragColor = vec4(uColor * (1.25 - 0.35 * vH), uAlpha * (1.0 - smoothstep(0.75, 1.0, vH))); }`;
  const fireGeo = (() => { const g = new THREE.ConeGeometry(0.5, 1, 6, 4, true); g.rotateX(Math.PI / 2); g.translate(0, 0, 0.5); return g; })();
  const FIRE_LAYERS = [[0xc2260f, 1.0, 0.75], [0xff6a14, 0.72, 0.85], [0xffb830, 0.48, 0.92], [0xfff0a0, 0.26, 1.0]];
  const glowTex = (() => {                            // a soft round glow, for the light a flame throws and for sparks
    const c = document.createElement('canvas'); c.width = c.height = 64;
    const g = c.getContext('2d'), r = g.createRadialGradient(32, 32, 0, 32, 32, 32);
    r.addColorStop(0, 'rgba(255,255,255,1)'); r.addColorStop(0.35, 'rgba(255,255,255,.45)'); r.addColorStop(1, 'rgba(255,255,255,0)');
    g.fillStyle = r; g.fillRect(0, 0, 64, 64);
    const t = new THREE.CanvasTexture(c); return t;
  })();
  const fires = [];
  function makeFire(x, y, z, size, seed) {
    z += hzAt(x, y);
    const grp = new THREE.Group(); grp.position.set(x, y, z);
    FIRE_LAYERS.forEach(([col, w, a], i) => {
      const mat = new THREE.ShaderMaterial({ vertexShader: FIRE_VS, fragmentShader: FIRE_FS, transparent: true, depthWrite: false,
        blending: THREE.AdditiveBlending, side: THREE.DoubleSide,
        uniforms: { uTime: time, uSeed: { value: seed * 3.1 + i * 1.7 }, uColor: { value: new THREE.Color(col) }, uAlpha: { value: a * 0.8 } } });
      const f = new THREE.Mesh(fireGeo, mat); f.scale.set(size * w, size * w, size * (1.5 - i * 0.12)); grp.add(f);
    });
    const glow = new THREE.Sprite(new THREE.SpriteMaterial({ map: glowTex, color: 0xff8a3a, transparent: true, blending: THREE.AdditiveBlending, depthWrite: false, opacity: 0.55 }));
    glow.scale.set(size * 5, size * 5, 1); glow.position.z = size * 0.4; grp.add(glow);
    const n = 14, ep = new Float32Array(n * 3), life = new Float32Array(n);   // a few drifting embers
    for (let i = 0; i < n; i++) life[i] = rnd(seed + i);
    const eg = new THREE.BufferGeometry(); eg.setAttribute('position', new THREE.BufferAttribute(ep, 3));
    const embers = new THREE.Points(eg, new THREE.PointsMaterial({ map: glowTex, color: 0xffa040, size: 5, sizeAttenuation: false, transparent: true, blending: THREE.AdditiveBlending, depthWrite: false }));
    grp.add(embers);
    scene.add(grp); things.push(grp);
    const f = { grp, glow, embers, life, size, seed, x, y, z };
    fires.push(f);
    return f;
  }
  function tickFire(f, t, dt) {
    const fl = 0.85 + 0.15 * Math.sin(t * 9 + f.seed) * Math.sin(t * 5.3 + f.seed * 2);
    f.glow.material.opacity = 0.42 * fl + 0.12;
    const a = f.embers.geometry.attributes.position;
    for (let i = 0; i < f.life.length; i++) {
      f.life[i] += dt * (0.35 + 0.3 * rnd(i + f.seed));
      if (f.life[i] > 1) f.life[i] = 0;
      const L = f.life[i], s = f.seed * 7 + i;
      a.setXYZ(i, Math.sin(s + t * 1.3) * f.size * 0.6 * L, Math.cos(s * 1.7 + t) * f.size * 0.6 * L, f.size * (0.4 + 4.5 * L));
    }
    a.needsUpdate = true;
    return fl;
  }

  // ── props: small low-poly pieces the map names (their rules live in battlemap.py's PROPS) ───────────────
  // Built from simple shapes here; a glTF prop kit can replace any kind later under the same name.
  const woodMat = new THREE.MeshStandardMaterial({ color: 0x8a5a2e, roughness: 0.85, flatShading: true });
  const darkWoodMat = new THREE.MeshStandardMaterial({ color: 0x5e3b1c, roughness: 0.9, flatShading: true });
  const ironMat = new THREE.MeshStandardMaterial({ color: 0x3a3a3e, roughness: 0.55, metalness: 0.6, flatShading: true });
  const stoneMat = new THREE.MeshStandardMaterial({ color: 0x8d877e, roughness: 0.92, flatShading: true });
  const clothMat = new THREE.MeshStandardMaterial({ color: 0xc8b48a, roughness: 1, flatShading: true });
  const cyl = (r1, r2, h, seg) => { const g = new THREE.CylinderGeometry(r1, r2, h, seg || 10); g.rotateX(Math.PI / 2); return g; };
  // ── the prop kit: real low-poly models (Quaternius, CC0), baked by kit/bake.py into kit.json + kit.bin ──
  // Loaded once, after the first picture is already up; until then (or if it never comes) the simple shapes
  // below are used, so nothing waits on it.
  const kit = {};
  let kitMat = null, lastMap = null;
  (function loadKit() {
    let base; try { base = new URL('.', import.meta.url); } catch (_) { return; }
    const get = (name, how) => fetch(new URL(name, base)).then(r => r.ok ? r[how]() : null);
    Promise.all([get('kit.json', 'json'), get('kit.bin', 'arrayBuffer')]).then(([j, buf]) => {
      if (!j || !buf || dead) return;
      const lin = (c) => { c /= 255; return c <= 0.04045 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4); };
      for (const name in j.models) {
        const m = j.models[name], q = new Int16Array(buf, m.pos, m.n * 3), c = new Uint8Array(buf, m.rgb, m.n * 3);
        const pos = new Float32Array(m.n * 3), col = new Float32Array(m.n * 3);
        for (let i = 0; i < pos.length; i++) { pos[i] = q[i] * m.ext / 32767; col[i] = lin(c[i]); }
        const g = new THREE.BufferGeometry();
        g.setAttribute('position', new THREE.BufferAttribute(pos, 3)); g.setAttribute('color', new THREE.BufferAttribute(col, 3));
        g.setIndex(new THREE.BufferAttribute(m.big ? new Uint32Array(buf.slice(m.idx, m.idx + m.tris * 12)) : new Uint16Array(buf.slice(m.idx, m.idx + m.tris * 6)), 1));
        g.computeBoundingSphere(); g.computeBoundingBox();
        kit[name] = g;
      }
      kitMat = new THREE.MeshStandardMaterial({ vertexColors: true, flatShading: true, roughness: 0.85, metalness: 0 });
      kitMat.color.setScalar(2.0);                         // the packs' colours are meant for a brighter, flatter light than the map's
      if (lastMap) setMap(lastMap);
    }).catch(() => {});
  })();
  const KIT_PROP = { barrel: 'barrel', crate: 'crate', cart: 'cart', bookcase: 'bookcase', statue: 'statue', pillar: 'pillar', chest: 'chest', pot: 'pot', stump: 'stump', log: 'log', table: 'table', sacks: 'sacks', chair: 'chair', vase: 'vase', pedestal: 'pedestal' };
  function part(grp, geo, mat, x, y, z, rz) { const m = new THREE.Mesh(geo, mat); m.position.set(x, y, z); if (rz) m.rotation.z = rz; m.castShadow = m.receiveShadow = true; grp.add(m); return m; }
  const PROP_BUILD = {
    barrel(g) { part(g, cyl(17, 15, 36, 10), woodMat, 0, 0, 18); part(g, cyl(17.6, 17.6, 3, 10), ironMat, 0, 0, 8); part(g, cyl(17.6, 17.6, 3, 10), ironMat, 0, 0, 28); },
    crate(g, r) { part(g, new THREE.BoxGeometry(38, 38, 34), woodMat, 0, 0, 17, r * 0.6); part(g, new THREE.BoxGeometry(40, 6, 36), darkWoodMat, 0, 0, 17, r * 0.6 + 0.78); },
    sacks(g, r) { for (let i = 0; i < 3; i++) { const m = part(g, new THREE.IcosahedronGeometry(14, 1), clothMat, (i - 1) * 16, (rnd(r + i) - 0.5) * 14, 11 + (i === 1 ? 6 : 0)); m.scale.set(1, 0.8, 0.75); } },
    table(g) { part(g, new THREE.BoxGeometry(78, 48, 5), woodMat, 0, 0, 30); [[-32, -18], [32, -18], [-32, 18], [32, 18]].forEach(([a, b]) => part(g, new THREE.BoxGeometry(5, 5, 28), darkWoodMat, a, b, 14)); },
    fence(g) { [-38, 0, 38].forEach(a => part(g, new THREE.BoxGeometry(6, 6, 34), darkWoodMat, a, 0, 17)); part(g, new THREE.BoxGeometry(96, 3, 6), woodMat, 0, 0, 26); part(g, new THREE.BoxGeometry(96, 3, 6), woodMat, 0, 0, 12); },
    lowwall(g) { part(g, new THREE.BoxGeometry(100, 24, 26), stoneMat, 0, 0, 13); },
    cart(g) { part(g, new THREE.BoxGeometry(84, 52, 24), woodMat, 0, 0, 30); [-30, 30].forEach(a => { const w = part(g, new THREE.CylinderGeometry(17, 17, 5, 12), darkWoodMat, a * 0.2, a, 17); w.rotation.x = 0; }); },
    rock(g, r) { const m = part(g, rockGeo, stoneMat, 0, 0, 18, r * 6); m.scale.set(34, 28 + 8 * rnd(r), 26); },
    statue(g) { part(g, new THREE.BoxGeometry(50, 50, 14), stoneMat, 0, 0, 7); part(g, cyl(13, 16, 52, 8), stoneMat, 0, 0, 40); part(g, new THREE.IcosahedronGeometry(11, 0), stoneMat, 0, 0, 73); },
    pillar(g) { part(g, new THREE.BoxGeometry(52, 52, 10), stoneMat, 0, 0, 5); part(g, cyl(20, 20, 110, 12), stoneMat, 0, 0, 65); part(g, new THREE.BoxGeometry(52, 52, 10), stoneMat, 0, 0, 122); },
    chest(g, r) { part(g, new THREE.BoxGeometry(44, 28, 24), woodMat, 0, 0, 12, r * 6); },
    pedestal(g) { part(g, new THREE.BoxGeometry(46, 46, 50), stoneMat, 0, 0, 25); },
    log(g, r) { part(g, cyl(10, 10, 78, 8), darkWoodMat, 0, 0, 10, r * 6).rotation.y = Math.PI / 2; },
    chair(g, r) { part(g, new THREE.BoxGeometry(22, 22, 20), woodMat, 0, 0, 10, r * 6); },
    vase(g) { part(g, cyl(8, 11, 30, 8), clothMat, 0, 0, 15); },
    stump(g) { part(g, cyl(15, 18, 16, 8), darkWoodMat, 0, 0, 8); },
    bookcase(g) { part(g, new THREE.BoxGeometry(92, 26, 84), darkWoodMat, 0, 0, 42); },
    campfire(g, r, x, y) { for (let i = 0; i < 7; i++) { const a = i / 7 * 6.283; const m = part(g, rockGeo, stoneMat, Math.cos(a) * 26, Math.sin(a) * 26, 4); m.scale.set(8, 7, 6); }
      part(g, cyl(4, 4, 44, 6), darkWoodMat, 0, 0, 6, 0.4).rotation.y = Math.PI / 2; part(g, cyl(4, 4, 44, 6), darkWoodMat, 0, 0, 7, -0.9).rotation.y = Math.PI / 2;
      makeFire(x, y, 6, 26, r * 9); },
    brazier(g, r, x, y) { part(g, cyl(5, 7, 36, 6), ironMat, 0, 0, 18); part(g, cyl(22, 12, 12, 10), ironMat, 0, 0, 40); makeFire(x, y, 44, 20, r * 9); },
    torch(g, r, x, y) { part(g, cyl(3, 4, 50, 6), darkWoodMat, 0, 0, 25); makeFire(x, y, 50, 13, r * 9); },
  };
  function placeProps(props) {
    (props || []).forEach((p, i) => {
      const kg = kitMat && (p.kind === 'rock' ? kit['rock' + (1 + (i + p.x * 3 + p.y) % 7)] : kit[KIT_PROP[p.kind]]);
      const b = PROP_BUILD[p.kind]; if (!b && !kg) return;
      const g = new THREE.Group(), x = p.x * CELL + 50, y = -(p.y * CELL + 50);
      g.position.set(x, y, hz(p.x, p.y)); scene.add(g); things.push(g);
      if (kg) { const m = part(g, kg, kitMat, 0, 0, 0, ['bookcase', 'pillar', 'statue', 'table'].includes(p.kind) ? 0 : rnd(i * 3.7 + p.x * 11 + p.y * 7) * 6.28); if (p.kind === 'rock') m.scale.setScalar(1.15); return; }
      b(g, rnd(i * 3.7 + p.x * 11 + p.y * 7), x, y);
    });
  }

  // ── spell effects: a small reusable set, picked by shape and coloured by damage type ─────────────────
  const FX_COL = {
    fire: [0xfff0a0, 0xff8a1a, 0xc2260f], cold: [0xf0faff, 0xa8dcff, 0x5aa7e8], radiant: [0xfffbe0, 0xffd75e, 0xffb52e],
    necrotic: [0x6a4a8a, 0x2b1a3a, 0x0e0812], lightning: [0xffffff, 0xcfe6ff, 0x7fb0ff], acid: [0xe8ff8a, 0x8fe03a, 0x3a7a10],
    poison: [0xc8ff9a, 0x6ac24a, 0x2f5a1a], thunder: [0xeef2ff, 0xb0bcff, 0x6070c8], force: [0xf0e8ff, 0xb08cff, 0x6a42d0],
    psychic: [0xffd0f6, 0xe070d0, 0x8a3090], healing: [0xeaffea, 0x7cff9c, 0xfff2a0], arcane: [0xeeeaff, 0xa8a0ff, 0x6a6ae0],
    bludgeoning: [0xffffff, 0xd8d0c0, 0x9a9080], piercing: [0xffffff, 0xd8d0c0, 0x9a9080], slashing: [0xffffff, 0xd8d0c0, 0x9a9080],
  };
  const DARK = { necrotic: 1 };                         // dark wisps can't glow: they are drawn normally, not added as light
  const PT_VS = `attribute float aSize; attribute vec3 aCol; attribute float aA; varying vec3 vC; varying float vA;
    void main() { vC = aCol; vA = aA; gl_PointSize = aSize; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0); }`;
  const PT_FS = `uniform sampler2D uTex; varying vec3 vC; varying float vA;
    void main() { vec4 t = texture2D(uTex, gl_PointCoord); gl_FragColor = vec4(vC, t.a * vA); }`;
  const effects = [], decals = [];
  function particles(n, dark) {
    const g = new THREE.BufferGeometry();
    g.setAttribute('position', new THREE.BufferAttribute(new Float32Array(n * 3), 3));
    g.setAttribute('aCol', new THREE.BufferAttribute(new Float32Array(n * 3), 3));
    g.setAttribute('aSize', new THREE.BufferAttribute(new Float32Array(n), 1));
    g.setAttribute('aA', new THREE.BufferAttribute(new Float32Array(n), 1));
    const m = new THREE.ShaderMaterial({ vertexShader: PT_VS, fragmentShader: PT_FS, uniforms: { uTex: { value: glowTex } }, transparent: true,
      depthWrite: false, blending: dark ? THREE.NormalBlending : THREE.AdditiveBlending });
    const p = new THREE.Points(g, m); p.frustumCulled = false; p.layers.set(1); scene.add(p);
    return p;
  }
  // ── effect pieces after the looks in ultra-elements (Ian Cadle, MIT), rewritten small for this map ──
  // Its engine draws through its own multi-pass renderer, so nothing is copied: these keep the ideas. A shock
  // ring that grows like a blast wave with a sharp front and a soft wake; a casting circle drawn on the ground
  // while a spell gathers; lightning as a jagged channel with branches that re-strikes down the same path.
  const QUAD_VS = 'varying vec2 vQ; void main() { vQ = position.xy * 2.0; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0); }';
  const groundQuad = new THREE.PlaneGeometry(1, 1);
  function flatMat(fs, uniforms) {
    return new THREE.ShaderMaterial({ vertexShader: QUAD_VS, fragmentShader: fs, uniforms, transparent: true, depthWrite: false, blending: THREE.AdditiveBlending });
  }
  const RING_FS = `uniform vec3 uCol; uniform float uR; uniform float uTh; uniform float uE; varying vec2 vQ;
    void main() { float x = (length(vQ) - uR) / (0.5 * uTh), prof = exp(-x * x * (x > 0.0 ? 6.0 : 0.8));
      gl_FragColor = vec4(uCol * prof * uE + vec3(1.0) * prof * prof * prof * uE * 0.2, 1.0); }`;
  // radius r0 -> r1 following r ~ t^0.4 (a blast wave slows as it spreads); the glow dies away as (1 - x)^3
  function shockRing(c, at, r0, r1, dur, col, power) {
    const u = { uCol: { value: col.clone() }, uR: { value: 0 }, uTh: { value: 0.2 }, uE: { value: 0 } };
    const m = new THREE.Mesh(groundQuad, flatMat(RING_FS, u)); m.position.set(c.x, c.y, 1.6); m.scale.setScalar(r1 * 2.4); m.visible = false; m.layers.set(1); scene.add(m);
    return { end: at + dur, tick(t) { const x = (t - at) / dur; m.visible = x > 0 && x < 1; if (!m.visible) return;
        u.uR.value = (r0 + (r1 - r0) * Math.pow(x, 0.4)) / (r1 * 1.2); u.uTh.value = 0.30 * (0.5 + 0.5 * x); u.uE.value = power * Math.pow(1 - x, 3); },
      done() { scene.remove(m); m.material.dispose(); } };
  }
  const SIGIL_FS = `uniform vec3 uCol; uniform float uRot; uniform float uN; uniform float uDraw; uniform float uA; varying vec2 vQ;
    float ln(float d, float w) { return smoothstep(w, 0.0, abs(d)); }
    void main() { float r = length(vQ); if (r > 1.0) discard; float a = atan(vQ.y, vQ.x), w = 0.016, s = 0.0;
      s += ln(r - 0.95, w) + ln(r - 0.84, w * 0.7) + ln(r - 0.40, w);
      float k = (a + uRot) / 6.2832 * 28.0, h = fract(sin(floor(k) * 91.7) * 4375.5);                 // marks round the rim
      s += step(0.86, r) * step(r, 0.93) * step(0.3, h) * ln(fract(k) - 0.5, 0.1 + 0.22 * h) * 0.8;
      float sec = 6.2832 / uN, inr = 0.84 * cos(sec * 0.5);                                         // two turning figures inside
      s += (ln(r * cos(mod(a - uRot * 0.6, sec) - sec * 0.5) - inr, w) + ln(r * cos(mod(a + uRot * 0.6 + sec * 0.5, sec) - sec * 0.5) - inr, w)) * step(r, 0.85);
      float glow = exp(-abs(r - 0.95) * 16.0) * 0.3 + exp(-r * 3.0) * 0.12;
      float pen = step(fract((a + 3.1416) / 6.2832), uDraw);                                        // drawn round, like a pen
      gl_FragColor = vec4((uCol * (s * 1.2 + glow) + vec3(1.0) * s * s * s * 0.5) * pen * uA, 1.0); }`;
  const SIGIL_N = { fire: 3, cold: 6, lightning: 4, thunder: 4, radiant: 8, healing: 8, necrotic: 5, poison: 5, acid: 5, psychic: 7, force: 4 };
  // shown from the moment the spell is called until it lands: `lead` seconds of gathering before t = 0
  function sigil(c, radius, col, type, lead, hold) {
    const u = { uCol: { value: col.clone() }, uRot: { value: 0 }, uN: { value: SIGIL_N[type] || 5 }, uDraw: { value: 0 }, uA: { value: 0 } };
    const m = new THREE.Mesh(groundQuad, flatMat(SIGIL_FS, u)); m.position.set(c.x, c.y, 1.2); m.scale.setScalar(radius * 2); m.layers.set(1); scene.add(m);
    return { end: hold + 0.5, tick(t) { const g = Math.min(1, Math.max(0, (t + lead) / Math.max(0.15, lead * 0.8)));
        u.uDraw.value = g; u.uRot.value = (t + lead) * 0.9; u.uA.value = (t < hold ? 0.55 + 0.45 * g : Math.max(0, 1 - (t - hold) / 0.5)) * 0.6; m.visible = u.uA.value > 0.001; },
      done() { scene.remove(m); m.material.dispose(); } };
  }
  // Lightning after Reed & Wyvill: the straight line a -> b pushed sideways by several octaves of lattice noise
  // (each octave is one level of midpoint displacement), pinned at both ends. Branches leave the channel and
  // wander with a free tip. A re-strike keeps the channel and redraws the branches.
  const eye = new THREE.Vector3(0, 0, 1);                 // toward the viewer (set with the view), so ribbons face them
  const BOLT_FS = 'uniform vec3 uCol; uniform float uE; varying float vV; void main() { float k = 1.0 - abs(vV); gl_FragColor = vec4(uCol * k * k * uE, 1.0); }';
  const BOLT_VS = 'attribute float aV; varying float vV; void main() { vV = aV; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0); }';
  function boltPath(a, b, seed, segs, jag, free) {
    const d = b.clone().sub(a), L = d.length(), dir = d.clone().normalize();
    const u = new THREE.Vector3().crossVectors(dir, Math.abs(dir.z) < 0.9 ? new THREE.Vector3(0, 0, 1) : new THREE.Vector3(1, 0, 0)).normalize(), v = new THREE.Vector3().crossVectors(dir, u);
    const h = (i, k) => rnd(i * 12.9 + k * 78.2 + seed * 3.3) * 2 - 1;
    const noise = (x, k) => { const i = Math.floor(x), f = x - i; return h(i, k) * (1 - f) + h(i + 1, k) * f; };
    const out = [];
    for (let i = 0; i <= segs; i++) {
      const t = i / segs, env = Math.sqrt(Math.sin(Math.PI * (free ? t / 2 : t)));
      let n1 = 0, n2 = 0, g = 1;
      for (let k = 0; k < 6; k++) { n1 += g * noise(t * 2 * (1 << k) + k * 17.0, k); n2 += g * noise(t * 2 * (1 << k) + k * 31.0, k + 9); g *= 0.55; }
      out.push(a.clone().addScaledVector(d, t).addScaledVector(u, n1 * L * jag * env).addScaledVector(v, n2 * L * jag * env));
    }
    return out;
  }
  function bolt(a, b, at, col, width) {
    const strands = 7, SEG = [72, 18, 18, 18, 18, 18, 18], total = SEG.reduce((x, y) => x + y, 0);
    const mk = (w, c, e) => {
      const g = new THREE.BufferGeometry();
      g.setAttribute('position', new THREE.BufferAttribute(new Float32Array(total * 6 * 3), 3));
      g.setAttribute('aV', new THREE.BufferAttribute(new Float32Array(total * 6), 1));
      const m = new THREE.Mesh(g, new THREE.ShaderMaterial({ vertexShader: BOLT_VS, fragmentShader: BOLT_FS, uniforms: { uCol: { value: c }, uE: { value: 0 } },
        transparent: true, depthWrite: false, depthTest: false, blending: THREE.AdditiveBlending, side: THREE.DoubleSide }));
      m.frustumCulled = false; m.visible = false; m.renderOrder = 5; scene.add(m); return { m, w, e };
    };
    const glow = mk(width * 5, col.clone(), 0.55); glow.m.layers.set(1);
    const core = mk(width, new THREE.Color(1, 1, 1).lerp(col, 0.25), 1.6);
    const seed = Math.random() * 1000; let struck = -1;
    function build(n) {
      const main = boltPath(a, b, seed, SEG[0], 0.085, false), paths = [[main, 1]];
      const L = a.distanceTo(b), dir = b.clone().sub(a).normalize();
      for (let k = 1; k < strands; k++) {                  // branches: from a point on the channel, off to one side
        const r = (j) => rnd(seed + n * 7.7 + k * 13.1 + j), from = main[Math.floor((0.12 + 0.7 * r(1)) * SEG[0])];
        const off = new THREE.Vector3(r(2) - 0.5, r(3) - 0.5, r(4) - 0.5).normalize().multiplyScalar(0.8).add(dir).normalize();
        paths.push([boltPath(from, from.clone().addScaledVector(off, L * (0.14 + 0.22 * r(5))), seed + k * 5 + n, SEG[k], 0.16, true), 0.45]);
      }
      for (const layer of [glow, core]) {
        const pos = layer.m.geometry.attributes.position, av = layer.m.geometry.attributes.aV; let o = 0;
        for (const [pts, thin] of paths) for (let i = 0; i < pts.length - 1; i++) {
          const p = pts[i], q = pts[i + 1], side = new THREE.Vector3().subVectors(q, p).cross(eye).normalize().multiplyScalar(layer.w * thin * 0.5);
          const c = [[p, -1], [q, -1], [q, 1], [p, -1], [q, 1], [p, 1]];
          for (const [w, sgn] of c) { pos.setXYZ(o, w.x + side.x * sgn, w.y + side.y * sgn, w.z + side.z * sgn); av.setX(o, sgn); o++; }
        }
        pos.needsUpdate = av.needsUpdate = true;
      }
    }
    return { end: at + 0.75, tick(t) { const x = t - at, on = x > 0 && x < 0.75; glow.m.visible = core.m.visible = on; if (!on) return;
        const n = Math.min(3, Math.floor(x / 0.09));        // four strokes down the same channel, then the glow cools
        if (n !== struck) { struck = n; build(n); }
        const flick = x < 0.36 ? 0.55 + 0.45 * Math.pow(1 - (x % 0.09) / 0.09, 2) : Math.max(0, 1 - (x - 0.36) / 0.39);
        glow.m.material.uniforms.uE.value = glow.e * flick; core.m.material.uniforms.uE.value = core.e * flick * (x < 0.36 ? 1 : flick); },
      done() { for (const l of [glow, core]) { scene.remove(l.m); l.m.geometry.dispose(); l.m.material.dispose(); } } };
  }
  const cellPos = (c, z) => new THREE.Vector3(c[0] * CELL + 50, -(c[1] * CELL + 50), (z === undefined ? 40 : z) + hz(c[0], c[1]));
  // Each effect is a list of particles with a start time, a life, a start and a velocity; one update moves them all.
  function effect(ev, t0) {
    const cols = (FX_COL[ev.type] || FX_COL.arcane).map(c => new THREE.Color(c)), dark = !!DARK[ev.type];
    const a = cellPos(ev.from), b = cellPos(ev.to), size = Math.max(1, ev.size || 3) * CELL;
    const P = [];      // {t, life, p:Vector3, v:Vector3, s, c}
    const add = (t, life, p, v, s, c) => P.push({ t, life, p, v, s, c: cols[c] || cols[1] });
    const R = () => Math.random() - 0.5;
    let end = 0, landAt = 0;
    const travel = Math.max(0.25, a.distanceTo(b) / 1400);
    function burstAt(c, t, r) {
      for (let i = 0; i < 340; i++) {
        const d = new THREE.Vector3(R(), R(), Math.random() * 0.8).normalize().multiplyScalar(r * (0.6 + 0.6 * Math.random()) / 0.7);
        add(t + Math.random() * 0.08, 0.5 + 0.4 * Math.random(), c.clone(), d, 16 + 30 * Math.random(), (i % 3));
      }
      for (let i = 0; i < 26; i++) {                         // the fireball itself: big soft blooms that swell and fade
        const ang = Math.random() * 6.283, rr = r * 0.75 * Math.sqrt(Math.random());
        add(t + Math.random() * 0.1, 0.45 + 0.35 * Math.random(), c.clone().add(new THREE.Vector3(Math.cos(ang) * rr, Math.sin(ang) * rr, 0)), new THREE.Vector3(R() * 30, R() * 30, 50), r * (0.26 + 0.22 * Math.random()), i % 2);
      }
      for (let i = 0; i < 30; i++) add(t + 0.15 + Math.random() * 0.3, 1.2 + Math.random(), c.clone().add(new THREE.Vector3(R() * r, R() * r, 0)), new THREE.Vector3(R() * 20, R() * 20, 40 + 40 * Math.random()), 18 + 14 * Math.random(), 2);
      end = Math.max(end, t + 1.6);
    }
    const shape = ev.shape || 'projectile';
    if (shape === 'projectile') {
      const dir = b.clone().sub(a);
      for (let i = 0; i < 70; i++) {                       // the bright head and its trail
        const f = i / 70, t = f * travel;
        add(t, 0.35, a.clone().addScaledVector(dir, f), new THREE.Vector3(R() * 30, R() * 30, R() * 30), 22 - 8 * Math.random(), i % 3);
        if (i % 3 === 0) add(t, 0.12, a.clone().addScaledVector(dir, f), dir.clone().multiplyScalar(1 / travel), 70, 0);      // the glowing head
      }
      landAt = travel; end = travel + 0.4;
      if (ev.then === 'burst') burstAt(b, travel, size);
      else for (let i = 0; i < 40; i++) add(travel, 0.45, b.clone(), new THREE.Vector3(R(), R(), Math.random()).normalize().multiplyScalar(160), 14, i % 3);
    } else if (shape === 'beam') {
      const dir = b.clone().sub(a);
      for (let i = 0; i < 220; i++) { const f = Math.random(); add(f * 0.12, 0.55 + 0.3 * Math.random(), a.clone().addScaledVector(dir, f).add(new THREE.Vector3(R() * 6, R() * 6, R() * 6)), new THREE.Vector3(R() * 14, R() * 14, R() * 14), 10 + 10 * Math.random(), i % 3); }
      landAt = 0.12; end = 0.9;
      for (let i = 0; i < 40; i++) add(0.12, 0.4, b.clone(), new THREE.Vector3(R(), R(), Math.random()).normalize().multiplyScalar(140), 12, i % 3);
    } else if (shape === 'burst') {
      burstAt(b, 0, size); landAt = 0;
    } else if (shape === 'cone' || shape === 'line') {
      const dir = b.clone().sub(a); dir.z = 0; if (dir.lengthSq() < 1) dir.set(0, -1, 0); dir.normalize();
      const side = new THREE.Vector3(-dir.y, dir.x, 0);
      for (let i = 0; i < 300; i++) {
        const spread = shape === 'cone' ? (Math.random() - 0.5) * 0.93 : 0;     // about 53 degrees
        const d = dir.clone().applyAxisAngle(new THREE.Vector3(0, 0, 1), spread);
        const off = shape === 'line' ? side.clone().multiplyScalar(R() * CELL * 0.8) : new THREE.Vector3();
        const speed = size / 0.55 * (0.75 + 0.35 * Math.random());
        add(Math.random() * 0.35, 0.55, a.clone().add(off), d.multiplyScalar(speed).add(new THREE.Vector3(0, 0, R() * 40)), 14 + 18 * Math.random(), i % 3);
      }
      landAt = 0.3; end = 1.1;
    } else if (shape === 'aura') {
      for (let i = 0; i < 260; i++) {
        const ang = Math.random() * 6.283, r = size * (0.25 + 0.75 * Math.sqrt(Math.random()));
        const p = b.clone().add(new THREE.Vector3(Math.cos(ang) * r, Math.sin(ang) * r, -30 + 60 * Math.random()));
        add(Math.random() * 1.6, 0.9 + 0.6 * Math.random(), p, new THREE.Vector3(-Math.sin(ang) * 90, Math.cos(ang) * 90, 25), 14 + 14 * Math.random(), i % 3);
      }
      landAt = 0; end = 2.8;
    } else {                                                  // touch / glow: light rising round the target
      for (let i = 0; i < 120; i++) { const ang = Math.random() * 6.283, r = 18 + 22 * Math.random();
        add(Math.random() * 0.8, 0.8 + 0.4 * Math.random(), b.clone().add(new THREE.Vector3(Math.cos(ang) * r, Math.sin(ang) * r, -35)), new THREE.Vector3(-Math.sin(ang) * 40, Math.cos(ang) * 40, 90 + 40 * Math.random()), 12 + 10 * Math.random(), i % 3); }
      landAt = 0.3; end = 1.6;
    }
    // the pieces above, by shape and damage type
    const extra = [], lead = Math.max(0, t0 - performance.now() / 1000), flat = (v) => new THREE.Vector3(v.x, v.y, 0);
    const lit = ev.type === 'lightning';
    if (shape === 'burst' || (shape === 'projectile' && ev.then === 'burst')) {
      if (!dark) { extra.push(shockRing(flat(b), landAt, size * 0.15, size * 1.15, 0.7, cols[1], 0.8)); if (ev.type === 'thunder' || ev.type === 'force') extra.push(shockRing(flat(b), landAt + 0.12, size * 0.1, size * 1.4, 0.9, cols[0], 0.5)); }
      extra.push(sigil(flat(b), size, cols[1], ev.type, lead, landAt));
      if (lit) extra.push(bolt(b.clone().setZ(1100), flat(b), landAt, cols[1], 7));
    } else if (shape === 'aura') extra.push(sigil(flat(b), size, cols[1], ev.type, lead, 2.2));
    else if (shape === 'touch' || shape === 'glow') extra.push(sigil(flat(b), CELL * 0.6, cols[1], ev.type, lead, 1.0));
    else if (shape === 'projectile' && !dark) extra.push(shockRing(flat(b), landAt, 8, CELL * 0.7, 0.45, cols[1], 1.2));
    if (lit && (shape === 'line' || shape === 'beam' || shape === 'projectile')) {
      const dir = b.clone().sub(a); if (shape === 'line') { dir.z = 0; if (dir.lengthSq() < 1) dir.set(0, -1, 0); dir.normalize().multiplyScalar(size); }
      extra.push(bolt(a, a.clone().add(dir), shape === 'projectile' ? Math.max(0, landAt - 0.1) : 0.05, cols[1], 6));
    }
    if (shape === 'cone' || shape === 'line') extra.push(sigil(flat(a), CELL * 0.55, cols[1], ev.type, lead, 0.5));
    for (const x of extra) end = Math.max(end, x.end);
    const pts = particles(P.length, dark);
    const flash = new THREE.Sprite(new THREE.SpriteMaterial({ map: glowTex, color: cols[1], transparent: true, blending: dark ? THREE.NormalBlending : THREE.AdditiveBlending, depthWrite: false, opacity: 0 }));
    flash.position.copy(shape === 'cone' || shape === 'line' ? a : b); flash.layers.set(1); scene.add(flash);
    const light = pool[pool.length - 1 - (effects.length % 3)];
    const fx = { ev, t0, P, pts, flash, light, end, landAt, decal: false, extra,
      done() { for (const x of extra) x.done(); scene.remove(pts); pts.geometry.dispose(); pts.material.dispose(); scene.remove(flash); flash.material.dispose(); } };
    effects.push(fx);
    return fx;
  }
  function tickEffect(fx, now) {
    for (const x of fx.extra) x.tick(now - fx.t0);
    const t = now - fx.t0, g = fx.pts.geometry, pos = g.attributes.position, col = g.attributes.aCol, sz = g.attributes.aSize, al = g.attributes.aA;
    const dpr = 2.3 * renderer.domElement.height / Math.max(1, cam.top - cam.bottom);    // sizes are in map units, so effects scale with zoom
    fx.P.forEach((q, i) => {
      const k = (t - q.t) / q.life;
      if (k < 0 || k > 1) { al.setX(i, 0); return; }
      const e = k * q.life;
      pos.setXYZ(i, q.p.x + q.v.x * e, q.p.y + q.v.y * e, q.p.z + q.v.z * e * (1 - 0.3 * k));
      col.setXYZ(i, q.c.r, q.c.g, q.c.b); sz.setX(i, q.s * dpr * (1 - 0.5 * k)); al.setX(i, Math.sin(Math.PI * Math.min(1, k * 1.3)) * 0.95);
    });
    pos.needsUpdate = col.needsUpdate = sz.needsUpdate = al.needsUpdate = true;
    const lt = t - fx.landAt, fl = lt > 0 ? Math.max(0, 1 - lt / 0.6) : 0;
    const sweep = fx.ev.shape === 'cone' || fx.ev.shape === 'line' || fx.ev.shape === 'aura';      // these have no single blast: a small flare at the caster
    fx.flash.material.opacity = fl * (sweep ? 0.4 : 0.42);
    fx.flash.scale.setScalar((sweep ? 2.2 : Math.min(6, Math.max(1, fx.ev.size || 3)) * (1.5 + 1.2 * lt)) * CELL);
    if (lt > 0 && fl > 0 && !DARK[fx.ev.type]) { fx.light.position.copy(fx.flash.position); fx.light.position.z = 80; fx.light.color.copy(fx.flash.material.color); fx.light.intensity = (sweep ? 700 : 1500) * fl; fx.light.distance = 700; fx.lit = true; }
    if (lt > 0 && !fx.decal) { fx.decal = true; leaveMark(fx.ev); const w = cellPos(fx.ev.to, 0); splash(w.x, -w.y, 1.8); }
    return t < fx.end;
  }
  // A light mark where an effect lands (scorch, frost, acid), fading after a few rounds.
  const MARK = { fire: 0x1a0e08, cold: 0xdaf0ff, acid: 0x6a8a1a, lightning: 0x221a14, necrotic: 0x1a1020, radiant: 0xfff0b0 };
  function leaveMark(ev) {
    if (!MARK[ev.type] || ['touch', 'glow', 'aura'].includes(ev.shape)) return;
    const big = ev.then === 'burst' || ev.shape === 'burst', r = big ? Math.max(1, ev.size || 3) * CELL : CELL * 0.6;
    const m = new THREE.Mesh(new THREE.PlaneGeometry(r * 2, r * 2), new THREE.MeshBasicMaterial({ map: glowTex, color: MARK[ev.type], transparent: true,
      opacity: ev.type === 'cold' || ev.type === 'radiant' ? 0.45 : 0.6, depthWrite: false,
      blending: ev.type === 'cold' || ev.type === 'radiant' ? THREE.AdditiveBlending : THREE.NormalBlending }));
    if (ev.shape === 'cone' || ev.shape === 'line') {
      const a = cellPos(ev.from, 0), b = cellPos(ev.to, 0), d = b.clone().sub(a).setZ(0).normalize().multiplyScalar(Math.max(1, ev.size || 3) * CELL * 0.5);
      m.position.copy(a).add(d); m.scale.set(ev.shape === 'line' ? 0.5 : 0.9, 0.9, 1);
    } else m.position.copy(cellPos(ev.to, 0));
    m.position.z = 0.8; m.rotation.z = Math.random() * 6.28;
    scene.add(m); decals.push({ m, born: performance.now() / 1000, base: m.material.opacity });
    while (decals.length > 14) { const o = decals.shift(); scene.remove(o.m); o.m.geometry.dispose(); o.m.material.dispose(); }
  }
  // ── the spell engine: ultra-elements (Ian Cadle, MIT), hosted by ue/host.js and built into spellfx.js ──
  // Off unless the game asks for it (setFx). Its spells are drawn into the map's picture between the scene and the
  // finishing pass; a spell it has no match for, or any failure, falls back to the effects above.
  const UE = {            // damage type -> shape -> [spell, form]; '*' is any other shape
    fire: { '*': ['fire', 'Fireball'] },
    cold: { '*': ['ice', 'Glacial Spike'], burst: ['absolute-zero', ''], aura: ['blizzard', ''] },
    lightning: { '*': ['lightning', 'Thunderstrike'], line: ['lightning', 'Chain Arc'], beam: ['lightning', 'Chain Arc'] },
    radiant: { '*': ['light', 'Radiant Lance'], burst: ['light', 'Judgment'] },
    acid: { '*': ['acid', 'Toxic Bloom'], burst: ['acid', 'Corrosion Cloud'], aura: ['acid', 'Corrosion Cloud'] },
    poison: { '*': ['acid', 'Corrosion Cloud'] },
    force: { '*': ['arcane', 'Arcane Barrage'] }, arcane: { '*': ['arcane', 'Arcane Barrage'] }, psychic: { '*': ['arcane', 'Arcane Barrage'] },
    necrotic: { '*': ['black-flame', ''] },
    thunder: { '*': ['wind', 'Wind Slash'] },
  };
  function engineOff(e) { try { engine && engine.dispose(); } catch (_) {} engine = null; engineState = 'failed'; try { console.warn('spell engine off:', e && e.message || e); } catch (_) {} }
  function engineSync() {
    if (!engine || !post) return;
    try {
      engine.resize(post.w, post.h);
      engine.setView(new THREE.Matrix4().multiplyMatrices(cam.projectionMatrix, cam.matrixWorldInverse), eye);
    } catch (e) { engineOff(e); }
  }
  function engineLook() {
    if (!engine) return;
    try {
      const sc = new THREE.Color(mood.sun).multiplyScalar(mood.si / Math.PI), am = new THREE.Color(mood.sky).multiplyScalar(mood.hi * 0.5 / Math.PI);
      engine.setLook({ zen: new THREE.Color(...mood.zen), hor: new THREE.Color(...mood.hor), ground: new THREE.Color(mood.gnd).multiplyScalar(0.3),
        sun: new THREE.Vector3(mood.dir[0], mood.dir[1], mood.dir[2]).normalize(), sunColor: sc, ambient: am, gain: UE_GAIN });
      if (!engine.active()) engine.setCentre(W / 2, -H / 2);
      engine.setBodies(bodies);
    } catch (e) { engineOff(e); }
  }
  const UE_GAIN = 1;      // the engine's brightness against the map's
  function setFx(mode) {
    engineWant = mode === 'engine';
    if (!engineWant || engineState) return;
    engineState = 'loading';
    let url; try { url = new URL('spellfx.js', import.meta.url).href; } catch (_) { engineState = 'failed'; return; }
    import(url).then((mod) => {
      if (dead || postBad) { engineState = 'failed'; return; }
      sizePost();                         // from now on the scene's picture keeps its depth
      engine = mod.createSpellEngine(renderer, { centre: { x: W / 2, y: -H / 2 } });
      engineState = 'on'; engineSync(); engineLook(); draw();
    }).catch(engineOff);
  }
  function castEngine(ev, startsIn) {
    const m = UE[ev.type], pick = m && (m[ev.shape === 'projectile' && ev.then === 'burst' ? 'projectile' : ev.shape] || m['*']);
    if (!pick || !engine) return false;
    const low = ev.shape === 'burst' || ev.shape === 'aura';
    const wide = low || ev.then === 'burst';                 // an area spell: sized to its radius (squares -> metres)
    const a = cellPos(ev.from, 80), b = cellPos(ev.to, low ? 0 : 60);
    if (a.distanceTo(b) < 20) a.z += 260;                    // cast on one's own square: it comes down from above
    const fallback = () => { effect(ev, performance.now() / 1000); draw(); };
    setTimeout(() => {
      if (!engine) return fallback();
      engine.cast(pick[0], pick[1], a, b, { radius: wide ? Math.max(1, ev.size || 3) * 1.5 : 0 }).then((c) => { if (!c) fallback(); else draw(); }, fallback);
      draw();
    }, Math.max(0, startsIn || 0) * 1000);
    setTimeout(() => { if (dead) return; leaveMark(ev); const w = cellPos(ev.to, 0); splash(w.x, -w.y, 1.8); draw(); }, (Math.max(0, startsIn || 0) + 1.4) * 1000);
    return true;
  }
  function play(ev, startsIn) {          // startsIn: seconds from now (screens share the moment through the table's clock)
    if (!ev || ev.k !== 'spell') return;
    if (!(engine && castEngine(ev, startsIn))) effect(ev, performance.now() / 1000 + Math.max(0, startsIn || 0));
    draw();
  }

  // ── standees: an acrylic-style token with the portrait on front and back, in a round coloured base ──
  // The map's squares and the SVG stay the truth (taps, rings, HP bars); this only draws the pieces, and
  // moves them with springs: a hop when they move, a lean and lag while dragged, a shake and flash when hit.
  const SIDE_COL = { pc: 0x2fa84f, ally: 0x3a7bd5, enemy: 0xc43a2f };
  // A piece is a printed card with a rounded top, standing in a black plastic base: a clip in its side's colour
  // (green hero, blue friend, red foe) holds the card, and the base carries its label on the sloped front.
  const STAND_W = 72, STAND_H = 190;     // tall, because the map is seen from well above and height is foreshortened
  const CARD_Z = 9, ARCH = (STAND_W / 2) / LEAN;      // the arch is drawn tall so it looks round once foreshortened
  const TEX_W = 144, TEX_H = 384, KX = TEX_W / STAND_W, KY = TEX_H / (STAND_H * LEAN);     // canvas pixels per pixel seen
  const picCache = {};
  function picFor(name, label, url, col) {
    const key = (url || '') + '|' + name + '|' + col;
    if (picCache[key]) return picCache[key];
    const c = document.createElement('canvas'); c.width = TEX_W; c.height = TEX_H;
    const g = c.getContext('2d');
    const M = 5, ix = M * KX, iy = M * KY, iw = TEX_W - 2 * ix, ih = TEX_H - 2 * iy, ry = (iw / 2) * (KY / KX);
    const inside = () => { g.beginPath(); g.moveTo(ix, iy + ih); g.lineTo(ix, iy + ry); g.ellipse(ix + iw / 2, iy + ry, iw / 2, ry, 0, Math.PI, 0); g.lineTo(ix + iw, iy + ih); g.closePath(); };
    const paint = (img) => {
      g.fillStyle = '#eadfc6'; g.fillRect(0, 0, TEX_W, TEX_H);                       // the card's paper
      for (let i = 0; i < 260; i++) { g.fillStyle = 'rgba(90,70,40,' + (0.03 + 0.05 * rnd(i * 3.1)) + ')'; g.fillRect(rnd(i) * TEX_W, rnd(i + 0.5) * TEX_H, 2, 2 * KY / KX); }
      g.save(); inside(); g.clip();
      g.fillStyle = '#' + new THREE.Color(col).multiplyScalar(0.5).getHexString(); g.fillRect(0, 0, TEX_W, TEX_H);
      if (img) {      // the picture covers the card in its true shape; a square one loses only a sliver at the sides
        const sc = Math.max((iw / KX) / img.width, (ih / KY) / img.height), w = img.width * sc * KX, h = img.height * sc * KY;
        g.drawImage(img, ix + (iw - w) / 2, iy + (ih - h) * 0.3, w, h);
      } else {
        g.translate(TEX_W / 2, iy + ih * 0.5); g.scale(1, KY / KX); g.fillStyle = '#fff'; g.font = 'bold ' + ((label || '?').length > 2 ? 50 : 70) + 'px Georgia, serif';
        g.textAlign = 'center'; g.textBaseline = 'middle'; g.fillText(label || '?', 0, 0);
      }
      g.restore();
      // ink on board, not a screen: the print takes the paper's warmth and tooth, fades a little toward the rim,
      // and the cut edge is scuffed pale where the top layer has worn
      g.save(); inside(); g.clip();
      g.globalCompositeOperation = 'multiply'; g.fillStyle = '#efe2c4'; g.fillRect(0, 0, TEX_W, TEX_H);
      g.globalCompositeOperation = 'source-over';
      for (let i = 0; i < 2600; i++) {
        const a = rnd(i * 1.7 + 3), lt = rnd(i * 0.91) > 0.5;
        g.fillStyle = lt ? 'rgba(255,246,225,' + (0.03 + 0.09 * a) + ')' : 'rgba(50,34,16,' + (0.03 + 0.08 * a) + ')';
        g.fillRect(rnd(i + 0.2) * TEX_W, rnd(i * 2.3 + 0.7) * TEX_H, 1 + (i % 7 === 0 ? 5 * a : 0), (1 + (i % 11 === 0 ? 3 * a : 0)) * KY / KX);
      }
      const vg = g.createRadialGradient(TEX_W / 2, TEX_H / 2, TEX_W * 0.2, TEX_W / 2, TEX_H / 2, TEX_H * 0.62);
      vg.addColorStop(0, 'rgba(60,40,20,0)'); vg.addColorStop(1, 'rgba(60,40,20,.28)'); g.fillStyle = vg; g.fillRect(0, 0, TEX_W, TEX_H);
      g.restore();
      inside(); g.strokeStyle = 'rgba(40,28,14,.6)'; g.lineWidth = 2; g.stroke();
      for (let i = 0; i < 90; i++) {                    // wear: pale nicks along the outer cut and into the print's border
        const side = i % 4, u = rnd(i * 5.3), w = 2 + 5 * rnd(i * 1.3), h = (2 + 7 * rnd(i * 2.9)) * KY / KX;
        const x = side === 0 ? rnd(i) * 5 : side === 1 ? TEX_W - 5 - rnd(i) * 4 : u * TEX_W, y = side < 2 ? u * TEX_H : side === 2 ? TEX_H - h - rnd(i) * 8 : rnd(i) * 40 * (0.3 + Math.abs(u - 0.5) * 3);
        g.fillStyle = 'rgba(250,244,230,' + (0.25 + 0.5 * rnd(i * 7.7)) + ')'; g.fillRect(x, y, w, h);
      }
    };
    paint(null);
    const tex = new THREE.CanvasTexture(c); tex.colorSpace = THREE.SRGBColorSpace; tex.anisotropy = 4;
    const both = { back: tex, front: tex };
    if (url) { const img = new Image(); img.onload = () => { paint(img); tex.needsUpdate = true; draw(); }; img.src = url; }
    picCache[key] = both;
    return both;
  }
  const cardGeo = (() => {
    const sh = new THREE.Shape(), w = STAND_W / 2;
    sh.moveTo(-w, 0); sh.lineTo(w, 0); sh.lineTo(w, STAND_H - ARCH); sh.absellipse(0, STAND_H - ARCH, w, ARCH, 0, Math.PI, false, 0); sh.lineTo(-w, 0);
    // thick board with a slightly pressed edge; across its thickness the cut shows the layers (paper, grey core, paper)
    const TH = 7, geo = new THREE.ExtrudeGeometry(sh, { depth: TH, bevelEnabled: true, bevelThickness: 1, bevelSize: 1, bevelSegments: 2, curveSegments: 18 });
    const pos = geo.attributes.position, uv = geo.attributes.uv, sides = geo.groups[1];
    for (let i = 0; i < pos.count; i++) uv.setXY(i, (pos.getX(i) + w) / STAND_W, pos.getY(i) / STAND_H);
    for (let i = sides.start; i < sides.start + sides.count; i++) uv.setXY(i, (pos.getZ(i) + 1) / (TH + 2), 0.5);
    geo.rotateX(Math.PI / 2); geo.translate(0, TH / 2, CARD_Z);        // stand it up: faces front and back, thickness front to back
    return geo;
  })();
  const baseGeo = (() => {               // a wedge: sloped front (group 0, carries the label), the rest plain (group 1)
    const A = [-33, -26, 0], B = [33, -26, 0], C = [-29, -11, 16], D = [29, -11, 16], E = [-29, 11, 16], F = [29, 11, 16], G = [-33, 14, 0], H = [33, 14, 0];
    const v = [], uv = [], quad = (a, b, c, d, tex) => { v.push(...a, ...b, ...c, ...a, ...c, ...d); uv.push(...(tex ? [0, 0, 1, 0, 1, 1, 0, 0, 1, 1, 0, 1] : new Array(12).fill(0))); };
    quad(A, B, D, C, true); quad(C, D, F, E); quad(E, F, H, G); quad(A, C, E, G); quad(B, H, F, D);
    const geo = new THREE.BufferGeometry(); geo.setAttribute('position', new THREE.Float32BufferAttribute(v, 3)); geo.setAttribute('uv', new THREE.Float32BufferAttribute(uv, 2));
    geo.addGroup(0, 6, 0); geo.addGroup(6, 24, 1); geo.computeVertexNormals(); return geo;
  })();
  const clipGeo = new THREE.BoxGeometry(36, 9, 13), plasticMat = new THREE.MeshStandardMaterial({ color: 0x19191b, roughness: 0.45, metalness: 0.1 });
  const canvasTex = (w, h, fn) => { const c = document.createElement('canvas'); c.width = w; c.height = h; fn(c.getContext('2d')); const t = new THREE.CanvasTexture(c); return t; };
  const boardEdge = canvasTex(16, 4, g => {         // the cut edge of the board
    g.fillStyle = '#b9ad98'; g.fillRect(0, 0, 16, 4); g.fillStyle = '#f1e9d6'; g.fillRect(0, 0, 4, 4); g.fillRect(12, 0, 4, 4);
    g.fillStyle = '#a2957f'; g.fillRect(7, 0, 1, 4); g.fillRect(10, 0, 1, 4);
  }); boardEdge.colorSpace = THREE.SRGBColorSpace;
  const paperBump = canvasTex(128, 128, g => {      // the tooth of uncoated paper: fine grain and a few fibres
    g.fillStyle = '#808080'; g.fillRect(0, 0, 128, 128);
    for (let i = 0; i < 5000; i++) { const v = Math.floor(90 + 80 * rnd(i * 1.37)); g.fillStyle = 'rgb(' + v + ',' + v + ',' + v + ')'; g.fillRect(rnd(i) * 128, rnd(i + 0.31) * 128, 1 + (i % 9 === 0 ? 6 * rnd(i * 3.3) : 0), 1); }
  }); paperBump.wrapS = paperBump.wrapT = THREE.RepeatWrapping; paperBump.repeat.set(3, 6);
  const paperMat = new THREE.MeshStandardMaterial({ map: boardEdge, roughness: 0.95 });
  let camTurn = 0, rise = LEAN;
  const standees = {};       // id -> {grp, card, base, x, y, hop, shake, tiltX, tiltY, vx, vy, lift, mats}
  // whose turn it is, who is picked, who has a condition: a bright band on the ground round the base, not a circle
  // drawn over the piece
  const ringGeos = [new THREE.RingGeometry(31, 38, 48), new THREE.RingGeometry(40, 45, 48)];
  const ringMesh = (i) => { const m = new THREE.Mesh(ringGeos[i], new THREE.MeshBasicMaterial({ transparent: true, opacity: 0.95, depthWrite: false, toneMapped: false })); m.position.z = 1.5 + i * 0.2; m.visible = false; m.layers.set(1); m.renderOrder = 2; return m; };
  function setTokens(list) {
    bodies = (list || []).filter(t => !t.down).map(t => ({ x: t.x * CELL + 50, y: -(t.y * CELL + 50), z: hz(t.x, t.y), r: 26, h: 110 }));
    if (engine) try { engine.setBodies(bodies); } catch (_) {}
    const seen = {};
    (list || []).forEach(t => {
      seen[t.id] = 1;
      const col = t.down ? 0x666666 : (SIDE_COL[t.kind] || SIDE_COL.enemy);
      let s = standees[t.id];
      const wx = t.x * CELL + 50, wy = -(t.y * CELL + 50);
      if (!s) {
        const grp = new THREE.Group(), edge = new THREE.MeshStandardMaterial({ color: col, roughness: 0.35, metalness: 0.1 });
        // the portrait glows a little by itself, so it reads at night and in shadow, like a printed sticker would not
        const face = new THREE.MeshStandardMaterial({ roughness: 0.96, metalness: 0, bumpMap: paperBump, bumpScale: 1.2, emissive: 0xffffff, emissiveIntensity: 0.2 }), faceF = face;
        const card = new THREE.Mesh(cardGeo, [face, paperMat]);      // the print on both faces, bare paper round the edge
        const base = new THREE.Mesh(baseGeo, [plasticMat, plasticMat]);   // plain base: the card already says who it is
        const rim = new THREE.Mesh(clipGeo, edge); rim.position.set(0, -4, 16 + 6.5);          // the coloured clip
        [card, base, rim].forEach(m => { m.castShadow = true; m.receiveShadow = true; });
        // where a tree, a wall or another piece stands in front, the piece still shows through as a flat shape
        // in its side's colour: drawn only where something nearer has already been drawn
        const ghost = new THREE.Mesh(cardGeo, new THREE.MeshBasicMaterial({ color: col, transparent: true, opacity: 0.55, depthFunc: THREE.GreaterDepth, depthWrite: false }));
        ghost.renderOrder = 4; ghost.layers.set(1);
        // The card is built tall (height is foreshortened on screen). It tilts with its true proportions and the
        // tallness is put back after the tilt, so a wobbling piece swings like a card instead of stretching.
        const unstretch = new THREE.Group(); unstretch.scale.z = LEAN; unstretch.add(card, ghost);
        const tilt = new THREE.Group(); tilt.add(unstretch);
        const stretch = new THREE.Group(); stretch.scale.z = 1 / rise; stretch.add(tilt);
        const rings = [ringMesh(0), ringMesh(1)];
        grp.add(base, rim, stretch, rings[0], rings[1]); grp.position.set(wx, wy, 0); grp.rotation.z = camTurn; scene.add(grp);
        s = standees[t.id] = { rings, grp, tilt, stretch, card, ghost, edge, face, faceF, x: wx, y: wy, from: null, hop: 0, shake: 0, flash: 0, ax: 0, ay: 0, wx: 0, wy: 0, lift: 0, liftV: 0, drag: null, key: '' };
      }
      const key = [t.name, t.label, t.art || '', col].join('|');
      if (s.key !== key) {
        s.key = key; s.edge.color.setHex(col); s.ghost.material.color.setHex(col).multiplyScalar(1.5);
        const pic = picFor(t.name, t.label, t.art, col);
        s.face.map = s.face.emissiveMap = pic.back; s.faceF.map = s.faceF.emissiveMap = pic.front;
        s.face.needsUpdate = s.faceF.needsUpdate = true;
      }
      s.down = !!t.down;
      s.rings.forEach((m, i) => { const c = (t.rings || [])[i]; m.visible = !!c; if (c) m.material.color.set(c); });
      if (!s.drag && (Math.abs(s.x - wx) > 1 || Math.abs(s.y - wy) > 1)) {      // moved: hop to the new square
        s.from = [s.grp.position.x, s.grp.position.y]; s.x = wx; s.y = wy; s.hop = performance.now() / 1000;
      }
    });
    Object.keys(standees).forEach(id => { if (!seen[id]) { const s = standees[id]; scene.remove(s.grp); delete standees[id]; } });
    draw();
  }
  function hitToken(id) { const s = standees[id]; if (s) { s.shake = performance.now() / 1000; draw(); } }
  // While a piece is held: it hangs from the grab point, so it tilts against the way it moves and lags behind.
  function dragToken(id, wx, wy) {
    const s = standees[id]; if (!s) return;
    const now = performance.now() / 1000, p = [wx, -wy];
    if (!s.drag) { s.drag = { p, last: p, t: now, vx: 0, vy: 0 }; s.liftV = 0; }
    const d = s.drag, dt = Math.max(0.016, now - d.t);
    d.vx = d.vx * 0.6 + 0.4 * (p[0] - d.last[0]) / dt; d.vy = d.vy * 0.6 + 0.4 * (p[1] - d.last[1]) / dt;
    d.last = p; d.t = now; d.p = p; draw();
  }
  function dropToken(id, put) {          // put: the piece lands (a little bounce); otherwise it springs back
    const s = standees[id]; if (!s || !s.drag) return;
    s.drag = null; s.land = performance.now() / 1000; s.put = !!put; splash(s.grp.position.x, -s.grp.position.y, 1.2); draw();
  }
  function tickStandees(now, dt) {
    let busy = false;
    const k = 170, damp = 14;                             // spring stiffness and damping: settles with a small overshoot
    for (const id in standees) {
      const s = standees[id], g = s.grp;
      let tx = s.x, ty = s.y, z = 0, wantAx = 0, wantAy = 0, wantLift = 0;
      if (s.drag) {
        tx = s.drag.p[0]; ty = s.drag.p[1]; wantLift = 22;
        wantAx = Math.max(-0.5, Math.min(0.5, s.drag.vy * 0.0016));   // leans back against the way it travels
        wantAy = Math.max(-0.5, Math.min(0.5, -s.drag.vx * 0.0016));
        s.drag.vx *= 0.85; s.drag.vy *= 0.85; busy = true;
        g.position.x += (tx - g.position.x) * Math.min(1, dt * 18); g.position.y += (ty - g.position.y) * Math.min(1, dt * 18);
        if (now - (s.wake || 0) > 0.3 && Math.abs(s.drag.vx) + Math.abs(s.drag.vy) > 40 && splash(g.position.x, -g.position.y, 0.6)) s.wake = now;
      } else if (s.from) {
        const f = Math.min(1, (now - s.hop) / 0.32), e = f * f * (3 - 2 * f);
        g.position.x = s.from[0] + (tx - s.from[0]) * e; g.position.y = s.from[1] + (ty - s.from[1]) * e;
        z = Math.sin(Math.PI * f) * 26; if (f >= 1) { s.from = null; splash(tx, -ty, 1.2); } busy = true;
      } else { g.position.x = tx; g.position.y = ty; }
      s.wx += (k * (wantAx - s.ax) - damp * s.wx) * dt; s.ax += s.wx * dt;
      s.wy += (k * (wantAy - s.ay) - damp * s.wy) * dt; s.ay += s.wy * dt;
      s.liftV += (k * (wantLift - s.lift) - damp * s.liftV) * dt; s.lift += s.liftV * dt;
      if (Math.abs(s.wx) + Math.abs(s.wy) + Math.abs(s.liftV) > 0.02) busy = true;
      s.tilt.rotation.x = s.ax + (s.down ? 1.35 : 0); s.tilt.rotation.y = s.ay;
      let sx = 0;
      const sh = now - s.shake;
      if (s.shake && sh < 0.45) { sx = Math.sin(sh * 70) * 7 * (1 - sh / 0.45); s.edge.emissive.setHex(0xff2010); s.edge.emissiveIntensity = 1.2 * (1 - sh / 0.45); busy = true; }
      else if (s.shake) { s.shake = 0; s.edge.emissiveIntensity = 0; }
      g.position.z = z + Math.max(0, s.lift) + hzAt(g.position.x, g.position.y); g.position.x += sx;
      if (s.land) { const l = now - s.land; if (l < 0.3) busy = true; else s.land = 0; }
    }
    return busy;
  }
  function onEvent(ev, startsIn) { if (ev && ev.k === 'spell') play(ev, startsIn); }


  function setMap(m) {
    clearThings(); lastMap = m;
    const cold = m.mood === 'snow', grim = m.mood === 'fog' || m.mood === 'night';
    const models = {};                                    // kit model name -> where each copy stands
    const stand = (name, mx) => { (models[name] = models[name] || []).push(mx); };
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
    mapIds = ids; mapCols = cols; mapRows = rows; hasWater = water;
    mapHigh = []; (m.heights || []).forEach((row, y) => { for (let x = 0; x < cols; x++) mapHigh[y * cols + x] = parseInt(String(row)[x], 36) || 0; });
    const ledges = [];
    for (const d of uDrops.value) d.set(0, 0, -99, 0);
    // the ground is one sheet, in world units; where the map has heights it is cut finely and lifted into slopes
    const hilly = mapHigh.some(v => v > 0), SEG = (hilly || water) ? 6 : 0;
    uBed.value = water ? 1 : 0; waterSheet.visible = !!water; waterSheet.scale.set(W, H, 1); waterSheet.position.set(W / 2, -H / 2, SURF);
    ground.geometry.dispose();
    ground.geometry = new THREE.PlaneGeometry(W, H, SEG ? cols * SEG : 1, SEG ? rows * SEG : 1);
    ground.scale.set(1, 1, 1); ground.position.set(W / 2, -H / 2, 0);
    if (skirt) { scene.remove(skirt); skirt.geometry.dispose(); skirt = null; }
    if (hilly) {
      const gp = ground.geometry.attributes.position;
      for (let i = 0; i < gp.count; i++) gp.setZ(i, slopeAt(gp.getX(i) + W / 2, gp.getY(i) - H / 2));
      ground.geometry.computeVertexNormals();
      // where a hill runs off the board, close its cut side with earth
      const sv = [], side = (x0, y0, x1, y1) => {
        const n = Math.round(Math.hypot(x1 - x0, y1 - y0) / (CELL / SEG));
        for (let i = 0; i < n; i++) {
          const ax = x0 + (x1 - x0) * i / n, ay = y0 + (y1 - y0) * i / n, bx = x0 + (x1 - x0) * (i + 1) / n, by = y0 + (y1 - y0) * (i + 1) / n;
          const az = slopeAt(ax, ay), bz = slopeAt(bx, by); if (az < 0.5 && bz < 0.5) continue;
          sv.push(ax, ay, 0, bx, by, 0, bx, by, bz, ax, ay, 0, bx, by, bz, ax, ay, az);
        }
      };
      side(0, -H, W, -H); side(W, -H, W, 0); side(W, 0, 0, 0); side(0, 0, 0, -H);
      if (sv.length) {
        const sg = new THREE.BufferGeometry(); sg.setAttribute('position', new THREE.Float32BufferAttribute(sv, 3)); sg.computeVertexNormals();
        skirt = new THREE.Mesh(sg, earthMat); scene.add(skirt);
      }
    }

    const walls = [], roofs = [], leaves = [], trunks = [], rocks = [], doorsX = [], doorsY = [], posts = [];
    const idAt = (x, y) => (x < 0 || y < 0 || x >= cols || y >= rows) ? 14 : ids[y * cols + x];
    const solid = (x, y) => [8, 12, 14].includes(idAt(x, y)), indoor = (x, y) => [1, 2, 3].includes(idAt(x, y));
    const DOOR_H = WALL_H * 0.92;
    ids.forEach((id, i) => {
      const x = i % cols, y = Math.floor(i / cols), cx = x * CELL + 50, cy = -(y * CELL + 50), r = (k) => rnd(i * 7.31 + k), gz = hz(x, y);
      if (gz > 0 && (id === 1 || id === 2 || id === 3)) ledges.push(mtx(cx, cy, gz / 2, 1, 1, gz));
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
      else if (id === 12 && kitMat && kit.wall) {       // a core block, with a brick face on every side that shows
        walls.push(mtx(cx, cy, WALL_H / 2, 0.97, 0.97, WALL_H));
        const open = (dx, dy) => { const n = idAt(x + dx, y + dy); return n !== 12 && n !== 14; }, off = 50 - 7.7, hz = WALL_H / 100;
        if (open(0, 1)) stand('wall', mtx(cx, cy - off, 0, 1, 0.7, hz, 0));
        if (open(0, -1)) stand('wall', mtx(cx, cy + off, 0, 1, 0.7, hz, Math.PI));
        if (open(1, 0)) stand('wall', mtx(cx + off, cy, 0, 1, 0.7, hz, Math.PI / 2));
        if (open(-1, 0)) stand('wall', mtx(cx - off, cy, 0, 1, 0.7, hz, -Math.PI / 2));
      }
      else if (id === 12) walls.push(mtx(cx, cy, WALL_H / 2, 1, 1, WALL_H));
      else if (id === 8) roofs.push(mtx(cx, cy, ROOF_H / 2, 1, 1, ROOF_H));
      else if (id === 13 && kitMat) {                   // a real tree: leafy or pine by the patch of wood it is in
        const pine = dnPatch(x, y) > 0.56, n = 1 + Math.floor(r(1) * 5) % 5, s = 0.82 + 0.36 * r(6);
        const name = grim && r(7) < 0.3 ? 'deadtree' + (1 + n % 3) : (pine ? 'pine' : 'tree') + (cold ? '_snow' : '') + n;
        stand(name, mtx(cx + (r(2) - 0.5) * 24, cy + (r(3) - 0.5) * 24, gz, s, s, s * (0.9 + 0.2 * r(8)), r(4) * 6.28));
      } else if (id === 9 && kitMat) {
        const kinds = cold ? ['bush_snow1', 'bush_snow2'] : ['bush1', 'bush2', 'berrybush1', 'bush1', 'bush2', 'berrybush2'];
        for (let k = 0; k < 2; k++) { const s = 0.75 + 0.4 * r(k + 13); stand(kinds[Math.floor(r(k + 3) * kinds.length) % kinds.length], mtx(cx + (k - 0.5) * 44 + (r(k + 5) - 0.5) * 16, cy + (r(k + 9) - 0.5) * 50, gz, s, s, s, r(k) * 6.28)); }
      } else if (id === 10 && kitMat) {
        const set = cold ? 'rock_snow' : r(2) < 0.5 ? 'rock_moss' : 'rock';
        for (let k = 0; k < 5; k++) { const s = 0.25 + 0.5 * r(k + 20); stand(set + (1 + Math.floor(r(k + 70) * 7) % 7), mtx(cx + (r(k + 30) - 0.5) * 76, cy + (r(k + 40) - 0.5) * 76, gz, s, s, s, r(k + 60) * 6.28)); }
      }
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
    // thin walls and doors on the lines between squares (map.edges): a wall panel standing on the line, posts where
    // walls meet or end, a plank door shut across its gap or swung back against a post
    if (m.edges) {
      const knots = {}, knot = (gx, gy) => { knots[gx + ',' + gy] = [gx, gy]; };
      const run = (mark, gx, gy, along) => {            // from grid point (gx, gy), one square along x or along y
        if (mark !== '#' && mark !== '+' && mark !== '/') return;
        const px = gx * CELL, py = -gy * CELL, mx = px + (along === 'x' ? 50 : 0), my = py - (along === 'y' ? 50 : 0);
        const gz = Math.max(hz(gx, gy), along === 'x' ? hz(gx, gy - 1) : hz(gx - 1, gy));
        knot(gx, gy); knot(gx + (along === 'x' ? 1 : 0), gy + (along === 'y' ? 1 : 0));
        if (mark === '#') {
          if (kitMat && kit.wall) stand('wall', mtx(mx, my, gz, 1, 0.62, WALL_H / 100, along === 'x' ? 0 : Math.PI / 2));
          else walls.push(along === 'x' ? mtx(mx, my, gz + WALL_H / 2, 1, 0.13, WALL_H) : mtx(mx, my, gz + WALL_H / 2, 0.13, 1, WALL_H));
        } else if (along === 'x') {
          posts.push(mtx(px + 9, py, gz + WALL_H / 2, 0.18, 0.15, WALL_H), mtx(px + 91, py, gz + WALL_H / 2, 0.18, 0.15, WALL_H));
          if (mark === '+') doorsX.push(mtx(mx, my, gz + DOOR_H / 2, 0.66, 0.08, DOOR_H)); else doorsY.push(mtx(px + 18, py - 33, gz + DOOR_H / 2, 0.08, 0.66, DOOR_H));
        } else {
          posts.push(mtx(px, py - 9, gz + WALL_H / 2, 0.15, 0.18, WALL_H), mtx(px, py - 91, gz + WALL_H / 2, 0.15, 0.18, WALL_H));
          if (mark === '+') doorsY.push(mtx(mx, my, gz + DOOR_H / 2, 0.08, 0.66, DOOR_H)); else doorsX.push(mtx(px + 33, py - 18, gz + DOOR_H / 2, 0.66, 0.08, DOOR_H));
        }
      };
      (m.edges.h || []).forEach((row, gy) => { for (let gx = 0; gx < row.length; gx++) run(row[gx], gx, gy, 'x'); });
      (m.edges.v || []).forEach((row, gy) => { for (let gx = 0; gx < row.length; gx++) run(row[gx], gx, gy, 'y'); });
      for (const k in knots) { const [gx, gy] = knots[k]; posts.push(mtx(gx * CELL, -gy * CELL, hz(gx, gy) + (WALL_H + 3) / 2, 0.17, 0.17, WALL_H + 3)); }
    }
    inst(boxGeo, wallMat, walls, true);
    inst(boxGeo, roofMat, roofs, true);
    inst(boxGeo, doorXMat, doorsX, true);
    inst(boxGeo, doorYMat, doorsY, true);
    inst(boxGeo, postMat, posts, true);
    inst(trunkGeo, trunkMat, trunks, true);
    const lm = inst(leafGeo, leafMat, leaves, true);
    if (lm) { const c = new THREE.Color(); leaves.forEach((_, i) => { c.setHSL(0.27 + 0.05 * rnd(i + 3), 0.45, 0.24 + 0.08 * rnd(i + 9)); lm.setColorAt(i, c); }); }
    inst(rockGeo, rockMat, rocks, true);
    inst(ledgeGeo, earthMat, ledges, true);
    inst(groundQuad, groundMat, ledges.map(mx => { const p = new THREE.Vector3().setFromMatrixPosition(mx); return mtx(p.x, p.y, p.z * 2 + 0.4, CELL, CELL, 1); }), false);
    for (const name in models) if (kit[name]) inst(kit[name], kitMat, models[name], true);

    torches.length = 0; fires.length = 0;
    placeProps(m.props);
    (m.lights || []).forEach((cell, i) => {
      const mm = /^([A-Za-z])(\d+)$/.exec(String(cell)); if (!mm) return;
      const x = mm[1].toUpperCase().charCodeAt(0) - 65, y = +mm[2] - 1;
      makeFire(x * CELL + 50, -(y * CELL + 50), 30, 14, i * 1.7 + 0.3);
      torches.push({ x: x * CELL + 50, y: -(y * CELL + 50), seed: i * 1.7 });
    });

    mood = MOODS[m.mood] || MOODS.day;
    const d = new THREE.Vector3(mood.dir[0], mood.dir[1], mood.dir[2]).normalize();
    sun.color.setHex(mood.sun); sun.intensity = mood.si;
    sun.shadow.intensity = mood.shade;
    uZen.value.set(...mood.zen); uHor.value.set(...mood.hor);
    { const c = new THREE.Color(mood.sun); uGlint.value.set(c.r, c.g, c.b).multiplyScalar(mood.si * 0.42); }
    hemi.color.setHex(mood.sky); hemi.groundColor.setHex(mood.gnd); hemi.intensity = mood.hi;
    renderer.toneMappingExposure = mood.exp;
    const look = LOOK[m.mood] || LOOK.day;
    pU.thr.value = look.thr; pU.amt.value = look.bloom; pU.lo.value.set(...look.lo); pU.hi.value.set(...look.hi); pU.sat.value = look.sat; pU.con.value = look.con; pU.vig.value = look.vig;
    uCloud.value = look.cloud;
    engineLook();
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
    {
      const look = LOOK[m.mood] || LOOK.day, n = Math.min(140, Math.round(cols * rows * 0.45));
      air = [];
      if (look.motes) air.push(makeAir(Math.round(n * look.motes), 0xfff2c8, 3.2, 0, 150));
      if (look.flies) air.push(makeAir(Math.round(n * 0.5 * look.flies), 0xc8ff5a, 5.5, 1, 70));
      air.forEach(a => { a.material.uniforms.uCol.value.multiplyScalar(look.flies && a.material.uniforms.uBlink.value ? 3.0 : 0.5); scene.add(a); });
      if (look.mist) {                        // thin mist lying low over the ground after dusk
        const g = new THREE.PlaneGeometry(W, H);
        const mm = new THREE.Mesh(g, new THREE.ShaderMaterial({ transparent: true, depthWrite: false, uniforms: { uTime: time, uA: { value: look.mist } },
          vertexShader: 'varying vec2 vP; varying vec2 vE; void main() { vec4 w = modelMatrix * vec4(position, 1.0); vP = w.xy; vE = uv; gl_Position = projectionMatrix * viewMatrix * w; }',
          fragmentShader: NOISE + 'uniform float uTime; uniform float uA; varying vec2 vP; varying vec2 vE; void main() { float n = dnF(vP * 0.0035 + vec2(uTime * 0.012, uTime * 0.008)); vec2 e = min(vE, 1.0 - vE); gl_FragColor = vec4(0.62, 0.70, 0.85, smoothstep(0.4, 0.8, n) * uA * smoothstep(0.0, 0.08, min(e.x, e.y))); }' }));
        mm.position.set(W / 2, -H / 2, 26); mm.layers.set(1); mm.frustumCulled = false; air.push(mm); scene.add(mm);
      }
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
    fires.forEach((f, i) => { if (!torches.some(t => t.x === f.x && t.y === f.y)) torches.push({ x: f.x, y: f.y, seed: f.seed, z: f.z }); });
    animated = water || torches.length > 0 || !!flakes || !!fogPlane || m.mood === 'night' || m.mood === 'dusk';
    ambient = !animated && !!(uCloud.value || (air && air.length));       // only the air moves: redraw slowly
    draw();
  }

  let heroLights = [];
  function setHeroes(list) { heroLights = list || []; draw(); }

  function setView(view, bw, bh) {
    // the same squares as the SVG: screen = world * s + (x, y); three's y points up, the map's down
    cam.left = -view.x / view.s; cam.right = (bw - view.x) / view.s;
    cam.top = view.y / view.s; cam.bottom = -(bh - view.y) / view.s;
    // turning the board: the camera swings round the middle of the map (view.r, clockwise on screen), and every
    // standee turns with it so its face stays toward the players
    const r = view.r || 0, cx = view.cx || 0, cy = -(view.cy || 0);
    cam.position.set(cx - cx * Math.cos(r) + cy * Math.sin(r), cy - cx * Math.sin(r) - cy * Math.cos(r), CAMZ);
    cam.rotation.set(0, 0, r);
    cam.updateMatrixWorld();
    cam.updateProjectionMatrix();
    // tilting the board: the same as an orthographic camera lowered toward the table edge. The ground is
    // foreshortened about the middle of the map and heights show more (view.p: 0 looking down, more = lower)
    const tp = view.p || 0, cp = Math.cos(tp); rise = Math.max(LEAN, Math.sin(tp));
    // pieces turn to face the players, and keep the same height on screen at any tilt
    eye.set(0, -rise, cp).normalize().applyAxisAngle(new THREE.Vector3(0, 0, 1), r);
    camTurn = r; for (const id in standees) { standees[id].grp.rotation.z = r; standees[id].stretch.scale.z = 1 / rise; }
    const shear = new THREE.Matrix4().set(1, 0, 0, 0, 0, cp, rise, rise * CAMZ + (1 - cp) * cy, 0, 0, 1, 0, 0, 0, 0, 1);
    cam.projectionMatrix.multiply(shear);
    cam.projectionMatrixInverse.copy(cam.projectionMatrix).invert();
    engineSync();
    draw();
  }
  function resize(w, h) {
    const dpr = Math.min(window.devicePixelRatio || 1, 2), budget = 2.2e6;
    renderer.setPixelRatio(Math.min(dpr, Math.sqrt(budget / Math.max(1, w * h))));
    renderer.setSize(w, h, false);
    sizeMirror(); sizePost();
    canvas.style.width = w + 'px'; canvas.style.height = h + 'px';
    draw();
  }

  let lastT = performance.now() / 1000;
  function frame() {
    raf = 0;
    if (dead) return;
    let busy = false;
    try {
      const t = performance.now() / 1000, dt = Math.min(0.05, t - lastT); lastT = t; frameDt = dt;
      time.value = t;
      for (const f of fires) tickFire(f, t, dt);
      for (let i = effects.length - 1; i >= 0; i--) {
        const fx = effects[i];
        if (t < fx.t0) { for (const x of fx.extra) x.tick(t - fx.t0); busy = true; continue; }
        if (!tickEffect(fx, t)) { if (fx.lit) fx.light.intensity = 0; fx.done(); effects.splice(i, 1); } else busy = true;
      }
      for (const d of decals) d.m.material.opacity = d.base * Math.max(0, 1 - (t - d.born) / 90);     // about 15 rounds
      if (tickStandees(t, dt)) busy = true;
      let li = 0;
      for (const tc of torches) {
        if (li >= pool.length - 3) break;             // the last three lights are kept for spell flashes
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
      for (; li < pool.length - 3; li++) pool[li].intensity = 0;
      if (!effects.length) for (; li < pool.length; li++) pool[li].intensity = 0;
      if (engine && engine.active()) {                // the engine's brightest spell lights fall on the map through the same three lamps
        busy = true;
        const tl = engine.topLights(3);
        for (let i = 0; i < 3; i++) {
          const l = pool[pool.length - 1 - i], e = tl[i];
          if (!e) { if (!effects.length) l.intensity = 0; continue; }
          l.position.set(e.x, e.y, Math.max(30, e.z)); l.color.setRGB(e.r, e.g, e.b);
          l.intensity = Math.min(5000, e.intensity * engine.gain * 4444); l.distance = Math.max(300, e.range);
        }
        for (const sp of engine.splashes.splice(0)) splash(sp.x, -sp.y, 1.2);
      }
      if (flakes) {
        const a = flakes.geometry.attributes.position;
        for (let i = 0; i < a.count; i++) {
          let z = a.getZ(i) - 2.2, x = a.getX(i) + Math.sin(t + i) * 0.6;
          if (z < 0) { z = 400; }
          a.setXYZ(i, x, a.getY(i), z);
        }
        a.needsUpdate = true;
      }
      uMirror.value = 0;
      if (hasWater && mirror && !mirrorBad) {
        try {
          // the same view of the world turned upside down through the ground; flipped left to right as well so
          // faces keep their winding, and flipped back when the water reads it
          mirrorCam.projectionMatrix.copy(FLIP_X).multiply(cam.projectionMatrix).multiply(cam.matrixWorldInverse).multiply(FLIP_Z);
          mirrorCam.projectionMatrixInverse.copy(mirrorCam.projectionMatrix).invert();
          ground.visible = false; waterSheet.visible = false; if (fogPlane) fogPlane.visible = false;
          for (const d of decals) d.m.visible = false;
          renderer.setRenderTarget(mirror); renderer.setClearColor(0x000000, 0); renderer.clear();
          renderer.render(scene, mirrorCam);
          uMirror.value = 1;
        } catch (e) { mirrorBad = true; }
        renderer.setRenderTarget(null); renderer.setClearColor(0x0d0a07, 1);
        ground.visible = true; waterSheet.visible = hasWater; if (fogPlane) fogPlane.visible = true;
        for (const d of decals) d.m.visible = true;
      }
      present();
    } catch (e) { fail(e && e.message || String(e)); return; }
    if (busy && !document.hidden) draw();           // effects and moving pieces: every frame
    else if ((animated || ambient) && !document.hidden && !timer) timer = setTimeout(() => { timer = 0; draw(); }, animated ? 40 : 110);
  }
  function draw() { if (!raf && !dead) raf = requestAnimationFrame(frame); }
  document.addEventListener('visibilitychange', () => { if (!document.hidden) draw(); });

  function dispose() {
    dead = true; clearThings();
    effects.forEach(fx => fx.done()); effects.length = 0;
    for (const id in standees) scene.remove(standees[id].grp);
    try { engine && engine.dispose(); } catch (_) {}
    engine = null;
    try { renderer.dispose(); } catch (_) {}
  }
  // a first draw now finds shader problems at once
  try { renderer.compile(scene, cam); } catch (e) { fail(e && e.message || String(e)); }
  return { setMap, setView, resize, setHeroes, setFx, fxState: () => engineState, _engine: () => engine, dispose, renderer, cam, setTokens, hitToken, dragToken, dropToken, splash, liftAt: (x, y) => hz(x, y) * rise, play: onEvent, standH: STAND_H * LEAN };
}
