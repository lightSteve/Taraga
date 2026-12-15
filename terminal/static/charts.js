// 외부 라이브러리 없이 그리는 SVG 차트. 축은 차트마다 하나만 쓴다.
import { h, s, INVESTORS, day, won, price, tone } from './core.js';

const COLORS = { f: 'var(--foreign)', i: 'var(--inst)', p: 'var(--retail)' };
const PAD = { left: 4, right: 62, top: 8, bottom: 20 };

function ticks(min, max, count = 4) {
  const raw = (max - min) / count || 1;
  const base = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * base).find((v) => v >= raw);
  const out = [];
  for (let v = Math.ceil(min / step) * step; v <= max + step * 1e-6; v += step) out.push(Math.abs(v) < step * 1e-6 ? 0 : v);
  return out;
}

const extent = (values, pad = 0.06) => {
  const lo = Math.min(...values); const hi = Math.max(...values);
  const room = (hi - lo || Math.abs(hi) || 1) * pad;
  return [lo - room, hi + room];
};

const path = (points) => points.map(([x, y], n) => `${n ? 'L' : 'M'}${x.toFixed(1)} ${y.toFixed(1)}`).join('');

// 화면 폭이 바뀌면 다시 그리고, 커서나 좌우 화살표로 값을 읽는다.
function frame({ height, label, count, draw, tip }) {
  const box = h('div', { class: 'chart' });
  const bubble = h('div', { class: 'tip', hidden: true });
  let at = count - 1;
  const render = (width) => {
    const plot = { x0: PAD.left, x1: width - PAD.right, y0: PAD.top, y1: height - PAD.bottom };
    const slot = (plot.x1 - plot.x0) / count;
    const x = (n) => plot.x0 + slot * (n + 0.5);
    const svg = s('svg', { viewBox: `0 0 ${width} ${height}`, height, role: 'img', 'aria-label': label, tabindex: 0 });
    draw(svg, plot, x, slot);
    const cross = s('line', { class: 'cross', y1: plot.y0, y2: plot.y1, visibility: 'hidden' });
    svg.append(cross);
    const show = (n) => {
      at = Math.max(0, Math.min(count - 1, n));
      cross.setAttribute('x1', x(at)); cross.setAttribute('x2', x(at)); cross.setAttribute('visibility', 'visible');
      bubble.replaceChildren(...tip(at)); bubble.hidden = false;
      const left = x(at) + 12 + bubble.offsetWidth > width ? x(at) - 12 - bubble.offsetWidth : x(at) + 12;
      bubble.style.left = `${Math.max(0, left)}px`;
    };
    const hide = () => { bubble.hidden = true; cross.setAttribute('visibility', 'hidden'); };
    svg.addEventListener('pointermove', (e) => show(Math.floor((e.clientX - svg.getBoundingClientRect().left - plot.x0) / slot)));
    svg.addEventListener('pointerleave', hide); svg.addEventListener('blur', hide);
    svg.addEventListener('focus', () => svg.matches(':focus-visible') && show(at));
    svg.addEventListener('keydown', (e) => {
      const move = { ArrowLeft: -1, ArrowRight: 1 }[e.key];
      if (move) { e.preventDefault(); show(at + move); }
    });
    box.replaceChildren(svg, bubble);
  };
  let last = 0;
  new ResizeObserver(([entry]) => {
    const width = Math.round(entry.contentRect.width);
    if (width && width !== last) { last = width; requestAnimationFrame(() => render(width)); }
  }).observe(box);
  return box;
}

function axes(svg, plot, y, values, format, labels, x) {
  for (const v of values) {
    svg.append(s('line', { class: v === 0 ? 'zero' : 'gridline', x1: plot.x0, x2: plot.x1, y1: y(v), y2: y(v) }),
      s('text', { x: plot.x1 + 8, y: y(v) + 4 }, format(v)));
  }
  const every = Math.ceil(labels.length / Math.max(2, Math.floor((plot.x1 - plot.x0) / 70)));
  labels.forEach((text, n) => {
    if (n % every === 0) svg.append(s('text', { x: x(n), y: plot.y1 + 15, 'text-anchor': n ? 'middle' : 'start' }, text));
  });
}

