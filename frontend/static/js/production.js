/** Durable workspace controls, deliberately separate from generation/rendering. */
import { API, cancelCurrentJob, currentJob, runDurableTask } from './api.js';
import { el, escapeHtml as esc } from './render.js';
import { flushServer, sourceBindings, toast, updateMultiResult, importCompletedTask, saveConflictCopy } from './workspace.js';

let multi = null;
let multiPayload = null;
let undo = [];
let composeQueue = Promise.resolve();
let editTimer;
let composeEpoch = 0;
let hooks = {};
let taskState;
let prefs = [];
let lastPrivacySignature = '';
let libraryRequest = 0;
let preferenceRequest = 0;
const genreLabels = { '': '通用', academic_paper: '学术论文', policy_report: '政策报告' };
const stamp = text => new Date(text).toLocaleString('zh-CN');
const emit = (name, detail = {}) => document.dispatchEvent(new CustomEvent(name, { detail }));

function dialog(title, html) {
  el('workspaceDialogTitle').textContent = title;
  el('workspaceDialogBody').innerHTML = html;
  if (!el('workspaceDialog').open) el('workspaceDialog').showModal();
}

async function guarded(action, button) {
  if (button?.disabled) return;
  if (button) button.disabled = true;
  try { await action(); }
  catch (error) { toast(error.message); }
  finally { if (button) button.disabled = false; }
}

export async function privacyPreflight(payload) {
  const signature = JSON.stringify(payload);
  if (signature === lastPrivacySignature) return true;
  const [status, settings] = await Promise.all([API.llmStatus(), API.request('/privacy/settings')]);
  if (!status.enabled) return true;
  const findings = [];
  for (let offset = 0; offset < signature.length; offset += 199900) {
    const inspected = await API.request('/privacy/inspect', 'POST', { text: signature.slice(offset, offset + 200000) });
    findings.push(...inspected.items);
  }
  if (findings.length && !settings.redact_pii) {
    const kinds = [...new Set(findings.map(item => item.kind))].join('、');
    if (!window.confirm(`检测到${kinds}。目前未开启自动脱敏，继续会将这些内容发送到模型。\n可取消后到写作偏好开启脱敏。`)) return false;
  }
  lastPrivacySignature = signature;
  return true;
}

export function installMultiEditor(data, payload) {
  if (typeof window === 'undefined') return;
  composeEpoch++;
  clearTimeout(editTimer);
  multi = structuredClone(data);
  multiPayload = payload;
  multi.editedSections ||= (data.ast?.sections || []).map(section => ({
    id: section.section, title: section.title || '', text: (section.nodes || []).filter(node => node.type === 'paragraph').map(node => node.text).join('\n\n'),
  }));
  undo = [];
  el('writeSections').hidden = true;
  el('multiEditor').hidden = false;
  drawMulti();
  hooks.onAst?.(multi.ast);
}

export function clearMultiEditor() {
  composeEpoch++; clearTimeout(editTimer); multi = null; undo = [];
  if (typeof window === 'undefined') return;
  el('multiEditor').hidden = true; el('multiEditor').innerHTML = ''; el('writeSections').hidden = false;
}

function sectionLabel(id) {
  return multi?.ast?.sections.find(section => section.section === id)?.label ||
    document.querySelector(`#chapterInputs textarea[data-section="${id}"]`)?.previousElementSibling?.textContent || id;
}

