// 리버패스.pdf의 주도주 단타 기법을 규칙으로 옮긴 화면
import { api, h, won, pct, ratio, price, table, stockCell, colored, segment, head, empty, panel, day } from '../core.js';

const state = { pick: 'follower' };
const MAX_ROWS = 40;
const stat = (name, value, cls) => h('div', {}, h('dt', {}, name), h('dd', { class: `num ${cls ?? ''}` }, value));
const longDay = (d) => `${d.slice(0, 4)}.${d.slice(4, 6)}.${d.slice(6)}`;
const points = (v) => ratio(v, 2).replace('%', '%p');
const MOOD_NOTES = ['글쓴이는 이런 날 비중을 줄이거나 쉰다고 적었습니다.', '글쓴이는 시장이 받아주는지 보며 비중을 천천히 조절한다고 적었습니다.', '글쓴이는 이런 날에만 비중을 조금씩 늘린다고 적었습니다.'];
const CHECKS = ['뉴스나 공시가 새로운지, 이미 주가에 반영됐는지', '상한가 잔량이 줄거나 매도가 쌓이는지', '프로그램 매수가 이어지는지, 매도로 바뀌었는지', '보호예수 해제, 단기과열, 투자경고 지정이 가까운지', '손절 가격과 하루 손실 한도를 사기 전에 정했는지'];

function moodPanel(live, moods, partial) {
  const m = live.mood;
  return panel('시장 상태', `${day(live.day)} ${partial ? '장중' : '마감'} 기준`,
    h('div', { class: 'quote' }, h('b', {}, moods[m.level] ?? '계산 중')),
    h('p', { class: 'says' }, MOOD_NOTES[m.level] ?? ''),
    h('dl', { class: 'stats' }, stat('상한가', `${m.limits}개`), stat('크게 움직인 종목', `${m.movers}개`), stat('전체 거래대금', won(m.turnover, false))),
    h('p', { class: 'note' }, `최근 60거래일 평균은 상한가 ${m.usual.limits.toFixed(0)}개, 크게 움직인 종목 ${m.usual.movers.toFixed(0)}개, 거래대금 ${won(m.usual.turnover, false)}원입니다. 크게 움직인 종목은 거래대금 1천억원 이상이면서 10% 넘게 오르내린 종목입니다.${partial ? ' 장중에는 거래대금이 쌓이는 중이라 실제보다 나쁘게 나옵니다.' : ''}`));
}

function themePanel(live, names) {
  const link = (code) => h('a', { class: 'name', href: `#/stock/${code}` }, names[code] ?? code);
  return panel('돈이 몰린 테마', '종목 평균 등락률 순',
    live.themes.length ? table('테마 순위', [
      ['테마', (r) => [r.name, h('span', { class: 'sub' }, `${r.count}개 중 ${r.up}개 상승`)]], ['평균', (r) => colored(r.ret, ratio(r.ret))], ['거래대금', (r) => won(r.value, false), 'wide'],
      ['1등주', (r) => link(r.top[0])], ['2등주', (r) => link(r.top[1])], ['전날 순위', (r) => (r.before ? `${r.before}위` : '-'), 'wide'],
    ], live.themes) : empty('거래대금이 몰린 테마가 없습니다.'),
    h('p', { class: 'note' }, '테마 분류는 한국투자증권이 배포하는 파일을 씁니다. 자주 갱신되지 않아 최근에 생긴 테마는 빠져 있을 수 있습니다.'));
}

