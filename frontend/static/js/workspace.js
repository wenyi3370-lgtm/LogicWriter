/** Workspace navigation, progressive controls and browser-local drafts.
 * The existing API and editor keep ownership of writing and diagnostics.
 */
import { API } from './api.js';
import { el, escapeHtml } from './render.js';

const ROUTES = { home: '工作台', drafts: '我的草稿', write: '写作空间', review: '检查与润色',
  artifacts: '图表与公式', corpus: '个人语料库', library: '文档资料库', preferences: '写作偏好',
  kb: '知识库', prompts: '提示词与版本' };
const DRAFT_KEY = 'lw_workspace_drafts_v1';
const FORM_KEY = 'lw_workspace_form_v1';
const FIELDS = ['doctype', 'topic', 'section', 'domain', 'facts', 'structure', 'negative',
  'writeTopic', 'writeDomain', 'writeCitations', 'writeNegative', 'writingSkill', 'skillContext'];
let drafts = [];
let activeIds = { single: null, multi: null };
let editorLoadedId = null;
let writeMode = 'single';
let saveTimer;
let toastTimer;
let restoring = false;
let formCache = {};
let storageWarned = false;
let hydrated = false;
let multiSaveTimer;
let multiPending = null;
let syncQueue = Promise.resolve();
const revisions = new Map();
const pending = new Map();

function syncDraft(draft, reason = '自动保存') {
  const payload = structuredClone(draft);
  if (!hydrated) { pending.set(draft.id, payload); return; }
  syncQueue = syncQueue.catch(() => {}).then(async () => {
    try {
      const saved = await API.request(`/manuscripts/${encodeURIComponent(payload.id)}`, 'PUT', {
        payload, expected_revision: revisions.get(payload.id) || 0, reason,
      });
      revisions.set(saved.id, saved.revision);
      const current = drafts.find(item => item.id === saved.id);
      if (current) current.revision = saved.revision;
      store(DRAFT_KEY, drafts);
      el('saveIndicator').textContent = '已保存到本地数据库';
    } catch (error) {
      el('saveIndicator').textContent = '数据库未同步，浏览器暂存仍保留';
      toast(error.message);
      if (error.message.includes('新版本')) document.dispatchEvent(new CustomEvent('workspace:conflict', { detail: payload }));
      throw error;
    }
  });
  // Keep a handled observer: callers can still await the original rejected queue.
  void syncQueue.catch(() => {});
}

export async function flushServer() {
  flushDraft();
  if (multiPending) {
    clearTimeout(multiSaveTimer); syncDraft(multiPending, '编辑章节正文'); multiPending = null;
  }
  await syncQueue;
}

export async function saveConflictCopy(payload) {
  clearTimeout(saveTimer);
  const copy = { ...structuredClone(payload), id: crypto.randomUUID(), title: payload.title + '（冲突副本）', revision: 0 };
  const saved = await API.request('/manuscripts/' + copy.id, 'PUT', { payload: copy, expected_revision: 0, reason: '保留标签页冲突副本' });
  revisions.set(copy.id, saved.revision); drafts.unshift(saved);
  restoring = true;
  try { await hydrateDrafts(); await openDraft(copy.id); }
  finally { restoring = false; }
}

async function hydrateDrafts() {
  try {
    const [data, recycle] = await Promise.all([API.request('/manuscripts'), API.request('/manuscripts?deleted=true')]);
    const deleted = new Set(recycle.items.map(item => item.id));
    const remote = new Map(data.items.map(item => [item.id, item]));
    for (const item of data.items) revisions.set(item.id, item.revision);
    const migrations = [];
    for (const item of drafts) {
      if (deleted.has(item.id)) continue;
      const existing = remote.get(item.id);
      if (!existing || (item.revision === existing.revision && Date.parse(item.updatedAt) > Date.parse(existing.updatedAt))) {
        remote.set(item.id, item); migrations.push(item);
      }
    }
    drafts = Array.from(remote.values()).sort((a, b) => Date.parse(b.updatedAt) - Date.parse(a.updatedAt));
    hydrated = true;
    for (const item of [...migrations, ...pending.values()]) syncDraft(item, '迁移浏览器草稿');
    pending.clear();
    store(DRAFT_KEY, drafts);
    renderDrafts();
    el('saveIndicator').textContent = '数据库已连接，草稿自动保存';
  } catch {
    el('saveIndicator').textContent = '数据库未连接，暂用浏览器保存';
    toast('数据库草稿加载失败，浏览器中的材料仍保留，请连接服务后刷新。');
  }
}

