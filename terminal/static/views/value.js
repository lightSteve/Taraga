import { api, h, pct, ratio, price, table, stockCell, colored, segment, head, empty } from '../core.js';
import { times, share, perText, quarter } from './valuation.js';

const MARKETS = { ALL: '전체', KOSPI: '코스피', KOSDAQ: '코스닥' };
const SORTS = { score: '점수 높은 순', gap: '적정가 대비 싼 순', per: 'PER 낮은 순', pbr: 'PBR 낮은 순' };
const last = (v) => v ?? Infinity;
const ORDER = { score: (a, b) => b.score.total - a.score.total, gap: (a, b) => (b.fair?.gap ?? -Infinity) - (a.fair?.gap ?? -Infinity), per: (a, b) => last(a.per) - last(b.per), pbr: (a, b) => last(a.pbr) - last(b.pbr) };
const parts = (r) => Object.values(r.score.parts).filter((x) => x !== null).length;
const PAGE = 100;
const state = { market: 'ALL', sort: 'score', sector: '', shown: PAGE };

export async function render(signal, redraw) {
  const data = await api(`/value?market=${state.market}`, { signal });
  const sectors = [...new Set(data.rows.map((r) => r.sector))].sort((a, b) => a.localeCompare(b, 'ko'));
  if (!sectors.includes(state.sector)) state.sector = '';
  const rows = data.rows.filter((r) => !state.sector || r.sector === state.sector).sort(ORDER[state.sort]);
  const set = (key) => (v) => { state[key] = v; state.shown = PAGE; redraw(); };
  const more = rows.length > state.shown && h('div', { class: 'controls says' }, h('button', { class: 'btn', type: 'button', onclick: () => { state.shown += PAGE; redraw(); } }, `${Math.min(PAGE, rows.length - state.shown)}개 더 보기 (${state.shown.toLocaleString()} / ${rows.length.toLocaleString()})`));
  const pick = h('select', { 'aria-label': '업종', onchange: (e) => { e.target.blur(); set('sector')(e.target.value); } }, h('option', { value: '' }, '모든 업종'), sectors.map((s) => h('option', { value: s, selected: s === state.sector }, s)));
  return [
    head('저평가 순위', h('p', { class: 'muted' }, 'PER·PBR·이익률·재무건전성으로 매긴 5점 만점 점수')),
    h('div', { class: 'controls' }, segment('시장', MARKETS, state.market, set('market')), segment('정렬', SORTS, state.sort, set('sort')), pick),
    h('section', { class: 'panel' },
      data.waiting > data.tracked * 0.02 && h('p', { class: 'says' }, `재무제표를 받는 중입니다. ${data.tracked.toLocaleString()}개 중 ${(data.tracked - data.waiting).toLocaleString()}개를 받았습니다. 처음에는 30분쯤 걸리고, 그 뒤에는 일주일마다 새로 받습니다.`),
      rows.length ? table('저평가 순위', [
        ['종목', stockCell], ['점수', (r) => [h('span', { class: 'score' }, r.score.total.toFixed(1)), h('span', { class: 'sub' }, `${r.score.grade}등급${parts(r) < 4 ? ` · ${parts(r)}개 항목` : ''}`)]], ['PER', perText], ['PBR', (r) => times(r.pbr, 2)],
        ['ROE', (r) => share(r.roe)], ['이익률', (r) => share(r.margin), 'wide'], ['부채비율', (r) => share(r.debt, 0), 'wide'],
        ['적정가 추정', (r) => (r.fair ? price(r.fair.mid) : '-'), 'wide'], ['현재가 대비', (r) => colored(r.fair?.gap, ratio(r.fair?.gap, 0))], ['현재가', (r) => [price(r.price), h('span', { class: 'sub' }, colored(r.pct, pct(r.pct)))]], ['재무 기준', (r) => quarter(r.as_of), 'wide'],
      ], rows.slice(0, state.shown)) : empty('아직 계산한 종목이 없습니다.'),
      more,
      h('p', { class: 'note' }, '코스피·코스닥 보통주 전체가 대상입니다(스팩·거래정지 종목 제외). 적자이거나 재무제표가 없는 종목은 점수가 빠질 수 있습니다. 싸 보이는 데는 이유가 있을 수 있고, 이 점수의 과거 성과는 검증하지 않았습니다. 매수 추천이 아닙니다. 재무제표는 야후 파이낸스에서 받으며 공시보다 늦을 수 있습니다.')),
  ];
}
