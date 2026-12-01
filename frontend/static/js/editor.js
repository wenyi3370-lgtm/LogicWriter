/**
 * editor.js — 成稿编辑器（迭代 3 决策 43）：内联批注 + 建议自动应用。
 *
 * 双模式设计（不迁框架的取舍，避开 contenteditable 的选区/undo/输入法坑）：
 * - 批注视图：把当前文本以高亮 span 渲染（只读），点击批注出建议卡，
 *   机械类建议（删除/标点替换）可一键应用；
 * - 编辑态：普通 textarea（即原 #edited），btnDiff/btnLearn 链路不变。
 *
 * 批注锚定：对**当前文本**调 POST /api/v1/review 拿 issue（start/end 基于
 * 传入文本），而不是复用生成时的 lint——lint 基于 draft，而 final_text 经
 * reviser 机械改写，偏移不可靠。应用建议会改变文本，因此每次应用后重新
 * review 刷新全部批注（其余批注偏移会漂移，不刷新必然错位）。
 * 应用/采纳/驳回同步发 /api/v1/feedback 事件（复用决策 39 的事件通道）。
 */

import { API } from './api.js';
import { el, escapeHtml, ISSUE_TYPE_LABELS } from './render.js';

/* 机械可应用的标点替换：rule_id → 目标标点（linter 的两类标点 issue 恒单点定位） */
const PUNCTUATION_FIX = {
  'punctuation:semicolon': '。',
  'punctuation:em_dash': ',',
};

const AUTO_APPLY_TYPES = ['defensive', 'negative_constraint', 'format'];

/* 反馈事件落库后的回调（main.js 注入最近反馈列表的刷新），避免 editor→main 反向依赖 */
let onFeedbackRecorded = null;

export function setOnFeedbackRecorded(fn) {
  onFeedbackRecorded = typeof fn === 'function' ? fn : null;
}

let state = {
  text: '',
  annotations: [],
  statuses: new Map(),   // 批注下标 → 'accepted' | 'rejected'
  context: null,          // {section, domain, documentType, negatives}，生成 final 时注入
  cardIndex: null,
  mode: 'edit',
  loading: false,
  error: '',
};

/* ---------------- 纯函数（渲染测试直接覆盖） ---------------- */

export function canAutoApply(issue) {
  if (!Number.isInteger(issue.start) || !Number.isInteger(issue.end)) return false;
  if (issue.rule_id in PUNCTUATION_FIX) return true;
  return AUTO_APPLY_TYPES.includes(issue.type);
}

/** 应用机械建议：标点类按 rule_id 替换目标标点，其余（删除类）移除区间。 */
export function applyIssueToText(text, issue) {
  const replacement = PUNCTUATION_FIX[issue.rule_id] !== undefined ? PUNCTUATION_FIX[issue.rule_id] : '';
  return text.slice(0, issue.start) + replacement + text.slice(issue.end);
}

/** 文本 + 批注 → 高亮 HTML。从前往后贪心选取互不重叠的区间（保留先出现的
 * 批注，与其重叠的后续批注跳过高亮），文本逐段转义；决策态映射到 mark 的样式类。 */
export function buildAnnotatedHtml(text, annotations, statuses) {
  const located = annotations
    .map((issue, index) => ({ issue, index }))
    .filter(item => Number.isInteger(item.issue.start)
      && Number.isInteger(item.issue.end)
      && item.issue.end > item.issue.start);
  located.sort((a, b) => a.issue.start - b.issue.start || a.issue.end - b.issue.end);
  const marks = [];
  let frontier = -1;
  for (const item of located) {
    if (item.issue.start < frontier) continue;
    marks.push(item);
    frontier = item.issue.end;
  }
  let html = '';
  let pos = 0;
  for (const m of marks) {
    html += escapeHtml(text.slice(pos, m.issue.start));
    const decision = statuses.get(m.index);
    const cls = decision ? ` ${decision}` : '';
    html += `<mark class="anno${cls}" data-anno-index="${m.index}">${escapeHtml(text.slice(m.issue.start, m.issue.end))}</mark>`;
    pos = m.issue.end;
  }
  html += escapeHtml(text.slice(pos));
  return html;
}

/** 建议卡 HTML：机械类建议给「应用建议」按钮；决策态显示状态章。 */
export function renderSuggestionCardHtml(annotations, statuses, index) {
  const issue = annotations[index];
  if (!issue) return '';
  const label = ISSUE_TYPE_LABELS[issue.type] || issue.type;
  const decision = statuses.get(index);
  const statusHtml = decision
    ? `<span class="fb-status ${decision === 'accepted' ? 'ok' : 'muted'}">${decision === 'accepted' ? '已采纳' : '已驳回'}</span>`
    : '';
  const applyBtn = canAutoApply(issue)
    ? `<button class="ghost fb-btn" type="button" data-action="apply" data-index="${index}">应用建议</button>`
    : '';
  return `<div><b>[${escapeHtml(label)}]</b> ${escapeHtml(issue.message)}</div>
    ${issue.suggestion ? `<div class="hint">建议：${escapeHtml(issue.suggestion)}</div>` : ''}
    <div class="issue-actions">
      ${applyBtn}
      <button class="ghost fb-btn" type="button" data-action="accept" data-index="${index}">采纳</button>
      <button class="ghost fb-btn" type="button" data-action="reject" data-index="${index}">驳回</button>
      <button class="ghost fb-btn" type="button" data-action="close" data-index="${index}">关闭</button>
      ${statusHtml}
    </div>`;
}

/* ---------------- 状态与 DOM（main.js 只接事件，逻辑在此模块） ---------------- */

