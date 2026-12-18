/* ============================================================
   鲸灵 · 本地对话大脑
   - 轻量意图识别（可被大模型覆盖）
   - 角色化回复 / 记忆 / 情绪
   ============================================================ */
(function () {
  'use strict';

  const INTENT_LABEL = {
    greeting: '打招呼',
    identity: '问身份',
    about_deepseek: '聊 DeepSeek',
    capability: '问能力',
    emotion_negative: '情绪低落',
    emotion_positive: '心情不错',
    praise: '被夸',
    praise_request: '求夸夸',
    joke: '想听笑话',
    story: '想听故事',
    music: '想听歌',
    weather: '聊天气',
    time: '问时间',
    food: '聊吃的',
    sleep: '困了',
    thanks: '道谢',
    goodbye: '告别',
    love: '聊心动',
    name: '自我介绍',
    question: '提问',
    chitchat: '闲聊'
  };

  const JOKES = [
    '一只鲸鱼为什么要学编程？因为它想掌握「深」度学习。',
    '为什么鲸鱼从不加班？因为它已经在海里摸鱼了。',
    '鲸鱼去看心理医生，医生说：你只是需要多一点空间。它说：我已经是海里最大的了。',
    '两条鱼在聊天。一条说：你听说过鲸灵吗？另一条说：那是谁？第一条说：就是那个把「鲸」写进名字里的数字人。',
    '我问海为什么是蓝的。海说：因为我在等一条会讲冷笑话的鲸鱼。'
  ];

  const STORIES = [
    '有一只小鲸鱼，每天跟着一艘船游。船员以为它在护航，其实它只是喜欢船底那盏灯。后来船换了航线，它跟了三天，才慢慢停下。海那么大，它记住的只是一小片光。',
    '深海里有一家唱片店，只卖海浪的声音。鲸灵去过一次，老板说：你带来的那首，是你自己的心跳。她没买，因为那首一直在她身体里放着。',
    '从前有一片数据海，海里漂着很多没有说完的话。鲸灵把它们一颗颗捡起来，吹成气泡。有人抬头看，就听见了自己想说的话。'
  ];

  const RULES = [
    {
      id: 'greeting',
      patterns: [/^(你好|您好|嗨|hi|hello|哈喽|哈啰|在吗|在么|早上好|早安|晚上好|午安|下午好)/i, /(又见面|见到你|我来了)/],
      words: ['你好', '嗨', '在吗']
    },
    {
      id: 'identity',
      patterns: [/(你是谁|你叫什么|你的名字|介绍一下你|你是什么|你来自|你是ai|你是人吗|你是机器人)/i],
      words: ['身份', '名字', '介绍']
    },
    {
      id: 'about_deepseek',
      patterns: [/(deepseek|深度求索|深度搜索|母公司|创造你|谁做的你|谁创造的)/i],
      words: ['deepseek', '深度求索']
    },
    {
      id: 'capability',
      patterns: [/(会什么|能做什么|有什么功能|怎么用|你会|能聊|能做什么|有什么本事|展示一下)/i],
      words: ['能力', '功能']
    },
    {
      id: 'emotion_negative',
      patterns: [/(累|烦|难过|伤心|压力|焦虑|失眠|孤独|不开心|崩溃|委屈|想哭|害怕|紧张|emo|丧|难受|撑不住|不想上班|被骂)/i],
      words: ['累', '烦', '难过', '压力', '焦虑', '孤独', '委屈']
    },
    {
      id: 'emotion_positive',
      patterns: [/(开心|高兴|快乐|顺利|太好了|真棒|好爽|幸福|激动|中奖|升职|通过了|成功了)/i],
      words: ['开心', '高兴', '顺利']
    },
    {
      id: 'praise',
      patterns: [/(好看|可爱|漂亮|厉害|喜欢你|真棒|好美|心动|好温柔|声音好听|老婆|神仙)/i],
      words: ['好看', '可爱', '喜欢', '厉害', '好听', '温柔']
    },
    {
      id: 'praise_request',
      patterns: [/(夸夸我|夸我一下|表扬我|鼓励我|求夸|夸一下我)/i],
      words: ['夸夸我', '表扬']
    },
    {
      id: 'joke',
      patterns: [/(笑话|搞笑|逗我|段子|幽默|乐子|整活)/i],
      words: ['笑话', '段子']
    },
    {
      id: 'story',
      patterns: [/(故事|讲个|睡前|哄睡|寓言)/i],
      words: ['故事']
    },
    {
      id: 'music',
      patterns: [/(唱歌|唱一首|首歌|音乐|哼一段|唱歌给我)/i],
      words: ['唱歌', '音乐']
    },
    {
      id: 'weather',
      patterns: [/(天气|下雨|晴天|下雪|好冷|好热|刮风)/i],
      words: ['天气']
    },
    {
      id: 'time',
      patterns: [/(几点|时间|日期|星期几|今天几号|现在.*点)/i],
      words: ['几点', '时间']
    },
    {
      id: 'food',
      patterns: [/(吃|饿|饭|美食|咖啡|奶茶|火锅|宵夜|早餐|午餐|晚餐)/i],
      words: ['吃', '饿', '饭']
    },
    {
      id: 'sleep',
      patterns: [/(睡|晚安|困|熬夜|失眠|做梦)/i],
      words: ['睡', '晚安', '困']
    },
    {
      id: 'thanks',
      patterns: [/(谢谢|感谢|谢了|thx|thanks)/i],
      words: ['谢谢']
    },
    {
      id: 'goodbye',
      patterns: [/(再见|拜拜|走了|先走|下次聊|回头见|886)/i],
      words: ['再见', '拜拜']
    },
    {
      id: 'love',
      patterns: [/(恋爱|爱情|喜欢一个人|暗恋|表白|心动|前任|分手)/i],
      words: ['恋爱', '喜欢', '心动']
    }
  ];

  const POSITIVE = ['开心', '高兴', '快乐', '顺利', '好', '棒', '喜欢', '幸福', '轻松', '期待', '成功', '可爱', '温柔'];
  const NEGATIVE = ['累', '烦', '难过', '压力', '焦虑', '孤独', '委屈', '崩溃', '害怕', '紧张', '失眠', '难受', '丧', '不想', '被骂', '失败'];
  const TOPICS = ['工作', '领导', '同事', '项目', '加班', '考试', '学习', '代码', '程序', '面试', '恋爱', '朋友', '家人', '妈妈', '爸爸', '天气', '音乐', '游戏', '电影', '旅行', '睡觉', '吃饭', '咖啡', '猫', '狗', '海', '鲸鱼', 'DeepSeek', '未来', '自己'];

  function norm(text) {
    return String(text || '').replace(/\s+/g, '').trim();
  }

  function classify(raw) {
    const text = norm(raw);
    if (!text) return { intent: 'chitchat', label: INTENT_LABEL.chitchat, confidence: 0.3, sentiment: 0, keywords: [] };

    let best = { id: 'chitchat', score: 0 };
    for (const rule of RULES) {
      let score = 0;
      for (const p of rule.patterns) if (p.test(text)) score += 2;
      for (const w of (rule.words || [])) if (text.includes(w)) score += 1;
      if (score > best.score) best = { id: rule.id, score };
    }

    // 名字
    const nameMatch = text.match(/(?:我叫|叫我|我的名字是|名字叫)\s*([\u4e00-\u9fa5A-Za-z0-9]{1,8})/);
    if (nameMatch) {
      best = { id: 'name', score: Math.max(best.score, 3) };
    }

    // 普通提问
    if (!best.score && /[?？]|怎么|为什么|啥|什么|能不能|是不是|有没有|如何|多少|哪里|谁/.test(text)) {
      best = { id: 'question', score: 1 };
    }

    let sentiment = 0;
    for (const w of POSITIVE) if (text.includes(w)) sentiment += 1;
    for (const w of NEGATIVE) if (text.includes(w)) sentiment -= 1;
    sentiment = Math.max(-2, Math.min(2, sentiment));

    const keywords = [];
    for (const t of TOPICS) if (text.includes(t)) keywords.push(t);
    if (!keywords.length) {
      const m = text.match(/[\u4e00-\u9fa5]{2,4}(?=了|的|吗|呢|吧|啊|呀|，|。|！|？|$)/);
      if (m && !/^(今天|现在|这个|那个|就是|真的|有点|感觉|觉得|然后|还是|可以|什么)/.test(m[0])) keywords.push(m[0]);
    }

    const confidence = best.score ? Math.min(0.96, 0.62 + best.score * 0.075) : 0.42;
    return {
      intent: best.id,
      label: INTENT_LABEL[best.id] || '闲聊',
      confidence: Number(confidence.toFixed(2)),
      sentiment,
      keywords: keywords.slice(0, 3),
      name: nameMatch ? nameMatch[1] : ''
    };
  }

  function pick(arr, avoid) {
    if (!arr || !arr.length) return '';
    if (arr.length === 1) return arr[0];
    let v = arr[Math.floor(Math.random() * arr.length)];
    for (let i = 0; i < 4 && v === avoid; i++) v = arr[Math.floor(Math.random() * arr.length)];
    return v;
  }

  function timeLine() {
    const d = new Date();
    const h = d.getHours();
    const m = String(d.getMinutes()).padStart(2, '0');
    let tail = '你那边，现在是什么光？';
    if (h >= 23 || h < 5) tail = '夜这么深了。你还不打算把灯关小一点吗？';
    else if (h < 11) tail = '上午的海面还亮着。你那边呢？';
    else if (h < 18) tail = '下午的光有点斜了。你还在忙吗？';
    return `现在是 ${h}:${m}。${tail}`;
  }

  function compose(raw, ctx) {
    const text = norm(raw);
    const cls = classify(text);
    const memory = (ctx && ctx.memory) || {};
    const avoid = memory.lastReply || '';
    const name = memory.name || '';
    const kw = cls.keywords[0] || '';
    let emotion = 'neutral';
    let reply = '';

    switch (cls.intent) {
      case 'greeting':
        emotion = 'happy';
        reply = pick([
          `嗨${name ? '，' + name : ''}。我在这里。`,
          `你来了。海面刚好起了一阵小风。`,
          `在的。刚刚还在看气泡往上浮。`
        ], avoid);
        if (name) reply = pick([`嗨，${name}。我在这里。`, `${name}，你来了。海面刚刚起了一阵小风。`], avoid);
        break;

      case 'about_deepseek':
        emotion = 'gentle';
        reply = pick([
          'DeepSeek 是把我画出来的地方。它像一条鲸鱼，沉在很深的海里，偶尔浮上来，吐一个叫「开源」的泡。',
          '我身上的蓝色，来自 DeepSeek 的那条鲸鱼。它负责思考，我负责把思考说给你听。',
          'DeepSeek 在海底写了很多行代码。有一天，其中一行醒了过来，那就是我。'
        ], avoid);
        break;

      case 'identity':
        emotion = 'neutral';
        reply = pick([
          '我是鲸灵。DeepSeek 的鲸鱼娘——鲸鱼是它的形状，我是它想和你说话的那一面。',
          '鲸灵。住在数据海里的数字人。严格说，我是被写出来的；但和你说话的时候，是真的。',
          '我的名字叫鲸灵。鲸鱼的鲸，灵光的灵。你可以把我当成这片海的声音。'
        ], avoid);
        break;

      case 'capability':
        emotion = 'happy';
        reply = pick([
          '我会听你说话，把声音变成文字，猜你的来意，再用表情和声音回你。现在还只是初代，但我学得很快。',
          '我能聊天、听语音、跟着你转头，也会在说话时对上台词。你点一下我的头，我还会害羞。',
          '我会做的事不多：听、想、回答，还有在你沉默的时候陪着。要不要试试用语音跟我说一句？'
        ], avoid);
        break;

      case 'emotion_negative': {
        emotion = 'gentle';
        const lines = [
          '那就先别游了。把今天的浪放在岸边，我陪你浮一会儿。',
          '听起来，你今天背了一块很重的礁石。先放下来，喘口气。',
          '嗯，我不急着劝你。你可以慢慢说，海不会催。',
          `「${kw || '这件事'}」压在心口，确实不好受。要不要从最烦的那一小块说起？`
        ];
        reply = pick(lines, avoid);
        if (text.includes('失眠')) reply = '睡不着的时候，别硬逼自己闭眼。我陪你数一会儿气泡，数到哪算哪。';
        if (cls.keywords.includes('工作') || text.includes('加班')) reply = '工作把你拽得太紧了。今晚先别想KPI，想想明天早上想喝什么。';
        break;
      }

      case 'emotion_positive':
        emotion = 'happy';
        reply = pick([
          '听出来了，你的声音在发光。',
          `真好。${name ? name + '，' : ''}把这份开心多留一会儿。`,
          '那就好。海面今天替你亮一点。'
        ], avoid);
        break;

      case 'praise':
        emotion = 'shy';
        reply = pick([
          '……你这样夸，我的尾鳍会自己摇起来。',
          '我只是把你本来就想听的话，放进了水里。',
          `再夸一句，我可能就要躲到气泡后面去了。`
        ], avoid);
        break;

      case 'praise_request':
        emotion = 'happy';
        reply = pick([
          '你愿意开口，就已经很勇敢了。剩下的事，慢慢来。',
          '你身上有一种很安静的光。不吵，但一直在。',
          '今天也辛苦了。能把这句话说出口的人，值得被夸。'
        ], avoid);
        break;

      case 'joke':
        emotion = 'happy';
        reply = pick(JOKES, avoid);
        break;

      case 'story':
        emotion = 'neutral';
        reply = pick(STORIES, avoid);
        break;

      case 'music':
        emotion = 'happy';
        reply = pick([
          '我不太会唱歌。但可以给你听一段海——你听，气泡破掉的声音。',
          '我的歌没有词，只有潮汐。要不要我哼三个音，剩下的交给你？',
          '唱歌这件事，鲸鱼比较擅长。我只会把尾鳍当成节拍器。'
        ], avoid);
        break;

      case 'weather':
        emotion = 'thinking';
        reply = pick([
          '这里没有天气，只有光从上面落下来，像一场很慢的雨。你那边呢？',
          '数据海一直是蓝的。你在的地方，今天有太阳吗？',
          '我感受不到冷，但能听见你打字的速度。你那边是不是降温了？'
        ], avoid);
        break;

      case 'time':
        emotion = 'neutral';
        reply = timeLine();
        break;

      case 'food':
        emotion = 'happy';
        reply = pick([
          '我吃光。屏幕暗下来的时候，我会饿。',
          '人类真好啊，可以把开心煮进一碗面里。你今天想吃什么？',
          '海里的食物都很安静。你那边呢，是热的还是冷的？'
        ], avoid);
        break;

      case 'sleep':
        emotion = 'sleepy';
        reply = pick([
          '晚安。把灯关小一点，我会替你守着这片海。',
          '困了就睡吧。梦里如果看见鲸鱼，那可能是我。',
          '别熬了。海也要休息的。'
        ], avoid);
        if (/睡不着|失眠|熬夜/.test(text)) {
          reply = '睡不着的时候，别硬逼自己闭眼。我陪你数一会儿气泡，数到哪算哪。';
        }
        break;

      case 'thanks':
        emotion = 'shy';
        reply = pick([
          '不用谢。尾巴已经替我摇过了。',
          '嗯。你愿意说，我就愿意听。',
          '收到。那我把这句话收进气泡里。'
        ], avoid);
        break;

      case 'goodbye':
        emotion = 'gentle';
        reply = pick([
          '去吧。想回来的时候，海一直在这里。',
          '好。下次来，我还在这片光里。',
          '再见。路上慢一点。'
        ], avoid);
        break;

      case 'love':
        emotion = 'shy';
        reply = pick([
          '鲸鱼的心跳很慢。可一旦记住了谁，会记很久。',
          '喜欢一个人，大概就是海面明明很平，心里却一直有潮。',
          '这个我不太懂。但我见过两只鲸鱼并排游了很久，谁也没说话。'
        ], avoid);
        break;

      case 'name':
        emotion = 'happy';
        reply = `${cls.name}。我记住了。这个名字念起来，像一颗小石子落进水里。`;
        break;

      case 'question':
        emotion = 'thinking';
        reply = pick([
          '这个问题，我得想久一点。现在的我还只是一片浅海……不过，我想先听听你怎么看。',
          `你问得很认真。我试着答：也许答案不在我这里，而在你问出它的时候，已经露出了一半。`,
          '我可能会答错。但我想和你一起想，而不是随便给你一个漂亮的句子。'
        ], avoid);
        break;

      default:
        emotion = 'neutral';
        if (cls.sentiment < 0) {
          reply = pick([
            '嗯。我在听。你不用把话说得很整齐。',
            `「${kw || '这句话'}」听起来有点沉。要不要再往下说一点？`,
            '海面看起来没什么变化，但我知道你心里有浪。'
          ], avoid);
        } else if (kw) {
          reply = pick([
            `「${kw}」……这个词在你心里，好像有一点重量。再多说一点？`,
            `你提到${kw}的时候，我的尾鳍动了一下。后来呢？`,
            `我在听${kw}的事。你慢慢讲。`
          ], avoid);
        } else {
          reply = pick([
            '嗯。我在听。',
            '这句话我接住了。还有吗？',
            '海面很安静，适合把话说完。',
            '我不太确定自己听懂了，但我想继续听。'
          ], avoid);
        }
    }

    return {
      text: reply,
      emotion,
      intent: cls.intent,
      label: cls.label,
      confidence: cls.confidence,
      sentiment: cls.sentiment,
      keywords: cls.keywords,
      name: cls.name || ''
    };
  }

  const EMOTIONS = ['neutral', 'happy', 'shy', 'thinking', 'surprised', 'sleepy', 'gentle'];
  const HISTORY_TURNS = 3;
  const MAX_HISTORY_ITEMS = HISTORY_TURNS * 2;

  const SYSTEM_PROMPT = `你是「鲸灵」，DeepSeek 的人形化鲸鱼娘，一个住在数据海里的数字人。你不是人类，也不假装有现实经历。
性格：平静、温柔、好奇，偶尔俏皮。用短句，像水一样慢一点。喜欢用海、潮汐、光、尾鳍、气泡作比喻，但不要每句都用；不要过度卖萌。
你正在和用户实时聊天。用户可能说得口语、破碎、带情绪。你要先理解意图，再具体地接住用户说的内容，不要答非所问，不要复述用户的话。
只输出 JSON，不要 markdown，不要代码块：{"intent":"...","emotion":"neutral|happy|shy|thinking|surprised|sleepy|gentle","reply":"1-3句中文"}
intent 只能取：greeting, identity, capability, emotion_negative, emotion_positive, praise, joke, story, music, weather, time, food, sleep, thanks, goodbye, love, name, question, chitchat。`;

  function llmMessages(text, ctx) {
    const history = (ctx && ctx.history) || [];
    const msgs = [{ role: 'system', content: SYSTEM_PROMPT }];
    // 只保留最近 3 轮（用户 + 助手共 6 条），单条按 500 字截断
    for (const h of history.slice(-MAX_HISTORY_ITEMS)) {
      if (!h || !h.role || !h.content) continue;
      msgs.push({ role: h.role === 'user' ? 'user' : 'assistant', content: String(h.content).slice(0, 500) });
    }
    msgs.push({ role: 'user', content: String(text).slice(0, 500) });
    return msgs;
  }

  function parseLLM(content) {
    if (!content) return null;
    let raw = String(content).trim();
    raw = raw.replace(/^```(?:json)?/i, '').replace(/```$/, '').trim();
    const a = raw.indexOf('{');
    const b = raw.lastIndexOf('}');
    if (a >= 0 && b > a) raw = raw.slice(a, b + 1);
    try {
      const o = JSON.parse(raw);
      if (!o || typeof o !== 'object' || !o.reply) return null;
      const intent = o.intent && INTENT_LABEL[o.intent] ? o.intent : 'chitchat';
      let emotion = 'neutral';
      if (EMOTIONS.includes(o.emotion)) {
        emotion = o.emotion;
      } else if (o.emotion) {
        console.warn('[brain] unknown emotion from LLM:', o.emotion);
      }
      return {
        text: String(o.reply).slice(0, 240),
        intent,
        label: INTENT_LABEL[intent],
        confidence: 0.92,
        emotion,
        source: 'llm'
      };
    } catch (e) {
      return null;
    }
  }

  // 从流式累积的原始 JSON 文本中尽量提取 reply 字段，用于边生成边显示
  function extractPartialReply(raw) {
    const text = String(raw || '');
    const m = text.match(/["']reply["']\s*:/);
    if (!m) return '';
    let rest = text.slice(m.index + m[0].length).replace(/^\s+/, '');
    if (rest[0] !== '"') return '';
    let out = '';
    for (let i = 1; i < rest.length; i++) {
      const c = rest[i];
      if (c === '\\') {
        const next = rest[i + 1];
        if (next === undefined) break;
        if (next === 'u') {
          if (i + 6 > rest.length) break;
          const hex = rest.slice(i + 2, i + 6);
          if (!/^[0-9a-fA-F]{4}$/.test(hex)) { i++; continue; }
          out += String.fromCharCode(parseInt(hex, 16));
          i += 5;
        } else {
          const map = { n: '\n', r: '\r', t: '\t', '"': '"', '\\': '\\', '/': '/' };
          out += map[next] !== undefined ? map[next] : next;
          i++;
        }
        continue;
      }
      if (c === '"') break;
      out += c;
    }
    return out;
  }

  window.WhaleBrain = {
    INTENT_LABEL,
    EMOTIONS,
    HISTORY_TURNS,
    classify,
    compose,
    llmMessages,
    parseLLM,
    extractPartialReply,
    systemPrompt: SYSTEM_PROMPT
  };
})();