function drawMulti() {
  el('multiEditor').innerHTML = `<div class="multi-edit-heading"><p class="hint">直接修改正文。导出、检查和版本保存使用当前内容。</p><button class="text-button" data-multi-action="undo" ${undo.length ? '' : 'disabled'}>撤销上次操作</button></div>` +
    multi.editedSections.map((section, index) => `<section class="editable-chapter" data-chapter="${esc(section.id)}"><div class="panel-heading"><h3>${esc(sectionLabel(section.id))}</h3><details class="export-menu"><summary aria-label="章节操作">···</summary><div><button data-multi-action="up" data-section="${esc(section.id)}" ${index === 0 ? 'disabled' : ''}>向前移动</button><button data-multi-action="down" data-section="${esc(section.id)}" ${index === multi.editedSections.length - 1 ? 'disabled' : ''}>向后移动</button><button data-multi-action="regenerate" data-section="${esc(section.id)}">仅重新生成此章</button><button data-multi-action="review" data-section="${esc(section.id)}">检查此章</button><button data-multi-action="evidence" data-section="${esc(section.id)}">核对来源</button></div></details></div><label>章节标题<input data-edit-title="${esc(section.id)}" aria-label="${esc(sectionLabel(section.id))}标题" maxlength="200" value="${esc(section.title || '')}"></label><textarea data-edit-section="${esc(section.id)}" aria-label="${esc(sectionLabel(section.id))}正文" maxlength="50000">${esc(section.text)}</textarea></section>`).join('');
}

function pushUndo() { undo.push(structuredClone(multi.editedSections)); if (undo.length > 30) undo.shift(); }

function queueCompose() {
  if (!multi) return;
  const data = multi;
  const epoch = composeEpoch;
  const sections = structuredClone(data.editedSections);
  // Retain edited text even if composition fails or the tab closes immediately.
  updateMultiResult(data);
  composeQueue = composeQueue.catch(() => {}).then(async () => {
    const result = await API.request('/manuscripts/compose', 'POST', {
      document_type: data.document_type, sections, previous_ast: data.ast,
    });
    if (epoch !== composeEpoch) return;
    data.ast = result.ast; data.problems = result.problems;
    hooks.onAst?.(result.ast);
    el('writeProblems').textContent = result.problems.length ? result.problems.map(item => item.message || JSON.stringify(item)).join('\n') : '当前编辑稿的结构与引用检查通过。';
    el('writeStats').textContent = `${sections.length} 章 · 当前编辑稿`;
    updateMultiResult(data);
  });
  void composeQueue.catch(error => toast('结构更新失败，正文仍保留，请重试导出。' + error.message));
}

export async function flushMultiEdits() {
  if (!multi) return;
  clearTimeout(editTimer); queueCompose(); await composeQueue; await flushServer();
}

async function multiAction(action, id) {
  if (!multi) return;
  const index = multi.editedSections.findIndex(section => section.id === id);
  if (action === 'undo') {
    if (undo.length) multi.editedSections = undo.pop();
  } else if (action === 'up' || action === 'down') {
    pushUndo(); const next = index + (action === 'up' ? -1 : 1);
    if (next < 0 || next >= multi.editedSections.length) return;
    [multi.editedSections[index], multi.editedSections[next]] = [multi.editedSections[next], multi.editedSections[index]];
  } else if (action === 'regenerate') {
    if (currentJob()) throw new Error('当前任务还在执行，请稍候。');
    if (!window.confirm('重新生成此章？当前正文可用撤销恢复。')) return;
    const payload = { ...multiPayload, sections: { [id]: multiPayload.sections[id] } };
    if (!(await privacyPreflight(payload))) return;
    const current = multi;
    const result = await runDurableTask('multi', payload);
    if (multi !== current) throw new Error('文稿已切换，结果保留在最近任务中。');
    pushUndo(); multi.editedSections[index].text = result.written[id].final_text;
  } else if (action === 'review') {
    const data = await API.review({ text: multi.editedSections[index].text, section: id,
      domain: multiPayload.domain, document_type: multi.document_type, negative_constraints: multiPayload.negative_constraints || [], writing_skill: multiPayload.writing_skill });
    dialog('当前章节检查', `<pre class="source-passage">${esc(JSON.stringify(data, null, 2))}</pre>`); return;
  } else if (action === 'evidence') { await inspectEvidence(multi.editedSections[index].text, true); return; }
  drawMulti(); queueCompose();
}

