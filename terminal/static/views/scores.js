import { api, h, pct, ratio, table, stockCell, colored, segment, head, empty, panel, streakText } from '../core.js';

const MARKETS = { ALL: '전체', KOSPI: '코스피', KOSDAQ: '코스닥' };
const state = { market: 'ALL' };

function validation(v) {
  if (!v) return panel('과거 검증', null, empty('검증하려면 과거 수급이 더 필요합니다.'));
  const verdict = v.significant && v.ic > 0 ? '과거 구간에서는 점수가 높을수록 이후 수익률이 높은 경향이 있었습니다. 앞으로도 그렇다는 뜻은 아닙니다.'
    : v.significant ? '과거 구간에서는 점수가 높을수록 이후 수익률이 오히려 낮았습니다. 순위를 매수 신호로 보지 마세요.'
      : '이 기간에는 점수가 이후 수익률을 예측했다고 볼 근거가 부족합니다. 종목을 추려보는 용도로만 쓰세요.';
  const item = (name, value) => h('div', {}, h('dt', {}, name), h('dd', { class: 'num' }, value));
  return panel('과거 검증', `이후 ${v.horizon}거래일 수익률과 비교, ${v.samples}개 구간`,
    h('p', { class: 'says' }, verdict),
    h('dl', { class: 'stats' }, item('순위 상관(IC)', v.ic.toFixed(3)), item('t값', v.t.toFixed(2)),
      item('상위 20% - 하위 20%', ratio(v.spread, 2)), item('상위가 이긴 구간', `${Math.round(v.hit * 100)}%`)),
    h('p', { class: 'note' }, '현재 시가총액 상위 종목만으로 계산해서 실제보다 좋게 나올 수 있고, 수수료와 세금은 빠져 있습니다.'));
}

export async function render(signal, redraw, meta) {
  if (!meta.has_flows) return [head('수급 스코어'), h('section', { class: 'panel' }, empty('점수는 실제 외국인·기관 수급으로 계산합니다. 한국투자증권 API 키를 연결하면 볼 수 있습니다.'))];
  const data = await api(`/scores?market=${state.market}`, { signal });
  const bar = (name) => (r) => h('span', { title: `${r.parts[name]}점` }, h('span', { class: 'meter', 'aria-hidden': 'true' }, h('i', { style: { width: `${r.parts[name]}%` } })), ` ${r.parts[name]}`);
  return [
    head('수급 스코어', h('p', { class: 'muted' }, '종목끼리 비교한 상대 순위이며 투자 의견이 아닙니다')),
    h('div', { class: 'grid' }, validation(data.validation)),
    h('div', { class: 'controls' }, segment('시장', MARKETS, state.market, (v) => { state.market = v; redraw(); })),
    h('section', { class: 'panel' }, data.rows.length ? table('수급 스코어 순위', [
      ['종목', stockCell], ['점수', (r) => h('span', { class: 'score' }, r.score.toFixed(1))],
      ...Object.entries(data.labels).map(([k, name]) => [`${name} ${Math.round(data.weights[k] * 100)}%`, bar(k), 'wide']),
      ['외국인+기관', (r) => streakText(r.streak)], ['20일 주가', (r) => colored(r.ret20, ratio(r.ret20))], ['오늘', (r) => colored(r.pct, pct(r.pct))],
    ], data.rows.slice(0, 100)) : empty('점수를 계산하는 중입니다. 처음 실행하면 몇 분 걸립니다.')),
  ];
}
