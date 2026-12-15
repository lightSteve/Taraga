// 공통 도구. 외부에서 온 글자는 항상 텍스트 노드로만 넣는다.
export const INVESTORS = { f: '외국인', i: '기관', p: '개인' };
export const SVG = 'http://www.w3.org/2000/svg';

function append(el, children) {
  for (const child of children.flat(Infinity)) {
    if (child === null || child === undefined || child === false) continue;
    el.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return el;
}

function assign(el, attrs) {
  for (const [key, value] of Object.entries(attrs ?? {})) {
    if (value === null || value === undefined || value === false) continue;
    if (key === 'style') Object.assign(el.style, value);
    else if (key.startsWith('on')) el.addEventListener(key.slice(2), value);
    else el.setAttribute(key, value === true ? '' : value);
  }
  return el;
}

export const h = (tag, attrs, ...children) => append(assign(document.createElement(tag), attrs), children);
export const s = (tag, attrs, ...children) => append(assign(document.createElementNS(SVG, tag), attrs), children);

export class ApiError extends Error {
  constructor(message, status) { super(message); this.status = status; }
}

const FALLBACK = {
  404: '실행 중인 서버에 없는 기능입니다. 업데이트했다면 터미널에서 Ctrl+C로 끄고 start.command를 다시 실행해주세요.',
  422: '입력값을 확인해주세요.',
};

export async function api(path, { method = 'GET', body, signal } = {}) {
  const headers = { 'X-Taraga': '1' };
  if (body) headers['Content-Type'] = 'application/json';
  let res;
  try {
    res = await fetch(`/api${path}`, { method, headers, signal, body: body ? JSON.stringify(body) : undefined });
  } catch (error) {
    if (error.name === 'AbortError') throw error;
    throw new ApiError('서버에 연결할 수 없습니다. 실행 중인 터미널 창이 닫히지 않았는지 확인해주세요.', 0);
  }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new ApiError(data.error ?? FALLBACK[res.status] ?? '서버에서 오류가 났습니다. 터미널 창의 기록을 확인해주세요.', res.status);
  return data;
}

const has = (v) => typeof v === 'number' && Number.isFinite(v);
const signOf = (v) => (v > 0 ? '+' : v < 0 ? '-' : '');
export const tone = (v) => (!has(v) || v === 0 ? '' : v > 0 ? 'up' : 'down');
export const price = (v, digits = 0) => (has(v) ? v.toLocaleString('ko-KR', { minimumFractionDigits: digits, maximumFractionDigits: digits }) : '-');
export const pct = (v, digits = 2) => (has(v) ? `${signOf(Number(v.toFixed(digits)))}${Math.abs(v).toFixed(digits)}%` : '-');
export const ratio = (v, digits = 1) => (has(v) ? pct(v * 100, digits) : '-');
export function won(v, signed = true) {
  if (!has(v)) return '-';
  const sign = signed ? signOf(v) : '';
  const size = Math.abs(v);
  if (size >= 1e12) return `${sign}${(size / 1e12).toLocaleString('ko-KR', { maximumFractionDigits: size >= 1e14 ? 0 : 2 })}조`;
  if (size >= 1e8) return `${sign}${Math.round(size / 1e8).toLocaleString('ko-KR')}억`;
  return size === 0 ? '0' : `${sign}${Math.round(size / 1e4).toLocaleString('ko-KR')}만`;
}
export const day = (d) => (d ? `${Number(d.slice(4, 6))}/${Number(d.slice(6, 8))}` : '-');
export const clock = (sec) => new Date(sec * 1000).toLocaleTimeString('ko-KR', { hour: '2-digit', minute: '2-digit', hour12: false });
export const streakText = (n) => (n ? `${Math.abs(n)}일 연속 ${n > 0 ? '매수' : '매도'}` : '-');

export const colored = (value, text) => h('span', { class: `num ${tone(value)}` }, text);
export const panel = (title, side, ...body) => h('section', { class: 'panel' }, h('header', {}, h('h2', {}, title), side && h('span', { class: 'muted small' }, side)), ...body);
export const empty = (text, action) => h('div', { class: 'empty' }, h('p', {}, text), action);
export const head = (title, side) => h('div', { class: 'head' }, h('h1', {}, title), side);

export function segment(label, options, current, onPick) {
  return h('div', { class: 'seg', role: 'group', 'aria-label': label },
    Object.entries(options).map(([value, text]) =>
      h('button', { type: 'button', 'aria-pressed': String(value === String(current)), onclick: () => onPick(value) }, text)));
}

export function stockCell(row) {
  return h('td', {}, h('a', { class: 'name', href: `#/stock/${row.code}` }, row.name),
    row.stale && h('span', { class: 'flag' }, '시세 지연'), (row.flags ?? []).map((flag) => h('span', { class: 'flag' }, flag)),
    h('span', { class: 'sub' }, `${row.code} · ${row.market === 'KOSPI' ? '코스피' : '코스닥'} · ${row.sector}`));
}

// columns: [제목, 행 → 셀 내용 또는 td 노드, 클래스]
export function table(caption, columns, rows) {
  return h('div', { class: 'scroll' }, h('table', {}, h('caption', { class: 'sr' }, caption),
    h('thead', {}, h('tr', {}, columns.map(([title, , cls]) => h('th', { scope: 'col', class: cls }, title)))),
    h('tbody', {}, rows.map((row) => h('tr', {}, columns.map(([, cell, cls]) => {
      const value = cell(row);
      return value instanceof HTMLTableCellElement ? value : h('td', { class: `num ${cls ?? ''}` }, value);
    }))))));
}