const scale = (lo, hi, plot) => (v) => plot.y1 - ((v - lo) / (hi - lo)) * (plot.y1 - plot.y0);
const tipRow = (name, value, cls) => h('div', {}, h('span', {}, cls && h('i', { class: `sw line ${cls}` }), name), h('b', {}, value));

export const legend = (keys = ['f', 'i', 'p']) => h('div', { class: 'legend' }, keys.map((k) => h('span', {}, h('i', { class: `sw line ${k}` }), INVESTORS[k])));

// 투자자별 순매수 선. cumulative면 기간 첫날부터 누적한다.
export function flowLines(rows, { cumulative = true, height = 220, label, name = (r) => day(r.d) } = {}) {
  const series = Object.fromEntries(Object.keys(INVESTORS).map((k) => {
    let sum = 0;
    return [k, rows.map((r) => (cumulative ? (sum += r[k]) : r[k]))];
  }));
  const [lo, hi] = extent([0, ...Object.values(series).flat()]);
  return frame({
    height, label, count: rows.length,
    draw(svg, plot, x) {
      const y = scale(lo, hi, plot);
      axes(svg, plot, y, ticks(lo, hi), (v) => won(v), rows.map(name), x);
      for (const [k, values] of Object.entries(series)) {
        svg.append(s('path', { d: path(values.map((v, n) => [x(n), y(v)])), fill: 'none', stroke: COLORS[k], 'stroke-width': 2, 'stroke-linejoin': 'round', 'stroke-linecap': 'round' }),
          s('circle', { cx: x(values.length - 1), cy: y(values.at(-1)), r: 4, fill: COLORS[k], stroke: 'var(--surface)', 'stroke-width': 2 }));
      }
    },
    tip: (n) => [h('div', { class: 'muted' }, name(rows[n])), ...Object.keys(INVESTORS).map((k) => tipRow(INVESTORS[k], won(series[k][n]), k))],
  });
}

export function priceLine(rows, { height = 150, label, digits = 2, name = (r) => day(r.d) } = {}) {
  const [lo, hi] = extent(rows.map((r) => r.c));
  return frame({
    height, label, count: rows.length,
    draw(svg, plot, x) {
      const y = scale(lo, hi, plot);
      axes(svg, plot, y, ticks(lo, hi, 3), (v) => price(v), rows.map(name), x);
      svg.append(s('path', { d: path(rows.map((r, n) => [x(n), y(r.c)])), fill: 'none', stroke: 'var(--ink)', 'stroke-width': 2, 'stroke-linejoin': 'round' }));
    },
    tip: (n) => [h('div', { class: 'muted' }, name(rows[n])), tipRow('지수', price(rows[n].c, digits))],
  });
}

// 이름이 붙은 여러 선. series: [{ name, values, color, dash }]
export function compareLines(labels, series, { height = 280, label, format = (v) => v } = {}) {
  const [lo, hi] = extent(series.flatMap((line) => line.values));
  return h('div', {}, h('div', { class: 'legend' }, series.map((line) => h('span', {}, s('svg', { class: 'key', viewBox: '0 0 18 4', 'aria-hidden': 'true' }, s('line', { x1: 0, x2: 18, y1: 2, y2: 2, stroke: line.color, 'stroke-width': 3, 'stroke-dasharray': line.dash })), line.name))),
    frame({
      height, label, count: labels.length,
      draw(svg, plot, x) {
        const y = scale(lo, hi, plot);
        axes(svg, plot, y, ticks(lo, hi), format, labels, x);
        for (const line of [...series].reverse()) {
          svg.append(s('path', { d: path(line.values.map((v, n) => [x(n), y(v)])), fill: 'none', stroke: line.color, 'stroke-width': 2, 'stroke-dasharray': line.dash, 'stroke-linejoin': 'round' }));
        }
      },
      tip: (n) => [h('div', { class: 'muted' }, labels[n]), ...series.map((line) => tipRow(line.name, format(line.values[n])))],
    }));
}

