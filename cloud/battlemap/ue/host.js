// The ultra-elements effect systems (Ian Cadle, MIT: see LICENSE), run inside the battle map's own renderer.
//
// That project draws its spells in a stone arena of its own, through its own camera and finishing pass. Here the
// battle map takes the arena's place:
//   - the map's finished picture and its depth are handed to the engine as its "opaque scene", so effects are hidden
//     by walls and pieces, smoke can darken the map, and heat can bend it;
//   - the engine's world is metres with y up, the map's is pixels with z up (a square is 100 px = 5 ft = 1.5 m);
//     toE()/toMap() convert, and the engine's camera is a very long lens placed far off along the map's own line of
//     sight, so its picture lands on the map's flat (orthographic, slanted) view to within a pixel;
//   - its own sky, pool, practice dummies and finishing pass are left out; small stand-ins below keep spells happy.
// The systems under src/vfx and the spells under src/spells are the project's own files, changed in three marked
// places (search "dnd-kit").
import * as THREE from 'three';
import { Q } from './src/engine/quality.js';
import { CameraRig } from './src/engine/camera.js';
import { FullscreenQuad, rawPass } from './src/engine/fullscreen.js';
import { U, ARENA, packWorld, lights, forces, impacts, occluders } from './src/vfx/common.js';
import { bakeNoise } from './src/vfx/noise.js';
import { GroundField } from './src/vfx/GroundField.js';
import { Particles } from './src/vfx/Particles.js';
import { TrailRibbons, AnalyticRibbons } from './src/vfx/Ribbons.js';
import { Bolts } from './src/vfx/Bolts.js';
import { Volumes } from './src/vfx/Volumes.js';
import { Shockwaves } from './src/vfx/Shockwaves.js';
import { FxTarget } from './src/vfx/FxTarget.js';
import { Lens } from './src/vfx/Lens.js';
import { Spikes } from './src/vfx/Spikes.js';
import { Sigils } from './src/vfx/Sigils.js';
import { Metaballs } from './src/vfx/Metaballs.js';
import { Casts } from './src/spells/cast.js';
import { SPELLS, ENTRIES } from './src/spells/index.js';
import { configureWorldFetch } from './src/scene/arenaMaterial.js';

export const PX_PER_M = 100 / 1.5;
const FAR_OFF = 12000;      // metres from the map to the engine's camera: far enough that its perspective is under a pixel
const REACH = 400;          // metres of depth kept either side of the middle of the view
const NOMINAL = 30;         // what spells are told the camera's distance is (thunder delay, level of detail)

// the map's colour and depth, written into the engine's own target: colour scaled into the engine's brightness,
// depth re-expressed for the engine's camera
const SEED = /* glsl */`
precision highp float;
uniform sampler2D uColor;
uniform highp sampler2D uDepth;
uniform vec4 uRow;      // distance along the line of sight from (ndc x, ndc y, clip z, 1)
uniform vec2 uNF;
uniform float uGain;
in vec2 vUv;
out vec4 outColor;
void main() {
  float d = texture(uDepth, vUv).r;
  float z = clamp(dot(uRow, vec4(vUv * 2.0 - 1.0, d * 2.0 - 1.0, 1.0)), uNF.x, uNF.y);
  gl_FragDepth = uNF.y * (z - uNF.x) / (z * (uNF.y - uNF.x));
  outColor = vec4(texture(uColor, vUv).rgb / uGain, 1.0);
}`;

