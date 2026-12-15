import { api, h, won, price, pct, tone, panel, table, stockCell, colored, segment, head, empty } from '../core.js';
import { flowLines, flowBars, priceLine, legend } from '../charts.js';

const NAMES = { KOSPI: '코스피', KOSDAQ: '코스닥' };
const DETAIL = { pension: '연기금', trust: '투신', private: '사모', securities: '금융투자', insurance: '보험', bank: '은행' };
const LISTS = { up: '많이 오른 종목', down: '많이 내린 종목', active: '거래대금이 큰 종목' };
const LIQUIDITY = { 0: '전체', 1000000000: '10억 이상', 10000000000: '100억 이상' };
const state = { min: 1000000000 };

function marketCard(key, m) {
  const move = h('span', { class: `chg num ${tone(m.pct)}` }, `${m.pct > 0 ? '▲' : m.pct < 0 ? '▼' : ''} ${price(Math.abs(m.change), 2)} (${pct(m.pct)})`);
  const breadth = m.up === null ? null : [
    h('div', { class: 'breadth', 'aria-hidden': 'true' }, [['up', m.up], ['flat', m.flat], ['down', m.down]].map(([c, n]) => h('i', { class: `b-${c}`, style: { flex: String(Math.max(n, 0.001)) } }))),
    h('div', { class: 'spread small num' }, h('span', { class: 'up' }, `상승 ${m.up}`), h('span', { class: 'muted' }, `보합 ${m.flat}`), h('span', { class: 'down' }, `하락 ${m.down}`))];
  return h('section', { class: 'panel' },
    h('header', {}, h('h2', {}, NAMES[key]), h('span', { class: 'muted small' }, m.value ? `거래대금 ${won(m.value, false)}` : '')),
    h('div', { class: 'quote' }, h('b', { class: 'num' }, price(m.price, 2)), move),
    h('p', { class: 'says' }, m.summary),
    m.flows ? [flowBars(m.flows), h('div', { class: 'chips' }, h('span', {}, '기관 세부'), Object.entries(DETAIL).map(([k, name]) => h('span', {}, name, ' ', colored(m.flows.detail[k], won(m.flows.detail[k])))))] : null,
    breadth);
}

function trend(key, m) {
  const withFlows = m.history.length > 1 && m.history.every((r) => r.f !== null);
  const live = m.intraday.filter((r) => r.f !== null);
  return panel(`${NAMES[key]} 최근 ${m.history.length}거래일`, withFlows ? '지수와 누적 순매수' : '지수',
    m.history.length > 1 ? priceLine(m.history, { label: `${NAMES[key]} 지수 추이` }) : empty('지수 기록을 받는 중입니다.'),
    withFlows ? [legend(), flowLines(m.history, { label: `${NAMES[key]} 투자자별 누적 순매수` })] : null,
    live.length > 2 ? [h('header', {}, h('h2', {}, '오늘 장중 순매수 흐름'), h('span', { class: 'muted small' }, '이 프로그램이 켜져 있던 시간만 기록됩니다')), legend(),
      flowLines(live, { cumulative: false, name: (r) => r.t, label: `${NAMES[key]} 오늘 장중 투자자별 순매수` })] : null);
}

export async function render(signal, redraw, meta) {
  const data = await api(`/overview?min_value=${state.min}&limit=12`, { signal });
  const markets = Object.entries(data.markets);
  const set = (key) => (value) => { state[key] = value; redraw(); };
  return [
    head('오늘의 시장과 수급', !meta.has_flows && h('p', { class: 'flag' }, '외국인·기관·개인 수급은 한국투자증권 API 키를 연결하면 표시됩니다')),
    markets.length ? h('div', { class: 'grid two' }, markets.map(([k, m]) => marketCard(k, m))) : panel('시장', null, empty('시장 데이터를 받는 중입니다. 몇 초만 기다려주세요.')),
    h('div', { class: 'head' }, h('div', {}, h('h2', {}, meta.open ? '당일 등락' : '최근 거래일 등락'), h('p', { class: 'muted small' }, `${data.scanned.toLocaleString('ko-KR')}개 종목 확인`)),
      h('label', { class: 'inline' }, '거래대금', segment('거래대금 조건', LIQUIDITY, state.min, set('min')))),
    h('div', { class: 'grid three' }, Object.entries(LISTS).map(([key, title]) => panel(title, null, data[key].length ? table(`${title} 상위 종목`, [
      ['종목', stockCell], ['현재가', (r) => price(r.price)], ['등락률', (r) => colored(r.pct, pct(r.pct))], ['거래대금', (r) => won(r.value, false)],
    ], data[key]) : empty('조건에 맞는 종목이 없습니다.')))),
    h('div', { class: 'grid two' }, markets.map(([k, m]) => trend(k, m))),
  ];
}
