/**
 * rules.js — 写作规则面板（建议制 2.0）。
 * 在「写作偏好」页展示全部规则的说明、适用范围与启停状态；事实与引用、
 * 用户禁用词等锁定规则不可停用（后端同样拒绝）。仅影响当前账号。
 */
import { API } from './api.js';
import { escapeHtml } from './render.js';

const el = (id) => document.getElementById(id);

const CATEGORY_LABELS = {
  fact: '事实与引用（不可停用）',
  user: '用户显式要求（不可停用）',
  logic: '章节逻辑',
  style: '表达偏好',
  format: '格式',
  prompt_fact: '提示词 · 事实纪律（不可停用）',
  prompt_logic: '提示词 · 章节任务',
  prompt_preference: '提示词 · 用户偏好',
};

const LAYER_LABELS = { lint: '检查', check: '检查', prompt: '提示词' };

function ruleRow(rule) {
  const locked = Boolean(rule.locked);
  const scope = rule.scope ? `<small>${escapeHtml(rule.scope)}</small>` : '';
  const meta = [];
  meta.push(CATEGORY_LABELS[rule.category] || rule.category);
  if (rule.layer) meta.push(LAYER_LABELS[rule.layer] || rule.layer);
  if (rule.suggestion_only) meta.push('只建议不改稿');
  if (locked) meta.push('不可停用');
  const toggle = locked
    ? '<span class="muted">始终启用</span>'
    : `<label class="rule-toggle"><input type="checkbox" data-rule="${escapeHtml(rule.id)}" ${rule.enabled ? 'checked' : ''}>启用</label>`;
  return `<div class="rule-row">
    <div class="rule-main">
      <b>${escapeHtml(rule.id)}</b> <small class="muted">v${escapeHtml(String(rule.version || '1.0.0'))}</small>
      <p>${escapeHtml(rule.description || '')}</p>
      ${scope}
      <span class="hint">${meta.map(escapeHtml).join(' · ')}</span>
    </div>
    ${toggle}
  </div>`;
}

async function refreshRules() {
  const box = el('rulesList');
  if (!box) return;
  try {
    const data = await API.request('/rules');
    const version = el('rulesVersion');
    if (version) version.textContent = '规则版本 ' + data.version;
    box.innerHTML = data.items.map(ruleRow).join('');
  } catch (err) {
    box.innerHTML = `<p class="hint">${escapeHtml(err.message)}</p>`;
  }
}

function bindRulesPanel() {
  const list = el('rulesList');
  if (!list) return;
  list.addEventListener('change', async (event) => {
    const input = event.target.closest('input[data-rule]');
    if (!input) return;
    try {
      await API.request(`/rules/${encodeURIComponent(input.dataset.rule)}/enabled`, 'PUT', { enabled: input.checked });
    } catch (err) {
      input.checked = !input.checked;
      alert(err.message);
    }
  });
}

if (typeof window !== 'undefined') {
  bindRulesPanel();
  refreshRules();
}
