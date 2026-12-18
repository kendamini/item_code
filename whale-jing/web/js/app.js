/* ============================================================
   鲸灵 · 对话应用
   语音 → 文字 → 意图 → 回应
   ============================================================ */
(function () {
  'use strict';

  const $ = id => document.getElementById(id);
  const pick = arr => arr[Math.floor(Math.random() * arr.length)];

  const STORE_KEY = 'whalejing.settings.v1';

  const DEFAULTS = {
    voice: true,
    rate: 1,
    mouthGain: 1,
    gaze: true,
    useLLM: false,
    llmEndpoint: '/api/chat'
  };

  function loadSettings() {
    try {
      const raw = localStorage.getItem(STORE_KEY);
      if (!raw) return Object.assign({}, DEFAULTS);
      return Object.assign({}, DEFAULTS, JSON.parse(raw) || {});
    } catch (e) { return Object.assign({}, DEFAULTS); }
  }

  const settings = loadSettings();

  function saveSettings() {
    try {
      localStorage.setItem(STORE_KEY, JSON.stringify(settings));
    } catch (e) {}
  }

  const els = {
    vrmStage: $('vrmStage'),
    vrmCanvas: $('vrmCanvas'),
    vrmLoading: $('vrmLoading'),
    vrmProgress: $('vrmProgress'),
    speech: $('speech'),
    speechText: $('speechText'),
    speechInner: $('speechInner'),
    speechMeta: $('speechMeta'),
    chatLog: $('chatLog'),
    intent: $('intentChip'),
    mood: $('moodLabel'),
    input: $('input'),
    btnSend: $('btnSend'),
    btnMic: $('btnMic'),
    btnVoice: $('btnVoice'),
    btnPanel: $('btnPanel'),
    panel: $('panel'),
    panelTitle: $('panelTitle'),
    btnClosePanel: $('btnClosePanel'),
    pipeSteps: document.querySelectorAll('.pipe-step'),
    pipeHear: $('pipeHear'),
    pipeUnderstand: $('pipeUnderstand'),
    pipeReply: $('pipeReply'),
    userline: $('userline'),
    userText: $('userText'),
    hint: $('hint'),
    toast: $('toast'),
    engineLabel: $('engineLabel'),
    enginePill: $('enginePill'),
    llmStatus: $('llmStatus'),
    tgLLM: $('tgLLM'),
    tgVoice: $('tgVoice'),
    tgGaze: $('tgGaze'),
    rgRate: $('rgRate'),
    rgMouth: $('rgMouth'),
    rateVal: $('rateVal'),
    mouthVal: $('mouthVal'),
    llmEndpoint: $('llmEndpoint'),
    moodGrid: $('moodGrid'),
    btnTestLLM: $('btnTestLLM'),
    btnReset: $('btnReset'),
    actBlink: $('actBlink'),
    actLook: $('actLook'),
    actBubble: $('actBubble')
  };

  // 轻量埋点：console.debug 输出，可通过 window.WhaleJing.metrics 读取
  const metrics = {
    events: [],
    emit(name, data) {
      const entry = Object.assign({ event: name, ts: Math.round(performance.now()) }, data || {});
      this.events.push(entry);
      if (this.events.length > 200) this.events.shift();
      console.debug('[metrics]', entry);
    }
  };

  // VRM 加载完成前使用空实现占位，主界面不再有任何 SVG 角色
  const placeholderAvatar = {
    voiceOn: true, rate: 1, mouthGain: 1, gazeFollow: true, speaking: false, headHit: null,
    onMood: null, onPat: null, onPoke: null,
    setMood() {}, setParticles() {}, stopSpeaking() {}, pat() {}, poke() {},
    blinkNow() {}, lookCenter() {}, bubble() {},
    speak(text, opts) {
      if (opts && opts.onReveal) opts.onReveal(text, true);
      if (opts && opts.onDone) opts.onDone();
      return Promise.resolve();
    }
  };
  let avatar = placeholderAvatar;
  const brain = window.WhaleBrain;

  const state = {
    turn: 0,
    busy: false,
    history: [],
    memory: {},
    lastSpontaneous: 0,
    recognition: null,
    listening: false,
    asrSent: false,
    asrTranscript: '',
    llmOnline: false,
    llmModel: '',
    llmCtrl: null,
    introDone: false,
    vrmReady: false
  };

  /* ------------------------------------------------------------
     通用 UI
     ------------------------------------------------------------ */
  let toastTimer = 0;
  function toast(msg, ms) {
    els.toast.textContent = msg;
    els.toast.classList.add('show');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => els.toast.classList.remove('show'), ms || 3200);
  }

  function setSpeech(text, opts) {
    opts = opts || {};
    els.speech.classList.add('show');
    els.speechInner.textContent = text == null ? '……' : text;
    els.speechText.classList.toggle('typing', !!opts.typing);
    if (opts.speaking !== undefined) els.speech.classList.toggle('speaking', !!opts.speaking);
  }

  const MOOD_LABEL = {
    neutral: '平静', happy: '开心', shy: '害羞', thinking: '思考',
    surprised: '惊讶', sleepy: '困倦', gentle: '温柔'
  };

  function setMood(mood, label) {
    els.mood.textContent = label || MOOD_LABEL[mood] || '平静';
    if (els.moodGrid) {
      els.moodGrid.querySelectorAll('button').forEach(b => {
        b.classList.toggle('on', b.dataset.mood === mood);
      });
    }
  }

  function setIntent(label, conf, source) {
    if (!label) {
      els.intent.textContent = '意图 · 待机';
      els.intent.classList.remove('active');
      return;
    }
    const pct = conf ? ` ${Math.round(conf * 100)}%` : '';
    els.intent.textContent = `意图 · ${label}${pct}${source === 'llm' ? ' · LLM' : ''}`;
    els.intent.classList.add('active');
  }

  function setPipe(step, value, mode) {
    const map = { hear: 'pipeHear', understand: 'pipeUnderstand', reply: 'pipeReply' };
    const el = els[map[step]];
    if (el && value != null) el.textContent = value;
    els.pipeSteps.forEach(s => {
      if (s.dataset.step === step) {
        s.classList.toggle('active', mode === 'active');
        s.classList.toggle('done', mode === 'done');
      } else if (mode === 'active') {
        s.classList.remove('active');
      }
    });
  }

  function resetPipeline(delay) {
    setTimeout(() => {
      els.pipeSteps.forEach(s => s.classList.remove('active', 'done'));
      els.pipeHear.textContent = '等待声音';
      els.pipeUnderstand.textContent = '待理解';
      els.pipeReply.textContent = '待回应';
    }, delay || 2600);
  }

  function showUserLine(text, listening) {
    els.userText.textContent = text || '';
    els.userline.classList.add('show');
    els.userline.classList.toggle('listening', !!listening);
    clearTimeout(showUserLine._t);
    if (!listening) {
      showUserLine._t = setTimeout(() => els.userline.classList.remove('show'), 7000);
    }
  }

  function hideUserLine() {
    els.userline.classList.remove('show', 'listening');
  }

  // 最近对话记录（可滚动回看，最多保留 8 条）
  function appendChatLog(role, text) {
    if (!els.chatLog) return;
    const item = document.createElement('div');
    item.className = 'chat-item ' + role;
    const tag = document.createElement('span');
    tag.className = 'chat-tag';
    tag.textContent = role === 'user' ? '你' : '鲸灵';
    const body = document.createElement('span');
    body.className = 'chat-body';
    body.textContent = text;
    item.appendChild(tag);
    item.appendChild(body);
    els.chatLog.appendChild(item);
    while (els.chatLog.children.length > 8) els.chatLog.removeChild(els.chatLog.firstChild);
    els.chatLog.classList.add('has-items');
    els.chatLog.scrollTop = els.chatLog.scrollHeight;
  }

  function clearChatLog() {
    if (!els.chatLog) return;
    els.chatLog.textContent = '';
    els.chatLog.classList.remove('has-items');
  }

  function paintRange(el) {
    if (!el) return;
    const min = Number(el.min || 0), max = Number(el.max || 100), val = Number(el.value || 0);
    const pct = max > min ? ((val - min) / (max - min)) * 100 : 0;
    el.style.setProperty('--p', pct.toFixed(1) + '%');
  }

  function setEngine() {
    if (settings.useLLM && state.llmOnline) {
      els.engineLabel.textContent = state.llmModel ? `大模型 · ${state.llmModel}` : '大模型已接入';
      els.enginePill.classList.add('llm');
    } else {
      els.engineLabel.textContent = '本地对话引擎';
      els.enginePill.classList.remove('llm');
    }
  }

  function setLLMStatus(on, text) {
    els.llmStatus.classList.toggle('on', !!on);
    els.llmStatus.textContent = '';
    const dot = document.createElement('span');
    dot.className = 'dot';
    els.llmStatus.appendChild(dot);
    els.llmStatus.appendChild(document.createTextNode(text));
    els.tgLLM.checked = !!settings.useLLM;
    setEngine();
  }

  /* ------------------------------------------------------------
     语音合成开关
     ------------------------------------------------------------ */
  function applyVoice() {
    avatar.voiceOn = !!settings.voice;
    els.btnVoice.classList.toggle('muted', !settings.voice);
    els.tgVoice.checked = !!settings.voice;
    if (!settings.voice) {
      avatar.ttsEnded = true;
      if ('speechSynthesis' in window) {
        try { window.speechSynthesis.cancel(); } catch (e) {}
      }
    }
    saveSettings();
  }

  els.btnVoice.addEventListener('click', () => {
    settings.voice = !settings.voice;
    applyVoice();
    toast(settings.voice ? '语音已开启' : '语音已静音（仍会显示文字与口型）');
  });

  /* ------------------------------------------------------------
     角色反应
     ------------------------------------------------------------ */
  const PAT_LINES = [
    '……别摸头。尾鳍会乱的。',
    '唔。你的手心是暖的。',
    '再摸一下，我就要记住你了。',
    '好痒。海里的鱼都不这么打招呼。'
  ];
  const POKE_LINES = [
    '呀。你戳到我的气泡了。',
    '我在呢。不用戳。',
    '尾鳍被你吓了一跳。',
    '……你手好快。'
  ];

  async function spontaneous(text, emotion) {
    if (!state.vrmReady) return;
    const now = performance.now();
    if (now - state.lastSpontaneous < 1400) return;
    state.lastSpontaneous = now;
    abortLLM();
    avatar.stopSpeaking(true);
    const my = ++state.turn;
    state.busy = false;
    // 互动台词不写入 state.history，避免污染大模型上下文
    state.memory.lastReply = text;
    setSpeech('', { typing: true, speaking: true });
    setPipe('reply', '说话中', 'active');
    avatar.setMood(emotion || 'shy', 2600);
    await avatar.speak(text, {
      emotion: emotion || 'shy',
      rate: settings.rate,
      onReveal: (visible, final) => {
        if (my !== state.turn) return;
        setSpeech(visible || '……', { typing: !final, speaking: true });
        if (final) els.speech.classList.remove('speaking');
      }
    });
    if (my !== state.turn) return;
    els.speech.classList.remove('speaking');
    setPipe('reply', '完成', 'done');
    state.busy = false;
    setTimeout(() => { if (my === state.turn) avatar.setMood('neutral', 0); }, 2600);
    resetPipeline(3000);
  }

  const handleMood = (mood, label) => setMood(mood, label);
  const handlePat = () => spontaneous(pick(PAT_LINES), 'shy');
  const handlePoke = () => spontaneous(pick(POKE_LINES), 'surprised');
  function bindAvatar(a) {
    a.onMood = handleMood;
    a.onPat = handlePat;
    a.onPoke = handlePoke;
  }
  bindAvatar(avatar);

  function abortLLM() {
    if (state.llmCtrl) {
      try { state.llmCtrl.abort(); } catch (e) {}
      state.llmCtrl = null;
    }
  }

  // 点击气泡/按键打断：取消在途 LLM 请求 + 停止 TTS + 字幕收敛
  function interrupt() {
    const wasStreaming = !!state.llmCtrl;
    abortLLM();
    if (wasStreaming) {
      state.turn++;
      const shown = els.speechInner.textContent;
      setSpeech(shown && shown !== '……' ? shown : '……', { typing: false, speaking: false });
      els.speech.classList.remove('speaking');
      setPipe('reply', '已打断', '');
      state.busy = false;
      toast('已打断', 1600);
    }
    if (avatar.speaking) avatar.stopSpeaking();
  }

  els.speech.addEventListener('click', interrupt);
  els.speech.addEventListener('keydown', e => {
    if (e.key === 'Enter' || e.key === ' ') {
      e.preventDefault();
      interrupt();
    }
  });

  /* ------------------------------------------------------------
     意图链路
     ------------------------------------------------------------ */
  function applyIntent(result) {
    const conf = result.confidence;
    const label = result.label || (brain.INTENT_LABEL[result.intent] || '闲聊');
    setIntent(label, conf, result.source);
    setPipe('understand', `${label} · ${Math.round(conf * 100)}%`, 'done');
    if (result.name) {
      state.memory.name = result.name;
    }
    state.memory.mood = result.emotion;
  }

  function resolveLLMCall(endpoint) {
    const clean = endpoint.replace(/\/+$/, '');
    if (clean === '/api/chat') return { mode: 'stream', url: clean + '/stream' };
    if (clean.endsWith('/api/chat/stream')) return { mode: 'stream', url: endpoint };
    return { mode: 'json', url: endpoint };
  }

  async function readSSE(res, onEvent) {
    if (!res.body || !res.body.getReader) throw new Error('浏览器不支持流式读取');
    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    let buf = '';
    const parseBlock = block => {
      for (const line of block.split('\n')) {
        if (!line.startsWith('data:')) continue;
        const data = line.slice(5).trim();
        if (!data) continue;
        let obj;
        try { obj = JSON.parse(data); } catch (e) { continue; }
        onEvent(obj);
      }
    };
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buf += decoder.decode(value, { stream: true });
      let idx;
      while ((idx = buf.indexOf('\n\n')) >= 0) {
        const block = buf.slice(0, idx);
        buf = buf.slice(idx + 2);
        parseBlock(block);
      }
    }
    buf += decoder.decode();
    if (buf.trim()) parseBlock(buf);
  }

  async function callLLMStream(url, body, opts) {
    const res = await fetch(url, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
      signal: opts.signal
    });
    if (!res.ok) {
      let detail = '';
      try { detail = (await res.text()).slice(0, 120); } catch (e) {}
      throw new Error(`HTTP ${res.status} ${detail}`);
    }
    let raw = '';
    let donePayload = null;
    let streamError = '';
    let sawDelta = false;
    await readSSE(res, ev => {
      if (typeof ev.delta === 'string') {
        raw += ev.delta;
        if (!sawDelta) {
          sawDelta = true;
          if (opts.onFirstChunk) opts.onFirstChunk();
        }
        if (opts.onPartial) {
          const partial = brain.extractPartialReply(raw);
          if (partial) opts.onPartial(partial.slice(0, 240));
        }
      } else if (ev.done) {
        donePayload = ev;
      } else if (ev.error) {
        streamError = ev.error;
      }
    });
    if (streamError) throw new Error(streamError);
    const content = (donePayload && donePayload.content) || raw;
    if (!content) throw new Error('空响应');
    const parsed = brain.parseLLM(content);
    if (!parsed) throw new Error('响应解析失败');
    return { parsed, model: (donePayload && donePayload.model) || '' };
  }

  async function callLLM(text, opts) {
    opts = opts || {};
    const endpoint = (settings.llmEndpoint || '/api/chat').trim();
    if (!endpoint) throw new Error('未配置接口');
    if (location.protocol === 'file:' && endpoint.startsWith('/')) {
      throw new Error('file:// 下无法访问本地接口，请用 python server/app.py 启动');
    }
    const target = resolveLLMCall(endpoint);
    const messages = brain.llmMessages(text, { history: state.history.slice(0, -1) });
    if (target.mode === 'stream') {
      return callLLMStream(target.url, {
        messages,
        temperature: 0.85,
        max_tokens: 320,
        stream: true
      }, opts);
    }
    const res = await fetch(target.url, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ messages, temperature: 0.85, max_tokens: 320 }),
      signal: opts.signal
    });
    if (!res.ok) {
      let detail = '';
      try { detail = (await res.text()).slice(0, 120); } catch (e) {}
      throw new Error(`HTTP ${res.status} ${detail}`);
    }
    const data = await res.json();
    const content = data.content || (data.choices && data.choices[0] && data.choices[0].message && data.choices[0].message.content);
    if (!content) throw new Error('空响应');
    const parsed = brain.parseLLM(content);
    if (!parsed) throw new Error('响应解析失败');
    return { parsed, model: data.model || '' };
  }

  function currentModelLabel() {
    return state.llmModel || '大模型';
  }

  async function send(raw, opts) {
    opts = opts || {};
    const text = String(raw == null ? '' : raw).trim();
    if (!text) return;
    if (!state.vrmReady) {
      toast('3D 角色还在加载，请稍等…', 1600);
      return;
    }

    state.introDone = true;
    els.hint.classList.add('hide');
    abortLLM();
    avatar.stopSpeaking(true);
    if (state.listening && state.recognition) {
      state.asrSent = true;
      try { state.recognition.stop(); } catch (e) {}
    }
    const my = ++state.turn;
    state.busy = true;

    hideUserLine();
    showUserLine(text, false);
    state.history.push({ role: 'user', content: text });
    if (state.history.length > 24) state.history = state.history.slice(-24);
    appendChatLog('user', text);

    setPipe('hear', opts.voice ? '已转写' : '文字输入', 'done');
    setPipe('understand', '识别意图…', 'active');
    setPipe('reply', '待回应', '');
    setIntent('', 0);
    setSpeech('……', { typing: true, speaking: false });
    avatar.setMood('thinking', 0);
    els.speechMeta.textContent = '正在理解 · 本地意图引擎';

    const started = performance.now();
    const turnInfo = { turn: my, input: opts.voice ? 'voice' : 'text' };
    let firstChunkMs = null;

    let result = null;
    let llmFailed = false;
    if (settings.useLLM && state.llmOnline) {
      els.speechMeta.textContent = '正在理解 · 大模型';
      setPipe('understand', '大模型理解中…', 'active');
      const ctrl = new AbortController();
      state.llmCtrl = ctrl;
      const timer = setTimeout(() => { try { ctrl.abort(); } catch (e) {} }, 25000);
      try {
        const out = await callLLM(text, {
          signal: ctrl.signal,
          onFirstChunk: () => {
            if (my !== state.turn) return;
            firstChunkMs = Math.round(performance.now() - started);
            metrics.emit('llm_first_chunk', { ms: firstChunkMs });
          },
          onPartial: partial => {
            if (my !== state.turn) return;
            setSpeech(partial, { typing: true, speaking: false });
            els.speechMeta.textContent = `${currentModelLabel()} · 流式生成中`;
          }
        });
        if (my !== state.turn) return;
        result = out.parsed;
        if (out.model) state.llmModel = out.model;
      } catch (e) {
        if (my !== state.turn) return; // 已被新 turn 接管或主动打断
        llmFailed = true;
        console.warn('[LLM]', e);
      } finally {
        clearTimeout(timer);
        if (state.llmCtrl === ctrl) state.llmCtrl = null;
      }
    }
    if (my !== state.turn) return;

    if (!result) {
      result = brain.compose(text, { memory: state.memory, history: state.history });
    }
    const intentMs = Math.round(performance.now() - started);
    metrics.emit('intent_done', { ms: intentMs, source: result.source || 'local' });

    if (result.name) state.memory.name = result.name;
    state.memory.lastReply = result.text;
    state.memory.turns = (state.memory.turns || 0) + 1;

    applyIntent(result);
    state.history.push({ role: 'assistant', content: result.text });
    if (state.history.length > 24) state.history = state.history.slice(-24);
    appendChatLog('assistant', result.text);

    avatar.setMood(result.emotion || 'neutral', 0);
    setPipe('reply', '说话中', 'active');
    els.speechMeta.textContent = result.source === 'llm'
      ? `${currentModelLabel()} · 实时回复`
      : '本地对话引擎 · 角色化回复';
    setSpeech('', { typing: true, speaking: true });

    if (llmFailed) toast('大模型未响应，已切回本地对话', 2600);

    const reply = result.text;
    const ttsStart = performance.now();
    metrics.emit('tts_start', { chars: reply.length, source: result.source || 'local' });
    await avatar.speak(reply, {
      emotion: result.emotion || 'neutral',
      rate: settings.rate,
      onReveal: (visible, final) => {
        if (my !== state.turn) return;
        setSpeech(visible || '……', { typing: !final, speaking: true });
        if (final) {
          els.speech.classList.remove('speaking');
          els.speechInner.textContent = reply;
        }
      }
    });

    if (my !== state.turn) return;
    const ttsMs = Math.round(performance.now() - ttsStart);
    metrics.emit('tts_end', { ms: ttsMs });
    els.speech.classList.remove('speaking');
    setSpeech(reply, { typing: false });
    setPipe('reply', '完成', 'done');
    els.speechMeta.textContent = result.source === 'llm'
      ? `${currentModelLabel()} · 一轮对话`
      : '本地对话引擎 · 初代原型';
    state.busy = false;
    const linger = result.emotion === 'thinking' ? 1000 : 3400;
    setTimeout(() => { if (my === state.turn) avatar.setMood('neutral', 0); }, linger);

    metrics.emit('turn_done', {
      input: turnInfo.input,
      source: result.source || 'local',
      first_chunk_ms: firstChunkMs,
      intent_ms: intentMs,
      tts_ms: ttsMs,
      total_ms: Math.round(performance.now() - started)
    });

    resetPipeline(3400);
  }

  /* ------------------------------------------------------------
     输入 / 快捷语
     ------------------------------------------------------------ */
  els.btnSend.addEventListener('click', () => {
    const v = els.input.value.trim();
    if (!v) { els.input.focus(); return; }
    els.input.value = '';
    send(v);
  });

  els.input.addEventListener('keydown', e => {
    if (e.key === 'Enter' && !e.isComposing) {
      e.preventDefault();
      const v = els.input.value.trim();
      if (!v) return;
      els.input.value = '';
      send(v);
    }
  });

  document.querySelectorAll('.chip').forEach(chip => {
    chip.addEventListener('click', () => {
      const p = chip.dataset.prompt;
      if (!p) return;
      els.input.value = '';
      send(p);
    });
  });

  /* ------------------------------------------------------------
     浏览器语音识别
     ------------------------------------------------------------ */
  let asrPending = null;
  let asrRaf = 0;
  function scheduleASRUpdate(fn) {
    asrPending = fn;
    if (asrRaf) return;
    asrRaf = requestAnimationFrame(() => {
      asrRaf = 0;
      const run = asrPending;
      asrPending = null;
      if (run) run();
    });
  }

  function initRecognition() {
    const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (!SR) return null;
    const rec = new SR();
    rec.lang = 'zh-CN';
    rec.interimResults = true;
    rec.continuous = false;
    rec.maxAlternatives = 1;

    rec.onstart = () => {
      abortLLM();
      avatar.stopSpeaking(true);
      if (els.speechText.classList.contains('typing')) {
        const shown = els.speechInner.textContent;
        setSpeech(shown && shown !== '……' ? shown : '……', { typing: false, speaking: false });
        els.speech.classList.remove('speaking');
      }
      state.turn++;
      state.busy = false;
      state.listening = true;
      state.asrSent = false;
      state.asrTranscript = '';
      els.btnMic.classList.add('listening');
      els.input.placeholder = '正在听…';
      setPipe('hear', '正在听…', 'active');
      showUserLine(' ', true);
      els.speechMeta.textContent = '正在听你说话…';
      avatar.setMood('neutral', 0);
      els.hint.classList.add('hide');
    };

    rec.onresult = ev => {
      let interim = '';
      let final = '';
      for (let i = ev.resultIndex; i < ev.results.length; i++) {
        const r = ev.results[i];
        const txt = r[0] ? r[0].transcript : '';
        if (r.isFinal) final += txt; else interim += txt;
      }
      const text = (final || interim).trim();
      if (!text) return;
      state.asrTranscript = text;
      scheduleASRUpdate(() => {
        els.input.value = text;
        showUserLine(text, !final);
        setPipe('hear', final ? '已转写' : '转写中…', final ? 'done' : 'active');
      });
      if (final) {
        metrics.emit('asr_final', { chars: text.length });
        els.btnMic.classList.remove('listening');
        state.listening = false;
        if (state.asrSent) return;
        state.asrSent = true;
        setTimeout(() => {
          if (myASRStillValid()) {
            els.input.value = '';
            send(text, { voice: true });
          }
        }, 360);
      }
    };

    rec.onerror = e => {
      state.listening = false;
      els.btnMic.classList.remove('listening');
      els.input.placeholder = '和鲸灵说点什么…';
      if (e.error === 'not-allowed' || e.error === 'service-not-allowed') {
        toast('麦克风权限被拒绝。可在浏览器地址栏允许，或直接打字。', 3600);
      } else if (e.error === 'no-speech') {
        toast('没听清。再说一次，或者打字也行。', 2600);
      } else if (e.error === 'network') {
        toast('语音识别需要联网。也可以直接打字。', 3000);
      } else if (e.error !== 'aborted') {
        toast('语音识别暂时不可用：' + e.error, 3000);
      }
      setPipe('hear', '等待声音', '');
      if (!state.busy) els.speechMeta.textContent = '本地对话 · 初代原型';
      hideUserLine();
    };

    rec.onend = () => {
      state.listening = false;
      els.btnMic.classList.remove('listening');
      els.input.placeholder = '和鲸灵说点什么…';
      if (!state.busy) els.speechMeta.textContent = '本地对话 · 初代原型';
      if (!state.asrSent && state.asrTranscript.trim()) {
        const text = state.asrTranscript.trim();
        state.asrSent = true;
        setTimeout(() => {
          if (myASRStillValid()) {
            els.input.value = '';
            send(text, { voice: true });
          }
        }, 260);
      }
    };

    return rec;
  }

  function myASRStillValid() {
    return !state.listening;
  }

  els.btnMic.addEventListener('click', () => {
    if (!state.vrmReady) {
      toast('3D 角色还在加载，请稍等…', 1600);
      return;
    }
    if (state.listening) {
      try { state.recognition && state.recognition.stop(); } catch (e) {}
      return;
    }
    if (!state.recognition) state.recognition = initRecognition();
    if (!state.recognition) {
      toast('当前浏览器不支持语音识别，请用 Edge / Chrome，或直接打字。', 3600);
      els.input.focus();
      return;
    }
    try {
      state.recognition.start();
    } catch (e) {
      toast('麦克风启动失败：' + (e.message || e), 2600);
    }
  });

  /* ------------------------------------------------------------
     舞台控制
     ------------------------------------------------------------ */
  let lastPanelFocus = null;
  function openPanel(open) {
    const isOpen = els.panel.classList.contains('open');
    if (open === isOpen) return;
    els.panel.classList.toggle('open', open);
    els.btnPanel.setAttribute('aria-expanded', open ? 'true' : 'false');
    if (els.panel && 'inert' in els.panel) els.panel.inert = !open;
    if (open) {
      lastPanelFocus = document.activeElement;
      if (els.panelTitle) {
        try { els.panelTitle.focus(); } catch (e) {}
      }
    } else {
      const target = (lastPanelFocus && lastPanelFocus.focus) ? lastPanelFocus : els.btnPanel;
      try { target.focus(); } catch (e) {}
      lastPanelFocus = null;
    }
  }
  els.btnPanel.addEventListener('click', () => openPanel(!els.panel.classList.contains('open')));
  els.btnClosePanel.addEventListener('click', () => openPanel(false));
  document.addEventListener('keydown', e => {
    if (e.key === 'Escape' && els.panel.classList.contains('open')) openPanel(false);
  });

  els.moodGrid.addEventListener('click', e => {
    const btn = e.target.closest('button[data-mood]');
    if (!btn) return;
    avatar.setMood(btn.dataset.mood, 4200);
    setMood(btn.dataset.mood);
  });

  els.actBlink.addEventListener('click', () => avatar.blinkNow());
  els.actLook.addEventListener('click', () => avatar.lookCenter());
  els.actBubble.addEventListener('click', () => avatar.bubble());

  els.tgVoice.addEventListener('change', () => {
    settings.voice = els.tgVoice.checked;
    applyVoice();
  });

  els.rgRate.addEventListener('input', () => {
    settings.rate = Number(els.rgRate.value);
    els.rateVal.textContent = settings.rate.toFixed(2) + '×';
    paintRange(els.rgRate);
    avatar.rate = settings.rate;
    saveSettings();
  });

  els.rgMouth.addEventListener('input', () => {
    settings.mouthGain = Number(els.rgMouth.value);
    els.mouthVal.textContent = settings.mouthGain.toFixed(2) + '×';
    paintRange(els.rgMouth);
    avatar.mouthGain = settings.mouthGain;
    saveSettings();
  });

  els.tgGaze.addEventListener('change', () => {
    settings.gaze = els.tgGaze.checked;
    avatar.gazeFollow = settings.gaze;
    saveSettings();
  });

  els.tgLLM.addEventListener('change', () => {
    if (els.tgLLM.checked && !state.llmOnline) {
      toast('大模型接口还没连上。先运行 server/app.py 并配置 API Key，或点“测试连接”。', 4200);
      els.tgLLM.checked = false;
      settings.useLLM = false;
      saveSettings();
      return;
    }
    settings.useLLM = els.tgLLM.checked;
    saveSettings();
    setEngine();
    toast(settings.useLLM ? '已开启大模型增强：意图识别与回复走模型' : '已切回本地意图引擎');
  });

  els.llmEndpoint.addEventListener('change', () => {
    settings.llmEndpoint = els.llmEndpoint.value.trim() || '/api/chat';
    saveSettings();
  });

  els.btnTestLLM.addEventListener('click', async () => {
    const btn = els.btnTestLLM;
    const endpoint = (els.llmEndpoint.value || '/api/chat').trim();
    if (location.protocol === 'file:' && endpoint.startsWith('/')) {
      toast('当前是 file:// 打开。请先运行 python server/app.py，再用 http://127.0.0.1:8787 打开。', 4800);
      return;
    }
    // 接口字段只保留基础地址，测试连接固定走非流式 /api/chat
    const testUrl = endpoint.replace(/\/+$/, '').replace(/\/stream$/, '');
    btn.disabled = true;
    btn.textContent = '连接中…';
    try {
      const res = await fetch(testUrl, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          messages: [
            { role: 'system', content: '只回复一个词：OK' },
            { role: 'user', content: '连接测试' }
          ],
          temperature: 0,
          max_tokens: 8
        })
      });
      if (!res.ok) throw new Error('HTTP ' + res.status);
      const data = await res.json();
      const content = data.content || (data.choices && data.choices[0] && data.choices[0].message && data.choices[0].message.content) || '';
      state.llmOnline = true;
      state.llmModel = data.model || '';
      settings.useLLM = true;
      els.tgLLM.checked = true;
      saveSettings();
      setLLMStatus(true, `已连接 · ${state.llmModel || 'OpenAI 兼容接口'}`);
      setEngine();
      toast('大模型连接成功。现在她会用模型理解你、回复你。', 3200);
      console.log('[LLM] test ok:', content);
    } catch (e) {
      state.llmOnline = false;
      settings.useLLM = false;
      els.tgLLM.checked = false;
      saveSettings();
      setLLMStatus(false, '连接失败 · 使用本地意图引擎');
      setEngine();
      toast('连接失败：' + (e.message || e), 4200);
    } finally {
      btn.disabled = false;
      btn.textContent = '测试连接';
    }
  });

  els.btnReset.addEventListener('click', () => {
    abortLLM();
    avatar.stopSpeaking(true);
    state.turn++;
    state.history = [];
    state.memory = {};
    state.busy = false;
    hideUserLine();
    clearChatLog();
    els.input.value = '';
    setIntent('', 0);
    setMood('neutral');
    avatar.setMood('neutral', 0);
    setSpeech('你来了。我是鲸灵，DeepSeek 的鲸鱼娘。', { typing: false, speaking: false });
    els.speechMeta.textContent = '本地对话 · 初代原型';
    resetPipeline(0);
    toast('记忆已重置。海面重新变干净了。');
  });

  /* ------------------------------------------------------------
     初始化
     ------------------------------------------------------------ */
  function initUI() {
    applyVoice();
    avatar.rate = settings.rate;
    avatar.mouthGain = settings.mouthGain;
    avatar.gazeFollow = settings.gaze;

    els.tgGaze.checked = settings.gaze;
    els.rgRate.value = settings.rate;
    els.rateVal.textContent = Number(settings.rate).toFixed(2) + '×';
    els.rgMouth.value = settings.mouthGain;
    els.mouthVal.textContent = Number(settings.mouthGain).toFixed(2) + '×';
    paintRange(els.rgRate);
    paintRange(els.rgMouth);
    els.llmEndpoint.value = settings.llmEndpoint || '/api/chat';
    els.tgLLM.checked = !!settings.useLLM;
    els.btnPanel.setAttribute('aria-expanded', 'false');
    if (els.panel && 'inert' in els.panel) els.panel.inert = true;

    setIntent('', 0);
    setMood('neutral');
    setLLMStatus(false, '未连接 · 使用本地意图引擎');
    setEngine();

    // 低端设备/减少动态偏好：关闭高开销背景动画
    const reduceMotion = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    const lowEnd = reduceMotion || (navigator.hardwareConcurrency && navigator.hardwareConcurrency <= 4);
    if (lowEnd) document.body.classList.add('low-fx');

    setTimeout(() => els.speech.classList.add('show'), 520);
    setTimeout(() => els.hint.classList.add('hide'), 12000);
    setPipe('hear', '等待声音', '');

    if (!('speechSynthesis' in window)) {
      toast('当前浏览器不支持语音合成，文字与口型仍会正常工作。', 3600);
    }
  }

  async function checkHealth() {
    if (!location.protocol.startsWith('http')) return;
    try {
      const res = await fetch('/api/health', { cache: 'no-store' });
      if (!res.ok) return;
      const data = await res.json();
      if (data.llm) {
        state.llmOnline = true;
        state.llmModel = data.model || '';
        setLLMStatus(true, `服务端已就绪${data.model ? ' · ' + data.model : ''} · 可开启大模型`);
        if (settings.useLLM) {
          els.tgLLM.checked = true;
          setEngine();
        }
      } else {
        state.llmOnline = false;
        settings.useLLM = false;
        els.tgLLM.checked = false;
        saveSettings();
        setLLMStatus(false, '服务端已启动 · 未配置 LLM_API_KEY');
        setEngine();
      }
    } catch (e) {
      // 静态打开或服务未启动，保持本地模式
    }
  }

  function showVRMError(title, detail) {
    if (!els.vrmStage || !els.vrmLoading) return;
    els.vrmStage.classList.add('on');
    els.vrmLoading.classList.remove('hide');
    els.vrmLoading.style.display = 'flex';
    const spinner = els.vrmLoading.querySelector('.vrm-spinner');
    if (spinner) spinner.style.display = 'none';
    const b = els.vrmLoading.querySelector('b');
    if (b) b.textContent = title;
    if (els.vrmProgress) {
      els.vrmProgress.textContent = detail;
      els.vrmProgress.style.fontSize = '11px';
      els.vrmProgress.style.letterSpacing = '.04em';
      els.vrmProgress.style.maxWidth = '320px';
      els.vrmProgress.style.lineHeight = '1.8';
      els.vrmProgress.style.textAlign = 'center';
    }
    document.body.classList.add('vrm-error');
  }

  function withTimeout(promise, ms, message) {
    return new Promise((resolve, reject) => {
      const t = setTimeout(() => reject(new Error(message || 'timeout')), ms);
      promise.then(v => {
        clearTimeout(t);
        resolve(v);
      }, e => {
        clearTimeout(t);
        reject(e);
      });
    });
  }

  async function loadVRM() {
    if (!els.vrmCanvas) return;
    if (location.protocol === 'file:') {
      showVRMError('3D 模型需要本地服务', '请双击「启动鲸灵.bat」，或运行 python server/app.py 后打开 http://127.0.0.1:8787');
      return;
    }
    if (!window.VRMAvatar) {
      loadVRM.tries = (loadVRM.tries || 0) + 1;
      if (loadVRM.tries > 60) {
        showVRMError('VRM 模块未加载', '请确认 vendor/ 目录完整，并通过本地服务打开');
        return;
      }
      setTimeout(loadVRM, 150);
      return;
    }
    els.vrmStage.classList.add('on');
    els.vrmLoading.classList.remove('hide');
    const onProgress = (p, loaded, total) => {
      if (!els.vrmProgress) return;
      if (total) {
        const mb = (loaded / 1048576).toFixed(1);
        const totalMb = (total / 1048576).toFixed(1);
        els.vrmProgress.textContent = `${Math.round(p * 100)}% · ${mb} / ${totalMb} MB`;
      } else if (loaded) {
        els.vrmProgress.textContent = `${(loaded / 1048576).toFixed(1)} MB`;
      } else {
        els.vrmProgress.textContent = Math.round((p || 0) * 100) + '%';
      }
    };
    try {
      let vrm = null;
      let lastErr = null;
      for (let attempt = 0; attempt < 2; attempt++) {
        try {
          vrm = await withTimeout(window.VRMAvatar.create({
            canvas: els.vrmCanvas,
            url: '../models/whale-girl.vrm',
            onProgress
          }), 60000, '模型加载超时');
          break;
        } catch (e) {
          lastErr = e;
          if (attempt === 0 && els.vrmProgress) els.vrmProgress.textContent = '加载失败，正在重试…';
        }
      }
      if (!vrm) throw lastErr || new Error('VRM load failed');
      vrm.voiceOn = settings.voice;
      vrm.rate = settings.rate;
      vrm.mouthGain = settings.mouthGain;
      vrm.gazeFollow = settings.gaze;
      bindAvatar(vrm);
      avatar.stopSpeaking(true);
      avatar = vrm;
      state.vrmReady = true;
      document.body.classList.remove('vrm-loading', 'vrm-error');
      document.body.classList.add('vrm-live');
      els.vrmLoading.classList.add('hide');
      setTimeout(() => { if (els.vrmLoading) els.vrmLoading.style.display = 'none'; }, 500);
      console.info('[VRM] loaded');
    } catch (e) {
      console.warn('[VRM] load failed', e);
      state.vrmReady = false;
      showVRMError('VRM 加载失败', '请将模型放到 models/whale-girl.vrm（见 models/README.md），然后刷新重试。' + (e && e.message ? '（' + e.message + '）' : ''));
    }
  }

  initUI();
  checkHealth();
  setTimeout(loadVRM, 400);

  // 首次交互时把音频上下文/语音引擎唤醒
  document.addEventListener('pointerdown', function unlock() {
    if ('speechSynthesis' in window) {
      try { window.speechSynthesis.getVoices(); } catch (e) {}
    }
    document.removeEventListener('pointerdown', unlock);
  }, { once: true });

  // 暴露一个用于接真实后端的钩子
  window.WhaleJing = {
    send,
    brain,
    state,
    settings,
    metrics,
    say: spontaneous,
    interrupt,
    get avatar() { return avatar; }
  };
})();
