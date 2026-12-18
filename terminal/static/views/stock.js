import { api, h, won, price, pct, ratio, tone, panel, table, colored, segment, empty, day, streakText, INVESTORS } from '../core.js';
import { candles, flowLines, legend } from '../charts.js';
import { valuePanels, signalPanel, dcaPanel } from './valuation.js';
import { diagnosisPanel } from './diagnosis.js';
import { add } from './compare.js';

const RANGES = { 20: '1개월', 60: '3개월', 120: '6개월' };
const state = { range: '60' };

export async function render(signal, redraw, meta, code) {
  const d = await api(`/stock/${encodeURIComponent(code)}`, { signal });
  const v = await api(`/stock/${code}/value`, { signal }).catch((err) => { if (err.name === 'AbortError' || err.status === 401) throw err; return { error: err.message }; });
  const rows = d.history.slice(-Number(state.range));
  const flowRows = rows.filter((r) => r.f !== null);
  const periods = Object.entries(d.flows?.periods ?? {});
  const item = (name, value) => h('div', {}, h('dt', {}, name), h('dd', { class: 'num' }, value));
  const toggle = h('button', { class: 'btn', type: 'button', 'aria-pressed': String(d.watched), onclick: async () => {
    toggle.disabled = true;
    try { await api(`/watchlist/${code}`, { method: d.watched ? 'DELETE' : 'PUT' }); } finally { redraw(); }
  } }, d.watched ? '★ 관심종목' : '☆ 관심종목에 담기');
  const q = d.quote;
  return [
    h('div', { class: 'head' },
      h('div', {}, h('h1', {}, d.name, [...(d.stale ? ['시세 지연'] : []), ...d.flags].map((f) => h('span', { class: 'flag' }, f))), h('p', { class: 'muted' }, `${d.code} · ${d.market === 'KOSPI' ? '코스피' : '코스닥'} · ${d.sector}`)), h('div', { class: 'controls' }, h('button', { class: 'btn', type: 'button', onclick: () => { location.hash = `#/compare/${add(code).join()}`; } }, '비교에 담기'), toggle)),
    h('div', { class: 'grid side' },
      h('div', { class: 'stack' },
        h('section', { class: 'panel' },
          h('div', { class: 'quote' }, h('b', { class: 'num' }, price(d.price)), q && h('span', { class: `chg num ${tone(q.pct)}` }, `${q.pct > 0 ? '▲' : q.pct < 0 ? '▼' : ''} ${price(Math.abs(q.change))} (${pct(q.pct)})`)),
          h('div', { class: 'controls says' }, segment('기간', RANGES, state.range, (v) => { state.range = v; redraw(); }), h('span', { class: 'muted small' }, '회색 선은 20일 평균')),
          rows.length > 1 ? candles(d.today ? [...rows, d.today] : rows, { label: `${d.name} 일봉` }) : empty('일봉을 받지 못했습니다.')),
        flowRows.length > 1 && panel('투자자별 누적 순매수', `${day(flowRows[0].d)}부터`, legend(), flowLines(flowRows, { height: 260, label: `${d.name} 투자자별 누적 순매수` })),
        flowRows.length > 0 && panel('일별 수급', '최근 20거래일', table('일별 수급', [
          ['날짜', (r) => day(r.d)], ['종가', (r) => price(r.c)], ['등락', (r) => { const n = d.history.indexOf(r); const p = d.history[n - 1]; const v = p ? (r.c / p.c - 1) * 100 : null; return colored(v, pct(v)); }],
          ...Object.entries(INVESTORS).map(([k, name]) => [name, (r) => colored(r[k], won(r[k]))]), ['연기금', (r) => won(r.pension), 'wide'], ['거래대금', (r) => won(r.val, false), 'wide'],
        ], flowRows.slice(-20).reverse())),
        diagnosisPanel(code),
        valuePanels(v, d),
        dcaPanel(code, d.name)),
      h('div', { class: 'stack' },
        d.lines.length > 0 && panel('수급 요약', null, h('ul', { class: 'lines' }, d.lines.map((x) => h('li', {}, x)))),
        !meta.has_flows && panel('수급 요약', null, empty('투자자별 수급은 한국투자증권 API 키를 연결하면 볼 수 있습니다.')),
        d.estimate.length > 0 && panel('오늘 장중 추정', '단위: 주', table('장중 추정 순매수', [['시각', (r) => r.t], ['외국인', (r) => colored(r.f, price(r.f))], ['기관', (r) => colored(r.i, price(r.i))]], d.estimate),
          h('p', { class: 'note' }, '증권사가 장중에 집계한 추정치라 마감 후 확정 수치와 다를 수 있습니다.')),
        periods.length > 0 && panel('기간별 순매수', `${day(d.flows.as_of)} 마감 기준`, table('기간별 순매수', [['기간', ([n]) => `${n}일`], ...Object.entries(INVESTORS).map(([k, name]) => [name, ([, p]) => colored(p[k], won(p[k]))])], periods),
          h('p', { class: 'note' }, `외국인 ${streakText(d.flows.streak.f)}, 기관 ${streakText(d.flows.streak.i)}`)),
        d.drivers && panel('주가와 함께 움직인 수급', '최근 60거래일 상관계수', h('dl', { class: 'stats' }, Object.entries(d.drivers).map(([k, v]) => item(INVESTORS[k], v.toFixed(2)))),
          h('p', { class: 'note' }, '1에 가까울수록 그 투자자가 산 날 주가가 올랐다는 뜻입니다. 원인과 결과를 뜻하지는 않습니다.')),
        signalPanel(v, meta),
        panel('시세', null, h('dl', { class: 'stats' }, item('시가총액', won(d.cap, false)), item('거래대금', won(d.value, false)), q && item('시가', price(q.open)), q && item('고가', price(q.high)), q && item('저가', price(q.low)),
          d.score && item('수급 스코어', d.score.score.toFixed(1)), d.flows?.periods['20'] && item('20일 주가', ratio(d.flows.periods['20'].ret)))))),
  ];
}