export function sourceBindings() { return formCache.sources || []; }
export function attachSource(sourceId, target) {
  formCache.sources = [...(formCache.sources || []).filter(item => item.id !== sourceId || item.target !== target), { id: sourceId, target }];
}

export function updateMultiResult(data) {
  const draft = drafts.find(item => item.id === activeIds.multi);
  if (draft) {
    draft.data = data; draft.updatedAt = new Date().toISOString(); store(DRAFT_KEY, drafts);
    multiPending = draft; clearTimeout(multiSaveTimer);
    multiSaveTimer = setTimeout(() => { syncDraft(draft, '编辑章节正文'); multiPending = null; }, 400);
  }
}

export async function importCompletedTask(task) {
  if (task.status !== 'completed' || !task.result) throw new Error('任务尚未完成。');
  const id = 'task-' + task.id;
  if (drafts.some(item => item.id === id)) { await openDraft(id); return; }
  const payload = task.payload;
  const fields = { ...snapshot().fields, doctype: payload.document_type };
  fields.writingSkill = payload.writing_skill ? 'digital_governance' : '';
  fields.skillContext = payload.writing_skill ? JSON.stringify(payload.writing_skill) : '';
  if (task.kind === 'single') Object.assign(fields, { topic: payload.topic, section: payload.section,
    domain: payload.domain, facts: payload.facts, structure: payload.structure || '', negative: payload.negative_constraints.join(',') });
  else Object.assign(fields, { writeTopic: payload.topic, writeDomain: payload.domain,
    writeNegative: payload.negative_constraints.join(','), writeCitations: (payload.citations || []).map(item => item.id + '|' + item.title).join('\n') });
  const draft = { id, kind: task.kind, title: payload.topic, payload, data: task.result,
    edited: task.kind === 'single' ? task.result.final_text : null, updatedAt: new Date().toISOString(),
    form: { fields, chapters: { [payload.document_type]: payload.sections || {} }, sources: [], mode: task.kind } };
  drafts.unshift(draft); syncDraft(draft, '从持久任务恢复成稿'); await syncQueue;
  await openDraft(id);
}

function readStorage(key, fallback) {
  try { return JSON.parse(localStorage.getItem(key)) || fallback; }
  catch { return fallback; }
}

function store(key, value) {
  try {
    localStorage.setItem(key, JSON.stringify(value));
    return true;
  } catch {
    el('saveIndicator').textContent = '本机暂存不可用，请及时导出';
    el('saveIndicator').classList.add('storage-warning');
    if (!storageWarned) {
      storageWarned = true;
      toast('浏览器无法保存草稿，请及时复制或导出成稿。');
    }
    return false;
  }
}

export function toast(message) {
  if (typeof window === 'undefined') return;
  const box = el('toast');
  if (!box) return;
  clearTimeout(toastTimer);
  box.textContent = message;
  box.hidden = false;
  toastTimer = setTimeout(() => { box.hidden = true; }, 3200);
}

export function navigate(route) {
  if (!(route in ROUTES)) route = 'home';
  if (window.location.hash === '#' + route) showRoute(route);
  else window.location.hash = route;
}

function showRoute(route, focus = true) {
  if (!(route in ROUTES)) route = 'home';
  for (const page of document.querySelectorAll('[data-view]')) page.hidden = page.dataset.view !== route;
  for (const link of document.querySelectorAll('[data-nav]')) {
    const active = link.dataset.nav === route;
    link.classList.toggle('active', active);
    if (active) link.setAttribute('aria-current', 'page');
    else link.removeAttribute('aria-current');
  }
  el('breadcrumbCurrent').textContent = ROUTES[route];
  document.title = ROUTES[route] + ' · LogicWriter';
  closeSidebar();
  if (route === 'home' || route === 'drafts') renderDrafts();
  if (focus) {
    document.querySelector(`[data-view="${route}"] h1`)?.focus({ preventScroll: true });
    window.scrollTo({ top: 0, behavior: 'instant' });
  }
}

