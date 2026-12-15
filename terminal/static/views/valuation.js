// 종목 화면의 재무 평가, 거래량 신호, 적립식 시뮬레이션
import { api, h, won, price, ratio, tone, panel, table, colored, segment, empty, day } from '../core.js';
import { compareLines } from '../charts.js';

export const times = (v, digits = 1) => (typeof v === 'number' ? `${v.toFixed(digits)}배` : '-');
export const share = (v, digits = 1) => (typeof v === 'number' ? `${(v * 100).toFixed(digits)}%` : '-');
export const quarter = (d) => (d ? `${d.slice(0, 4)}년 ${Math.ceil(Number(d.slice(4, 6)) / 3)}분기` : '-');
export const perText = (v) => (v.loss ? '적자' : times(v.per));
const stat = (name, value, cls) => h('div', {}, h('dt', {}, name), h('dd', { class: `num ${cls ?? ''}` }, value));
const earned = (v) => h('span', { class: v < 0 ? 'down' : '' }, won(v, v < 0));
const MODELS = { roe: ['PBR-ROE', 'BPS × ROE ÷ 8%'], graham: ['그레이엄', '√(22.5 × EPS × BPS)'], peer: ['업종 PER', 'EPS × 업종 중앙값 PER'] };

export function valuePanels(data, stock) {
  const v = data.value;
  if (!v) return panel('재무 평가', null, empty(data.error ?? '계산에 필요한 재무제표가 없습니다.'));
  const note = `${quarter(v.as_of)}까지 최근 네 분기 합계 기준`;
  const peer = v.peers.own ? `${stock.sector} 업종 중앙값` : '전체 종목 중앙값';
  return h('div', { class: 'grid two flush' },
    panel('저평가 점수', note,
      v.score ? h('div', { class: 'quote' }, h('b', { class: 'num' }, v.score.total.toFixed(1)), h('span', { class: 'muted' }, `/ 5점 · ${v.score.grade}등급`)) : h('p', { class: 'says' }, '항목이 부족해 점수를 매기지 않았습니다.'),
      v.score && table('저평가 점수 구성', [['항목', ([k]) => data.labels[k]], ['점수', ([k, x]) => (x === null ? '해당 없음' : `${x} / ${data.weights[k]}`)],
        ['근거', ([k]) => ({ per: `${perText(v)} (업종 ${times(v.peers.per)})`, pbr: `${times(v.pbr, 2)} (업종 ${times(v.peers.pbr, 2)})`, margin: share(v.margin), health: v.debt === null || v.current === null ? '-' : `부채 ${share(v.debt, 0)} · 유동 ${share(v.current, 0)}` })[k]]], Object.entries(v.score.parts)),
      h('dl', { class: 'stats says' }, stat('ROE', share(v.roe), tone(v.roe)), stat('EPS', price(v.eps)), stat('BPS', price(v.bps))),
      h('p', { class: 'note' }, `PER·PBR은 ${peer}과 비교했습니다. 점수가 높다고 주가가 오른다는 뜻은 아니며, 이 점수의 과거 성과는 검증하지 않았습니다.`)),
    h('div', { class: 'stack' }, panel('적정주가 추정', v.fair && `현재가 ${price(stock.price)}원`,
      v.fair ? [
        h('p', { class: 'says' }, `세 방식의 가운데 값은 ${price(v.fair.mid)}원으로, 현재가보다 ${share(Math.abs(v.fair.gap), 0)} ${v.fair.gap >= 0 ? '높습니다' : '낮습니다'}.`),
        table('방식별 적정주가', [['방식', ([k]) => [MODELS[k][0], h('span', { class: 'sub' }, MODELS[k][1])]], ['추정 가격', ([, x]) => price(x)], ['현재가 대비', ([, x]) => colored(x - stock.price, ratio(x / stock.price - 1, 0))]], Object.entries(v.fair.models)),
        h('p', { class: 'note' }, '최근 네 분기 이익이 계속된다고 가정한 값입니다. 반도체처럼 이익이 크게 오르내리는 업종은 호황기에 지나치게 높게 나옵니다.'),
      ] : empty('최근 네 분기가 적자이거나 자본이 없어 계산하지 않습니다.')),
    data.years.length > 0 && panel('연간 실적', null, table('연간 실적', [['연도', (r) => r.y], ['매출', (r) => won(r.revenue, false)], ['영업이익', (r) => earned(r.operating)], ['순이익', (r) => earned(r.income)]], data.years.slice().reverse()))));
}