async function versions(id) {
  await flushServer();
  const [data, record] = await Promise.all([API.request(`/manuscripts/${id}/versions`), API.request(`/manuscripts/${id}`)]);
  dialog('历史版本 · ' + record.title, `<p class="hint">恢复会生成一个新版本，原有版本仍保留。</p>` + data.items.map(version =>
    `<div class="management-row"><div><strong>版本 ${version.revision}</strong><small>${esc(stamp(version.created_at))} · ${esc(version.reason)}</small></div><button class="text-button" data-preview-version="${version.revision}" data-id="${esc(id)}">预览</button><button class="text-button" data-restore-version="${version.revision}" data-id="${esc(id)}" data-expected="${record.revision}">恢复</button></div>`).join(''));
}

async function recycle() {
  const data = await API.request('/manuscripts?deleted=true');
  dialog('文稿回收站', data.items.length ? data.items.map(item => `<div class="management-row"><div><strong>${esc(item.title)}</strong><small>${esc(stamp(item.deleted_at))}</small></div><button class="text-button" data-recover-draft="${esc(item.id)}">恢复文稿</button></div>`).join('') : '<p class="hint">回收站是空的。</p>');
}

async function library() {
  const request = ++libraryRequest;
  const data = await API.request('/library?q=' + encodeURIComponent(el('sourceSearch').value));
  if (request !== libraryRequest) return;
  el('sourceLibrary').innerHTML = data.items.length ? data.items.map(item => `<button class="source-row" data-source="${esc(item.id)}"><span class="draft-icon">${esc(item.format.toUpperCase())}</span><span><strong>${esc(item.filename)}</strong><small>${item.character_count} 字${item.page_count ? ' · ' + item.page_count + ' 页' : ''} · ${item.has_original ? '保留原文件' : '仅解析文字'}</small></span><span aria-hidden="true">↗</span></button>`).join('') : '<div class="empty-drafts"><h3>把下一份材料留在这里</h3><p>上传时勾选保存到资料库，便能反复使用和查找出处。</p></div>';
}

async function source(id, paragraph) {
  const item = await API.request(`/library/${id}`);
  dialog(item.filename, `<div class="maintenance-actions"><button class="ghost" data-use-source="${esc(id)}">带入写作材料</button>${item.has_original ? `<button class="text-button" data-original="${esc(id)}">下载原文件</button><button class="text-button" data-reparse="${esc(id)}">重新解析</button>` : ''}<button class="text-button danger-button" data-delete-source="${esc(id)}">移除资料</button></div><p class="hint">${esc(item.warnings.join(' '))}</p>` + (item.passages || []).map(passage => `<article class="source-passage ${passage.paragraph === paragraph ? 'highlight' : ''}" id="passage-${passage.paragraph}"><small>${passage.page ? '第 ' + passage.page + ' 页 · ' : ''}段落 ${passage.paragraph}</small><p>${esc(passage.text)}</p></article>`).join(''));
  if (paragraph) el('workspaceDialogBody').querySelector('#passage-' + paragraph)?.scrollIntoView({ block: 'center' });
}

async function inspectEvidence(text, modal = false) {
  const ids = [...new Set(sourceBindings().map(item => item.id))];
  const result = await API.request('/evidence', 'POST', { text: text.slice(0, 200000), source_ids: ids });
  const html = `<p class="hint">${esc(result.notice)}</p>` + (result.items.length ? result.items.map(item => `<button class="evidence-row" data-source="${esc(item.source_id)}" data-paragraph="${item.paragraph}"><strong>${esc(item.filename)}</strong><small>${item.page ? '第 ' + item.page + ' 页 · ' : ''}段落 ${item.paragraph}</small><p>${esc(item.excerpt)}</p></button>`).join('') : '<p class="hint">未找到逐字匹配。可打开关联文档人工核对，改写后的句子不会被自动认定为有据可依。</p>') + ids.map(id => `<button class="text-button" data-source="${esc(id)}">打开关联文档 ↗</button>`).join('') + (result.missing_sources.length ? '<p class="hint">有来源已移除，请重新上传核对。</p>' : '');
  if (modal) dialog('材料来源核对', html); else el('sourceEvidence').innerHTML = html;
}