function closeSidebar() {
  el('sidebar').classList.remove('open');
  el('sidebarScrim').hidden = true;
  el('menuToggle').setAttribute('aria-expanded', 'false');
  document.body.style.overflow = '';
  el('sidebar').inert = window.matchMedia('(max-width:700px)').matches;
}

export function setWriteMode(mode) {
  writeMode = mode === 'multi' ? 'multi' : 'single';
  selectTabs('[data-write-mode]', 'writeMode', writeMode);
  el('singleWriting').hidden = writeMode !== 'single';
  el('multiWriting').hidden = writeMode !== 'multi';
}

function selectTabs(selector, key, selected) {
  for (const tab of document.querySelectorAll(selector)) {
    const on = tab.dataset[key] === selected;
    tab.classList.toggle('on', on);
    tab.setAttribute('aria-selected', String(on));
    tab.tabIndex = on ? 0 : -1;
  }
}

function setReviewMode(mode) {
  selectTabs('[data-review-mode]', 'reviewMode', mode);
  el('reviewPane').hidden = mode !== 'review';
  el('rewritePane').hidden = mode !== 'rewrite';
}

export function setResultTab(name) {
  selectTabs('[data-result-tab]', 'resultTab', name);
  for (const pane of document.querySelectorAll('[data-result-pane]')) pane.hidden = pane.dataset.resultPane !== name;
}

function bindTabs(selector, key, activate) {
  for (const tab of document.querySelectorAll(selector)) {
    tab.addEventListener('click', () => activate(tab.dataset[key]));
    tab.addEventListener('keydown', (event) => {
      if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return;
      event.preventDefault();
      const tabs = Array.from(document.querySelectorAll(selector));
      const index = tabs.indexOf(tab);
      const next = event.key === 'Home' ? 0 : event.key === 'End' ? tabs.length - 1 :
        (index + (event.key === 'ArrowRight' ? 1 : tabs.length - 1)) % tabs.length;
      if (tabs[next].disabled) return;
      activate(tabs[next].dataset[key]);
      tabs[next].focus();
    });
  }
}

function snapshot() {
  const fields = {};
  for (const id of FIELDS) fields[id] = el(id)?.value || '';
  const type = el('chapterInputs').dataset.genre || fields.doctype;
  const chapters = { ...(formCache.chapters || {}) };
  chapters[type] = Object.fromEntries(Array.from(document.querySelectorAll('#chapterInputs textarea'))
    .map(node => [node.dataset.section, node.value]));
  return { fields, chapters, mode: writeMode, activeIds: { ...activeIds }, sources: formCache.sources || [] };
}

export function cachedChapters(type) {
  return formCache.chapters?.[type] || {};
}

export function cacheChapters(type, chapters) {
  if (!type) return;
  formCache.chapters = { ...(formCache.chapters || {}), [type]: chapters };
}

export function restoreSectionSelection() {
  for (const id of ['section', 'reviewSection', 'rewriteSection']) {
    const select = el(id);
    const value = formCache.fields?.[id];
    if (value && Array.from(select.options).some(option => option.value === value)) select.value = value;
  }
}

function saveForm() {
  if (restoring) return;
  formCache = snapshot();
  store(FORM_KEY, formCache);
  const topic = formCache.fields[writeMode === 'multi' ? 'writeTopic' : 'topic'].trim();
  const hasMaterial = writeMode === 'single' ? formCache.fields.facts.trim() :
    Object.values(formCache.chapters[formCache.fields.doctype] || {}).some(text => text.trim());
  if (!topic && !hasMaterial) return;
  let draft = drafts.find(item => item.id === activeIds[writeMode]);
  if (!draft) {
    draft = { id: crypto.randomUUID(), kind: writeMode, title: topic || '未命名草稿', data: null };
    activeIds[writeMode] = draft.id;
  }
  Object.assign(draft, { title: topic || '未命名草稿', form: formCache, updatedAt: new Date().toISOString() });
  if (writeMode === 'single' && draft.data && draft.id === editorLoadedId) draft.edited = el('edited').value;
  formCache.activeIds = { ...activeIds };
  store(FORM_KEY, formCache);
  drafts = [draft, ...drafts.filter(item => item.id !== draft.id)];
  if (store(DRAFT_KEY, drafts)) {
    el('saveIndicator').textContent = '正在同步到数据库…';
    el('saveIndicator').classList.remove('storage-warning');
  }
  syncDraft(draft);
  renderDrafts();
}

