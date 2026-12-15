import { api, h, head, panel, table, clock } from '../core.js';

function passwordForm() {
  const error = h('p', { class: 'error', role: 'alert' });
  const field = (name, label, auto) => h('label', {}, label, h('input', { type: 'password', name, required: true, minlength: name === 'new' ? 10 : 1, autocomplete: auto }));
  return h('form', { class: 'form', onsubmit: async (e) => {
    e.preventDefault();
    const form = e.currentTarget; const data = Object.fromEntries(new FormData(form));
    try { await api('/password', { method: 'POST', body: data }); form.reset(); error.textContent = '바꿨습니다. 다른 기기에서는 다시 로그인해야 합니다.'; } catch (err) { error.textContent = err.message; }
  } }, field('current', '현재 비밀번호', 'current-password'), field('new', '새 비밀번호 (10자 이상)', 'new-password'), h('button', { class: 'btn main' }, '비밀번호 바꾸기'), error);
}

async function admin(signal, redraw) {
  const { rows } = await api('/admin/users', { signal });
  const out = h('div', { role: 'status' });
  const invite = async () => {
    const { token } = await api('/admin/invites', { method: 'POST' });
    const input = h('input', { class: 'invite', readonly: true, value: `${location.origin}/#/invite/${token}`, 'aria-label': '초대 링크', onfocus: (e) => e.target.select() });
    out.replaceChildren(input, h('p', { class: 'note' }, '한 사람만, 72시간 안에 쓸 수 있습니다. 지금만 보이니 복사해서 직접 전달해주세요.'));
    input.focus();
  };
  const toggle = (r) => r.role !== 'admin' && h('button', { class: 'btn', type: 'button', onclick: async () => { await api(`/admin/users/${r.id}/disabled`, { method: 'POST', body: { disabled: !r.disabled } }); redraw(); } }, r.disabled ? '차단 풀기' : '차단');
  return panel('사용자 관리', `${rows.length}명`, table('사용자', [
    ['아이디', (r) => r.username], ['구분', (r) => (r.role === 'admin' ? '관리자' : '멤버')], ['상태', (r) => (r.disabled ? '차단됨' : '사용 중')],
    ['최근 접속', (r) => (r.last_seen ? `${new Date(r.last_seen * 1000).toLocaleDateString('ko-KR')} ${clock(r.last_seen)}` : '-')], ['', toggle],
  ], rows), h('div', { class: 'controls says' }, h('button', { class: 'btn main', type: 'button', onclick: invite }, '초대 링크 만들기')), out);
}

export async function render(signal, redraw, meta, _arg, user) {
  return [head('계정'), h('div', { class: 'grid two' }, user.admin && await admin(signal, redraw),
    panel('비밀번호', user.name, passwordForm(), h('div', { class: 'controls says' }, h('button', { class: 'btn', type: 'button', onclick: async () => { await api('/logout', { method: 'POST' }); location.reload(); } }, '로그아웃'))))];
}
