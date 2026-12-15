import { api, h, clock, pct, colored, price } from './core.js';
import * as market from './views/market.js';
import * as flows from './views/flows.js';
import * as heatmap from './views/heatmap.js';
import * as scores from './views/scores.js';
import * as stock from './views/stock.js';
import * as leaders from './views/leaders.js';
import * as value from './views/value.js';
import * as compare from './views/compare.js';
import * as backtest from './views/backtest.js';
import * as watch from './views/watch.js';
import * as world from './views/world.js';
import * as account from './views/account.js';

const VIEWS = { market, flows, heatmap, scores, leaders, value, compare, backtest, watch, world, stock, account };
const NAV = { market: '시장', flows: '수급 순위', heatmap: '히트맵', scores: '스코어', leaders: '주도주', value: '저평가', compare: '비교', backtest: '백테스트', watch: '관심종목', world: '해외' };
const JOBS = { master: '종목 목록', quotes: '시세', market: '지수·시장 수급', daily: '일별 수급', global: '해외 시세', backtest: '백테스트', value: '재무제표', leaders: '주도주', scan: '전 종목 시세' };
const REFRESH = 15000;
const app = document.getElementById('app');
let user = null; let meta = null; let pending = null; let shell = null;

const route = () => { const [, view = 'market', arg] = location.hash.split('/'); return { view: view || 'market', arg }; };

function gate(title, fields, label, submit, foot) {
  const error = h('p', { class: 'error', role: 'alert' });
  const button = h('button', { class: 'btn main' }, label);
  const form = h('form', { onsubmit: async (e) => {
    e.preventDefault(); button.disabled = true; error.textContent = '';
    try { user = (await submit(Object.fromEntries(new FormData(form)))).user; location.hash = '#/market'; start(); } catch (err) { error.textContent = err.message; } finally { button.disabled = false; }
  } }, h('h1', {}, title), fields.map(([name, text, type, auto]) => h('label', {}, text, h('input', { name, type, autocomplete: auto, required: true, minlength: auto === 'new-password' ? 10 : 1 }))), button, error, foot && h('p', { class: 'note' }, foot));
  shell = null;
  app.replaceChildren(h('div', { class: 'gate', id: 'view' }, form));
  form.querySelector('input').focus();
}

const login = (setup) => gate('Taraga 수급 터미널', [['username', '아이디', 'text', 'username'], ['password', '비밀번호', 'password', 'current-password']], '로그인',
  (body) => api('/login', { method: 'POST', body }), setup ? '아직 계정이 없습니다. 터미널에서 관리자 계정을 먼저 만들어주세요.' : '초대받은 사람만 쓸 수 있습니다. 계정이 없으면 관리자에게 초대 링크를 받아주세요.');
const invite = (token) => gate('초대받으셨습니다', [['username', '사용할 아이디', 'text', 'username'], ['password', '비밀번호 (10자 이상)', 'password', 'new-password']], '계정 만들기',
  (body) => api('/invite/accept', { method: 'POST', body: { ...body, token } }), '초대 링크는 한 번만 쓸 수 있습니다.');

function searchBox() {
  const list = h('ul', { class: 'hits', hidden: true, id: 'hits' });
  let timer; let at = -1; let seq = 0;
  const close = () => { list.hidden = true; at = -1; };
  const input = h('input', { type: 'search', placeholder: '종목명 또는 코드  /', 'aria-label': '종목 검색', autocomplete: 'off',
    oninput: () => { clearTimeout(timer); timer = setTimeout(run, 120); },
    onkeydown: (e) => {
      const links = [...list.querySelectorAll('a')];
      if (e.key === 'Escape') { close(); input.blur(); }
      if (e.key === 'Enter' && links.length) { e.preventDefault(); links[Math.max(at, 0)].click(); }
      const move = { ArrowDown: 1, ArrowUp: -1 }[e.key];
      if (move && links.length) { e.preventDefault(); at = (at + move + links.length) % links.length; links.forEach((a, n) => a.classList.toggle('on', n === at)); }
    } });
  async function run() {
    const mine = ++seq; const q = input.value.trim();
    if (!q) { close(); return; }
    const { rows } = await api(`/search?q=${encodeURIComponent(q)}`).catch(() => ({ rows: [] }));
    if (mine !== seq) return;
    at = -1; list.hidden = false;
    list.replaceChildren(...(rows.length ? rows.map((r) => h('li', {}, h('a', { href: `#/stock/${r.code}`, onclick: () => { input.value = ''; close(); } }, h('span', {}, r.name, ' ', h('span', { class: 'muted small' }, r.code)), h('span', {}, price(r.price), ' ', colored(r.pct, pct(r.pct)))))) : [h('li', {}, h('p', { class: 'muted' }, '찾는 종목이 없습니다.'))]));
  }
  const box = h('div', { class: 'search' }, input, list);
  box.addEventListener('focusout', (e) => { if (!box.contains(e.relatedTarget)) setTimeout(close, 150); });
  return { box, input };
}

