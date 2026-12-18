/* ============================================================
   鲸灵 · VRM 1.0 数字人驱动
   - three.js + @pixiv/three-vrm
   - 与 SVG 版 WhaleAvatar 保持同一套 API
   ============================================================ */
import * as THREE from 'three';
import { GLTFLoader } from '../../vendor/GLTFLoader.js';
import { VRMLoaderPlugin } from '../../vendor/three-vrm.module.js';

const clamp = (v, a, b) => Math.max(a, Math.min(b, v));
const lerp = (a, b, t) => a + (b - a) * t;
const rand = (a, b) => a + Math.random() * (b - a);

const MOOD_LABEL = {
  neutral: '平静', happy: '开心', shy: '害羞', thinking: '思考',
  surprised: '惊讶', sleepy: '困倦', gentle: '温柔'
};

const MOOD_EXPR = {
  neutral: {},
  happy: { EA_happy_eye: 1, EA_happy_mouth: 1, EA_brow_happy: 0.55 },
  shy: { EA_card_blush: 1, EA_card_shyslashes: 0.6, EA_happy_eye: 0.55, EA_happy_mouth: 0.35 },
  thinking: { EA_card_question: 0.85, EA_relaxed_eye: 0.5, EA_brow_relaxed: 0.35 },
  surprised: { EA_surprised_eye: 1, EA_surprised_mouth: 1, EA_brow_surprised: 1 },
  sleepy: { EA_blink: 0.55, EA_relaxed_mouth: 0.5, EA_brow_relaxed: 0.4 },
  gentle: { EA_relaxed_eye: 0.8, EA_sad_mouth: 0.35, EA_brow_relaxed: 0.5 }
};

const CONTROLLED = [
  'EA_happy_eye', 'EA_happy_mouth', 'EA_brow_happy',
  'EA_relaxed_eye', 'EA_relaxed_mouth', 'EA_brow_relaxed',
  'EA_sad_eye', 'EA_sad_mouth', 'EA_brow_sad',
  'EA_surprised_eye', 'EA_surprised_mouth', 'EA_brow_surprised',
  'EA_card_blush', 'EA_card_question', 'EA_card_shyslashes',
  'EA_blink', 'EA_aa', 'EA_ih', 'EA_ou', 'EA_ee', 'EA_oh'
];

export class VRMAvatar {
  static async create({ canvas, url, onProgress }) {
    const avatar = new VRMAvatar(canvas);
    try {
      await avatar.load(url, onProgress);
      return avatar;
    } catch (e) {
      avatar.dispose();
      throw e;
    }
  }

  constructor(canvas) {
    this.canvas = canvas;
    this.voiceOn = true;
    this.rate = 1;
    this.mouthGain = 1;
    this.gazeFollow = true;
    this.speaking = false;
    this.headHit = null;
    this.onMood = null;
    this.onPat = null;
    this.onPoke = null;

    this.mood = 'neutral';
    this.moodUntil = 0;
    this.moodTilt = 0;
    this.moodNod = 0;
    this.mouthOpen = 0;
    this.mouthTarget = 0;
    this.blinkValue = 0;
    this.blinkStart = -1;
    this.nextBlink = performance.now() + 2200;
    this.speech = null;
    this.speechResolve = null;
    this.safetyTimer = 0;
    this.ttsEnded = true;
    this.ttsStarted = false;
    this.ttsBoundary = 0;
    this.lastBoundaryAt = 0;
    this.lastMouse = 0;
    this.mouseNX = 0;
    this.mouseNY = 0;
    this.gazeX = 0;
    this.gazeY = 0;

    this.rafId = 0;
    this.lastRender = 0;
    this.lastActivity = performance.now();
    this.disposed = false;
    this.pointerAbort = null;

    this.renderer = new THREE.WebGLRenderer({
      canvas, antialias: true, alpha: true, powerPreference: 'high-performance'
    });
    const compact = window.matchMedia && window.matchMedia('(max-width: 940px)').matches;
    this.renderer.setPixelRatio(Math.min(compact ? 1.5 : 2, window.devicePixelRatio || 1));
    this.renderer.outputColorSpace = THREE.SRGBColorSpace;
    this.renderer.toneMapping = THREE.ACESFilmicToneMapping;
    this.renderer.toneMappingExposure = 0.96;

    this.scene = new THREE.Scene();
    this.camera = new THREE.PerspectiveCamera(30, 1, 0.05, 50);
    this.clock = new THREE.Clock();
    this.raycaster = new THREE.Raycaster();
    this.pointer = new THREE.Vector2();

    this.setupLights();
    this.setupGround();
    this.resize();
    this.observer = new ResizeObserver(() => this.resize());
    this.observer.observe(canvas.parentElement || canvas);

    this.loadVoices();
    if ('speechSynthesis' in window) {
      this.onVoicesChanged = () => this.loadVoices();
      window.speechSynthesis.addEventListener('voiceschanged', this.onVoicesChanged);
    }

    this.onVisibility = () => {
      if (document.hidden) {
        this.stopLoop();
      } else if (!this.disposed) {
        this.lastActivity = performance.now();
        this.clock.getDelta();
        this.startLoop();
      }
    };
    document.addEventListener('visibilitychange', this.onVisibility);

    this.loop = this.loop.bind(this);
    if (!document.hidden) this.startLoop();
  }