export function flushDraft() {
  if (typeof window === 'undefined') return;
  clearTimeout(saveTimer);
  saveForm();
}

export function rememberResult(kind, data, payload) {
  if (typeof window === 'undefined') return;
  flushDraft();
  const draft = drafts.find(item => item.id === activeIds[kind]);
  if (draft) {
    Object.assign(draft, { data, payload, edited: kind === 'single' ? data.final_text : null });
    if (kind === 'single') editorLoadedId = draft.id;
    store(DRAFT_KEY, drafts);
    syncDraft(draft, '生成完成');
  }
  renderDrafts();
}

function draftRows(items, searching = false) {
  if (!items.length) return `<div class="empty-drafts"><svg class="icon"><use href="#i-doc"/></svg>
    <h3>${searching ? '没有找到相关草稿' : '为你的下一篇，留一张白纸'}</h3>
    <p>${searching ? '试试其他主题关键词。' : '开始一段写作，它会自动留在这里。<br>随时回来，接着把想法写完。'}</p>
    ${searching ? '' : '<a class="text-link" href="#write">写下第一个想法 ↗</a>'}</div>`;
  return items.map(item => {
    const genre = ({
      policy_report: '政策报告', media: '媒体文章', media_article: '媒体文章',
      institutional: '机构宣传稿', institution_publicity: '机构宣传稿',
    })[item.form?.fields?.doctype] || '学术论文';
    const date = new Date(item.updatedAt);
    const dateLabel = Number.isNaN(date.valueOf()) ? '' : date.toLocaleDateString('zh-CN', { month: 'short', day: 'numeric' });
    return `<div class="draft-row-layout"><button class="draft-row" data-draft-id="${escapeHtml(item.id)}"><span class="draft-icon"><svg class="icon"><use href="#i-doc"/></svg></span>
      <span class="draft-info"><strong>${escapeHtml(item.title)}</strong><small>${genre} · ${item.kind === 'multi' ? '多章节' : '单章节'} · ${item.data ? '已生成' : '材料草稿'}</small></span><span class="draft-date">${dateLabel}</span><svg class="icon" style="width:13px;color:#b29dc9"><use href="#i-chevron"/></svg></button><details class="export-menu draft-actions"><summary aria-label="文稿操作">···</summary><div><button data-history="${escapeHtml(item.id)}">历史版本</button><button data-trash-draft="${escapeHtml(item.id)}">移到回收站</button></div></details></div>`;
  }).join('');
}

function renderDrafts() {
  el('navDraftCount').textContent = drafts.length;
  el('homeDraftCount').textContent = drafts.length;
  el('recentDrafts').innerHTML = draftRows(drafts.slice(0, 3));
  const query = el('draftSearch').value.trim().toLocaleLowerCase();
  el('allDrafts').innerHTML = draftRows(drafts.filter(item => item.title.toLocaleLowerCase().includes(query)), Boolean(query));
}

async function openDraft(id) {
  await flushServer().catch(() => {});
  const draft = drafts.find(item => item.id === id);
  if (!draft?.form) return;
  restoring = true;
  try {
    formCache = draft.form;
    el('writingSkill').value = ''; el('skillContext').value = '';
    for (const [key, value] of Object.entries(formCache.fields || {})) if (FIELDS.includes(key)) el(key).value = value;
    activeIds[draft.kind] = id;
    setWriteMode(draft.kind);
    await new Promise(done => document.dispatchEvent(new CustomEvent('workspace:restore', { detail: { draft, done } })));
    editorLoadedId = draft.kind === 'single' && draft.data ? draft.id : null;
    formCache.activeIds = { ...activeIds };
    store(FORM_KEY, formCache);
    navigate('write');
    el('saveIndicator').textContent = '已恢复本机草稿';
  } finally { restoring = false; }
}