export function candles(rows, { height = 320, label } = {}) {
  const average = (n, size) => (n + 1 < size ? null : rows.slice(n + 1 - size, n + 1).reduce((a, r) => a + r.c, 0) / size);
  const ma = rows.map((_, n) => average(n, 20));
  const [lo, hi] = extent([...rows.flatMap((r) => [r.h ?? r.c, r.l ?? r.c]), ...ma.filter(Boolean)]);
  return frame({
    height, label, count: rows.length,
    draw(svg, plot, x, slot) {
      const y = scale(lo, hi, plot);
      axes(svg, plot, y, ticks(lo, hi, 5), (v) => price(v), rows.map((r) => day(r.d)), x);
      const width = Math.max(1, Math.min(12, slot - 2));
      rows.forEach((r, n) => {
        const open = r.o || r.c; const fill = r.c >= open ? 'var(--up)' : 'var(--down)';
        svg.append(s('line', { x1: x(n), x2: x(n), y1: y(r.h ?? r.c), y2: y(r.l ?? r.c), stroke: fill }),
          s('rect', { x: x(n) - width / 2, width, y: y(Math.max(open, r.c)), height: Math.max(1, Math.abs(y(open) - y(r.c))), fill }));
      });
      const line = ma.map((v, n) => v && [x(n), y(v)]).filter(Boolean);
      if (line.length) svg.append(s('path', { d: path(line), fill: 'none', stroke: 'var(--ink-2)', 'stroke-width': 1.5 }));
    },
    tip(n) {
      const r = rows[n]; const prev = rows[n - 1]?.c; const move = prev ? (r.c / prev - 1) * 100 : 0;
      return [h('div', { class: 'muted' }, day(r.d)), tipRow('종가', price(r.c)), h('div', {}, '등락', h('b', { class: tone(move) }, prev ? `${move > 0 ? '+' : ''}${move.toFixed(2)}%` : '-')),
        tipRow('고가', price(r.h)), tipRow('저가', price(r.l)), tipRow('거래대금', won(r.val, false)), ma[n] && tipRow('20일 평균', price(ma[n]))].filter(Boolean);
    },
  });
}

export function spark(values, change) {
  if (values.length < 2) return '';
  const [lo, hi] = extent(values);
  const points = values.map((v, n) => [2 + (n / (values.length - 1)) * 92, 26 - ((v - lo) / (hi - lo)) * 24]);
  return s('svg', { class: 'spark', viewBox: '0 0 96 28', 'aria-hidden': 'true' },
    s('path', { d: path(points), fill: 'none', stroke: change > 0 ? 'var(--up)' : change < 0 ? 'var(--down)' : 'var(--ink-3)', 'stroke-width': 1.5 }));
}

export function flowBars(flows) {
  const top = Math.max(...Object.keys(INVESTORS).map((k) => Math.abs(flows[k])), 1);
  return h('div', { class: 'flowbars' }, Object.entries(INVESTORS).map(([k, name]) => [
    h('span', {}, name),
    h('span', { class: 'track', 'aria-hidden': 'true' }, h('span', { class: `bar ${k} ${flows[k] >= 0 ? 'pos' : 'neg'}`, style: { width: `${(Math.abs(flows[k]) / top) * 50}%` } })),
    h('span', { class: `val num ${tone(flows[k])}` }, won(flows[k])),
  ]));
}

// 정사각형에 가깝게 채우는 트리맵 배치
export function squarify(items, x, y, w, ht) {
  const total = items.reduce((a, i) => a + i.size, 0);
  if (!total || w <= 0 || ht <= 0) return [];
  const queue = items.map((i) => ({ ...i, area: (i.size / total) * w * ht }));
  const out = [];
  const worst = (row, side) => {
    const sum = row.reduce((a, r) => a + r.area, 0);
    return Math.max(...row.map((r) => Math.max((side * side * r.area) / (sum * sum), (sum * sum) / (side * side * r.area))));
  };
  while (queue.length) {
    const side = Math.min(w, ht);
    const row = [queue.shift()];
    while (queue.length && worst([...row, queue[0]], side) <= worst(row, side)) row.push(queue.shift());
    const thick = row.reduce((a, r) => a + r.area, 0) / side;
    let offset = 0;
    for (const r of row) {
      const long = r.area / thick;
      out.push(w >= ht ? { ...r, x, y: y + offset, w: thick, h: long } : { ...r, x: x + offset, y, w: long, h: thick });
      offset += long;
    }
    if (w >= ht) { x += thick; w -= thick; } else { y += thick; ht -= thick; }
  }
  return out;
}