  setupLights() {
    this.scene.add(new THREE.HemisphereLight(0xd6f4ff, 0x0a1830, 1.15));

    const key = new THREE.DirectionalLight(0xfff2e4, 1.95);
    key.position.set(2.2, 3.2, 2.6);
    this.scene.add(key);

    const fill = new THREE.DirectionalLight(0x8fd8ff, 0.55);
    fill.position.set(-2.6, 1.8, 1.4);
    this.scene.add(fill);

    const rim = new THREE.DirectionalLight(0x8fe3ff, 1.15);
    rim.position.set(0.4, 2.4, -3.2);
    this.scene.add(rim);

    const under = new THREE.PointLight(0x4d6bfe, 3.5, 3.5, 2);
    under.position.set(0, 0.18, 0.5);
    this.scene.add(under);
  }

  setupGround() {
    const c = document.createElement('canvas');
    c.width = c.height = 256;
    const ctx = c.getContext('2d');
    const g = ctx.createRadialGradient(128, 128, 8, 128, 128, 120);
    g.addColorStop(0, 'rgba(0,8,20,.48)');
    g.addColorStop(0.55, 'rgba(0,8,20,.22)');
    g.addColorStop(1, 'rgba(0,8,20,0)');
    ctx.fillStyle = g;
    ctx.fillRect(0, 0, 256, 256);
    const tex = new THREE.CanvasTexture(c);
    const plane = new THREE.Mesh(
      new THREE.PlaneGeometry(1.9, 1.9),
      new THREE.MeshBasicMaterial({ map: tex, transparent: true, depthWrite: false, opacity: 0.9 })
    );
    plane.rotation.x = -Math.PI / 2;
    plane.position.y = 0.003;
    this.scene.add(plane);
  }