export function updateWordCount() {
  if (typeof window !== 'undefined') el('manuscriptCount').textContent = `${el('edited').value.replace(/\s/g, '').length} 字`;
}

export function forgetEditor() { editorLoadedId = null; }

export async function copyText(text) {
  if (!text?.trim()) { toast('还没有可复制的文字。'); return; }
  try { await navigator.clipboard.writeText(text); toast('文字已复制'); }
  catch { toast('浏览器未允许复制，请选中文字后手动复制。'); }
}

function exportSingle(format) {
  const text = el('edited').value;
  if (format === 'copy') { void copyText(text); return; }
  const title = (el('topic').value || 'LogicWriter 成稿').replace(/[\\/:*?"<>|]/g, '-').slice(0, 90);
  const content = format === 'md' ? '# ' + (el('topic').value || '成稿') + '\n\n' + text : text;
  const blob = new Blob([content], { type: 'text/plain;charset=utf-8' });
  const link = document.createElement('a');
  link.href = URL.createObjectURL(blob);
  link.download = title + '.' + format;
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 1000);
  toast('成稿已导出');
}

function writingBusy() {
  return ['btnRunDemo', 'btnRunWrite'].some(id => el(id).getAttribute('aria-busy') === 'true');
}

function newWriting() {
  if (writingBusy()) { toast('当前文稿正在生成，请稍候再新建。'); return; }
  flushDraft();
  activeIds = { single: null, multi: null };
  for (const id of ['topic', 'facts', 'structure', 'writeTopic', 'writeCitations']) el(id).value = '';
  for (const input of document.querySelectorAll('#chapterInputs textarea')) input.value = '';
  formCache = { ...formCache, chapters: {}, sources: [] };
  setWriteMode('single');
  document.dispatchEvent(new CustomEvent('workspace:new'));
  el('saveIndicator').textContent = '材料会自动暂存';
  formCache = snapshot();
  store(FORM_KEY, formCache);
  navigate('write');
  el('topic').focus();
}

async function loadServiceStatus() {
  try {
    const status = await API.llmStatus();
    el('modelLabel').textContent = status.enabled ? '模型写作已启用' : '模板模式';
    el('serviceName').textContent = status.enabled ? '模型写作已启用' : '本地模板模式';
    el('serviceDescription').textContent = status.enabled ?
      '当前使用 ' + (status.model || status.provider || '已配置模型') + '，生成结果仍会经过规则检查。' :
      '目前通过内置模板组织材料。启用模型后可获得更完整的起草能力。';
  } catch {
    el('modelIndicator').classList.add('offline');
    el('modelLabel').textContent = '服务暂不可用';
    el('serviceName').textContent = '未连接到本地服务';
    el('serviceDescription').textContent = '请确认本地服务已启动，再刷新页面。草稿仍保留在当前浏览器。';
  }
}

export function initWorkspace() {
  if (typeof window === 'undefined') return;
  const saved = readStorage(DRAFT_KEY, []);
  drafts = (Array.isArray(saved) ? saved : []).filter(item => item && typeof item.id === 'string' &&
    typeof item.title === 'string' && ['single', 'multi'].includes(item.kind));
  formCache = readStorage(FORM_KEY, {});
  for (const mode of ['single', 'multi']) {
    const id = formCache.activeIds?.[mode];
    activeIds[mode] = drafts.some(draft => draft.id === id && draft.kind === mode) ? id : null;
  }
  for (const id of FIELDS) if (typeof formCache.fields?.[id] === 'string') el(id).value = formCache.fields[id];
  setWriteMode(formCache.mode);
  el('todayLabel').textContent = new Date().toLocaleDateString('en-US', {
    weekday: 'long', month: 'long', day: 'numeric'
  }).toUpperCase() + ' / YOUR WRITING SPACE';
  showRoute(window.location.hash.slice(1), false);
  window.addEventListener('hashchange', () => {
    if (window.location.hash === '#mainContent') { el('mainContent').focus(); return; }
    flushDraft();
    showRoute(window.location.hash.slice(1));
  });
  window.addEventListener('pagehide', flushDraft);
  window.addEventListener('resize', () => {
    if (!window.matchMedia('(max-width:700px)').matches) closeSidebar();
    else if (!el('sidebar').classList.contains('open')) el('sidebar').inert = true;
  });
  document.addEventListener('visibilitychange', () => { if (document.hidden) flushDraft(); });
  el('menuToggle').addEventListener('click', () => {
    const open = !el('sidebar').classList.contains('open');
    el('sidebar').classList.toggle('open', open);
    el('sidebar').inert = !open;
    el('sidebarScrim').hidden = !open;
    el('menuToggle').setAttribute('aria-expanded', String(open));
    document.body.style.overflow = open ? 'hidden' : '';
    if (open) el('sidebar').querySelector('a').focus();
  });
  el('sidebarScrim').addEventListener('click', closeSidebar);
  document.addEventListener('keydown', (event) => {
    if (event.key === 'Escape') {
      const open = el('sidebar').classList.contains('open');
      closeSidebar();
      document.querySelectorAll('.export-menu[open]').forEach(menu => { menu.open = false; });
      if (open) el('menuToggle').focus();
    }
    if (event.key.toLowerCase() === 'n' && !event.ctrlKey && !event.metaKey && !event.altKey &&
      !event.target.closest('input,textarea,select,[contenteditable]')) { event.preventDefault(); newWriting(); }
    if (event.key === 'Tab' && el('sidebar').classList.contains('open')) {
      const links = Array.from(el('sidebar').querySelectorAll('a'));
      if (event.shiftKey && document.activeElement === links[0]) { event.preventDefault(); links.at(-1).focus(); }
      else if (!event.shiftKey && document.activeElement === links.at(-1)) { event.preventDefault(); links[0].focus(); }
    }
  });
  document.addEventListener('click', (event) => {
    const trash = event.target.closest('[data-trash-draft]');
    if (trash) {
      void (async () => {
        if (!window.confirm('将这篇文稿移到回收站？可在回收站恢复。')) return;
        await flushServer();
        await API.request(`/manuscripts/${encodeURIComponent(trash.dataset.trashDraft)}`, 'DELETE', {});
        drafts = drafts.filter(item => item.id !== trash.dataset.trashDraft);
        if (Object.values(activeIds).includes(trash.dataset.trashDraft)) {
          activeIds = { single: null, multi: null };
          for (const id of ['topic', 'facts', 'structure', 'writeTopic', 'writeCitations']) el(id).value = '';
          document.querySelectorAll('#chapterInputs textarea').forEach(node => { node.value = ''; });
          formCache = { ...formCache, chapters: {}, sources: [] };
          document.dispatchEvent(new CustomEvent('workspace:new'));
          formCache = snapshot(); store(FORM_KEY, formCache);
        }
        store(DRAFT_KEY, drafts); renderDrafts(); toast('已移到回收站');
      })().catch(error => toast(error.message));
      return;
    }
    const history = event.target.closest('[data-history]');
    if (history) { document.dispatchEvent(new CustomEvent('workspace:history', { detail: { id: history.dataset.history } })); return; }
    const draftButton = event.target.closest('[data-draft-id]');
    if (draftButton) {
      if (writingBusy()) { toast('请等待当前文稿生成完成。'); return; }
      void openDraft(draftButton.dataset.draftId);
    }
    const fresh = event.target.closest('[data-new-writing]');
    if (fresh) { event.preventDefault(); newWriting(); return; }
    const exporting = event.target.closest('[data-export-single]');
    if (exporting) { exportSingle(exporting.dataset.exportSingle); el('singleExport').open = false; }
    for (const menu of document.querySelectorAll('.export-menu[open]')) if (!menu.contains(event.target)) menu.open = false;
    const routeLink = event.target.closest('a[href^="#"]');
    const route = routeLink?.getAttribute('href').slice(1);
    if (route in ROUTES && !event.ctrlKey && !event.metaKey && !event.shiftKey && !event.altKey) {
      event.preventDefault();
      navigate(route);
    }
  });
  bindTabs('[data-write-mode]', 'writeMode', mode => { flushDraft(); setWriteMode(mode); });
  bindTabs('[data-review-mode]', 'reviewMode', setReviewMode);
  bindTabs('[data-result-tab]', 'resultTab', setResultTab);
  document.querySelector('[data-view="write"]').addEventListener('input', () => {
    if (restoring) return;
    updateWordCount();
    clearTimeout(saveTimer);
    el('saveIndicator').textContent = '正在暂存…';
    saveTimer = setTimeout(saveForm, 400);
  });
  el('doctype').addEventListener('change', () => { clearTimeout(saveTimer); saveTimer = setTimeout(saveForm, 400); });
  el('draftSearch').addEventListener('input', renderDrafts);
  el('quickStartForm').addEventListener('submit', event => {
    event.preventDefault();
    if (writingBusy()) { toast('请等待当前文稿生成完成。'); return; }
    const topic = el('quickTopic').value.trim();
    if (topic) { newWriting(); el('topic').value = topic; flushDraft(); }
    setWriteMode('single');
    navigate('write');
    (topic ? el('facts') : el('topic')).focus();
  });
  el('loadExample').addEventListener('click', () => {
    if (el('topic').value.trim() || el('facts').value.trim()) {
      if (!window.confirm('示例将替换当前主题和事实材料。继续吗？')) return;
      flushDraft();
    }
    el('topic').value = el('doctype').value === 'policy_report' ? '政务服务数字化改进' : '人工智能如何影响博物馆数字传播效果';
    el('facts').value = el('doctype').value === 'policy_report' ?
      '某省政务服务平台汇总了3264条办件记录。已统一材料清单，并上线办理进度查询。' :
      '模型A的F1值为0.872，比基线模型提高4.6个百分点。\n技术体验对持续参与意愿的影响显著为正。';
    flushDraft();
    toast('已放入示例材料，可以开始生成。');
  });
  el('reviewToRewrite').addEventListener('click', () => {
    for (const suffix of ['Text', 'Section', 'Domain', 'Negative']) el('rewrite' + suffix).value = el('review' + suffix).value;
    setReviewMode('rewrite');
    el('rewriteText').focus();
  });
  el('sendToReview').addEventListener('click', () => {
    el('reviewText').value = el('edited').value;
    el('reviewSection').value = el('section').value;
    el('reviewDomain').value = el('domain').value;
    el('reviewNegative').value = el('negative').value;
    el('reviewResult').classList.add('hidden');
    el('reviewEmpty').hidden = false;
    setReviewMode('review');
    navigate('review');
  });
  el('copyRewrite').addEventListener('click', () => copyText(el('rewriteAfter').textContent));
  el('clearLocalDrafts').addEventListener('click', () => {
    if (writingBusy()) { toast('请等待当前文稿生成完成。'); return; }
    if (!window.confirm('清除浏览器缓存？数据库中的文稿仍保留，页面将重新读取。')) return;
    clearTimeout(saveTimer);
    drafts = []; activeIds = { single: null, multi: null }; formCache = {};
    for (const id of ['topic', 'facts', 'structure', 'writeTopic', 'writeCitations']) el(id).value = '';
    document.querySelectorAll('#chapterInputs textarea').forEach(node => { node.value = ''; });
    document.dispatchEvent(new CustomEvent('workspace:new'));
    store(DRAFT_KEY, []); store(FORM_KEY, {});
    renderDrafts(); void hydrateDrafts(); toast('浏览器缓存已清理，正在重新读取数据库文稿');
  });
  renderDrafts();
  void hydrateDrafts();
  void loadServiceStatus();
}

document.addEventListener('workspace:refresh', () => { void hydrateDrafts(); });
document.addEventListener('workspace:open', event => { void openDraft(event.detail.id); });

document.addEventListener('workspace:reload', async event => {
  restoring = true;
  try { await hydrateDrafts(); await openDraft(event.detail.id); }
  finally { restoring = false; }
});
