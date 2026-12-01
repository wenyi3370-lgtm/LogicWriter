/**
 * kb.js — 第一部分改造：知识库与提示词两个视图的交互。
 *
 * - 知识库：按细分类隔离的库与条目（模板/词语/资料/规则/学习记录），
 *   待确认流程、回收站（恢复/二次确认永久删除）、共享快照与副本复制；
 * - 提示词：文体/细分类/通用表达三层版本（个人副本、恢复默认、采用官方
 *   新版、差异预览、备份恢复）。
 * 所有数据都走 /api/v1/catalog /kb /prompts（SQLite 持久化），不用 localStorage。
 */

import { API } from './api.js';
import { toast } from './workspace.js';

const state = {
  catalog: null,
  currentLibraryId: '',
  itemTypeFilter: '',
  trashVisible: false,
  promptScopes: [],
  currentScope: null,
  currentDetail: null,
};

function el(id) {
  return document.getElementById(id);
}

function escapeHtml(value) {
  return String(value ?? '').replace(/[&<>"']/g, ch => (
    { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[ch]
  ));
}

/* ---------- 目录与选择器（写作页共用） ---------- */

function categoryOptions(catalog, selectedGenre = '') {
  const options = [];
  for (const genre of catalog.genres) {
    if (selectedGenre && genre.id !== selectedGenre) continue;
    const group = document.createElement('optgroup');
    group.label = genre.name;
    for (const category of genre.categories) {
      const option = document.createElement('option');
      option.value = category.id;
      option.textContent = category.official ? category.name : `${category.name}（自建）`;
      group.appendChild(option);
    }
    options.push(group);
  }
  return options;
}

function fillCategorySelects(catalog) {
  const documentType = el('doctype')?.value || 'academic';
  const selectedGenre = ({academic_paper:'academic', policy_report:'academic'})[documentType] || documentType;
  for (const selectId of ['category', 'writeCategory', 'kbCategoryFilter']) {
    const select = el(selectId);
    if (!select) continue;
    const previous = select.value;
    select.innerHTML = '';
    for (const group of categoryOptions(catalog, selectId === 'kbCategoryFilter' ? '' : selectedGenre)) select.appendChild(group);
    select.value = previous;
    if (select.selectedIndex < 0) select.selectedIndex = 0;
  }
}

export async function refreshCategorySelects() {
  state.catalog = await API.catalog();
  fillCategorySelects(state.catalog);
  document.dispatchEvent(new CustomEvent('catalog:updated', { detail: state.catalog }));
  const extras = el('kbLibraryExtra');
  if (extras) {
    const selected = new Set(Array.from(extras.selectedOptions || []).map(o => o.value));
    const libraries = await API.kbLibraries();
    extras.innerHTML = libraries.map(lib => `<option value="${escapeHtml(lib.id)}"${selected.has(lib.id) ? ' selected' : ''}>${escapeHtml(lib.name)}</option>`).join('');
  }
}

/* ---------- 知识库视图 ---------- */

async function renderLibraries() {
  const categoryId = el('kbCategoryFilter')?.value || '';
  const libraries = await API.kbLibraries(categoryId);
  el('kbLibraryCount').textContent = String(libraries.length);
  const list = el('kbLibraryList');
  if (!libraries.length) {
    list.innerHTML = '<p class="hint">当前类别还没有知识库。新建一个，添加原句式模板与词语。</p>';
  } else {
    list.innerHTML = libraries.map(lib => `
      <div class="kb-library-row" data-library="${escapeHtml(lib.id)}">
        <button class="guide-row kb-library-open" data-open-library="${escapeHtml(lib.id)}">
          <span class="guide-number">v${lib.version}</span>
          <div><h3>${escapeHtml(lib.name)}</h3><p>${escapeHtml(lib.description || '无说明')}</p></div>
        </button>
        <div class="maintenance-actions">
          <button class="text-button" data-snapshot-library="${escapeHtml(lib.id)}">提交快照</button>
          <button class="text-button" data-trash-library="${escapeHtml(lib.id)}">删除</button>
        </div>
      </div>`).join('');
  }
  await renderTrash();
}

async function renderTrash() {
  const trash = await API.kbTrash();
  const box = el('kbTrashList');
  box.hidden = !state.trashVisible;
  if (!state.trashVisible) return;
  const rows = [];
  for (const lib of trash.libraries) {
    rows.push(`<div class="kb-library-row"><div><b>${escapeHtml(lib.name)}</b> <span class="chip">知识库</span></div>
      <div class="maintenance-actions"><button class="text-button" data-restore-library="${escapeHtml(lib.id)}">恢复</button>
      <button class="text-button" data-purge-library="${escapeHtml(lib.id)}" data-confirm-name="${escapeHtml(lib.name)}">永久删除</button></div></div>`);
  }
  for (const item of trash.items) {
    const handle = item.content?.text || item.content?.term || item.content?.title || item.content?.note || '（空条目）';
    rows.push(`<div class="kb-library-row"><div><b>${escapeHtml(String(handle).slice(0, 40))}</b> <span class="chip">${escapeHtml(item.content?.type || '')}</span></div>
      <div class="maintenance-actions"><button class="text-button" data-restore-item="${escapeHtml(item.id)}">恢复</button>
      <button class="text-button" data-purge-item="${escapeHtml(item.id)}" data-confirm-name="${escapeHtml(String(handle).slice(0, 60))}">永久删除</button></div></div>`);
  }
  box.innerHTML = rows.length ? rows.join('') : '<p class="hint">回收站是空的。</p>';
}

const TEMPLATE_KIND_LABELS = {
  body: '正文句式', title: '论文标题', viral_title: '爆款标题', institution_title: '机构稿标题',
  abstract: '摘要句式', transition: '过渡段句式', table_caption: '表题', figure_caption: '图题',
};

async function renderItems() {
  const libraryId = state.currentLibraryId;
  if (!libraryId) {
    el('kbItemsList').innerHTML = '';
    el('kbItemsEmpty').hidden = false;
    return;
  }
  el('kbItemsEmpty').hidden = true;
  const items = await API.kbItems(libraryId, state.itemTypeFilter, '');
  const list = el('kbItemsList');
  if (!items.length) {
    list.innerHTML = '<p class="hint">该库暂无条目。使用下方「添加条目」，或从资料中自动提取（提取结果同样待确认）。</p>';
    return;
  }
  list.innerHTML = items.map(item => {
    const content = item.content || {};
    let handle = '';
    let detail = '';
    if (content.type === 'template') {
      handle = content.text || '';
      detail = `用途：${TEMPLATE_KIND_LABELS[content.kind] || content.kind}｜来源：${content.source_title || '未登记'} ${content.source_location || ''}`;
    } else if (content.type === 'word') {
      handle = content.term || '';
      detail = `类型：${content.kind}｜来源：${content.source_title || '未登记'} ${content.source_location || ''}`;
    } else if (content.type === 'material') {
      handle = content.title || String(content.text || '').slice(0, 40);
      detail = `资料：${String(content.text || '').length} 字｜来源：${content.source_note || '未登记'}`;
    } else if (content.type === 'rule') {
      handle = String(content.text || '').slice(0, 60);
      detail = `规则｜来源：${content.source_note || '未登记'}`;
    } else {
      handle = String(content.note || '').slice(0, 60);
      detail = `学习记录｜来源：${content.source_note || '未登记'}`;
    }
    const statusChip = item.status === 'confirmed' ? '<span class="chip">已确认</span>'
      : item.status === 'rejected' ? '<span class="chip">已驳回</span>' : '<span class="chip">待确认</span>';
    const actions = item.status === 'pending'
      ? `<button class="text-button" data-confirm-item="${escapeHtml(item.id)}">确认入库</button>
         <button class="text-button" data-reject-item="${escapeHtml(item.id)}">驳回</button>`
      : '';
    return `<div class="kb-library-row"><div><b>${escapeHtml(handle)}</b> ${statusChip}<p class="hint">${escapeHtml(detail)}</p></div>
      <div class="maintenance-actions">${actions}
      <button class="text-button" data-trash-item="${escapeHtml(item.id)}">删除</button></div></div>`;
  }).join('');
  el('kbItemsTitle').textContent = '库内条目';
}

async function renderSnapshots() {
  const snapshots = await API.kbSnapshots();
  el('kbSnapshotCount').textContent = String(snapshots.length);
  const list = el('kbSnapshotList');
  list.innerHTML = snapshots.length ? snapshots.map(snap => `
    <div class="kb-library-row"><div><b>${escapeHtml(snap.source_library_name)}</b>
      <span class="chip">v${snap.source_library_version}</span><p class="hint">${escapeHtml(snap.note || '无说明')}｜${snap.item_count} 条</p></div>
      <div class="maintenance-actions"><button class="text-button" data-copy-snapshot="${escapeHtml(snap.id)}">复制为我的库</button></div></div>`).join('')
    : '<p class="hint">还没有共享快照。</p>';
}

async function refreshKbView() {
  if (!state.catalog) await refreshCategorySelects();
  await renderLibraries();
  await renderItems();
  await renderSnapshots();
  await fillExtractSources();
}

async function fillExtractSources() {
  const select = el('kbExtractSource');
  if (!select) return;
  try {
    const sources = await API.librarySources();
    const items = (sources && sources.items) || [];
    const current = select.value;
    select.innerHTML = '<option value="">（粘贴文本）</option>' + items.map(source =>
      '<option value="' + escapeHtml(source.id) + '">' + escapeHtml(source.title || '未命名资料') + '</option>'
    ).join('');
    select.value = current;
  } catch (error) {
    /* 资料库不可用时保留粘贴入口 */
  }
}

/* ---------- 提示词视图 ---------- */

async function refreshPromptView() {
  const overview = await API.promptsOverview();
  state.promptScopes = overview.prompts;
  el('promptScopeCount').textContent = String(overview.prompts.length);
  el('promptScopeList').innerHTML = overview.prompts.map(scope => `
    <button class="guide-row" data-open-prompt="${escapeHtml(scope.scope)}|${escapeHtml(scope.ref_id)}">
      <span class="guide-number">${scope.using_user_copy ? '改' : '官'}</span>
      <div><h3>${escapeHtml(scope.name)}</h3><p>当前 ${escapeHtml(scope.active_version)}｜官方 ${escapeHtml(scope.official_version)}</p></div>
    </button>`).join('');
  el('lockedLayers').innerHTML = overview.locked_layers.map(layer =>
    `<p>· ${escapeHtml(layer.id)} <span class="chip">v${escapeHtml(layer.version)}</span></p>`).join('');
}

async function openPrompt(scope, refId) {
  state.currentScope = { scope, ref_id: refId };
  state.currentDetail = await API.promptDetail(scope, refId);
  const detail = state.currentDetail;
  const scopeMeta = state.promptScopes.find(item => item.scope === scope && item.ref_id === refId);
  el('promptEditorTitle').textContent = scopeMeta ? scopeMeta.name : `${scope}:${refId}`;
  el('promptVersionChip').textContent = `当前 ${detail.active.version}${detail.using_user_copy ? '（个人副本）' : '（官方）'}`;
  el('promptEditorText').value = detail.active.text || '';
  el('promptStatus').textContent = '';
  const history = detail.user_versions || [];
  el('promptVersionHistory').innerHTML = history.length
    ? history.map(v => `<p>· ${escapeHtml(v.version)} <span class="chip">${escapeHtml(v.created_at || '').slice(0, 19)}</span></p>`).join('')
    : '尚无个人副本。';
}

/* ---------- 事件绑定 ---------- */

export function initKb() {
  const kbFilter = el('kbCategoryFilter');
  if (!kbFilter) return;

  document.addEventListener('catalog:updated', () => {});
  el('doctype')?.addEventListener('change', () => refreshCategorySelects().catch(error => toast(error.message)));

  el('btnNewCategory').addEventListener('click', async () => {
    const genreId = prompt('所属文体 id（academic / media / institutional）', 'academic');
    if (!genreId) return;
    const name = prompt('类别名称');
    if (!name) return;
    try {
      await API.createCategory({ genre_id: genreId.trim(), name: name.trim(), description: '' });
      toast('已创建自建类别');
      await refreshCategorySelects();
      await refreshKbView();
    } catch (error) {
      toast(error.message || '创建失败', 'error');
    }
  });

  el('btnNewKbLibrary').addEventListener('click', async () => {
    const categoryId = kbFilter.value;
    if (!categoryId) {
      toast('请先选择细分类', 'error');
      return;
    }
    const name = prompt('知识库名称');
    if (!name) return;
    const genre = (state.catalog?.genres || []).find(g => g.categories.some(c => c.id === categoryId));
    await API.createKbLibrary({ category_id: categoryId, genre_id: genre?.id || 'academic', name: name.trim(), description: '' });
    toast('已新建知识库');
    await renderLibraries();
  });

  kbFilter.addEventListener('change', renderLibraries);
  el('kbItemTypeFilter').addEventListener('change', () => {
    state.itemTypeFilter = el('kbItemTypeFilter').value;
    renderItems();
  });
  el('kbTrashToggle').addEventListener('click', async () => {
    state.trashVisible = !state.trashVisible;
    await renderTrash();
  });

  el('kbLibraryList').addEventListener('click', async event => {
    const target = event.target.closest('button');
    if (!target) return;
    try {
      if (target.dataset.openLibrary) {
        state.currentLibraryId = target.dataset.openLibrary;
        await renderItems();
      } else if (target.dataset.snapshotLibrary) {
        const note = prompt('快照说明（可选）') || '';
        const result = await API.publishSnapshot(target.dataset.snapshotLibrary, note);
        toast(`快照已提交（${result.item_count} 条，原库 v${result.source_library_version} 继续保留）`);
        await renderSnapshots();
      } else if (target.dataset.trashLibrary) {
        await API.deleteKbLibrary(target.dataset.trashLibrary);
        toast('已移入回收站');
        if (state.currentLibraryId === target.dataset.trashLibrary) state.currentLibraryId = '';
        await refreshKbView();
      }
    } catch (error) {
      toast(error.message || '操作失败', 'error');
    }
  });

  el('kbTrashList').addEventListener('click', async event => {
    const target = event.target.closest('button');
    if (!target) return;
    try {
      if (target.dataset.restoreLibrary) {
        await API.restoreKbLibrary(target.dataset.restoreLibrary);
        toast('已恢复');
        await refreshKbView();
      } else if (target.dataset.purgeLibrary) {
        const confirmName = prompt(`永久删除不可恢复。请输入知识库名称确认：${target.dataset.confirmName}`);
        if (confirmName == null) return;
        await API.purgeKbLibrary(target.dataset.purgeLibrary, confirmName);
        toast('已永久删除');
        await refreshKbView();
      } else if (target.dataset.restoreItem) {
        await API.restoreKbItem(target.dataset.restoreItem);
        toast('已恢复');
        await refreshKbView();
      } else if (target.dataset.purgeItem) {
        const confirmName = prompt('永久删除不可恢复。请再次输入条目内容确认：');
        if (confirmName == null) return;
        await API.purgeKbItem(target.dataset.purgeItem, confirmName);
        toast('已永久删除');
        await refreshKbView();
      }
    } catch (error) {
      toast(error.message || '操作失败', 'error');
    }
  });

  el('kbItemsList').addEventListener('click', async event => {
    const target = event.target.closest('button');
    if (!target) return;
    try {
      if (target.dataset.confirmItem) {
        await API.confirmKbItem(target.dataset.confirmItem);
        toast('已确认入库，库版本已更新');
        await renderItems();
        await renderLibraries();
      } else if (target.dataset.rejectItem) {
        await API.rejectKbItem(target.dataset.rejectItem);
        await renderItems();
      } else if (target.dataset.trashItem) {
        await API.deleteKbItem(target.dataset.trashItem);
        toast('已移入回收站');
        await renderItems();
        await renderTrash();
      }
    } catch (error) {
      toast(error.message || '操作失败', 'error');
    }
  });

  el('btnExtractKb').addEventListener('click', async () => {
    if (!state.currentLibraryId) {
      toast('请先选择知识库', 'error');
      return;
    }
    const sourceId = el('kbExtractSource').value;
    const text = el('kbExtractText').value;
    if (!sourceId && !text.trim()) {
      toast('请选择资料或粘贴文本', 'error');
      return;
    }
    el('kbExtractStatus').textContent = '正在提取…';
    try {
      const result = await API.kbExtract({ library_id: state.currentLibraryId, source_id: sourceId, text });
      el('kbExtractStatus').textContent = '已提取 ' + result.added.templates + ' 条句式候选、' + result.added.words + ' 条词语候选（全部待确认）。';
      toast('候选已加入，待确认');
      await renderItems();
      await renderLibraries();
    } catch (error) {
      el('kbExtractStatus').textContent = '';
      toast(error.message || '提取失败', 'error');
    }
  });

  el('kbCategoryFilter').addEventListener('change', async () => {
    state.currentLibraryId = '';
    try { await refreshKbView(); } catch (error) { toast(error.message); }
  });

  el('kbItemType').addEventListener('change', () => {
    const type = el('kbItemType').value;
    el('kbTemplateFields').hidden = type !== 'template';
    el('kbWordFields').hidden = type !== 'word';
    el('kbTextFields').hidden = !['material', 'rule', 'learning'].includes(type);
  });

  el('btnAddKbItem').addEventListener('click', async () => {
    if (!state.currentLibraryId) {
      toast('请先选择知识库', 'error');
      return;
    }
    const type = el('kbItemType').value;
    let content = {};
    if (type === 'template') {
      content = {
        text: el('kbTemplateText').value,
        kind: el('kbTemplateKind').value,
        source_title: el('kbTemplateSource').value,
        source_location: el('kbTemplateLocation').value,
      };
    } else if (type === 'word') {
      content = {
        term: el('kbWordTerm').value,
        kind: el('kbWordKind').value,
        source_title: el('kbWordSource').value,
        source_location: el('kbWordLocation').value,
      };
    } else {
      content = { text: el('kbItemText').value, note: el('kbItemText').value, title: '', source_note: el('kbItemSource').value };
      if (type === 'material') content = { title: '', text: el('kbItemText').value, source_note: el('kbItemSource').value };
      if (type === 'rule') content = { text: el('kbItemText').value, source_note: el('kbItemSource').value };
      if (type === 'learning') content = { note: el('kbItemText').value, source_note: el('kbItemSource').value };
    }
    try {
      await API.addKbItem(state.currentLibraryId, type, content);
      toast('已加入，待确认');
      await renderItems();
    } catch (error) {
      toast(error.message || '添加失败', 'error');
    }
  });

  el('kbSnapshotList').addEventListener('click', async event => {
    const target = event.target.closest('button');
    if (!target || !target.dataset.copySnapshot) return;
    const name = prompt('副本库名称（留空自动命名）') || '';
    try {
      const library = await API.copySnapshot(target.dataset.copySnapshot, name);
      toast(`已复制为「${library.name}」，来源记录已保留`);
      await renderLibraries();
    } catch (error) {
      toast(error.message || '复制失败', 'error');
    }
  });

  /* ---- 提示词视图 ---- */
  el('promptScopeList').addEventListener('click', async event => {
    const target = event.target.closest('button');
    if (!target || !target.dataset.openPrompt) return;
    const [scope, refId] = target.dataset.openPrompt.split('|');
    await openPrompt(scope, refId);
  });

  el('btnSavePrompt').addEventListener('click', async () => {
    if (!state.currentScope) {
      toast('请先选择范围', 'error');
      return;
    }
    try {
      const result = await API.savePrompt(state.currentScope.scope, state.currentScope.ref_id, el('promptEditorText').value);
      toast(result.using_user_copy ? '已保存个人副本（官方更新不会覆盖）' : '已恢复默认（空文本）');
      await refreshPromptView();
      await openPrompt(state.currentScope.scope, state.currentScope.ref_id);
    } catch (error) {
      toast(error.message || '保存失败', 'error');
    }
  });

  el('btnRestorePromptDefault').addEventListener('click', async () => {
    if (!state.currentScope) return;
    const detail = await API.promptDetail(state.currentScope.scope, state.currentScope.ref_id);
    if (!detail.using_user_copy) {
      toast('当前已是官方默认版本');
      return;
    }
    const diff = await API.promptDiff(detail.active.text, detail.official.text, '我的副本', '官方默认');
    if (!confirm(`恢复默认将回到官方版本。差异预览：\n\n${diff.diff.slice(0, 1500)}`)) return;
    await API.restorePromptDefault(state.currentScope.scope, state.currentScope.ref_id);
    toast('已恢复默认，个人历史保留');
    await refreshPromptView();
    await openPrompt(state.currentScope.scope, state.currentScope.ref_id);
  });

  el('btnAdoptPrompt').addEventListener('click', async () => {
    if (!state.currentScope) return;
    const detail = await API.promptDetail(state.currentScope.scope, state.currentScope.ref_id);
    const officials = detail.official_versions || [];
    const newer = officials.filter(item => item.version_id !== detail.official.version_id);
    if (!newer.length) {
      toast('没有可采用的官方新版本');
      return;
    }
    const target = newer[newer.length - 1];
    const diff = await API.promptDiff(detail.active.text, target.text, '当前', `官方 ${target.version}`);
    if (!confirm(`采用官方 ${target.version}？差异预览：\n\n${diff.diff.slice(0, 1500)}`)) return;
    await API.adoptPrompt(state.currentScope.scope, state.currentScope.ref_id, target.version_id);
    toast('已采用官方新版，旧版本保留在历史');
    await refreshPromptView();
    await openPrompt(state.currentScope.scope, state.currentScope.ref_id);
  });

  el('btnDiffPrompt').addEventListener('click', async () => {
    if (!state.currentScope) return;
    const detail = await API.promptDetail(state.currentScope.scope, state.currentScope.ref_id);
    const diff = await API.promptDiff(detail.official.text, detail.active.text, '官方', '当前生效');
    el('promptStatus').textContent = diff.diff || '（与官方版本一致）';
  });

  el('btnBackupPrompts').addEventListener('click', async () => {
    const payload = await API.backupPrompts();
    const blob = new Blob([JSON.stringify(payload, null, 2)], { type: 'application/json' });
    const link = document.createElement('a');
    link.href = URL.createObjectURL(blob);
    link.download = 'logicwriter-prompts-backup.json';
    link.click();
    URL.revokeObjectURL(link.href);
  });

  el('restorePromptsFile').addEventListener('change', async event => {
    const file = event.target.files?.[0];
    if (!file) return;
    try {
      const payload = JSON.parse(await file.text());
      const result = await API.restorePrompts(payload);
      toast(`已恢复 ${result.restored} 条（仅本人数据）`);
      await refreshPromptView();
    } catch (error) {
      toast(error.message || '恢复失败', 'error');
    } finally {
      event.target.value = '';
    }
  });

  /* 路由进入时刷新（Node 测试桩没有 window/location，防御式判断） */
  if (typeof window !== 'undefined') {
    window.addEventListener('hashchange', () => {
      if (location.hash === '#kb') refreshKbView();
      if (location.hash === '#prompts') refreshPromptView();
    });
    if (location.hash === '#kb') refreshKbView();
    if (location.hash === '#prompts') refreshPromptView();
  }

  refreshCategorySelects().catch(() => {});
}