  async load(url, onProgress) {
    const loader = new GLTFLoader();
    loader.register(parser => new VRMLoaderPlugin(parser));
    const gltf = await loader.loadAsync(url, e => {
      if (!onProgress) return;
      if (e.total) onProgress(Math.min(1, e.loaded / e.total), e.loaded, e.total);
      else onProgress(0, e.loaded, 0);
    });
    const vrm = gltf.userData.vrm;
    if (!vrm) throw new Error('not a VRM model');

    this.vrm = vrm;
    this.model = vrm.scene;
    this.scene.add(this.model);
    this.setupHeartsSafe();

    // 可用表情
    this.exprNames = new Set(
      vrm.expressionManager ? Object.keys(vrm.expressionManager.expressionMap) : []
    );
    this.exprState = {};
    for (const k of CONTROLLED) this.exprState[k] = 0;

    // 归一化骨骼
    this.bones = {};
    for (const name of [
      'hips', 'spine', 'chest', 'neck', 'head',
      'leftShoulder', 'leftUpperArm', 'leftLowerArm', 'leftHand',
      'rightShoulder', 'rightUpperArm', 'rightLowerArm', 'rightHand'
    ]) {
      this.bones[name] = vrm.humanoid ? vrm.humanoid.getNormalizedBoneNode(name) : null;
    }

    // 视线目标
    this.lookTarget = new THREE.Object3D();
    this.lookTarget.position.set(0, 1.45, 2.6);
    this.scene.add(this.lookTarget);
    if (vrm.lookAt) {
      vrm.lookAt.target = this.lookTarget;
      vrm.lookAt.autoUpdate = true;
    }

    // 手指自然弯曲，避免 T-pose 的“爪子”感
    this.fingerNodes = [];
    const fingerCurl = {
      ThumbProximal: 0.34, ThumbDistal: 0.3,
      IndexProximal: 0.5, IndexIntermediate: 0.55, IndexDistal: 0.4,
      MiddleProximal: 0.52, MiddleIntermediate: 0.58, MiddleDistal: 0.42,
      RingProximal: 0.5, RingIntermediate: 0.56, RingDistal: 0.4,
      LittleProximal: 0.46, LittleIntermediate: 0.52, LittleDistal: 0.36
    };
    for (const side of ['left', 'right']) {
      for (const [name, curl] of Object.entries(fingerCurl)) {
        const node = vrm.humanoid.getNormalizedBoneNode(side + name);
        if (!node) continue;
        node.rotation.z = (side === 'left' ? 1 : -1) * curl;
        this.fingerNodes.push(node);
      }
    }

    this.fitCamera();
    this.bindPointer();
    this.resize();
  }

  fitCamera() {
    const box = new THREE.Box3().setFromObject(this.model);
    const height = Math.max(0.5, box.max.y - box.min.y);
    this.modelHeight = height;
    const fov = THREE.MathUtils.degToRad(this.camera.fov);
    const dist = (height / 2) / Math.tan(fov / 2) * 1.2;
    this.camera.position.set(dist * 0.07, height * 0.55, dist);
    this.camera.lookAt(0, height * 0.52, 0);
    this.cameraBase = this.camera.position.clone();
  }

  resize() {
    const parent = this.canvas.parentElement || this.canvas;
    const w = Math.max(1, parent.clientWidth);
    const h = Math.max(1, parent.clientHeight);
    this.renderer.setSize(w, h, false);
    this.camera.aspect = w / h;
    this.camera.updateProjectionMatrix();
  }

  loadVoices() {
    if (!('speechSynthesis' in window)) return;
    const list = window.speechSynthesis.getVoices() || [];
    if (!list.length) return;
    this.voice =
      list.find(v => /zh[-_]CN/i.test(v.lang) && /Xiaoxiao|Xiaoyi|Huihui|Yaoyao|晓晓|晓伊|慧慧|瑶瑶|云希/i.test(v.name)) ||
      list.find(v => /zh[-_]CN/i.test(v.lang)) ||
      list.find(v => /^zh/i.test(v.lang)) ||
      null;
  }

  /* ---------------- 表情 / 情绪 ---------------- */
  setupHeartsSafe() {
    // 预留：为后续粒子/爱心层做扩展，当前无需额外资源
  }

  setMood(mood, duration, silent) {
    if (!MOOD_LABEL[mood]) mood = 'neutral';
    this.lastActivity = performance.now();
    this.mood = mood;
    this.moodUntil = duration ? performance.now() + duration : 0;
    const map = {
      neutral: [0, 0], happy: [0.03, 0], shy: [0.085, 0.035], thinking: [-0.055, -0.025],
      surprised: [-0.04, -0.02], sleepy: [0.07, 0.05], gentle: [0.03, 0.012]
    };
    const m = map[mood] || [0, 0];
    this.moodTilt = m[0];
    this.moodNod = m[1];
    if (this.onMood) this.onMood(mood, MOOD_LABEL[mood]);
    if (!silent && mood === 'happy') this.emitHearts(3);
  }

