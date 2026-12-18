import test from 'node:test';
import assert from 'node:assert/strict';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

globalThis.window = globalThis;
const here = path.dirname(fileURLToPath(import.meta.url));
await import(pathToFileURL(path.resolve(here, '..', 'web', 'js', 'brain.js')).href);
const brain = globalThis.WhaleBrain;

test('classify: 21 类意图各有覆盖', () => {
  const cases = [
    ['你好', 'greeting'],
    ['你是谁？', 'identity'],
    ['DeepSeek 是谁创造的', 'about_deepseek'],
    ['你会什么', 'capability'],
    ['今天好累', 'emotion_negative'],
    ['我今天好开心', 'emotion_positive'],
    ['你真可爱', 'praise'],
    ['夸夸我', 'praise_request'],
    ['给我讲个冷笑话', 'joke'],
    ['讲个故事', 'story'],
    ['唱首歌', 'music'],
    ['今天天气怎么样', 'weather'],
    ['现在几点', 'time'],
    ['我想吃饭', 'food'],
    ['晚安', 'sleep'],
    ['谢谢你', 'thanks'],
    ['再见', 'goodbye'],
    ['我暗恋一个人', 'love'],
    ['我叫小明', 'name'],
    ['为什么天空是蓝的', 'question'],
    ['嗯', 'chitchat']
  ];
  for (const [text, expected] of cases) {
    const r = brain.classify(text);
    assert.equal(r.intent, expected, `"${text}" 应识别为 ${expected}，实际 ${r.intent}`);
    assert.ok(r.label, `"${text}" 应有 label`);
    assert.ok(r.confidence > 0 && r.confidence <= 1);
  }
});

test('classify: 边界输入不抛错', () => {
  for (const input of ['', '   ', '！！！？？？', 'a'.repeat(5000), '<script>alert(1)</script>', '\n\t']) {
    const r = brain.classify(input);
    assert.ok(r && typeof r.intent === 'string');
    assert.ok(Array.isArray(r.keywords));
  }
  assert.equal(brain.classify('').intent, 'chitchat');
});

test('classify: 记住名字', () => {
  const r = brain.classify('我叫小明');
  assert.equal(r.intent, 'name');
  assert.equal(r.name, '小明');
});

test('compose: 返回结构完整且角色化', () => {
  const r = brain.compose('你好', { memory: {}, history: [] });
  assert.ok(r.text.length > 0);
  assert.equal(r.emotion, 'happy');
  assert.equal(r.intent, 'greeting');
  const named = brain.compose('我叫阿海', { memory: {}, history: [] });
  assert.ok(named.text.includes('阿海'));
});

test('parseLLM: 合法 JSON / 代码块 / 7 种情绪', () => {
  const ok = brain.parseLLM('{"intent":"greeting","emotion":"gentle","reply":"你好呀"}');
  assert.equal(ok.text, '你好呀');
  assert.equal(ok.emotion, 'gentle');
  assert.equal(ok.source, 'llm');

  for (const emo of brain.EMOTIONS) {
    const parsed = brain.parseLLM(JSON.stringify({ intent: 'chitchat', emotion: emo, reply: '嗯' }));
    assert.equal(parsed.emotion, emo, `emotion ${emo} 应被保留`);
  }
  assert.ok(brain.EMOTIONS.includes('gentle'));

  const fenced = brain.parseLLM('```json\n{"intent":"greeting","emotion":"happy","reply":"在的"}\n```');
  assert.equal(fenced.text, '在的');
  assert.equal(fenced.intent, 'greeting');
});

test('parseLLM: 非法 emotion 降级并 warn，解析失败返回 null', () => {
  const warns = [];
  const origWarn = console.warn;
  console.warn = (...args) => warns.push(args.join(' '));
  try {
    const parsed = brain.parseLLM('{"intent":"chitchat","emotion":"angry","reply":"嗯"}');
    assert.equal(parsed.emotion, 'neutral');
  } finally {
    console.warn = origWarn;
  }
  assert.ok(warns.some(w => w.includes('angry')), '应记录非法 emotion 警告');

  assert.equal(brain.parseLLM('这不是 JSON'), null);
  assert.equal(brain.parseLLM('{"intent":"greeting"}'), null);
  assert.equal(brain.parseLLM(''), null);
  assert.equal(brain.parseLLM(null), null);
});

test('llmMessages: 最近 3 轮共 6 条历史 + system + 当前用户', () => {
  const history = [];
  for (let i = 0; i < 10; i++) {
    history.push({ role: i % 2 === 0 ? 'user' : 'assistant', content: `m${i}` });
  }
  const msgs = brain.llmMessages('现在这句', { history });
  assert.equal(msgs.length, 8);
  assert.equal(msgs[0].role, 'system');
  assert.equal(msgs[1].content, 'm4');
  assert.equal(msgs[6].content, 'm9');
  assert.deepEqual(msgs[7], { role: 'user', content: '现在这句' });
  assert.ok(msgs[0].content.includes('gentle'));
});

test('llmMessages: 单条超长按 500 字截断', () => {
  const msgs = brain.llmMessages('x'.repeat(1200), { history: [{ role: 'user', content: 'y'.repeat(1200) }] });
  const last = msgs[msgs.length - 1];
  assert.equal(last.content.length, 500);
  assert.equal(msgs[1].content.length, 500);
});

test('extractPartialReply: 流式增量提取 reply 字段', () => {
  assert.equal(brain.extractPartialReply('{"intent":"ch'), '');
  assert.equal(brain.extractPartialReply('{"intent":"chitchat","reply":"你好'), '你好');
  assert.equal(brain.extractPartialReply('{"reply":"你好，海\n下一句\\"引号\\""}'), '你好，海\n下一句"引号"');
  assert.equal(brain.extractPartialReply('{"reply":"\\u4f60\\u597d"}'), '你好');
  assert.equal(brain.extractPartialReply(''), '');
});