async function preferences() {
  const request = ++preferenceRequest;
  const genre = el('preferenceGenre').value;
  const [data, corrections] = await Promise.all([API.request('/preferences?genre=' + genre), API.recentCorrections(5)]);
  if (request !== preferenceRequest) return;
  prefs = data.items;
  el('managedPreferences').innerHTML = data.items.length ? data.items.map(item => `<div class="management-row"><div><strong>${esc(item.value)}</strong><small>${genreLabels[item.genre]} · ${item.kind === 'avoid' ? '避免表达' : '写作要求'} · ${item.enabled ? '已启用' : '已停用'}</small></div><details class="export-menu"><summary aria-label="偏好操作">···</summary><div><button data-pref-edit="${esc(item.id)}">修改</button><button data-pref-toggle="${esc(item.id)}">${item.enabled ? '停用' : '启用'}</button><button data-pref-delete="${esc(item.id)}">删除</button></div></details></div>`).join('') : '<p class="hint">这个文体还没有手动偏好。</p>';
  el('managedCorrections').innerHTML = corrections.items.map(item => `<div class="management-row"><div><strong>${esc((item.edited || '').slice(0, 90))}</strong><small>修改记录 ${item.id}</small></div><button class="text-button" data-correction-id="${item.id}" data-excluded="${!data.excluded_corrections.includes(item.id)}">${data.excluded_corrections.includes(item.id) ? '重新用于学习' : '停止用于学习'}</button></div>`).join('') || '<p class="hint">暂无修改记录。</p>';
}

async function usage() {
  const [data, settings] = await Promise.all([API.request('/system/usage'), API.request('/privacy/settings')]);
  el('redactPii').checked = settings.redact_pii;
  el('usageLedger').innerHTML = data.items.length ? '<p>用量会保存在数据库中，重启后继续累计。</p>' + data.items.slice(0, 7).map(item => `<div class="management-row"><span>${esc(item.day)} · ${esc(item.model)}</span><strong>${item.tokens.toLocaleString()} tokens · ${item.calls} 次</strong></div>`).join('') : '尚无模型用量记录。';
}

async function jobs() {
  const data = await API.request('/tasks');
  const labels = { completed: '已完成', running: '执行中', queued: '等待中', failed: '失败', cancelled: '已停止', interrupted: '服务中断', cancel_requested: '正在停止' };
  el('recentJobs').innerHTML = data.items.length ? data.items.map(item => `<div class="management-row"><div><strong>${item.kind === 'multi' ? '多章节写作' : '单章节写作'} · ${labels[item.status] || item.status}</strong><small>${esc(item.stage)} · ${esc(stamp(item.started_at))}</small></div>${item.status === 'completed' ? `<button class="text-button" data-open-job="${esc(item.id)}">打开成稿</button>` : ['failed', 'cancelled', 'interrupted'].includes(item.status) ? `<button class="text-button" data-resume-job="${esc(item.id)}">继续任务</button>` : `<button class="text-button" data-stop-job="${esc(item.id)}">停止</button>`}</div>`).join('') : '<p class="hint">尚无写作任务。</p>';
}