function build() {
  const search = searchBox();
  shell = {
    nav: h('nav', { class: 'nav', 'aria-label': '주 메뉴' }), strip: h('div', { class: 'strip' }), banner: h('div'), main: h('main', { id: 'view', tabindex: -1 }), search: search.input,
  };
  const out = h('button', { class: 'btn wide', type: 'button', onclick: async () => { await api('/logout', { method: 'POST' }).catch(() => {}); user = null; start(); } }, '로그아웃');
  app.replaceChildren(shell.banner, h('header', { class: 'top' }, h('div', { class: 'top-in' }, h('a', { class: 'brand', href: '#/market' }, 'Taraga'), shell.nav, search.box, h('a', { class: 'btn', href: '#/account' }, '계정'), out)), shell.strip, shell.main);
}

function chrome(view) {
  shell.nav.replaceChildren(...Object.entries(NAV).map(([k, name]) => h('a', { href: `#/${k}`, 'aria-current': k === view && 'page' }, name)));
  const updated = meta.status.quotes?.ok_at;
  const broken = Object.entries(meta.status).filter(([, s]) => s.error);
  shell.strip.replaceChildren(h('span', {}, h('i', { class: `dot ${meta.open ? 'live' : ''}` }), meta.session), h('span', {}, meta.label), h('span', { class: 'num' }, updated ? `시세 ${clock(updated)} 갱신` : '시세 받는 중'),
    ...broken.map(([k, s]) => h('span', { class: 'flag', title: s.error }, `${JOBS[k] ?? k} 갱신 실패${s.ok_at ? `, ${clock(s.ok_at)} 자료 표시 중` : ''}`)));
  const text = meta.provider === 'demo' ? '예시 데이터입니다. 실제 시세나 수급이 아니므로 투자에 쓰지 마세요.' : '';
  shell.banner.className = text ? 'banner' : ''; shell.banner.textContent = text;
}

// 화면을 그린다. 자동 갱신 중에는 스크롤과 입력을 건드리지 않는다.
async function draw(quiet = false) {
  const { view, arg } = route();
  pending?.abort();
  const job = pending = new AbortController();
  if (!quiet) shell.main.classList.add('busy');
  try {
    meta = await api('/meta', { signal: job.signal });
    const nodes = await (VIEWS[view] ?? market).render(job.signal, () => draw(), meta, arg, user);
    if (job.signal.aborted) return;
    chrome(view);
    shell.main.replaceChildren(...nodes.flat(Infinity).filter(Boolean));
  } catch (err) {
    if (err.name === 'AbortError') return;
    if (err.status === 401) { user = null; login(false); return; }
    if (quiet) { shell.strip.replaceChildren(h('span', { class: 'flag' }, err.message)); return; }
    shell.main.replaceChildren(h('section', { class: 'panel' }, h('div', { class: 'empty' }, h('p', {}, err.message), h('button', { class: 'btn', onclick: () => draw() }, '다시 시도'))));
  } finally {
    if (pending === job && shell) shell.main.classList.remove('busy');
  }
}

async function start() {
  const { view, arg } = route();
  try {
    const session = await api('/session');
    user = session.user;
    if (!user) { if (view === 'invite' && arg) { history.replaceState(null, '', '/'); invite(arg); } else login(session.setup); return; }
  } catch (err) { app.replaceChildren(h('div', { class: 'gate' }, h('div', {}, h('p', {}, err.message), h('button', { class: 'btn', onclick: start }, '다시 시도')))); return; }
  build();
  await draw();
}

window.addEventListener('hashchange', () => { if (user && shell) draw().then(() => window.scrollTo(0, 0)); else start(); });
document.addEventListener('keydown', (e) => { if (e.key === '/' && shell && !e.target.closest('input, textarea')) { e.preventDefault(); shell.search.focus(); } });
setInterval(() => {
  const busy = shell?.main.contains(document.activeElement) && document.activeElement !== shell.main;
  const hovering = shell?.main.querySelector('.chart:hover, .map:hover');
  if (user && shell && !document.hidden && !busy && !hovering && route().view !== 'account') draw(true);
}, REFRESH);
start();
