import { api, h, price, pct, tone, head, empty, day } from '../core.js';
import { spark } from '../charts.js';

export async function render(signal) {
  const { groups } = await api('/global', { signal });
  if (!groups.length) return [head('해외 시장'), h('section', { class: 'panel' }, empty('해외 시세를 받는 중입니다. 몇 초만 기다려주세요.'))];
  return [
    head('해외 시장', h('p', { class: 'muted' }, '야후 파이낸스 지연 시세, 전일 종가 대비')),
    groups.map((g) => [h('h2', {}, g.title), h('div', { class: 'cards' }, g.items.map((x) => h('div', {},
      h('div', { class: 'spread muted small' }, h('span', {}, x.name), h('span', {}, day(x.d))), h('b', { class: 'num' }, price(x.price, x.price >= 10000 ? 0 : 2)),
      h('div', { class: 'spread' }, h('span', { class: `num ${tone(x.pct)}` }, pct(x.pct)), spark(x.spark, x.spark.at(-1) - x.spark[0])))))]),
  ];
}