  updateExpressions(dt) {
    if (!this.vrm || !this.vrm.expressionManager) return;
    const target = {};
    for (const k of CONTROLLED) target[k] = 0;
    const mood = MOOD_EXPR[this.mood] || {};
    for (const [k, v] of Object.entries(mood)) {
      if (CONTROLLED.includes(k)) target[k] = v;
    }

    if (this.blinkValue > 0.02) {
      target.EA_blink = Math.max(target.EA_blink || 0, this.blinkValue);
      target.EA_happy_eye = 0;
      target.EA_relaxed_eye = 0;
      target.EA_sad_eye = 0;
      target.EA_surprised_eye = 0;
    }

    if (this.speaking) {
      target.EA_happy_mouth = 0;
      target.EA_relaxed_mouth = 0;
      target.EA_sad_mouth = 0;
      target.EA_surprised_mouth = 0;
      target.EA_aa = this.mouthOpen * 0.95;
      target.EA_oh = this.mouthOpen * 0.22;
    }

    const speed = this.speaking ? 0.38 : 0.22;
    for (const k of CONTROLLED) {
      if (!this.exprNames.has(k)) continue;
      const cur = this.exprState[k] || 0;
      const next = lerp(cur, clamp(target[k] || 0, 0, 1), k === 'EA_blink' ? 0.55 : speed);
      this.exprState[k] = next;
      this.vrm.expressionManager.setValue(k, next);
    }
  }

  /* ---------------- 姿态 / 视线 ---------------- */
  updatePose(t) {
    if (!this.bones) return;
    const b = this.bones;
    const sway = Math.sin(t * 0.9);
    const breathe = Math.sin(t * 1.3);

    if (b.leftUpperArm) { b.leftUpperArm.rotation.x = 0.1; b.leftUpperArm.rotation.z = -1.15 + sway * 0.012; }
    if (b.rightUpperArm) { b.rightUpperArm.rotation.x = 0.1; b.rightUpperArm.rotation.z = 1.15 - sway * 0.012; }
    if (b.leftLowerArm) { b.leftLowerArm.rotation.x = 0.16; b.leftLowerArm.rotation.z = -0.04; }
    if (b.rightLowerArm) { b.rightLowerArm.rotation.x = 0.16; b.rightLowerArm.rotation.z = 0.04; }

    if (b.hips) b.hips.rotation.z = sway * 0.012;
    if (b.spine) b.spine.rotation.z = Math.sin(t * 0.9 + 0.4) * 0.008;
    if (b.chest) b.chest.rotation.x = breathe * 0.007;
    if (b.neck) {
      b.neck.rotation.z = this.moodTilt + Math.sin(t * 0.65) * 0.008;
      b.neck.rotation.x = this.moodNod + (this.speaking ? Math.sin(t * 6) * 0.012 : 0);
    }
  }

  updateGaze(t) {
    if (!this.vrm || !this.lookTarget) return;
    let tx = 0, ty = 0;
    const idle = performance.now() - this.lastMouse > 5500;
    if (this.gazeFollow && !idle) {
      tx = this.mouseNX * 0.9;
      ty = -this.mouseNY * 0.32;
    } else {
      tx = Math.sin(t * 0.31) * 0.18;
      ty = Math.sin(t * 0.52 + 1) * 0.1;
    }
    if (this.mood === 'thinking') { tx = -0.42; ty = 0.26; }
    else if (this.mood === 'shy') { tx = 0.32; ty = -0.24; }
    else if (this.mood === 'surprised') { tx = 0; ty = 0.12; }
    else if (this.mood === 'sleepy') { tx = 0; ty = -0.18; }

    this.gazeX = lerp(this.gazeX, tx, 0.08);
    this.gazeY = lerp(this.gazeY, ty, 0.08);
    this.lookTarget.position.set(this.gazeX, 1.45 + this.gazeY, 2.6);
  }

  updateBlink(now) {
    if (this.mood === 'happy') {
      this.blinkValue = 0;
      return;
    }
    if (this.blinkStart < 0 && now > this.nextBlink) {
      this.blinkStart = now;
      this.blinkDur = rand(120, 165);
    }
    if (this.blinkStart >= 0) {
      const p = (now - this.blinkStart) / this.blinkDur;
      if (p >= 1) {
        this.blinkStart = -1;
        this.nextBlink = now + rand(2400, 5600);
        this.blinkValue = 0;
      } else {
        this.blinkValue = Math.sin(Math.max(0, p) * Math.PI);
      }
    }
  }