export function createSpellEngine(renderer, { centre = { x: 0, y: 0 } } = {}) {
  if (!renderer.extensions.has('EXT_color_buffer_float')) throw new Error('this screen cannot draw to float pictures');
  const scenes = { opaque: new THREE.Scene(), refract: new THREE.Scene(), lines: new THREE.Scene(), fx: new THREE.Scene() };
  let cx = centre.x, cy = centre.y;                      // the map point the engine's origin sits on
  const toE = (p, out = new THREE.Vector3()) => out.set((p.x - cx) / PX_PER_M, (p.z || 0) / PX_PER_M, -(p.y - cy) / PX_PER_M);
  const toMap = (p, out = new THREE.Vector3()) => out.set(p.x * PX_PER_M + cx, -p.z * PX_PER_M + cy, p.y * PX_PER_M);
  const M = new THREE.Matrix4();
  function setCentre(x, y) { cx = x; cy = y; M.set(PX_PER_M, 0, 0, cx, 0, 0, -PX_PER_M, cy, 0, PX_PER_M, 0, 0, 0, 0, 0, 1); }
  setCentre(cx, cy);

  configureWorldFetch(renderer);
  bakeNoise(renderer, Q);
  const ground = new GroundField(renderer, Q.groundSize);
  const particles = new Particles(renderer, { ground });
  const trails = new TrailRibbons({ max: 64, points: 48 });
  const bolts = new Bolts();
  const volumes = new Volumes();
  const shocks = new Shockwaves();
  const spikes = new Spikes({ max: 48 });
  const sigils = new Sigils({ max: 8 });
  const metaballs = new Metaballs({ max: 4 });
  const fxTarget = new FxTarget(renderer);
  fxTarget.invert.set(0, 0, 0, 0);        // the photo-negative shell is off unless a spell sets it (left at its default, some GPUs show it everywhere)
  const lens = new Lens(renderer);

  // the sky spells reflect and are lit by: a small cube painted from the map's mood
  const skyRT = new THREE.WebGLCubeRenderTarget(32, { type: THREE.HalfFloatType, generateMipmaps: true, minFilter: THREE.LinearMipmapLinearFilter });
  const skyCam = new THREE.CubeCamera(0.1, 10, skyRT);
  const skyU = { zen: { value: new THREE.Color(0.25, 0.4, 0.7) }, hor: { value: new THREE.Color(0.7, 0.7, 0.7) }, gnd: { value: new THREE.Color(0.12, 0.11, 0.1) } };
  const skyScene = new THREE.Scene();
  skyScene.add(new THREE.Mesh(new THREE.SphereGeometry(5, 16, 8), new THREE.ShaderMaterial({ side: THREE.BackSide, uniforms: skyU,
    vertexShader: 'varying vec3 vD; void main() { vD = position; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0); }',
    fragmentShader: 'uniform vec3 zen; uniform vec3 hor; uniform vec3 gnd; varying vec3 vD; void main() { float y = normalize(vD).y; vec3 c = mix(hor, zen, smoothstep(0.0, 0.6, y)); gl_FragColor = vec4(mix(c, gnd, smoothstep(0.0, -0.15, y)), 1.0); }' })));
  U.uSkyCube.value = skyRT.texture;
  scenes.opaque.environment = skyRT.texture; scenes.refract.environment = skyRT.texture;
  let gain = 1;
  // zen, hor, ground: colours (map brightness); sun: direction toward the sun in map space; sunColor, ambient: colours
  function setLook(l) {
    gain = l.gain || 1;
    skyU.zen.value.copy(l.zen).multiplyScalar(1 / gain); skyU.hor.value.copy(l.hor).multiplyScalar(1 / gain); skyU.gnd.value.copy(l.ground).multiplyScalar(1 / gain);
    const prev = renderer.getRenderTarget();
    skyCam.update(renderer, skyScene);
    renderer.setRenderTarget(prev);
    U.uSunDir.value.set(l.sun.x, l.sun.z, -l.sun.y).normalize();
    U.uSunColor.value.set(l.sunColor.r, l.sunColor.g, l.sunColor.b).multiplyScalar(1 / gain);
    U.uAmbient.value.set(l.ambient.r, l.ambient.g, l.ambient.b).multiplyScalar(1 / gain);
  }

  // stand-ins for what the arena gave spells
  const rig = new CameraRig(), rigCam = new THREE.PerspectiveCamera();
  const post = { params: { flash: 0, droplets: 0 } };
  const arena = { focus: { color: new THREE.Color(1.0, 0.72, 0.42), intensity: 1 }, orb: { visible: false },
    setFocus(color, intensity = 1) { this.focus.color.copy(color); this.focus.intensity = intensity; } };
  const splashes = [];                                   // water spells touching "the pool": the map's own water answers
  const pool = { ripple(x, z, amp = 0.02) { if (splashes.length < 8) splashes.push({ x: x * PX_PER_M + cx, y: -z * PX_PER_M + cy, amp }); }, swirl() {}, flash() {} };

  const camera = new THREE.PerspectiveCamera(1, 1, FAR_OFF - REACH, FAR_OFF + REACH);     // what the engine draws through
  const nominal = new THREE.PerspectiveCamera();                                          // what spells are shown
  let seedN = 1;
  const fx = {
    renderer, camera: nominal, scenes, U, Q, ARENA, sky: null, arena, ground, particles, trails, bolts, volumes, shocks, spikes, sigils, metaballs,
    lights, forces, impacts, occluders, rig, post, lens, fxTarget, AnalyticRibbons,
    dummies: [], pool, spells: {}, reduced: matchMedia('(prefers-reduced-motion: reduce)').matches,
    systems: [],
    rand() { seedN = (Math.imul(seedN, 1664525) + 1013904223) >>> 0; return seedN / 4294967296; },
    flash(amount) {
      const now = performance.now();
      fx._flashes = (fx._flashes ?? []).filter((t) => now - t < 1000);
      if (fx.reduced && (fx._flashes.length >= 3 || amount > 0.3)) amount = Math.min(amount, 0.15);
      fx._flashes.push(now);
      post.params.flash = Math.min(2, Math.max(post.params.flash ?? 0, amount));
    },
  };
  rig.reduced = fx.reduced;

  // ground probes, as the engine's own main loop keeps them: each live cast's target
  const probeXZ = Array.from({ length: 16 }, () => new THREE.Vector2()), probePts = Array.from({ length: 16 }, () => [0, 0]);
  let probeN = 0, probeReadN = 0;
  const probeOut = new Float32Array(8), probeList = [];
  fx.groundAt = (x, z) => {
    let best = -1, bd = 1;
    for (let i = 0; i < Math.min(probeReadN, ground.probeCount); i++) { const d = Math.hypot(probeXZ[i].x - x, probeXZ[i].y - z); if (d < bd) { bd = d; best = i; } }
    if (best < 0) return null;
    for (let k = 0; k < 8; k++) probeOut[k] = ground.probes[best * 8 + k];
    return probeOut;
  };
  function updateProbes() {
    probeReadN = probeN;
    for (let i = 0; i < probeN; i++) probeXZ[i].set(probePts[i][0], probePts[i][1]);
    probeN = 0;
    for (const c of casts.list) if (c.alive && probeN < 16) { probePts[probeN][0] = c.to.x; probePts[probeN][1] = c.to.z; probeN++; }
    probeList.length = 0;
    for (let i = 0; i < probeN; i++) probeList.push(probePts[i]);
    ground.setProbes(probeList);
  }

  scenes.lines.add(bolts.cores, trails.lines, sigils.mesh);
  scenes.opaque.add(spikes.opaque);
  scenes.refract.add(spikes.refract, metaballs.group);
  scenes.fx.add(bolts.glows, trails.fx, shocks.mesh, volumes.group);
  for (const s of SPELLS) {
    s.defaults = { ...s.params };
    s.params = { ...s.params };
    for (const [k, def] of Object.entries(s.kinds ?? {})) particles.addKind(`${s.id}.${k}`, def);
    fx.spells[s.id] = s;
  }
  const sceneObjects = () => { const set = new Set(); for (const sc of Object.values(scenes)) sc.traverse((o) => set.add(o)); return set; };
  for (const s of SPELLS) {
    const before = sceneObjects();
    s.inst = s.create(fx);
    s.objects = [...sceneObjects()].filter((o) => !before.has(o));
    s.roots = s.objects.filter((o) => before.has(o.parent));
    s.warm = false;
  }
  particles.build();
  scenes.lines.add(particles.glow);
  scenes.fx.add(particles.media);
  scenes.opaque.add(...particles.debris);
  scenes.refract.add(scenes.lines);
  const casts = new Casts(fx);
  fx.casts = casts;
  const wind = forces.acquire();
  Object.assign(wind, { type: 0, p: [0, 0.35, 0.25, 0] });
  wind.dir.set(1, 0, 0.3).normalize();

  // ── targets ──
  let hdrRT = null, W = 0, H = 0;
  const seed = new FullscreenQuad(rawPass(SEED, { uColor: { value: null }, uDepth: { value: null }, uRow: { value: new THREE.Vector4() }, uNF: { value: new THREE.Vector2() }, uGain: { value: 1 } },
    { depthTest: true, depthWrite: true, depthFunc: THREE.AlwaysDepth }));
  function resize(w, h) {
    if (w === W && h === H) return;
    W = w; H = h;
    hdrRT?.dispose();
    hdrRT = new THREE.WebGLRenderTarget(w, h, { type: THREE.HalfFloatType, samples: Math.max(2, Q.msaa), generateMipmaps: false, depthTexture: new THREE.DepthTexture(w, h, THREE.FloatType) });
    U.uSceneColor.value = hdrRT.texture; U.uSceneDepth.value = hdrRT.depthTexture;
    U.uResolution.value.set(w, h);
    fxTarget.setSize(w, h, Q.fxScale);
    lens.setSize?.(w, h);
    warmHdr?.dispose(); warmHdr = null;
  }

  // ── the camera: the map's own view, seen through a long lens ──
  const pvm = new THREE.Matrix4(), inv = new THREE.Matrix4(), eyeE = new THREE.Vector3(), right = new THREE.Vector3(), up = new THREE.Vector3(),
    ax = new THREE.Vector3(), ay = new THREE.Vector3(), mid = new THREE.Vector3(), basis = new THREE.Matrix4();
  // pv: the map camera's projection x view; eye: unit vector from the map toward the viewer, in map space
  function setView(pv, eye) {
    pvm.multiplyMatrices(pv, M);
    const e = pvm.elements;
    ax.set(e[0], e[4], e[8]); ay.set(e[1], e[5], e[9]);            // screen x and y for a step along each engine axis
    eyeE.set(eye.x, eye.z, -eye.y).normalize();
    right.crossVectors(ay, eyeE).normalize(); if (right.dot(ax) < 0) right.negate();
    up.crossVectors(eyeE, right).normalize();
    const sx = ax.dot(right), sy = ay.dot(up);
    mid.set(0, 0, 0).addScaledVector(right, -e[12] / sx).addScaledVector(up, -e[13] / sy);     // what the middle of the screen looks at
    for (const [cam, D] of [[camera, FAR_OFF], [nominal, NOMINAL]]) {
      basis.makeBasis(right, up, eyeE);
      cam.quaternion.setFromRotationMatrix(basis);
      cam.position.copy(mid).addScaledVector(eyeE, D);
      cam.near = cam === camera ? D - REACH : 0.1; cam.far = D + REACH;
      cam.aspect = sy / sx; cam.fov = 2 * Math.atan(1 / (sy * D)) * 180 / Math.PI;
      cam.projectionMatrix.set(sx * D, 0, 0, 0, 0, sy * D, 0, 0, 0, 0, -(cam.far + cam.near) / (cam.far - cam.near), -2 * cam.far * cam.near / (cam.far - cam.near), 0, 0, -1, 0);
      cam.projectionMatrixInverse.copy(cam.projectionMatrix).invert();
      cam.updateMatrixWorld(true);
    }
    U.uNearFar.value.set(camera.near, camera.far);
    // distance along the line of sight of whatever the map drew at a pixel
    inv.copy(pvm).invert();
    const m = inv.elements, q = (j) => eyeE.x * m[j * 4] + eyeE.y * m[j * 4 + 1] + eyeE.z * m[j * 4 + 2];
    seed.material.uniforms.uRow.value.set(-q(0), -q(1), -q(2), camera.position.dot(eyeE) - q(3));
    seed.material.uniforms.uNF.value.set(camera.near, camera.far);
  }

  // ── getting shaders ready: each spell's programs are built the first time it is called for ──
  let warmHdr = null, warmFx = null;
  const sceneOf = (o) => { let p = o; while (p && !p.isScene) p = p.parent; return p; };
  const parked = [];
  for (const s of SPELLS) for (const o of s.roots) { parked.push([o, o.parent]); o.parent.remove(o); }
  const core = (async () => {
    const prev = renderer.getRenderTarget();
    if (hdrRT) renderer.setRenderTarget(hdrRT);
    const jobs = Object.values(scenes).map((sc) => renderer.compileAsync(sc, camera));
    renderer.setRenderTarget(prev);
    try { await Promise.all(jobs); } finally { for (const [o, p] of parked) p.add(o); }
  })();
  function warmSpell(s) {
    if (s.warm) return Promise.resolve();
    return (s.warming ??= (async () => {
      await core;
      let prev = renderer.getRenderTarget();
      renderer.setRenderTarget(hdrRT);
      const jobs = s.roots.map((o) => renderer.compileAsync(o, camera, sceneOf(o)));
      renderer.setRenderTarget(prev);
      await Promise.all(jobs);
      if (s.objects.length && hdrRT) {
        if (!warmHdr) { warmHdr = hdrRT.clone(); warmHdr.setSize(4, 4); }
        if (!warmFx) { warmFx = fxTarget.rt.clone(); warmFx.setSize(4, 4); }
        const saved = s.objects.map((o) => [o, o.visible, o.geometry?.isInstancedBufferGeometry ? o.geometry.instanceCount : null]);
        for (const o of s.objects) { o.visible = true; if (o.geometry?.isInstancedBufferGeometry) o.geometry.instanceCount = Math.max(1, o.geometry.instanceCount); }
        prev = renderer.getRenderTarget();
        const auto = renderer.autoClear; renderer.autoClear = false;
        renderer.setRenderTarget(warmHdr);
        renderer.render(scenes.opaque, camera);
        renderer.render(scenes.refract, camera);
        renderer.setRenderTarget(warmFx);
        renderer.render(scenes.fx, camera);
        renderer.setRenderTarget(prev); renderer.autoClear = auto;
        for (const [o, v, n] of saved) { o.visible = v; if (n !== null) o.geometry.instanceCount = n; }
      }
      s.warm = true;
    })());
  }

  // ── casting ──
  // which of a spell's own settings sets its reach, and how many metres of blast radius one unit of it gives
  const SIZE = { fire: ['size', 1.3], acid: ['size', 1.6], ice: ['size', 1.5], wind: ['size', 1.5], 'black-flame': ['size', 2], light: ['sigil', 1],
    'absolute-zero': ['radius', 1], blizzard: ['radius', 1] };
  let quiet = 1e9, simTime = 0, pending = 0;
  const _from = new THREE.Vector3(), _to = new THREE.Vector3();
  const find = (id, form) => ENTRIES.find((e) => e.spell.id === id && (!form || e.form === form || e.name === form)) ?? ENTRIES.find((e) => e.spell.id === id);
  // from, to: map points {x, y, z}. Returns a promise for the cast (null when the engine has no such spell).
  // opts.radius: the spell's blast radius in metres; the spell is sized to it as far as its own limits allow
  function cast(id, form, from, to, { radius = 0, ...opts } = {}) {
    const e = find(id, form);
    if (!e) return Promise.resolve(null);
    const sz = SIZE[id], sp = e.spell;
    if (sz && sz[0] in sp.params) {
      const r = sp.ranges?.[sz[0]], v = radius > 0 ? Math.min(Math.max(radius / sz[1], r?.[0] ?? 0.3), r?.[1] ?? 3) : sp.defaults[sz[0]];
      if (sp.params[sz[0]] !== v) { sp.params[sz[0]] = v; try { sp.inst.onParam?.(sz[0], v); } catch (_) {} }
    }
    toE(from, _from); toE(to, _to);
    const a = _from.clone(), b = _to.clone();
    pending++; quiet = 0;
    return warmSpell(e.spell).then(() => {
      pending--; quiet = 0;
      ARENA.focus.copy(a);
      return casts.cast(e.spell, b, { form: e.form, from: a, target: -1, ...opts });
    }, (err) => { pending--; throw err; });
  }
  // the pieces on the board, as the capsules spells splash against and that cast shadows in spell light
  const bodies = [];
  function setBodies(list) {
    for (const b of bodies) b.release();
    bodies.length = 0;
    for (const t of list.slice(0, 16)) {
      const p = toE(t), r = (t.r || 30) / PX_PER_M, h = Math.max((t.h || 120) / PX_PER_M, 2 * r);
      const o = occluders.add(new THREE.Vector3(p.x, p.y + r, p.z), new THREE.Vector3(p.x, p.y + h - r, p.z), r, 1);
      if (o) bodies.push(o);
    }
  }

  const active = () => quiet < 6 || pending > 0;
  // One frame. colorTex, depthTex: the map as just drawn (linear colour, the map camera's depth).
  // Returns the picture with the effects in it, in the engine's brightness (multiply by gain), or null when idle.
  function frame(dt, colorTex, depthTex) {
    if (!active() || !hdrRT) return null;
    const prevRT = renderer.getRenderTarget(), auto = renderer.autoClear, clear = renderer.getClearColor(new THREE.Color()), clearA = renderer.getClearAlpha();
    renderer.autoClear = false;
    try {
      dt = Math.min(dt, 0.05);
      rig.apply(rigCam, dt);
      const sdt = dt * rig.timeScale;
      simTime += sdt;
      U.uTime.value = simTime % 3600; U.uDt.value = sdt; U.uFrame.value++;
      casts.update(sdt);
      for (const s of SPELLS) s.inst.tick?.(sdt);
      spikes.update(sdt);
      sigils.update();
      packWorld(sdt, { maxLights: Q.maxLights, maxShadowed: Q.shadowLights });
      particles.update(sdt, simTime);
      updateProbes();
      ground.update(sdt);
      trails.update(sdt);
      bolts.update();
      volumes.update(camera);
      shocks.update(sdt);
      metaballs.update();
      for (const sys of fx.systems) sys.update(sdt, camera);

      const u = seed.material.uniforms;
      u.uColor.value = colorTex; u.uDepth.value = depthTex; u.uGain.value = gain;
      seed.render(renderer, hdrRT);
      renderer.setRenderTarget(hdrRT);
      renderer.render(scenes.opaque, camera);
      renderer.render(scenes.refract, camera);
      let out = fxTarget.render(scenes.fx, camera, hdrRT.texture, null, null);
      if (lens.active) out = lens.render(out, hdrRT.depthTexture, camera);
      post.params.flash = Math.max(0, (post.params.flash ?? 0) - dt * 6);
      quiet = casts.count() > 0 ? 0 : quiet + dt;
      return out;
    } finally {
      renderer.setRenderTarget(prevRT); renderer.autoClear = auto; renderer.setClearColor(clear, clearA);
    }
  }
  // the brightest spell lights, in map space, for the map's own lamps: [{ x, y, z, r, g, b, intensity, range }]
  const lit = [];
  function topLights(n) {
    lit.length = 0;
    for (const l of lights.items) if (l.active && l.intensity > 1e-3) lit.push(l);
    lit.sort((a, b) => b.intensity * b.range - a.intensity * a.range);
    return lit.slice(0, n).map((l) => ({ x: l.pos.x * PX_PER_M + cx, y: -l.pos.z * PX_PER_M + cy, z: l.pos.y * PX_PER_M, r: l.color.r, g: l.color.g, b: l.color.b, intensity: l.intensity, range: l.range * PX_PER_M }));
  }
  function dispose() { hdrRT?.dispose(); warmHdr?.dispose(); warmFx?.dispose(); skyRT.dispose(); casts.clear(); }

  return { cast, frame, resize, setView, setLook, setBodies, setCentre, topLights, active, dispose, toE, toMap, ready: core,
    get gain() { return gain; }, get flash() { return post.params.flash || 0; }, splashes, shake: rig, spells: ENTRIES.map((e) => ({ id: e.spell.id, form: e.form, name: e.name, element: e.element, shape: e.spell.formShapes?.[e.form] ?? e.spell.shape ?? 'projectile' })), _fx: fx };
}