async function download(path, filename) {
  const blob = await API.download(path); const url = URL.createObjectURL(blob);
  const a = document.createElement('a'); a.href = url; a.download = filename; a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

async function clickAction(event) {
  const b = event.target.closest('button');
  if (!b) return;
  const d = b.dataset;
  if (d.multiAction) return guarded(() => multiAction(d.multiAction, d.section), b);
  if (d.previewVersion) return guarded(async () => {
    const record = await API.request(`/manuscripts/${d.id}/versions/${d.previewVersion}`);
    const text = record.kind === 'single' ? (record.edited ?? record.data?.final_text ?? record.form?.fields?.facts ?? '') :
      (record.data?.editedSections || record.data?.ast?.sections?.map(section => ({ text: section.nodes.filter(node => node.type === 'paragraph').map(node => node.text).join('\n\n') })) || []).map(section => section.text).join('\n\n');
    dialog('版本 ' + d.previewVersion + ' · ' + record.title, `<button class="text-button" data-history="${esc(d.id)}">返回版本列表</button><pre class="source-passage">${esc(text || '这一版仅包含写作材料，尚无成稿。')}</pre>`);
  }, b);
  if (d.restoreVersion) return guarded(async () => {
    if (!window.confirm('恢复这个历史版本？当前版本也会保留。')) return;
    await API.request(`/manuscripts/${d.id}/versions/restore`, 'POST', { revision: Number(d.restoreVersion), expected_revision: Number(d.expected) });
    el('workspaceDialog').close(); emit('workspace:reload', { id: d.id }); toast('历史版本已恢复');
  }, b);
  if (d.recoverDraft) return guarded(async () => { await API.request(`/manuscripts/${d.recoverDraft}/restore`, 'POST', {}); emit('workspace:refresh'); await recycle(); }, b);
  if (d.source) return guarded(() => source(d.source, Number(d.paragraph)), b);
  if (d.useSource) return guarded(async () => {
    const item = await API.request(`/library/${d.useSource}`); el('workspaceDialog').close(); emit('document:source', item);
  }, b);
  if (d.original) return guarded(async () => {
    const item = await API.request(`/library/${d.original}`);
    await download(`/library/${d.original}/original`, item.filename);
  }, b);
  if (d.reparse) return guarded(async () => { await API.request(`/library/${d.reparse}/reparse`, 'POST', {}); await source(d.reparse); }, b);
  if (d.deleteSource) return guarded(async () => {
    if (!window.confirm('从资料库移除？已填入文稿的材料会保留。')) return;
    await API.request(`/library/${d.deleteSource}`, 'DELETE'); el('workspaceDialog').close(); await library();
  }, b);
  if (d.prefToggle || d.prefEdit || d.prefDelete) return guarded(async () => {
    const id = d.prefToggle || d.prefEdit || d.prefDelete;
    const item = prefs.find(item => item.id === id);
    if (d.prefDelete) { await API.request('/preferences/' + id, 'DELETE'); }
    else {
      const value = d.prefEdit ? window.prompt('修改偏好', item.value) : item.value;
      if (!value?.trim()) return;
      await API.request('/preferences/' + id, 'PUT', { ...item, value: value.trim(), enabled: d.prefToggle ? !item.enabled : item.enabled });
    }
    await preferences(); hooks.refreshProfile?.();
  }, b);
  if (d.correctionId) return guarded(async () => {
    await API.request(`/corrections/${d.correctionId}/settings`, 'PUT', { excluded: d.excluded === 'true', genre: el('preferenceGenre').value });
    await preferences(); hooks.refreshProfile?.();
  }, b);
  if (d.openJob) return guarded(async () => { const task = await API.request('/tasks/' + d.openJob); await importCompletedTask(task); }, b);
  if (d.resumeJob) return guarded(async () => {
    const task = await API.request('/tasks/' + d.resumeJob);
    if (!(await privacyPreflight(task.payload))) return;
    await runDurableTask(task.kind, task.payload, {}, task.id);
    await importCompletedTask(await API.request('/tasks/' + task.id)); await jobs();
  }, b);
  if (d.stopJob) return guarded(async () => { await API.request(`/tasks/${d.stopJob}/cancel`, 'POST', {}); await jobs(); }, b);
}

export function initProduction(options) {
  if (typeof window === 'undefined') return;
  hooks = options;
  document.addEventListener('click', clickAction);
  el('closeWorkspaceDialog').addEventListener('click', () => el('workspaceDialog').close());
  el('openRecycle').addEventListener('click', () => guarded(recycle));
  document.addEventListener('workspace:history', e => guarded(() => versions(e.detail.id)));
  document.addEventListener('workspace:conflict', e => {
    const payload = e.detail;
    dialog('另一页面已经保存了新版本', '<p class="hint">当前输入仍在浏览器中。保存为独立副本后，可以对照两份文稿。</p><button class="ghost" id="saveConflictCopy">保留当前输入为副本</button>');
    el('saveConflictCopy').addEventListener('click', () => guarded(async () => {
      await saveConflictCopy(payload); el('workspaceDialog').close(); toast('已保存冲突副本，两份内容均保留');
    }));
  });
  el('sourceSearch').addEventListener('input', () => guarded(library));
  el('inspectEvidence').addEventListener('click', () => guarded(() => inspectEvidence(el('edited').value)));
  el('preferenceGenre').addEventListener('change', () => guarded(preferences));
  el('preferenceForm').addEventListener('submit', event => {
    event.preventDefault(); void guarded(async () => {
      await API.request('/preferences', 'POST', { genre: el('preferenceGenre').value, kind: el('preferenceKind').value, value: el('preferenceValue').value.trim() });
      el('preferenceValue').value = ''; await preferences(); hooks.refreshProfile?.();
    });
  });
  el('redactPii').addEventListener('change', () => guarded(async () => {
    await API.request('/privacy/settings', 'PUT', { redact_pii: el('redactPii').checked }); lastPrivacySignature = ''; toast('隐私设置已保存');
  }));
  el('downloadBackup').addEventListener('click', () => guarded(async () => {
    await flushMultiEdits(); await flushServer(); await download('/system/backup', 'logicwriter-backup.sqlite3');
  }));
  el('restoreBackup').addEventListener('change', event => guarded(async () => {
    const file = event.target.files[0]; if (!file) return;
    if (!window.confirm('用备份中的数据恢复整个工作空间？当前数据库会先保存为恢复前副本。')) return;
    await API.restoreBackup(file);
    // Old browser cache must never overwrite a deliberately restored database.
    localStorage.removeItem('lw_workspace_drafts_v1'); localStorage.removeItem('lw_workspace_form_v1');
    window.location.reload();
  }));
  el('runDiagnostics').addEventListener('click', () => guarded(async () => {
    const data = await API.request('/system/diagnostics');
    el('diagnosticsResult').textContent = `版本 ${data.version}\n数据库 ${data.database_integrity === 'ok' ? '正常' : data.database_integrity}\n文稿 ${data.manuscripts} 篇 · 资料 ${data.library_documents} 份\n模型 ${data.llm.model || '尚未配置'}\n${data.active_tasks ? '仍有任务执行中' : '当前无执行中的任务'}`;
  }));
  el('multiEditor').addEventListener('input', event => {
    const titleEdit = event.target.dataset.editTitle;
    const id = titleEdit || event.target.dataset.editSection; if (!multi || !id) return;
    pushUndo(); multi.editedSections.find(section => section.id === id)[titleEdit ? 'title' : 'text'] = event.target.value;
    const report = el('writeSourceCheck');
    if (report) report.textContent = '内容已修改，请重新检查当前稿件。';
    updateMultiResult(multi); clearTimeout(editTimer); editTimer = setTimeout(queueCompose, 400);
    el('multiEditor').querySelector('[data-multi-action="undo"]').disabled = false;
  });
  document.addEventListener('task:progress', event => {
    taskState = event.detail; el('jobProgress').hidden = false; el('jobStage').textContent = taskState.stage;
    el('cancelJob').disabled = taskState.status === 'cancel_requested';
  });
  document.addEventListener('task:finished', () => { taskState = null; el('jobProgress').hidden = true; void guarded(jobs); void guarded(usage); });
  el('cancelJob').addEventListener('click', () => guarded(cancelCurrentJob));
  setInterval(() => {
    if (taskState) el('jobElapsed').textContent = '已用 ' + Math.round((Date.now() - taskState.started) / 1000) + ' 秒 · 关闭页面后任务仍会保存';
  }, 1000);
  window.addEventListener('hashchange', () => {
    if (location.hash === '#library') void guarded(library);
    if (location.hash === '#preferences') { void guarded(preferences); void guarded(usage); }
    void guarded(jobs);
  });
  el('recentJobsPanel').addEventListener('toggle', () => { if (el('recentJobsPanel').open) void guarded(jobs); });
  void guarded(library); void guarded(preferences); void guarded(usage); void guarded(jobs);
}