const SIDES = { in: '자금이 들어오는 쪽', out: '자금이 빠지는 쪽', mixed: '방향이 뚜렷하지 않음' };
const zone = (v, high, low) => (v >= high ? '과매수' : v <= low ? '과매도' : '중립');

export function signalPanel(data, meta) {
  const x = data.signal;
  if (!x) return null;
  const real = data.flows5 && data.flows5.f + data.flows5.i;
  return panel('거래량 신호', `${day(x.as_of)} 마감 기준`,
    h('p', { class: 'says' }, `${SIDES[x.side]} (유입 ${x.up}개, 유출 ${x.down}개)`),
    h('dl', { class: 'stats' }, stat('OBV 5일', x.obv > 0 ? '증가' : x.obv < 0 ? '감소' : '변화 없음', tone(x.obv)), stat('MFI', `${x.mfi.toFixed(0)} ${zone(x.mfi, 80, 20)}`), stat('CMF', `${x.cmf > 0 ? '+' : ''}${x.cmf.toFixed(2)}`, tone(x.cmf)),
      stat('RSI', `${x.rsi.toFixed(0)} ${zone(x.rsi, 70, 30)}`), stat('5일 거래량', times(x.surge)), stat('5일 주가', ratio(x.change), tone(x.change))),
    h('p', { class: 'note' }, meta.has_flows && real !== undefined && real !== null ? `가격과 거래량으로 추정한 값입니다. 같은 5일 동안 실제 외국인·기관 합산은 ${won(real)}원입니다.` : '가격과 거래량으로 추정한 값이며 실제 투자자별 수급이 아닙니다.'));
}

const YEARS = { 1: '1년', 3: '3년', 5: '5년', 10: '10년' };
const dca = { years: '3', amount: 300000, code: null, node: null };
const COLORS = ['var(--ink)', 'var(--s1)', 'var(--s2)'];

export function dcaPanel(code, name) {
  if (dca.code === code) return dca.node;  // 자동 갱신 때 입력과 차트를 그대로 둔다
  const body = h('div');
  const load = async () => {
    body.replaceChildren(h('p', { class: 'muted' }, '계산하는 중입니다.'));
    try {
      const { result: r } = await api(`/stock/${code}/dca?years=${dca.years}`);
      if (!r) { body.replaceChildren(empty('상장한 지 얼마 되지 않아 계산할 기간이 부족합니다.')); return; }
      const series = Object.entries(r.lines).map(([label, values], n) => ({ name: label, values, color: COLORS[n], dash: n === 2 ? '5 4' : undefined }));
      const result = h('div');
      const show = () => result.replaceChildren(table('적립식 결과', [['대상', (x) => x.name], ['넣은 돈', () => won(dca.amount * r.count, false)], ['평가액', (x) => won(dca.amount * r.count * x.values.at(-1), false)], ['수익률', (x) => colored(x.values.at(-1) - 1, ratio(x.values.at(-1) - 1))]], series));
      const amount = h('input', { type: 'number', min: 10000, step: 10000, value: dca.amount, inputmode: 'numeric', oninput: (e) => { const v = Number(e.target.value); if (v > 0) { dca.amount = v; show(); } } });
      show();
      body.replaceChildren(h('div', { class: 'controls' }, segment('기간', YEARS, dca.years, (v) => { dca.years = v; load(); }), h('label', { class: 'field' }, '매달', amount, '원')),
        compareLines(r.months.map((m) => `${m.slice(2, 4)}.${Number(m.slice(4))}`), series, { height: 220, label: `${name} 적립식 수익률`, format: (v) => ratio(v - 1) }), result,
        h('p', { class: 'note' }, `${r.count}개월 동안 매달 마지막 거래일 종가(이번 달은 최근 종가)에 샀다고 가정했습니다. 배당, 수수료, 세금은 빠져 있습니다.`));
    } catch (err) { body.replaceChildren(empty(err.message)); }
  };
  body.replaceChildren(h('button', { class: 'btn', type: 'button', onclick: load }, '계산하기'));
  dca.code = code; dca.node = panel('적립식 투자 시뮬레이션', '매달 같은 금액을 샀다면', body);
  return dca.node;
}