  /* ---------------- 语音 ---------------- */
  estimate(text, rate) {
    const chars = Array.from(text);
    const base = 132 / (rate || 1);
    let t = 0;
    const marks = [];
    for (const ch of chars) {
      t += base;
      if (/[，。！？…、；：,.!?;:]/.test(ch)) t += 170;
      else if (/\s/.test(ch)) t += 40;
      marks.push(t);
    }
    return { total: Math.max(700, t), marks, chars };
  }

  speak(text, opts) {
    opts = opts || {};
    this.stopSpeaking(true);
    const rate = opts.rate || this.rate || 1;
    const est = this.estimate(text, rate);
    const now = performance.now();

    this.lastActivity = now;
    this.speaking = true;
    this.ttsEnded = false;
    this.ttsStarted = false;
    this.ttsBoundary = 0;
    this.lastBoundaryAt = 0;
    this.mouthTarget = 0;
    this.speech = {
      text, chars: est.chars, marks: est.marks, total: est.total,
      start: now, reveal: 0, onReveal: opts.onReveal || null,
      onDone: opts.onDone || null
    };
    this.setMood(opts.emotion || 'neutral', 0, true);

    return new Promise(resolve => {
      this.speechResolve = resolve;
      const finish = () => this.finishSpeech();

      const canTTS = this.voiceOn && 'speechSynthesis' in window && text && text.length <= 260;
      if (canTTS) {
        try {
          const u = new SpeechSynthesisUtterance(text);
          u.lang = 'zh-CN';
          if (this.voice) u.voice = this.voice;
          u.rate = clamp(rate, 0.6, 1.6);
          u.pitch = 1.08;
          u.volume = 1;
          u.onstart = () => { this.ttsStarted = true; };
          u.onboundary = e => {
            if (typeof e.charIndex === 'number') {
              this.ttsBoundary = Math.max(this.ttsBoundary, Math.min(text.length, e.charIndex));
              this.lastBoundaryAt = performance.now();
            }
          };
          u.onend = () => { this.ttsEnded = true; };
          u.onerror = () => { this.ttsEnded = true; };
          window.speechSynthesis.speak(u);

          // 某些无音频环境不会触发 onstart/onend：确认引擎确实没在说话后，退回计时模式
          setTimeout(() => {
            const synth = window.speechSynthesis;
            if (!this.ttsStarted && !this.ttsEnded && !synth.speaking && !synth.pending) {
              this.ttsEnded = true;
            }
          }, 1800);
        } catch (e) {
          this.ttsEnded = true;
        }
      } else {
        this.ttsEnded = true;
      }

      // 只作为兜底：正常应等待 TTS 的 onend，不能按文本估算时长直接截断
      this.safetyTimer = setTimeout(finish, Math.max(18000, est.total * 2.5 + 8000));
    });
  }

  finishSpeech() {
    if (!this.speaking) return;
    this.speaking = false;
    this.ttsEnded = true;
    clearTimeout(this.safetyTimer);
    this.safetyTimer = 0;
    if ('speechSynthesis' in window) {
      try { window.speechSynthesis.cancel(); } catch (e) {}
    }
    if (this.speech && this.speech.onReveal) this.speech.onReveal(this.speech.text, true);
    const done = this.speech && this.speech.onDone;
    this.speech = null;
    this.mouthTarget = 0;
    const r = this.speechResolve;
    this.speechResolve = null;
    if (r) r();
    if (done) done();
  }

  stopSpeaking(silent) {
    if (!this.speaking) return;
    this.speaking = false;
    clearTimeout(this.safetyTimer);
    this.safetyTimer = 0;
    if ('speechSynthesis' in window) {
      try { window.speechSynthesis.cancel(); } catch (e) {}
    }
    // 静默中断也回调 final，避免字幕停在“打字中”
    if (this.speech && this.speech.onReveal) this.speech.onReveal(this.speech.text, true);
    const r = this.speechResolve;
    this.speechResolve = null;
    this.speech = null;
    this.mouthTarget = 0;
    if (r) r();
  }

