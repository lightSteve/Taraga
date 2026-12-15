import { api, h, won, pct, ratio, segment, head, empty } from '../core.js';
import { squarify } from '../charts.js';

const MODES = { pct: '오늘 등락', f5: '외국인 5일', i5: '기관 5일' };
const state = { mode: 'pct' };
const LIMIT = { pct: 4, f5: 0.15, i5: 0.15 };
const LABEL = 16;

// 가운데는 무채색, 양쪽으로 갈수록 진해진다. 흰 글자가 읽히는 밝기만 쓴다.
function shade(value, limit) {
  if (value === null || value === undefined) return 'rgb(92 97 106)';
  const t = Math.max(-1, Math.min(1, value / limit));
  const mix = (a, b) => Math.round(a + (b - a) * Math.abs(t));
  const end = t >= 0 ? [196, 26, 42] : [24, 88, 190];
  return `rgb(${mix(92, end[0])} ${mix(97, end[1])} ${mix(106, end[2])})`;
}

function draw(box, sectors, mode) {
  const { width, height } = box.getBoundingClientRect();
  const nodes = [];
  for (const sec of squarify(sectors.map((x) => ({ ...x, size: x.cap })), 0, 0, width, height)) {
    const titled = sec.w > 50 && sec.h > 40;
    if (titled) nodes.push(h('span', { class: 'sector', style: { left: `${sec.x}px`, top: `${sec.y}px`, width: `${sec.w - 2}px` } }, sec.sector));
    const top = titled ? LABEL : 0;
    for (const c of squarify(sec.items.map((x) => ({ ...x, size: x.cap })), sec.x, sec.y + top, sec.w - 3, sec.h - top - 3)) {
      const text = mode === 'pct' ? pct(c.pct) : ratio(c[mode]);
      const font = Math.max(10, Math.min(26, Math.sqrt(c.w * c.h) / 6));
      const fits = c.w > Math.max(38, c.name.length * font * 0.95) && c.h > font * 1.5;
      nodes.push(h('a', {
        href: `#/stock/${c.code}`, title: `${c.name} ${text} · 시가총액 ${won(c.cap, false)}`, 'aria-label': `${c.name} ${text}`,
        style: { left: `${c.x}px`, top: `${c.y}px`, width: `${Math.max(0, c.w - 2)}px`, height: `${Math.max(0, c.h - 2)}px`, background: shade(c[mode], LIMIT[mode]), fontSize: `${font}px` },
      }, fits && h('b', {}, c.name), fits && c.h > font * 2.8 && h('span', { class: 'num' }, text)));
    }
  }
  box.replaceChildren(...nodes);
}

export async function render(signal, redraw, meta) {
  const { sectors } = await api('/heatmap', { signal });
  const modes = meta.has_flows ? MODES : { pct: MODES.pct };
  const box = h('div', { class: 'map' });
  let last = 0;
  new ResizeObserver(([entry]) => {
    const width = Math.round(entry.contentRect.width);
    if (width && width !== last) { last = width; requestAnimationFrame(() => draw(box, sectors, state.mode)); }
  }).observe(box);
  const limit = LIMIT[state.mode];
  const edge = state.mode === 'pct' ? `${limit}%` : `${limit * 100}%`;
  return [
    head('업종 히트맵', h('p', { class: 'muted' }, '칸 크기는 시가총액, 색은 선택한 값')),
    h('div', { class: 'controls' }, segment('색 기준', modes, state.mode, (v) => { state.mode = v; redraw(); }),
      h('span', { class: 'scale' }, `-${edge} `, [-1, -0.5, 0, 0.5, 1].map((t) => h('i', { style: { background: shade(t, 1) } })), ` +${edge}`)),
    h('section', { class: 'panel' }, sectors.length ? box : empty('시세를 받는 중입니다. 몇 초만 기다려주세요.'),
      state.mode !== 'pct' && h('p', { class: 'note' }, '최근 5거래일 순매수를 같은 기간 거래대금으로 나눈 비율입니다.')),
  ];
}