function syncTextarea() {
  el('edited').value = state.text;
}

function flattenCategories(categories) {
  const issues = [];
  for (const list of Object.values(categories || {})) {
    for (const issue of list) issues.push(issue);
  }
  return issues;
}

function renderAnnotateView() {
  const box = el('annotateText');
  if (state.loading) {
    box.innerHTML = '<span class="hint">诊断中…</span>';
  } else if (state.error) {
    box.innerHTML = `<span class="hint">诊断失败：${escapeHtml(state.error)}</span>`;
  } else if (!state.annotations.length) {
    box.innerHTML = `<span class="hint">当前文本未发现可批注的诊断。</span>`;
  } else {
    box.innerHTML = buildAnnotatedHtml(state.text, state.annotations, state.statuses);
  }
  const card = el('suggestionCard');
  if (state.cardIndex === null || state.loading || state.error) {
    card.innerHTML = '';
    card.classList.add('hidden');
    return;
  }
  card.innerHTML = renderSuggestionCardHtml(state.annotations, state.statuses, state.cardIndex);
  card.classList.remove('hidden');
}

async function recordDecision(index, decision, fallbackError) {
  const issue = state.annotations[index];
  if (!issue) return '';
  const excerpt = (Number.isInteger(issue.start) && Number.isInteger(issue.end))
    ? state.text.slice(issue.start, issue.end).slice(0, 500)
    : null;
  try {
    await API.issueFeedback({
      decision,
      issue,
      section: (state.context && state.context.section) || '',
      document_type: (state.context && state.context.documentType) || '',
      excerpt,
    });
    if (onFeedbackRecorded) onFeedbackRecorded();
    return '';
  } catch (err) {
    return `${fallbackError}：${err.message}`;
  }
}

export async function refreshAnnotations() {
  if (!state.context || !state.text.trim()) {
    state.error = '请先运行完整写作链路生成结果，再使用批注视图';
    renderAnnotateView();
    return;
  }
  state.loading = true;
  state.error = '';
  renderAnnotateView();
  try {
    const data = await API.review({
      text: state.text,
      section: state.context.section,
      domain: state.context.domain,
      document_type: state.context.documentType,
      writing_skill: state.context.writingSkill,
      negative_constraints: state.context.negatives || [],
    });
    state.annotations = flattenCategories(data.categories);
    state.statuses.clear();
  } catch (err) {
    state.error = err.message;
  }
  state.loading = false;
  renderAnnotateView();
}

export function setEditorMode(mode) {
  state.mode = mode;
  const annotate = mode === 'annotate';
  if (annotate) {
    // 编辑态的手改以 textarea 为准；批注始终针对当前文本
    state.text = el('edited').value;
    state.cardIndex = null;
  }
  el('annotateView').classList.toggle('hidden', !annotate);
  el('edited').classList.toggle('hidden', annotate);
  el('btnAnnotateView').classList.toggle('on', annotate);
  el('btnEditMode').classList.toggle('on', !annotate);
  el('btnDiff').classList.toggle('hidden', annotate);
  el('btnLearn').classList.toggle('hidden', annotate);
  if (annotate) {
    void refreshAnnotations();
  } else {
    syncTextarea();
  }
}

export function showSuggestionCard(index) {
  state.cardIndex = index;
  renderAnnotateView();
}

export function closeSuggestionCard() {
  state.cardIndex = null;
  renderAnnotateView();
}

async function decideAndRender(index, decision) {
  const failure = await recordDecision(index, decision, '反馈记录失败');
  if (failure) {
    const card = el('suggestionCard');
    card.querySelector('.fb-error')?.remove();
    card.insertAdjacentHTML('beforeend', `<div class="fb-error hint">${escapeHtml(failure)}</div>`);
    return;
  }
  // 事件载荷用 accept/reject，决策态样式类用 accepted/rejected（与 D 卡决策 Map 同契约）
  state.statuses.set(index, decision === 'accept' ? 'accepted' : 'rejected');
  state.cardIndex = null;
  renderAnnotateView();
}

export async function applySuggestion(index) {
  const issue = state.annotations[index];
  if (!issue || !canAutoApply(issue)) return;
  state.text = applyIssueToText(state.text, issue);
  syncTextarea();
  el('edited').dispatchEvent(new Event('input', { bubbles: true }));
  const failure = await recordDecision(index, 'accept', '反馈记录失败');
  if (failure) {
    showSuggestionCard(index);
    const card = el('suggestionCard');
    card.querySelector('.fb-error')?.remove();
    card.insertAdjacentHTML('beforeend', `<div class="fb-error hint">${escapeHtml(failure)}</div>`);
    return;
  }
  // 文本已变：其余批注偏移漂移，必须重新诊断刷新
  await refreshAnnotations();
}

export function acceptSuggestion(index) {
  void decideAndRender(index, 'accept');
}

export function rejectSuggestion(index) {
  void decideAndRender(index, 'reject');
}

export function handleCardAction(action, index) {
  if (action === 'apply') return applySuggestion(index);
  if (action === 'accept') return acceptSuggestion(index);
  if (action === 'reject') return rejectSuggestion(index);
  if (action === 'close') return closeSuggestionCard();
}

export function setEditorContext(context) {
  state.context = context;
}

/** 新一轮生成到达：重置编辑器并回到编辑态（textarea 由 renderFinal 填充后再同步）。 */
export function resetEditor(text) {
  state = {
    ...state,
    text: text || '',
    annotations: [],
    statuses: new Map(),
    cardIndex: null,
    mode: 'edit',
    loading: false,
    error: '',
  };
  setEditorMode('edit');
}