  /* ---------------- 互动 ---------------- */
  bindPointer() {
    if (!this.pointerAbort) this.pointerAbort = new AbortController();
    const signal = this.pointerAbort.signal;
    this.canvas.addEventListener('pointermove', e => {
      const r = this.canvas.getBoundingClientRect();
      this.mouseNX = ((e.clientX - r.left) / r.width) * 2 - 1;
      this.mouseNY = ((e.clientY - r.top) / r.height) * 2 - 1;
      this.lastMouse = performance.now();
      this.lastActivity = this.lastMouse;
    }, { signal });
    this.canvas.addEventListener('pointerleave', () => {
      this.mouseNX = 0;
      this.mouseNY = 0;
    }, { signal });
    this.canvas.addEventListener('pointerdown', e => {
      if (!this.vrm) return;
      this.lastActivity = performance.now();
      const r = this.canvas.getBoundingClientRect();
      this.pointer.set(
        ((e.clientX - r.left) / r.width) * 2 - 1,
        -((e.clientY - r.top) / r.height) * 2 + 1
      );
      this.raycaster.setFromCamera(this.pointer, this.camera);
      const hits = this.raycaster.intersectObject(this.vrm.scene, true);
      if (!hits.length) return;
      const head = this.vrm.humanoid && this.vrm.humanoid.getRawBoneNode('head');
      if (head) {
        const hp = new THREE.Vector3();
        head.getWorldPosition(hp);
        if (hits[0].point.distanceTo(hp) < 0.5) {
          this.pat();
          return;
        }
      }
      this.poke();
    }, { signal });
  }

  unbindPointer() {
    if (this.pointerAbort) {
      this.pointerAbort.abort();
      this.pointerAbort = null;
    }
  }

  pat() {
    this.setMood('shy', 2600);
    this.emitHearts(6);
    if (this.onPat) this.onPat();
  }

  poke() {
    this.setMood('surprised', 900);
    if (this.onPoke) this.onPoke();
  }

  blinkNow() {
    this.blinkStart = performance.now();
  }

  lookCenter() {
    this.mouseNX = 0;
    this.mouseNY = 0;
    this.lastMouse = performance.now();
    this.setMood('happy', 1200);
  }

  bubble() {
    this.emitHearts(2);
  }

  // 保留 VRMAvatar 对外 API（当前实现无独立粒子层）
  setParticles() {}

  emitHearts(n) {
    if (!this.vrm) return;
    const head = this.vrm.humanoid && this.vrm.humanoid.getRawBoneNode('head');
    if (!head) return;
    const v = new THREE.Vector3();
    head.getWorldPosition(v);
    v.project(this.camera);
    const r = this.canvas.getBoundingClientRect();
    const x = (v.x * 0.5 + 0.5) * r.width;
    const y = (-v.y * 0.5 + 0.5) * r.height;
    const layer = this.canvas.parentElement;
    for (let i = 0; i < n; i++) {
      const s = document.createElement('span');
      s.className = 'vrm-heart';
      s.textContent = '♥';
      s.style.left = (x + rand(-46, 46)) + 'px';
      s.style.top = (y + rand(-26, 26)) + 'px';
      s.style.fontSize = rand(11, 20) + 'px';
      s.style.setProperty('--dx', rand(-22, 22) + 'px');
      layer.appendChild(s);
      setTimeout(() => s.remove(), 1600);
    }
  }

  /* ---------------- 主循环 ---------------- */
  startLoop() {
    if (this.rafId || this.disposed || document.hidden) return;
    this.rafId = requestAnimationFrame(this.loop);
  }

  stopLoop() {
    if (this.rafId) {
      cancelAnimationFrame(this.rafId);
      this.rafId = 0;
    }
  }

