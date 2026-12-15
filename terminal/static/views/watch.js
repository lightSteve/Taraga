import { api, h, price, pct, won, table, stockCell, colored, head, empty, streakText } from '../core.js';
import { spark } from '../charts.js';

export async function render(signal, redraw) {
  const { rows } = await api('/watchlist', { signal });
  const sorted = [...rows].sort((a, b) => (b.pct ?? 0) - (a.pct ?? 0));
  const remove = (r) => h('button', { class: 'btn', type: 'button', 'aria-label': `${r.name} 관심종목에서 빼기`, onclick: async () => { await api(`/watchlist/${r.code}`, { method: 'DELETE' }); redraw(); } }, '빼기');
  return [
    head('관심종목', rows.length > 0 && h('p', { class: 'muted num' }, `상승 ${rows.filter((r) => r.pct > 0).length}, 하락 ${rows.filter((r) => r.pct < 0).length}`)),
    h('section', { class: 'panel' }, rows.length ? table('관심종목', [
      ['종목', stockCell], ['현재가', (r) => price(r.price)], ['오늘', (r) => colored(r.pct, pct(r.pct))], ['30일', (r) => spark(r.spark, r.spark.at(-1) - r.spark[0]), 'wide'],
      ['외국인 5일', (r) => colored(r.five?.f, won(r.five?.f))], ['기관 5일', (r) => colored(r.five?.i, won(r.five?.i))],
      ['외국인 연속', (r) => streakText(r.streak?.f), 'wide'], ['스코어', (r) => r.score?.toFixed(1) ?? '-', 'wide'], ['', remove],
    ], sorted) : empty('아직 담은 종목이 없습니다. 오른쪽 위에서 종목을 검색해 담아보세요.')),
  ];
}
