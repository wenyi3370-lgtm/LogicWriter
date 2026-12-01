/**
 * auth.js — 登录门与账号管理（多用户内测）。
 * 启动时校验会话（/auth/me）：未登录显示登录门、隐藏工作区；会话过期
 * （任何 401）同样回到登录门。管理员在「写作偏好」页看到用户管理面板。
 * 页面其他模块不直接调用账号接口，统一走 api.js。
 */
import { API } from './api.js';

const el = (id) => document.getElementById(id);

function showGate(message) {
  if (typeof document !== 'undefined' && document.body) document.body.dataset.auth = 'locked';
  const gate = el('authGate');
  if (gate) gate.hidden = false;
  const error = el('authError');
  if (error) {
    error.textContent = message || '';
    error.hidden = !message;
  }
}

function hideGate() {
  if (typeof document !== 'undefined' && document.body) document.body.dataset.auth = 'open';
  const gate = el('authGate');
  if (gate) gate.hidden = true;
}

function initials(name) {
  return (name || '我').trim().slice(0, 1).toUpperCase() || '我';
}

function installAccount(me) {
  for (const id of ['accountAvatar', 'topAvatar', 'prefAvatar']) {
    const node = el(id);
    if (node) node.textContent = initials(me.username);
  }
  const name = el('accountName');
  if (name) name.textContent = me.username;
  const small = el('accountRole');
  if (small) small.textContent = me.role === 'admin' ? '管理员' : '成员';
}

/* ---- 登录门 ---- */

function bindGate() {
  const form = el('authForm');
  if (!form) return;
  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    const username = el('authUsername').value.trim();
    const password = el('authPassword').value;
    const button = el('authSubmit');
    button.disabled = true;
    try {
      await API.login(username, password);
      window.location.reload();
    } catch (err) {
      showGate(err.message || '登录失败，请重试。');
    } finally {
      button.disabled = false;
    }
  });
}

/* ---- 退出登录 ---- */

function bindLogout() {
  const button = el('logoutButton');
  if (!button) return;
  button.addEventListener('click', async () => {
    try { await API.logout(); } catch (e) { /* 会话已失效时忽略 */ }
    window.location.reload();
  });
}

/* ---- 管理员：用户管理面板 ---- */

const roleLabel = (role) => (role === 'admin' ? '管理员' : '成员');

function userRow(user) {
  const state = user.enabled ? '启用' : '已停用';
  const actions = [];
  actions.push(`<button class="text-button" data-user-toggle="${user.id}" data-enabled="${user.enabled ? '1' : '0'}">${user.enabled ? '停用' : '启用'}</button>`);
  actions.push(`<button class="text-button" data-user-reset="${user.id}">重置密码</button>`);
  return `<tr><td>${user.username}</td><td>${roleLabel(user.role)}</td><td>${state}</td>` +
    `<td class="muted">${user.daily_token_limit === null || user.daily_token_limit === undefined ? '默认' : user.daily_token_limit + ' tokens/日'}</td>` +
    `<td>${actions.join('')}</td></tr>`;
}

async function refreshUsers() {
  const box = el('adminUsers');
  if (!box) return;
  try {
    const { items } = await API.users();
    box.innerHTML = items.length
      ? `<table class="admin-table"><thead><tr><th>用户名</th><th>角色</th><th>状态</th><th>额度</th><th>操作</th></tr></thead>` +
        `<tbody>${items.map(userRow).join('')}</tbody></table>`
      : '<p class="hint">还没有其他用户。用下方表单为内测伙伴创建账号。</p>';
  } catch (err) {
    box.innerHTML = `<p class="hint">${err.message}</p>`;
  }
}

function bindAdminPanel() {
  const panel = el('adminPanel');
  if (!panel) return;
  const form = el('adminCreateForm');
  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    const username = el('adminNewUsername').value.trim();
    const password = el('adminNewPassword').value;
    const role = el('adminNewRole').value;
    try {
      await API.registerUser({ username, password, role });
      el('adminNewUsername').value = '';
      el('adminNewPassword').value = '';
      await refreshUsers();
    } catch (err) {
      el('adminNotice').textContent = err.message;
      el('adminNotice').hidden = false;
    }
  });
  el('adminUsers').addEventListener('click', async (event) => {
    const toggle = event.target.closest('[data-user-toggle]');
    if (toggle) {
      await API.setUserEnabled(toggle.dataset.userToggle, toggle.dataset.enabled !== '1');
      await refreshUsers();
      return;
    }
    const reset = event.target.closest('[data-user-reset]');
    if (reset) {
      const password = window.prompt('为该用户设置新密码（至少 8 位）：');
      if (!password) return;
      try {
        await API.resetUserPassword(reset.dataset.userReset, password);
        alert('密码已重置，该用户的所有会话已退出。');
      } catch (err) {
        alert(err.message);
      }
    }
  });
}

function showAdminPanel() {
  const panel = el('adminPanel');
  if (!panel) return;
  panel.hidden = false;
  bindAdminPanel();
  refreshUsers();
}

/* ---- 启动 ---- */

async function boot() {
  bindGate();
  bindLogout();
  // 会话过期先复核再锁界面：单个 401（如登录瞬间的竞态）不应误锁已登录用户。
  let confirming = false;
  document.addEventListener('auth:expired', async () => {
    if (confirming) return;
    confirming = true;
    try {
      await API.me();
    } catch {
      showGate('登录已过期，请重新登录。');
    }
    confirming = false;
  });
  try {
    const me = await API.me();
    hideGate();
    installAccount(me);
    if (me.role === 'admin') showAdminPanel();
  } catch {
    showGate();
  }
}

boot();