  dispose() {
    if (this.disposed) return;
    this.disposed = true;
    this.stopLoop();
    this.stopSpeaking(true);
    clearTimeout(this.safetyTimer);
    this.safetyTimer = 0;
    if (this.observer) {
      this.observer.disconnect();
      this.observer = null;
    }
    document.removeEventListener('visibilitychange', this.onVisibility);
    if (this.onVoicesChanged && 'speechSynthesis' in window) {
      window.speechSynthesis.removeEventListener('voiceschanged', this.onVoicesChanged);
      this.onVoicesChanged = null;
    }
    this.unbindPointer();
    if (this.model) {
      this.model.traverse(o => {
        if (!o.isMesh) return;
        if (o.geometry) o.geometry.dispose();
        const mats = Array.isArray(o.material) ? o.material : [o.material];
        for (const m of mats) {
          if (!m) continue;
          for (const key of Object.keys(m)) {
            const v = m[key];
            if (v && v.isTexture && v.dispose) v.dispose();
          }
          if (m.dispose) m.dispose();
        }
      });
      this.model = null;
    }
    this.vrm = null;
    if (this.renderer) {
      try { this.renderer.dispose(); } catch (e) {}
      try { if (this.renderer.forceContextLoss) this.renderer.forceContextLoss(); } catch (e) {}
    }
  }

  loop(ts) {
    if (this.disposed) return;
    if (document.hidden) {
      this.rafId = 0;
      return;
    }
    this.rafId = requestAnimationFrame(this.loop);
    const now = typeof ts === 'number' ? ts : performance.now();

    if (this.speaking || this.mood !== 'neutral' || now - this.lastActivity < 1800) {
      this.lastActivity = now;
    }
    const idle = !this.speaking && now - this.lastActivity >= 1800;
    // 待机时降到约 30fps，说话/互动时保持满帧
    if (idle && now - this.lastRender < 32) return;
    this.lastRender = now;

    const dt = Math.min(0.05, this.clock.getDelta());
    const t = this.clock.elapsedTime;

    if (this.moodUntil && now > this.moodUntil && !this.speaking) {
      this.moodUntil = 0;
      this.setMood('neutral', 0);
    }

    if (this.speech) {
      const sp = this.speech;
      const elapsed = now - sp.start;
      let idx = 0;
      while (idx < sp.marks.length && sp.marks[idx] <= elapsed) idx++;
      if (this.ttsBoundary > idx) idx = this.ttsBoundary;
      idx = Math.min(idx, sp.chars.length);
      if (idx !== sp.reveal) {
        sp.reveal = idx;
        if (sp.onReveal) sp.onReveal(sp.chars.slice(0, idx).join(''), false);
      }

      // 口型：有 TTS 边界回调时优先按 charIndex 驱动，无 TTS 时用估算时序兜底
      const PUNCT = /[，。！？…、；：,.!?;:\s]/;
      let target = 0;
      if (this.ttsStarted) {
        const bIdx = Math.min(this.ttsBoundary, sp.chars.length - 1);
        const ch = sp.chars[bIdx] || '';
        if (ch && !PUNCT.test(ch)) {
          const since = Math.max(0, now - this.lastBoundaryAt);
          const pulse = since < 260 ? 1 : Math.max(0.35, 1 - since / 700);
          target = (0.4 + 0.45 * Math.abs(Math.sin(since * 0.02 + bIdx * 1.7))) * pulse * this.mouthGain;
        }
      } else {
        const ch = sp.chars[Math.min(idx, sp.chars.length - 1)] || '';
        if (ch && !PUNCT.test(ch)) {
          target = (0.35 + 0.4 * Math.abs(Math.sin(now * 0.021 + idx * 1.93))) * this.mouthGain;
        }
      }
      this.mouthTarget = clamp(target, 0, 1);

      if (idx >= sp.chars.length) {
        const synth = 'speechSynthesis' in window ? window.speechSynthesis : null;
        const ttsDone = this.ttsEnded || (this.ttsStarted && synth && !synth.speaking && !synth.pending);
        if (ttsDone && elapsed > sp.total * 0.9) {
          this.finishSpeech();
        } else if (elapsed > sp.total + 20000) {
          // 极端情况：TTS 卡死，避免永久占用
          this.finishSpeech();
        }
      }
    } else {
      this.mouthTarget = 0;
    }
    this.mouthOpen = lerp(this.mouthOpen, this.mouthTarget, 0.3);

    this.updateBlink(now);
    this.updatePose(t);
    this.updateGaze(t);
    this.updateExpressions(dt);

    if (this.vrm) this.vrm.update(dt);
    this.renderer.render(this.scene, this.camera);
  }
}

window.VRMAvatar = VRMAvatar;
window.VRM_MOOD_LABEL = MOOD_LABEL;
