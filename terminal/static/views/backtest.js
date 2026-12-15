import { api, h, ratio, table, colored, segment, head, empty, panel, day, tone } from '../core.js';
import { compareLines } from '../charts.js';

const SIZES = { 0: '전체', 1: '기법 1개', 2: '2개 조합', 3: '3개 조합' };
const SORTS = { ret: '수익률 높은 순', steady: '꾸준한 순', mdd: '손실 작은 순' };
const SHOWN = 30;
const state = { size: '0', sort: 'ret', picked: null };

const steady = (r) => Math.min(r.first, r.second);
const ORDER = { ret: (a, b) => b.ret - a.ret, steady: (a, b) => steady(b) - steady(a), mdd: (a, b) => b.mdd - a.mdd };
const points = (v) => ratio(v).replace('%', '%p');
const fullDay = (d) => `${d.slice(0, 4)}.${Number(d.slice(4, 6))}.${Number(d.slice(6))}`;
const stat = (name, value, cls) => h('div', {}, h('dt', {}, name), h('dd', { class: `num ${cls ?? ''}` }, value));

function verdict(r, label) {
  const best = r.rows[0];
  const c = r.check;
  const both = r.rows.filter((x) => steady(x) > 0).length;
  const held = c.second > 0;
  return h('div', { class: 'grid two' },
    panel('지난 1년 성적', `${fullDay(r.from)} ~ ${fullDay(r.to)}`,
      h('p', { class: 'says' }, `수익률 1위는 ${label(best.combo)}, ${ratio(best.ret)}입니다.`),
      h('dl', { class: 'stats' }, stat('1위 조합', ratio(best.ret), tone(best.ret)), r.index && stat('코스피', ratio(r.index.ret), tone(r.index.ret)),
        stat('후보 종목 평균', ratio(r.base.ret), tone(r.base.ret)), stat('무작위 상위 5%', ratio(r.luck.p95), tone(r.luck.p95))),
      h('p', { class: 'note' }, r.index && best.ret < r.index.ret ? '1위 조합도 코스피 지수보다 낮았습니다. ' : '',
        `무작위 상위 5%는 매번 아무 종목이나 ${r.top}개 골랐을 때 운 좋은 쪽의 수익률입니다. ${r.rows.length}개 조합 중 ${r.luck.beat}개가 이보다 높았습니다.`)),
    panel('앞 6개월 1등은 뒤 6개월에도 통했나', '후보 종목 평균과의 차이',
      h('p', { class: 'says' }, held ? `앞 6개월 1등은 뒤 6개월에도 평균을 앞섰습니다. 순위는 ${c.total}개 중 ${c.rank}위입니다.` : `아니었습니다. 앞 6개월 1등은 뒤 6개월에 평균보다 뒤졌고, 순위는 ${c.total}개 중 ${c.rank}위입니다.`),
      h('dl', { class: 'stats' }, stat(`1등 앞 6개월`, points(c.first), tone(c.first)), stat('1등 뒤 6개월', points(c.second), tone(c.second)),
        stat(`상위 ${c.group}개 앞 6개월`, points(c.group_first), tone(c.group_first)), stat(`상위 ${c.group}개 뒤 6개월`, points(c.group_second), tone(c.group_second))),
      h('p', { class: 'note' }, `1등은 ${label(c.combo)}입니다. 앞뒤 모두 평균을 넘은 조합은 ${both}개입니다. 1년 수익률만 보고 고르지 말고 양쪽 기간을 함께 보세요.`)));
}

