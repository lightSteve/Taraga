import { api, h, won, price, pct, ratio, table, stockCell, colored, segment, head, empty, streakText, day } from '../core.js';

const WHO = { fi: '외국인+기관', both: '동반 매매', f: '외국인', i: '기관', p: '개인' };
const DAYS = { 1: '1일', 5: '5일', 20: '20일', 60: '60일' };
const SIDES = { buy: '순매수', sell: '순매도' };
const MARKETS = { ALL: '전체', KOSPI: '코스피', KOSDAQ: '코스닥' };
const state = { investor: 'fi', days: '5', side: 'buy', market: 'ALL' };

export async function render(signal, redraw, meta) {
  if (!meta.has_flows) {
    return [head('수급 순위'), h('section', { class: 'panel' }, empty('투자자별 수급은 한국투자증권 API 키를 연결하면 볼 수 있습니다. README의 "수급 데이터 연결"을 따라 .env에 키를 넣고 다시 실행해주세요.'))];
  }
  const data = await api(`/flows?${new URLSearchParams(state)}`, { signal });
  const set = (key) => (value) => { state[key] = value; redraw(); };
  return [
    head('수급 순위', h('p', { class: 'muted' }, data.as_of ? `${day(data.as_of)} 장 마감 기준, 시가총액 상위 ${data.tracked}개 종목${data.missing ? ` 중 자료가 늦은 ${data.missing}개 제외` : ''}` : '')),
    h('div', { class: 'controls' }, segment('기간', DAYS, state.days, set('days')), segment('투자자', WHO, state.investor, set('investor')),
      segment('방향', SIDES, state.side, set('side')), segment('시장', MARKETS, state.market, set('market'))),
    h('section', { class: 'panel' }, data.rows.length ? table('수급 순위', [
      ['종목', stockCell], ['순매수', (r) => colored(r.net, won(r.net))], ['거래대금 대비', (r) => colored(r.ratio, ratio(r.ratio))],
      ['기간 주가', (r) => colored(r.ret, ratio(r.ret))], ['연속', (r) => streakText(r.streak)],
      ['외국인', (r) => won(r.f), 'wide'], ['기관', (r) => won(r.i), 'wide'], ['개인', (r) => won(r.p), 'wide'],
      ['현재가', (r) => price(r.price), 'wide'], ['오늘', (r) => colored(r.pct, pct(r.pct))],
    ], data.rows) : empty(data.total === 0 && !data.as_of ? '종목별 수급을 받는 중입니다. 처음 실행하면 몇 분 걸립니다.' : '조건에 맞는 종목이 없습니다.'),
    h('p', { class: 'note' }, '거래대금 대비는 순매수 금액을 같은 기간 거래대금으로 나눈 값입니다. 종목 크기가 달라도 수급 강도를 비교할 수 있습니다. 동반 매매는 외국인과 기관이 같은 방향인 종목만 보여줍니다.')),
  ];
}
