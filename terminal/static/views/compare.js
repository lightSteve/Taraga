import { api, h, won, pct, ratio, price, table, colored, head, empty, panel, day } from '../core.js';
import { compareLines } from '../charts.js';
import { times, share, perText, quarter } from './valuation.js';

const MAX = 5;
const KEY = 'taraga-compare';
const COLORS = [['var(--s1)'], ['var(--s2)'], ['var(--s3)'], ['var(--s4)', '6 3'], ['var(--s5)', '2 3']];
const valid = (codes) => [...new Set(codes)].filter((c) => /^[0-9A-Z]{6}$/.test(c)).slice(-MAX);
const load = () => valid((sessionStorage.getItem(KEY) ?? '').split(','));
const save = (codes) => { sessionStorage.setItem(KEY, codes.join()); return codes; };
export const add = (code) => save(valid([...load(), code]));
const go = (codes) => { save(codes); const next = `#/compare/${codes.join()}`; if (location.hash === next) window.dispatchEvent(new Event('hashchange')); else location.hash = next; };

function picker(codes) {
  const list = h('ul', { class: 'hits', hidden: true });
  let seq = 0; let timer;
  const input = h('input', { type: 'search', placeholder: codes.length < MAX ? '종목 추가' : `최대 ${MAX}개`, disabled: codes.length >= MAX, 'aria-label': '비교할 종목 추가', autocomplete: 'off', oninput: () => { clearTimeout(timer); timer = setTimeout(run, 120); },
    onkeydown: (e) => { if (e.key === 'Enter') list.querySelector('a')?.click(); if (e.key === 'Escape') list.hidden = true; } });
  async function run() {
    const mine = ++seq; const q = input.value.trim();
    if (!q) { list.hidden = true; return; }
    const { rows } = await api(`/search?q=${encodeURIComponent(q)}`).catch(() => ({ rows: [] }));
    if (mine !== seq) return;
    list.hidden = false;
    list.replaceChildren(...(rows.length ? rows.map((r) => h('li', {}, h('a', { href: `#/compare/${valid([...codes, r.code]).join()}`, onclick: (e) => { e.preventDefault(); go(valid([...codes, r.code])); } }, r.name, h('span', { class: 'muted small' }, r.code)))) : [h('li', {}, h('p', { class: 'muted' }, '찾는 종목이 없습니다.'))]));
  }
  return h('div', { class: 'search' }, input, list);
}

export async function render(signal, redraw, meta, arg) {
  const codes = arg === undefined ? load() : save(valid(arg.split(',')));
  const top = [head('종목 비교', h('p', { class: 'muted' }, `최대 ${MAX}개`)), h('div', { class: 'controls' }, picker(codes))];
  if (!codes.length) return [...top, h('section', { class: 'panel' }, empty('비교할 종목을 검색해서 담아주세요. 종목 화면의 "비교에 담기"로도 담을 수 있습니다.'))];
  const data = await api(`/compare?codes=${codes.join()}`, { signal });
  save(data.rows.map((r) => r.code));
  if (!data.rows.length) return [...top, h('section', { class: 'panel' }, empty('비교할 수 있는 종목이 없습니다.'))];
  const period = (n, key) => (r) => r.periods[n]?.[key];
  const money = (get) => (r) => colored(get(r), won(get(r)));
  const rows = [
    ['현재가', (r) => price(r.price)], ['오늘', (r) => colored(r.pct, pct(r.pct))], ['시가총액', (r) => won(r.cap, false)], ['20일 주가', (r) => colored(r.ret20, ratio(r.ret20))],
    ['저평가 점수', (r) => (r.value?.score ? h('b', {}, `${r.value.score.total.toFixed(1)} (${r.value.score.grade})`) : '-')], ['PER', (r) => (r.value ? perText(r.value) : '-')], ['PBR', (r) => times(r.value?.pbr, 2)], ['ROE', (r) => share(r.value?.roe)],
    ['이익률', (r) => share(r.value?.margin)], ['부채비율', (r) => share(r.value?.debt, 0)], ['적정가 추정', (r) => (r.value?.fair ? [price(r.value.fair.mid), ' ', colored(r.value.fair.gap, ratio(r.value.fair.gap, 0))] : '-')], ['재무 기준', (r) => quarter(r.value?.as_of)],
    ...(meta.has_flows ? [['외국인 5일', money(period('5', 'f'))], ['기관 5일', money(period('5', 'i'))], ['외국인 20일', money(period('20', 'f'))], ['기관 20일', money(period('20', 'i'))], ['수급 스코어', (r) => r.flow_score?.toFixed(1) ?? '-']] : []),
  ];
  const title = (r) => [h('a', { class: 'name', href: `#/stock/${r.code}` }, r.name), ' ', h('button', { class: 'pick', type: 'button', 'aria-label': `${r.name} 빼기`, onclick: () => go(codes.filter((c) => c !== r.code)) }, '✕')];
  return [...top,
    data.days.length > 1 && h('div', { class: 'grid' }, panel('주가 흐름', `${day(data.days[0])}을 0%로 맞춤`, compareLines(data.days.map(day), data.rows.map((r, n) => ({ name: r.name, values: r.closes.map((c) => c / r.closes[0]), color: COLORS[n][0], dash: COLORS[n][1] })), { label: '종목별 주가 흐름 비교', format: (v) => ratio(v - 1) }))),
    panel('항목별 비교', null, table('종목 비교', [['', ([name]) => name], ...data.rows.map((r) => [title(r), ([, cell]) => cell(r)])], rows),
      h('p', { class: 'note' }, '저평가 점수는 같은 업종의 중앙값과 비교한 값이라, 업종이 다른 종목끼리는 그대로 견주기 어렵습니다.'))];
}