function record(result, key, exits, moods) {
  const row = result.table[key];
  if (!row) return panel('지난 1년 성적', null, empty('외국인·기관 수급이 100개 종목 넘게 모이면 계산합니다. 처음에는 한 시간 안팎이 걸립니다.'));
  const list = Object.entries(exits).map(([k, name]) => ({ name, ...row[k] }));
  const days = row.moods.map((m, n) => ({ name: `시장 ${moods[n]}`, days: result.mood_days[n], ...m }));
  const none = (f) => (r) => (r.n ? f(r) : '-');
  const columns = [['거래 수', none((r) => price(r.n))], ['평균 수익', none((r) => colored(r.avg, ratio(r.avg, 2)))], ['이긴 비율', none((r) => `${Math.round(r.win * 100)}%`)], ['비교 대상 대비', none((r) => colored(r.excess, points(r.excess)))]];
  return panel('지난 1년 성적', `${longDay(result.from)} ~ ${longDay(result.to)}, 왕복 비용 ${(result.cost * 100).toFixed(2)}% 차감`,
    table('파는 방법별 성적', [['사고파는 방법', (r) => r.name], ...columns, ['앞 6개월', none((r) => colored(r.first, points(r.first))), 'wide'], ['뒤 6개월', none((r) => colored(r.second, points(r.second))), 'wide']], list),
    h('h2', { class: 'says' }, '시장 상태에 따라 달랐나 (종가에 사서 다음 날 시가에 팔기)'),
    table('시장 상태별 성적', [['그날 시장', (r) => [r.name, h('span', { class: 'sub' }, `${r.days}일`)]], ...columns], days),
    h('p', { class: 'note' }, `비교 대상은 같은 날 거래대금 300억원이 넘은 종목 전체를 똑같이 사고팔았을 때의 평균입니다. ${key === 'limit' ? '상한가에 잠긴 종목은 줄을 서도 못 사는 경우가 많고, 쉽게 사지는 종목은 상한가가 풀린 종목일 때가 많습니다. 이 수익률은 실제로 얻기 어렵습니다. ' : ''}${key === 'flow' ? `수급을 모은 ${result.flow_stocks}개 종목만 계산했습니다. ` : ''}지금 상장된 종목만 들어 있고, 분봉 타점과 뉴스 판단은 반영하지 못했습니다.`));
}

export async function render(signal, redraw) {
  const data = await api('/leaders', { signal });
  if (!data.result) return [head('주도주'), h('section', { class: 'panel' }, empty('전 종목 1년 일봉을 받아 계산하는 중입니다. 처음에는 3분쯤 걸립니다.'))];
  const { result, live, techniques, names } = data;
  const picks = live.picks[state.pick];
  const tabs = Object.fromEntries(Object.entries(techniques).map(([k, t]) => [k, live.picks[k]?.length ? `${t.name} ${live.picks[k].length}` : t.name]));
  const reason = state.pick === 'follower'
    ? [['테마', (r) => r.theme], ['1등주', (r) => h('a', { class: 'name', href: `#/stock/${r.leader}` }, names[r.leader] ?? r.leader)]]
    : [['60일 최고가 대비', (r) => colored(r.from_high, ratio(r.from_high))]];
  return [
    head('주도주', h('p', { class: 'muted' }, '리버패스.pdf의 단타 기법을 일봉 규칙으로 옮김')),
    h('div', { class: 'grid two' }, h('div', { class: 'stack' }, moodPanel(live, data.moods, data.partial),
      panel('직접 확인할 것', '일봉으로는 알 수 없는 조건', h('ul', { class: 'lines' }, CHECKS.map((x) => h('li', {}, x))))), themePanel(live, names)),
    h('div', { class: 'controls' }, segment('기법', tabs, state.pick, (v) => { state.pick = v; redraw(); })),
    h('div', { class: 'grid' },
      panel(techniques[state.pick].name, `${day(live.day)} ${data.partial ? '장중' : '마감'} 기준`, h('p', { class: 'says' }, techniques[state.pick].about),
        picks?.length ? table('조건에 맞는 종목', [['종목', stockCell], ['현재가', (r) => [price(r.price), h('span', { class: 'sub' }, colored(r.pct, pct(r.pct)))]], ['거래대금', (r) => won(r.value, false)], ['평소 대비', (r) => (r.surge ? `${r.surge.toFixed(1)}배` : '-')], ...reason], picks.slice(0, MAX_ROWS))
          : empty(picks ? '지금 조건에 맞는 종목이 없습니다.' : '외국인·기관 수급을 모으는 중입니다.'),
        h('p', { class: 'note' }, '조건에 맞는 종목을 보여줄 뿐 매수 추천이 아닙니다. 아래 성적을 먼저 확인하세요.')),
      record(result, state.pick, data.exits, data.moods)),
  ];
}
