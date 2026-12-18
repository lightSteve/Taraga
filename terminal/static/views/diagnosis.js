// 종목 화면의 재무 진단: 최근 3년 재무제표, 숫자로 확인되는 신호, AI 분석
import { api, h, won, panel, table, empty } from '../core.js';

const pct = (v, digits = 1) => (typeof v === 'number' ? `${(v * 100).toFixed(digits)}%` : '-');
const loss = (v) => h('span', { class: v < 0 ? 'down' : '' }, won(v, v < 0));
const LINES = [
  ['매출', (p) => won(p.revenue, false)], ['영업이익', (p) => loss(p.operating)], ['순이익', (p) => loss(p.income)],
  ['영업이익률', (p) => pct(p.op_margin)], ['ROE', (p) => pct(p.roe)], ['부채비율', (p) => pct(p.debt_ratio, 0)], ['유동비율', (p) => pct(p.current_ratio, 0)],
  ['이자보상배율', (p) => (typeof p.coverage === 'number' ? `${p.coverage.toFixed(1)}배` : '-')],
  ['영업활동 현금흐름', (p) => loss(p.ocf)], ['잉여현금흐름', (p) => loss(p.fcf)], ['현금', (p) => won(p.cash, false)], ['차입금', (p) => won(p.debt, false)],
];
const LEVELS = { bad: '위험', warn: '주의', good: '좋음' };
const GRADES = { 튼튼함: 'good', 보통: 'plain', 주의: 'warn', 위험: 'bad' };
const cache = { code: null, node: null };

const list = (title, items, cls) => items.length > 0 && h('div', {}, h('h3', {}, title), h('ul', { class: `signals ${cls}` }, items.map((x) => h('li', {}, x))));

function aiView(entry) {
  const r = entry.result;
  const at = new Date(entry.at * 1000).toLocaleDateString('ko-KR');
  return h('div', { class: 'verdict' },
    h('p', { class: 'verdict-head' }, h('span', { class: `grade ${GRADES[r.grade]}` }, r.grade), h('b', {}, r.headline)),
    r.summary && h('p', { class: 'says' }, r.summary),
    h('div', { class: 'grid two flush' }, list('나쁜 점과 위험 신호', r.weak, 'bad'), list('좋은 점', r.strong, 'good')),
    r.valuation && h('p', { class: 'says' }, h('b', {}, '지금 주가 수준: '), r.valuation),
    list('다음 실적에서 볼 것', r.watch, 'plain'),
    h('p', { class: 'note' }, `${at} ${entry.model} 분석. 아래 재무제표 숫자만 보고 쓴 해석입니다. AI는 숫자를 잘못 읽을 수 있으니 표와 함께 확인하세요. 매수·매도 추천이 아니며 판단은 직접 하셔야 합니다.`));
}

function aiBlock(code, data) {
  const box = h('div', { class: 'ai-box' });
  if (data.ai) return box.replaceChildren(aiView(data.ai)), box;
  if (!data.ai_label) {
    return box.replaceChildren(h('p', { class: 'note' }, 'AI 분석을 무료로 쓰려면 Ollama 앱을 켜 두고 Taraga를 다시 실행하세요. 유료 키(ANTHROPIC_API_KEY, OPENAI_API_KEY)나 Gemini 무료 키(GEMINI_API_KEY)를 .env에 넣어도 됩니다. AI 없이도 아래 표와 신호는 볼 수 있습니다.')), box;
  }
  const run = async () => {
    box.replaceChildren(h('p', { class: 'muted' }, `${data.ai_label}가 재무제표를 읽는 중입니다. 30초쯤 걸립니다.`));
    try {
      const { ai } = await api(`/stock/${code}/ai`, { method: 'POST' });
      box.replaceChildren(aiView(ai));
    } catch (err) { box.replaceChildren(h('p', { class: 'error' }, err.message), button()); }
  };
  const button = () => h('button', { class: 'btn main', type: 'button', onclick: run }, `AI에게 분석 맡기기 (${data.ai_label})`);
  return box.replaceChildren(button(), h('p', { class: 'note' }, '아래 3년치 숫자를 AI가 읽고 지금 상태를 냉정하게 정리합니다. 한 번 분석하면 새 재무제표가 나올 때까지 저장해 둡니다.')), box;
}

function fill(body, code, data) {
  const r = data.result;
  if (!r) { body.replaceChildren(empty(data.error ?? '야후 파이낸스에 이 종목의 재무제표가 없습니다.')); return; }
  const signals = r.flags.length
    ? h('ul', { class: 'signals' }, r.flags.map((f) => h('li', { class: f.level }, h('span', { class: 'tag' }, LEVELS[f.level]), f.text)))
    : h('p', { class: 'muted' }, '정해 둔 기준으로는 눈에 띄는 경고나 장점이 없습니다.');
  body.replaceChildren(
    aiBlock(code, data),
    h('h3', {}, '숫자로 확인되는 신호'), signals,
    table('최근 3년 재무제표', [['항목', ([name]) => name], ...r.periods.map((p, n) => [p.label, ([, cell]) => cell(p), n === 0 ? 'wide' : undefined])], LINES),
    h('p', { class: 'note' }, `최근 4분기는 ${r.periods.at(-1).end.slice(0, 4)}년 ${Math.ceil(Number(r.periods.at(-1).end.slice(4, 6)) / 3)}분기까지 네 분기 합계이고, 잔액 항목은 그 분기 말 값입니다. 야후 파이낸스 자료라 공시와 조금 다르거나 늦을 수 있습니다.`));
}

export function diagnosisPanel(code) {
  if (cache.code === code) return cache.node;  // 자동 갱신 때 다시 부르지 않는다
  const body = h('div', {}, h('p', { class: 'muted' }, '최근 3년 재무제표를 받는 중입니다.'));
  api(`/stock/${code}/statements`).then((data) => fill(body, code, data), (err) => body.replaceChildren(empty(err.message)));
  cache.code = code;
  cache.node = panel('재무 진단', '최근 3년 재무제표', body);
  return cache.node;
}