export async function render(signal, redraw) {
  const { result: r, names } = await api('/backtest', { signal });
  if (!r) return [head('백테스트'), h('section', { class: 'panel' }, empty('지난 1년을 계산하는 중입니다. 보통 1분 안에 끝나고, 과거 수급을 처음 받을 때는 호출 한도에 따라 한 시간 안팎이 걸릴 수 있습니다.'))];
  const label = (combo) => combo.map((k) => r.techniques[k].name).join(' + ');
  const id = (row) => row.combo.join();
  const rows = r.rows.filter((x) => state.size === '0' || x.combo.length === Number(state.size)).sort(ORDER[state.sort]);
  const chosen = rows.find((x) => id(x) === state.picked) ?? rows[0];
  const set = (key) => (value) => { state[key] = value; state.picked = null; redraw(); };
  const pick = (row) => h('button', { class: 'pick', type: 'button', 'aria-pressed': String(row === chosen), onclick: () => { state.picked = id(row); redraw(); } }, label(row.combo));
  const lines = [{ name: label(chosen.combo), values: chosen.curve, color: 'var(--ink)' }, { name: '후보 종목 평균', values: r.base.curve, color: 'var(--inst)' },
    r.index && { name: '코스피', values: r.index.curve, color: 'var(--retail)', dash: '5 4' }].filter(Boolean);
  return [
    head('백테스트', h('p', { class: 'muted' }, `기법 ${Object.keys(r.techniques).length}개로 만든 ${r.rows.length}개 조합 비교`)),
    verdict(r, label),
    h('div', { class: 'controls' }, segment('조합 크기', SIZES, state.size, set('size')), segment('정렬', SORTS, state.sort, set('sort'))),
    h('div', { class: 'grid' }, panel(label(chosen.combo), `${fullDay(r.from)} ~ ${fullDay(r.to)}`,
      compareLines(r.dates.map(day), lines, { label: `${label(chosen.combo)} 누적 수익률 비교`, format: (v) => ratio(v - 1) }),
      h('dl', { class: 'stats says' }, stat('수익률', ratio(chosen.ret), tone(chosen.ret)), stat('평균 대비', points(chosen.excess), tone(chosen.excess)), stat('최대 낙폭', ratio(chosen.mdd)), stat('샤프 지수', chosen.sharpe.toFixed(2)), stat('평균을 이긴 주', `${Math.round(chosen.win * 100)}%`)),
      h('ul', { class: 'lines' }, chosen.combo.map((k) => h('li', {}, h('b', {}, r.techniques[k].name), `: ${r.techniques[k].about}`))),
      h('h2', { class: 'says' }, `${day(r.to)} 기준으로 이 조건에 가장 잘 맞는 종목`),
      h('div', { class: 'tags' }, chosen.now.map((code) => h('a', { href: `#/stock/${code}` }, names[code] ?? code))),
      h('p', { class: 'note' }, '조건에 맞는 종목을 보여줄 뿐 매수 추천이 아닙니다.'))),
    panel('조합별 결과', `${rows.length}개 중 ${Math.min(SHOWN, rows.length)}개`, table('조합별 백테스트 결과', [
      ['조합', pick], ['수익률', (x) => colored(x.ret, ratio(x.ret))], ['평균 대비', (x) => colored(x.excess, points(x.excess))],
      ['앞 6개월', (x) => colored(x.first, points(x.first))], ['뒤 6개월', (x) => colored(x.second, points(x.second))],
      ['최대 낙폭', (x) => ratio(x.mdd)], ['샤프 지수', (x) => x.sharpe.toFixed(2), 'wide'],
    ], rows.slice(0, SHOWN)),
    h('p', { class: 'note' }, `계산 방법: 그날 기준 시가총액 상위 ${r.universe}개 안팎에서 장 마감 자료로 ${r.top}종목을 고르고, 다음 거래일 시가에 같은 금액씩 삽니다. ${r.hold}거래일마다 바꾸고 사고팔 때마다 왕복 ${(r.cost * 100).toFixed(2)}%를 비용으로 뺍니다. 앞·뒤 6개월 값은 후보 종목 평균과의 차이입니다.`),
    h('p', { class: 'note' }, '한계: 그사이 상장폐지됐거나 크게 작아진 종목은 빠져 있어 실제보다 좋게 나올 수 있고, 배당은 넣지 않았습니다. 1년은 짧아서 시장 분위기가 바뀌면 순위도 크게 바뀝니다.',
      r.missing.length > 0 && ` ${r.missing.join(', ')} 기법은 한국투자증권 키를 연결하면 함께 계산합니다.`)),
  ];
}
