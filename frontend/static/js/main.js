/**
 * main.js — 事件绑定与流程编排（ES module 入口）。
 * 所有按钮事件在此集中绑定（index.html 不再使用 inline onclick）；
 * 页面加载即执行：module 脚本自带 defer 语义，DOM 已就绪。
 */
import { API, runDurableTask } from './api.js';
import './auth.js';
import './rules.js';
import { initDocumentUpload } from './document_upload.js';
import { initWritingSkill, preflightWritingSkill, writingSkill } from './writing_skill.js';
import { initProduction, privacyPreflight, installMultiEditor, clearMultiEditor, flushMultiEdits } from './production.js';
import { initKb, refreshCategorySelects } from './kb.js';
import { initResearch } from './research.js';
import {
  initWorkspace, rememberResult, toast, setResultTab, setWriteMode, flushDraft,
  cachedChapters, cacheChapters, restoreSectionSelection, updateWordCount,
  forgetEditor,
} from './workspace.js';
import {
  acceptSuggestion,
  applySuggestion,
  closeSuggestionCard,
  handleCardAction,
  rejectSuggestion,
  resetEditor,
  setEditorContext,
  setEditorMode,
  setOnFeedbackRecorded,
  showSuggestionCard,
} from './editor.js';
import {
  el,
  escapeHtml,
  renderArtifactFigureOut,
  renderArtifactFormulaOut,
  renderArtifactRequests,
  renderArtifactTableOut,
  renderCorpusHits,
  renderCorpusStats,
  renderCorpusStatus,
  renderDiff,
  renderDraft,
  renderDraftSource,
  renderFinal,
  renderLearned,
  renderLint,
  renderLogicPlan,
  renderProfile,
  renderProvenance,
  renderRecentCorrections,
  renderRecentFeedback,
  renderReview,
  renderRewrite,
  renderWrite,
  renderWriteChapter,
  renderWriteChapterPending,
  renderWriteSkipped,
  setWriteSectionLabels,
  showCorpusError,
  showError,
  hideError,
  showReviewError,
  showResult,
  renderPending,
} from './render.js';

let lastFinal = '';
let lastGeneratedRecord = null;

/* 迭代 3 反馈闭环：当前 generate 结果的上下文与逐条决策状态。
 * issueDecisions 在每次新结果到达时清空；renderLint 据此渲染已决策态。 */
let currentLint = null;
let currentSection = '';
let currentDocType = '';
const issueDecisions = new Map();

/* 加载态：请求期间禁用按钮并标记 aria-busy，防止重复提交；finally 保证恢复。 */
async function withBusy(buttonId, fn) {
  const btn = document.getElementById(buttonId);
  if (btn.disabled) {
    return;
  }
  const original = btn.innerHTML;
  const writing = ['btnRunDemo', 'btnRunWrite'].includes(buttonId);
  const controls = writing ? Array.from(document.querySelectorAll(
    (buttonId === 'btnRunDemo' ? '#singleWriting' : '#multiWriting') + ' input,' +
    (buttonId === 'btnRunDemo' ? '#singleWriting' : '#multiWriting') + ' textarea,' +
    (buttonId === 'btnRunDemo' ? '#singleWriting' : '#multiWriting') + ' select,' +
    '[data-write-mode],#doctype,#loadExample,#skillWorkbench input,#skillWorkbench select,#skillWorkbench button'
  )).map(node => [node, node.disabled]) : [];
  for (const [node] of controls) node.disabled = true;
  btn.disabled = true;
  btn.setAttribute('aria-busy', 'true');
  btn.textContent = '处理中…';
  try {
    await fn();
  } catch (error) {
    showError(error.message);
  } finally {
    btn.disabled = false;
    btn.removeAttribute('aria-busy');
    btn.innerHTML = original;
    for (const [node, disabled] of controls) node.disabled = disabled;
  }
}

/* 新文体体系：文体 id → genre_pack 文档类型（三文体九细分类，第一部分改造） */
const GENRE_DOCUMENT_TYPES = { academic: 'academic_paper', media: 'media_article', institutional: 'institution_publicity' };

function documentTypeFromGenre() {
  const value = el('doctype').value;
  return GENRE_DOCUMENT_TYPES[value] || value; /* 旧标识原样传递（历史任务兼容） */
}

function categoryPayload() {
  /* 细分类与显式共用的文体表达库：进入知识库受控模式时由后端强制核验 */
  const category = el('category') ? el('category').value : '';
  const extras = el('kbLibraryExtra')
    ? Array.from(el('kbLibraryExtra').selectedOptions).map(option => option.value).filter(Boolean)
    : [];
  return { category_id: category, extra_library_ids: extras };
}

function collectPayload() {
  const negatives = el('negative').value
    .split(',')
    .map(x => x.trim())
    .filter(Boolean);

  return {
    topic: el('topic').value,
    section: el('section').value,
    domain: el('domain').value,
    document_type: documentTypeFromGenre(),
    facts: el('facts').value,
    structure: el('structure').value,
    negative_constraints: negatives,
    writing_skill: writingSkill(),
    ...categoryPayload()
  };
}

/* LLM 外发确认：启用时首次使用弹出提示，用户确认后记住（localStorage）。 */
let llmStatusCache = null;

async function ensureLlmConsent() {
  if (llmStatusCache === null) {
    try {
      llmStatusCache = await API.llmStatus();
    } catch (err) {
      return true; /* 状态不可得时按未启用处理，不阻塞 */
    }
  }
  if (!llmStatusCache.enabled) {
    return true;
  }
  if (localStorage.getItem('lw_llm_outbound_ack') === '1') {
    return true;
  }
  const provider = llmStatusCache.provider || 'LLM';
  const ok = window.confirm(
    '已启用模型写作：你输入的主题、事实、语料等文本会发送到所配置的模型服务（' + provider + '）。\n' +
    '确定继续吗？取消则本次不发送，下次运行会再次询问。'
  );
  if (ok) {
    localStorage.setItem('lw_llm_outbound_ack', '1');
    return true;
  }
  showError('已取消，本次内容未发送。再次生成时会重新询问。');
  return false;
}

async function runDemo() {
  hideError();
  if (!el('topic').value.trim()) {
    showError('请先填写写作主题。');
    return;
  }
  if (!(await preflightWritingSkill(el('topic').value))) return;
  if (!(await ensureLlmConsent())) {
    return;
  }
  const payload = collectPayload();
  if (!(await privacyPreflight(payload))) return;
  flushDraft();
  el('singleExport').hidden = true;
  setResultTab('editor');
  renderPending();
  try {
    /* 决策 38：plan 事件先渲染 A/B 卡，draft 分片渐进写入初稿卡；
     * final 事件携带完整结果，整体重渲染全部卡片（与同步路径同一套代码）。 */
    let streamed = '';
    const data = await runDurableTask('single', payload, {
      onPlan: (plan) => {
        showResult();
        renderLogicPlan(plan.logic_plan, plan.discourse_function);
        renderCorpusHits(plan.corpus_hits);
      },
      onDraftDelta: (delta) => {
        streamed += delta.text;
        el('draft').textContent = streamed;
      },
    });
    renderGenerated(data, payload);
    rememberResult('single', data, payload);
    await refreshRecentCorrections();
  } catch (err) {
    if (lastGeneratedRecord) renderGenerated(lastGeneratedRecord.data, lastGeneratedRecord.payload, el('edited').value);
    else { el('out').classList.add('hidden'); el('empty').classList.remove('hidden'); }
    el('singleExport').hidden = !lastFinal;
    showError(err.message);
  }
}

/* 第一部分改造：逐句来源映射（kb 受控模式）；未匹配与版本如实呈现 */
function renderSourceMapping(data) {
  const mapping = data.source_mapping || [];
  const list = el('sourceMappingList');
  const status = el('mappingStatus');
  if (!list) return;
  if (!mapping.length && !(data.kb_gaps || []).length) {
    list.innerHTML = '<p class="hint">该历史记录没有逐句模板来源，不能据此判定合规。</p>';
    status.textContent = '缺少来源记录';
    el('kbGapDetail').hidden = true;
    el('ruleVersionDetail').hidden = true;
    return;
  }
  status.textContent = mapping.length ? (mapping.length + ' 句已映射') : '无已匹配句';
  const basisLabels = { fact: '本次提供事实，未独立核验', word: '词表', unverified: '未核实' };
  list.innerHTML = mapping.map(item => {
    const slotText = Object.entries(item.slot_values || {}).map(([name,value]) => name + '=' + value).join('、');
    const basis = Object.entries(item.slot_basis || {}).map(([name, tag]) => name + '=' + (basisLabels[tag] || tag)).join('、');
    const needsReview = item.status !== 'matched';
    return '<div class="mapping-row"><b>第' + item.sentence_id + '句</b> ' + escapeHtml(item.sentence_text)
      + (needsReview ? ' <span class="chip">待人工确认</span>' : '')
      + '<p class="hint">模板T' + (item.template_number ?? '—') + '：' + escapeHtml(item.original_template)
      + '｜知识库 ' + escapeHtml(item.library_id) + ' v' + item.library_version
      + '｜来源：' + escapeHtml(item.source_document || '未登记') + ' ' + escapeHtml(item.source_location || '')
      + '｜槽值：' + escapeHtml(slotText)
      + '｜槽值依据：' + escapeHtml(basis || '无') + '</p>'
      + '<details><summary>词语与固定表达来源</summary>'
      + Object.entries(item.vocabulary_source_map || {}).map(([term,source]) => '<p>' + escapeHtml(term) + ' · ' + escapeHtml(source) + '</p>').join('')
      + (item.fixed_expression_sources || []).map(source => '<p>' + escapeHtml(source.text) + ' · ' + escapeHtml(source.source_document) + ' ' + escapeHtml(source.source_location) + '</p>').join('')
      + '</details>'
      + ((item.unmatched_words && item.unmatched_words.length) ? '<p class="hint">未匹配词段：' + escapeHtml(item.unmatched_words.join('')) + '</p>' : '')
      + '</div>';
  }).join('');
  const gaps = data.kb_gaps || [];
  el('kbGapDetail').hidden = !gaps.length;
  el('kbGapList').innerHTML = gaps.map(gap => '<p>· ' + escapeHtml(gap) + '</p>').join('');
  const versions = data.rule_versions;
  el('ruleVersionDetail').hidden = !versions;
  if (versions) {
    el('ruleVersionList').innerHTML = Object.entries(versions).map(([key, value]) =>
      '<p>· ' + escapeHtml(key) + '：' + escapeHtml(typeof value === 'string' ? value : JSON.stringify(value)) + '</p>').join('');
  }
}

function renderGenerated(data, payload, edited = data.final_text) {
  lastGeneratedRecord = { data, payload };
  showResult();
  renderLogicPlan(data.logic_plan, data.discourse_function);
  renderCorpusHits(data.corpus_hits);
  renderDraft(data.draft);
  renderDraftSource(data);
  issueDecisions.clear();
  currentLint = data.lint;
  currentSection = payload.section;
  currentDocType = payload.document_type;
  renderLint(data.lint, issueDecisions);
  renderFinal(data);
  setEditorContext({ section: payload.section, domain: payload.domain,
    documentType: payload.document_type, negatives: payload.negative_constraints, writingSkill: payload.writing_skill });
  resetEditor(edited);
  renderProvenance(data.provenance);
  renderArtifactRequests(data.artifact_requests);
  renderSourceMapping(data);
  lastFinal = data.final_text;
  el('singleExport').hidden = false;
  updateWordCount();
}

async function runReview() {
  if (!el('reviewText').value.trim()) { showError('请先放入需要检查的文字。'); return; }
  hideError();
  const negatives = el('reviewNegative').value
    .split(',')
    .map(x => x.trim())
    .filter(Boolean);
  try {
    const data = await API.review({
      text: el('reviewText').value,
      section: el('reviewSection').value,
      domain: el('reviewDomain').value,
      document_type: documentTypeFromGenre(),
      negative_constraints: negatives,
      writing_skill: writingSkill()
    });
    renderReview(data);
    el('reviewEmpty').hidden = true;
  } catch (err) {
    showReviewError(err.message);
    el('reviewEmpty').hidden = true;
  }
}

async function learn() {
  /* TD-06：context 传章节 id（而非下拉框显示名）；空修改不提交。 */
  const select = el('section');
  const edited = el('edited').value;
  if (!lastFinal) {
    showError('请先运行完整写作链路生成最终文本，再提交修改。');
    return;
  }
  if (!edited.trim()) {
    showError('修改后的文本为空，没有可学习的内容。');
    return;
  }
  try {
    const data = await API.learnCorrection({
      original: lastFinal,
      edited: edited,
      context: select.value
    });
    await API.request(`/corrections/${data.id}/settings`, 'PUT', { excluded: false, genre: el('doctype').value });
    hideError();
    renderLearned(data);
    toast('已保存修改，写作偏好已更新。');
    await refreshRecentCorrections();
    await refreshProfile();
  } catch (err) {
    showError(err.message);
  }
}

async function refreshRecentCorrections() {
  try {
    const data = await API.recentCorrections(5);
    renderRecentCorrections(data.items);
  } catch (err) {
    /* 附属信息加载失败不再静默：就地弱化提示，不阻塞写作功能 */
    el('recentCorrections').innerHTML = '<span class="hint">最近纠错记录加载失败（不影响写作功能）。</span>';
  }
}

/* ---------------- 迭代 3：反馈闭环（诊断采纳/驳回、词级 diff） ---------------- */

/* #issues 事件委托：采纳/驳回只记录判断不改稿（lint 偏移基于 draft，
 * 而 final_text 是 reviser 改写后的文本，自动改稿会错位——见决策 39）。 */
async function handleIssueDecision(evt) {
  const btn = evt.target.closest('button[data-decision]');
  if (!btn || btn.disabled) {
    return;
  }
  const index = parseInt(btn.dataset.issueIndex, 10);
  const decision = btn.dataset.decision;
  const issue = currentLint && currentLint.issues ? currentLint.issues[index] : null;
  if (!issue) {
    return;
  }
  const row = document.querySelector(`[data-issue-row="${index}"]`);
  const buttons = row ? row.querySelectorAll('button[data-decision]') : [];
  buttons.forEach(b => { b.disabled = true; });
  /* excerpt 从 draft 按 issue 偏移截取，供后端将来偏移漂移时重新锚定 */
  const draftText = el('draft').textContent || '';
  const excerpt = (Number.isInteger(issue.start) && Number.isInteger(issue.end))
    ? draftText.slice(issue.start, issue.end).slice(0, 500)
    : null;
  try {
    await API.issueFeedback({
      decision,
      issue,
      section: currentSection,
      document_type: currentDocType,
      excerpt
    });
    issueDecisions.set(index, decision === 'accept' ? 'accepted' : 'rejected');
    renderLint(currentLint, issueDecisions);
    await refreshRecentFeedback();
  } catch (err) {
    /* 不隐瞒：失败就地弱化提示并恢复按钮，可重试 */
    buttons.forEach(b => { b.disabled = false; });
    const actions = row ? row.querySelector('.issue-actions') : null;
    if (actions) {
      let note = actions.querySelector('.fb-error');
      if (!note) {
        note = document.createElement('div');
        note.className = 'fb-error hint';
        actions.appendChild(note);
      }
      note.textContent = '记录失败：' + err.message;
    }
  }
}

async function runDiff() {
  if (!lastFinal) {
    el('editedDiff').innerHTML = '<div class="hint">请先运行完整写作链路生成最终文本，再对比修改。</div>';
    return;
  }
  try {
    const data = await API.diffTexts({ original: lastFinal, edited: el('edited').value });
    renderDiff(data);
  } catch (err) {
    el('editedDiff').innerHTML = `<div class="issue error">${escapeHtml(err.message)}</div>`;
  }
}

async function refreshRecentFeedback() {
  try {
    const data = await API.recentFeedback(5);
    renderRecentFeedback(data.items);
  } catch (err) {
    el('recentFeedback').innerHTML = '<span class="hint">最近反馈加载失败（不影响写作功能）。</span>';
  }
}

function parseArticles() {
  const raw = el('userArticles').value.trim();
  if (!raw) {
    throw new Error('请先粘贴文章内容');
  }
  const blocks = (raw.match(/^#\s+\S/m) ? raw.split(/(?=^#\s+\S)/m) : raw.split(/\n\s*\n/)).filter(b => b.trim());
  return blocks.map(block => {
    const text = block.trim();
    if (text.startsWith('#')) {
      const firstLine = text.split('\n')[0];
      return {
        title: firstLine.replace(/^#+\s*/, '').slice(0, 60),
        content: text.slice(firstLine.length).trim() || text
      };
    }
    return { title: text.slice(0, 20), content: text };
  });
}

async function uploadCorpus() {
  try {
    const articles = parseArticles();
    const data = await API.uploadCorpus({ articles, domain: el('corpusDomain').value });
    renderCorpusStatus(`<b style="color:#027a48">已入库 ${data.segments} 条表达片段（来自 ${data.articles} 篇文章）。</b>`);
    await refreshCorpusStats();
    el('userArticles').value = '';
    toast('文章已加入个人语料库。');
  } catch (err) {
    showCorpusError(err.message);
  }
}

async function clearCorpus() {
  if (!window.confirm('确定清空全部用户语料？该操作不可恢复。')) {
    return;
  }
  try {
    const data = await API.clearCorpus();
    renderCorpusStatus(`已清空 ${data.deleted} 条记录。`);
    await refreshCorpusStats();
  } catch (err) {
    showCorpusError(err.message);
  }
}

async function refreshCorpusStats() {
  try {
    const stats = await API.corpusStats();
    renderCorpusStats(stats);
    el('homeCorpusArticles').textContent = stats.articles;
    el('homeCorpusSegments').textContent = stats.segments;
  } catch (err) {
    el('corpusStatus').innerHTML = '<span class="hint">语料统计加载失败。</span>';
  }
}

/* ---------------- 事件绑定 ---------------- */

/* 章节下拉按文体动态渲染：结构来自 /api/v1/genres/{type} 的 pack。 */
let sectionRequest = 0;
let renderedChapterType = 'academic_paper';
async function refreshSectionOptions(restored = false) {
  const request = ++sectionRequest;
  const type = documentTypeFromGenre();
  const chapterRoot = el('chapterInputs');
  if (!restored) cacheChapters(renderedChapterType, Object.fromEntries(Array.from(
    document.querySelectorAll('#chapterInputs textarea')
  ).map(node => [node.dataset.section, node.value])));
  el('btnRunWrite').disabled = true;
  try {
    const data = await API.genreDetail(type);
    if (request !== sectionRequest || type !== documentTypeFromGenre()) return;
    const pack = data.pack || {};
    const sections = pack.sections || {};
    setWriteSectionLabels(sections);
    const structure = pack.structure || [];
    for (const id of ['section', 'reviewSection', 'rewriteSection']) {
      const select = el(id);
      const current = select.value;
      select.innerHTML = structure.map(sid =>
        `<option value="${escapeHtml(sid)}">${escapeHtml((sections[sid] && sections[sid].label) || sid)}</option>`
      ).join('');
      if (structure.includes(current)) {
        select.value = current;
      }
    }
    const materials = cachedChapters(type);
    chapterRoot.innerHTML = structure.map(sid => {
      const label = sections[sid]?.label || sid;
      const id = WRITE_TEXTAREAS[sid] || 'writeChapter_' + sid;
      return `<label for="${escapeHtml(id)}">${escapeHtml(label)}</label>` +
        `<textarea id="${escapeHtml(id)}" data-section="${escapeHtml(sid)}" placeholder="放入${escapeHtml(label)}的已知材料，留空跳过该章">${escapeHtml(materials[sid] || '')}</textarea>`;
    }).join('');
    chapterRoot.dataset.genre = type;
    renderedChapterType = type;
    if (restored) restoreSectionSelection();
    el('btnRunWrite').disabled = false;
  } catch (err) {
    if (request !== sectionRequest) return;
    if (type === renderedChapterType) el('btnRunWrite').disabled = false;
    showError('文体信息加载失败，请刷新页面后重试。');
  }
}

document.getElementById('doctype').addEventListener('change', () => {
  clearGeneratedResults();
  void refreshSectionOptions();
});

/* ---------------- v1.0 新增流程 ---------------- */

async function refreshProfile() {
  try {
    /* API 返回 {"profile": {...}} 信封，renderProfile 消费内层对象
     * （回归：曾因误传真信封在页面上显示「undefined 次纠错」） */
    const profile = (await API.profile()).profile;
    renderProfile(profile);
    el('homeProfileSummary').textContent = profile.total_corrections ?
      `已从 ${profile.total_corrections} 次修改中积累表达习惯。` : '从每一次修改中，积累你的用词习惯。';
  } catch (err) {
    el('profilePrefs').innerHTML = '<span class="hint">写作偏好加载失败。</span>';
  }
}

/* ---------------- v0.3-v0.7 新增流程 ---------------- */

function collectGoals() {
  return Array.from(document.querySelectorAll('.goals input:checked')).map(x => x.value);
}

async function runRewrite() {
  if (!el('rewriteText').value.trim()) { showError('请先放入需要修改的文字。'); return; }
  hideError();
  const negatives = el('rewriteNegative').value.split(',').map(x => x.trim()).filter(Boolean);
  try {
    const data = await API.rewrite({
      text: el('rewriteText').value,
      category_id: el('category').value,
      facts: el('facts').value,
      section: el('rewriteSection').value,
      domain: el('rewriteDomain').value,
      document_type: documentTypeFromGenre(),
      negative_constraints: negatives,
      goals: collectGoals(),
      writing_skill: writingSkill()
    });
    renderRewrite(data);
    el('rewriteEmpty').hidden = true;
  } catch (err) {
    el('rewriteEmpty').hidden = true;
    el('rewriteResult').classList.remove('hidden');
    el('rewriteRemaining').innerHTML = `<div class="issue error">${escapeHtml(err.message)}</div>`;
  }
}

const WRITE_TEXTAREAS = {
  literature_review: 'writeLiterature',
  method: 'writeMethod',
  results: 'writeResults',
  discussion: 'writeDiscussion',
  limitations: 'writeLimitations',
  research_question: 'writeQuestion'
};

function collectWriteSections() {
  const sections = {};
  for (const node of document.querySelectorAll('#chapterInputs textarea')) {
    const v = node.value.trim();
    if (v) sections[node.dataset.section] = v;
  }
  return sections;
}

function collectCitations() {
  return el('writeCitations').value.split('\n')
    .map(line => line.trim()).filter(Boolean)
    .map(line => {
      const [id, title] = line.split('|');
      return { id: parseInt(id, 10), title: (title || '').trim() };
    })
    .filter(c => Number.isInteger(c.id));
}

async function runWrite() {
  hideError();
  if (!el('writeTopic').value.trim()) { showError('请先填写文稿主题。'); return; }
  const negatives = el('writeNegative').value.split(',').map(x => x.trim()).filter(Boolean);
  const sections = collectWriteSections();
  if (!Object.keys(sections).length) {
    el('writeResult').classList.remove('hidden');
    el('writeSections').innerHTML = '<div class="issue error">请至少填写一个章节的材料。</div>';
    el('multiEmpty').hidden = true;
    return;
  }
  if (!(await preflightWritingSkill(el('writeTopic').value))) return;
  if (!(await ensureLlmConsent())) return;
  flushDraft();
  lastWriteAst = null;
  el('writeExport').hidden = true;
  el('multiEmpty').hidden = true;
  el('writeResult').classList.remove('hidden');
  el('writeSections').innerHTML = '<div class="hint">连接流式链路…</div>';
  el('writeAst').innerHTML = '';
  el('writeProblems').innerHTML = '';
  try {
    /* 决策 42：章级事件渐进渲染——skipped 先行、start 占位、final 就地替换；
     * 末尾以 final 载荷整体重渲染（与同步路径同一套 render* 代码）。 */
    const payload = {
      topic: el('writeTopic').value,
      domain: el('writeDomain').value,
      document_type: documentTypeFromGenre(),
      sections,
      negative_constraints: negatives,
      citations: collectCitations(),
      writing_skill: writingSkill(),
      category_id: el('writeCategory') ? el('writeCategory').value : '',
      extra_library_ids: el('kbLibraryExtra')
        ? Array.from(el('kbLibraryExtra').selectedOptions).map(option => option.value).filter(Boolean)
        : []
    };
    if (!(await privacyPreflight(payload))) return;
    clearMultiEditor();
    const data = await runDurableTask('multi', payload, {
      onChapterSkipped: (item) => {
        el('writeSections').insertAdjacentHTML('beforeend', renderWriteSkipped(item));
      },
      onChapterStart: (info) => {
        const hint = document.querySelector('#writeSections .hint');
        if (hint) hint.remove();
        el('writeSections').insertAdjacentHTML('beforeend', renderWriteChapterPending(info));
      },
      onChapterFinal: (item) => {
        const block = document.querySelector(`#writeSections [data-write-section="${item.section}"]`);
        const html = renderWriteChapter(item.section, item.result);
        if (block) {
          block.outerHTML = html;
        } else {
          el('writeSections').insertAdjacentHTML('beforeend', html);
        }
      },
    });
    lastWriteAst = data.ast;
    renderWrite(data);
    el('writeExport').hidden = false;
    rememberResult('multi', data, payload);
    installMultiEditor(data, payload);
  } catch (err) {
    el('writeResult').classList.remove('hidden');
    el('writeSections').innerHTML = `<div class="issue error">${escapeHtml(err.message)}</div>`;
  }
}

/* ---------------- 迭代 2：导出（Markdown / CSV / SVG / PNG） ---------------- */

let lastWriteAst = null;
let lastTableArtifact = null;
let lastFigureArtifact = null;

function downloadBlob(content, filename, mime) {
  const blob = content instanceof Blob ? content : new Blob([content], { type: mime });
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function toCsv(headers, rows) {
  const esc = (v) => {
    const s = String(v == null ? '' : v);
    return /[",\n]/.test(s) ? '"' + s.replace(/"/g, '""') + '"' : s;
  };
  const lines = [headers.map(esc).join(',')].concat(rows.map(r => r.map(esc).join(',')));
  return '\ufeff' + lines.join('\r\n');  /* BOM 让 Excel 正确识别 UTF-8 */
}

function safeFilename(name, fallback) {
  const clean = String(name || '').replace(/[\\/:*?"<>|\s]+/g, '-').replace(/^-+|-+$/g, '');
  return clean || fallback;
}

async function exportWriteMarkdown() {
  await flushMultiEdits();
  if (!lastWriteAst) {
    showError('请先运行「逐章写作并组装 AST」，再导出 Markdown。');
    return;
  }
  try {
    const data = await API.exportMarkdown(lastWriteAst);
    downloadBlob(data.markdown, data.filename || 'logicwriter-document.md', 'text/markdown;charset=utf-8');
  } catch (err) {
    showError(err.message);
  }
}

/* base64 → 字节（DOCX 导出是 JSON 契约里的 base64 串） */
function base64ToBytes(b64) {
  const binary = atob(b64);
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i++) {
    bytes[i] = binary.charCodeAt(i);
  }
  return bytes;
}

async function exportWriteDocx(mode = 'review') {
  await flushMultiEdits();
  if (!lastWriteAst) {
    showError('请先运行「逐章写作并组装 AST」，再导出 DOCX。');
    return;
  }
  try {
    const sourceMapping = [];
    for (const items of Object.values(lastWriteAst.source_mapping || {})) sourceMapping.push(...items);
    const title = el('writeTopic').value || '';
    const checked = await API.request('/research/validate-document', 'POST', {
      ast: lastWriteAst, title_text: title, category_id: el('writeCategory').value,
      facts: Object.values(collectWriteSections()).join('\n'),
      extra_library_ids: el('kbLibraryExtra') ? Array.from(el('kbLibraryExtra').selectedOptions).map(o => o.value).filter(Boolean) : [],
    });
    showDocumentCheck(checked);
    const data = await API.exportDocx({ ...lastWriteAst, mode, source_mapping: sourceMapping,
      title_text: title, validation_id: checked.validation_id });
    downloadBlob(
      base64ToBytes(data.docx),
      data.filename || 'logicwriter-document.docx',
      'application/vnd.openxmlformats-officedocument.wordprocessingml.document'
    );
    const compliance = data.compliance;
    if (compliance && compliance.is_compliant_final === false) {
      showError('已导出审阅稿：文档不得作为合规终稿。' + ((compliance.formulas && compliance.formulas.reason) || ''));
    } else if (data.problems && data.problems.length) {
      showError('导出完成，但有一致性问题需检查：' + data.problems.map(p => p.message).join('；'));
    }
  } catch (err) {
    showError(err.message);
  }
}

function showDocumentCheck(checked) {
  let panel = el('writeSourceCheck');
  if (!panel) {
    panel = document.createElement('div'); panel.id = 'writeSourceCheck'; panel.setAttribute('aria-live', 'polite');
    el('writeResult').appendChild(panel);
  }
  const gaps = checked.gaps || [];
  panel.innerHTML = `<h3>${checked.complete ? '当前来源检查通过' : '当前稿件有待处理项'}</h3>` +
    `<p>表达 ${checked.source_mapping?.length || 0} 处，公式 ${checked.formula_mapping?.length || 0} 处，图表 ${checked.artifact_mapping?.length || 0} 处，引用 ${checked.citation_mapping?.length || 0} 处。</p>` +
    `<p>检查依据为当前稿件和已确认资料。原文对应核对不代表独立事实核验或正式人工评审。</p>` +
    (gaps.length ? `<ul>${gaps.map(g => `<li>${escapeHtml(g)}</li>`).join('')}</ul>` : '') +
    (checked.transition_checks || []).map(t => `<p>过渡段 ${escapeHtml(t.before)}，当前 ${t.characters} 字，目标约 300 字。</p>`).join('') +
    `<details><summary>查看具体来源和原文位置</summary><pre>${escapeHtml(JSON.stringify({
      expressions: checked.source_mapping, formulas: checked.formula_mapping,
      artifacts: checked.artifact_mapping, citations: checked.citation_mapping,
    }, null, 2))}</pre></details>`;
}

async function checkCurrentDocument() {
  await flushMultiEdits();
  if (!lastWriteAst) { showError('请先组装当前稿件。'); return; }
  const checked = await API.request('/research/validate-document', 'POST', {
    ast: lastWriteAst, title_text: el('writeTopic').value || '', category_id: el('writeCategory').value,
    facts: Object.values(collectWriteSections()).join('\n'),
    extra_library_ids: el('kbLibraryExtra') ? Array.from(el('kbLibraryExtra').selectedOptions).map(o => o.value).filter(Boolean) : [],
  });
  showDocumentCheck(checked);
}

async function exportWriteDocxFinal() {
  await exportWriteDocx('final');
}

async function exportSingleDocx() {
  if (!el('edited').value.trim()) return;
  const data = await API.request('/manuscripts/compose', 'POST', {
    document_type: documentTypeFromGenre(),
    sections: [{id: el('section').value, text: el('edited').value}], previous_ast: {},
  });
  data.ast.title = el('topic').value;
  if (writingSkill()) data.ast.writing_skill = writingSkill();
  const file = await API.exportDocx({ ...data.ast, mode: 'review', source_mapping: (lastGeneratedRecord && lastGeneratedRecord.data && lastGeneratedRecord.data.source_mapping) || [], title_text: el('topic').value });
  downloadBlob(base64ToBytes(file.docx), file.filename, 'application/vnd.openxmlformats-officedocument.wordprocessingml.document');
}

function exportTableCsv() {
  if (!lastTableArtifact) {
    showError('请先用真实数据渲染表格，再导出 CSV。');
    return;
  }
  const csv = toCsv(lastTableArtifact.headers || [], lastTableArtifact.rows || []);
  downloadBlob(csv, safeFilename(lastTableArtifact.title, 'table') + '.csv', 'text/csv;charset=utf-8');
}

function exportFigureSvg() {
  if (!lastFigureArtifact) {
    showError('请先用真实数据渲染柱状图，再导出 SVG。');
    return;
  }
  downloadBlob(lastFigureArtifact.svg, safeFilename(lastFigureArtifact.title, 'figure') + '.svg', 'image/svg+xml;charset=utf-8');
}

function exportFigurePng() {
  if (!lastFigureArtifact) {
    showError('请先用真实数据渲染柱状图，再导出 PNG。');
    return;
  }
  const svg = lastFigureArtifact.svg;
  const match = svg.match(/viewBox="0 0 ([\d.]+) ([\d.]+)"/);
  const width = match ? parseFloat(match[1]) : 680;
  const height = match ? parseFloat(match[2]) : 360;
  const scale = 2;  /* 2x 导出,打印更清晰 */
  const img = new Image();
  img.onload = () => {
    const canvas = document.createElement('canvas');
    canvas.width = width * scale;
    canvas.height = height * scale;
    const ctx = canvas.getContext('2d');
    ctx.fillStyle = '#FFFFFF';
    ctx.fillRect(0, 0, canvas.width, canvas.height);
    ctx.drawImage(img, 0, 0, canvas.width, canvas.height);
    canvas.toBlob((blob) => {
      if (blob) {
        downloadBlob(blob, safeFilename(lastFigureArtifact.title, 'figure') + '.png', 'image/png');
      } else {
        showError('PNG 导出失败：浏览器拒绝了画布导出。');
      }
    }, 'image/png');
  };
  img.onerror = () => showError('PNG 导出失败：SVG 无法栅格化。');
  img.src = 'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(svg);
}

const ARTIFACT_TABS = ['table', 'figure', 'formula'];

function artifactTabId(name) {
  return 'tab' + name.charAt(0).toUpperCase() + name.slice(1);
}

function artifactPaneId(name) {
  return 'pane' + name.charAt(0).toUpperCase() + name.slice(1);
}

function switchArtifact(name) {
  for (const key of ARTIFACT_TABS) {
    const on = key === name;
    el(artifactPaneId(key)).classList.toggle('on', on);
    const tab = el(artifactTabId(key));
    tab.classList.toggle('on', on);
    tab.setAttribute('aria-selected', String(on));
    tab.tabIndex = on ? 0 : -1;  /* roving tabindex：tablist 内只有一个可 Tab 停留点 */
  }
}

/* WAI-ARIA tabs 键盘模式：方向键/Home/End 在三个 tab 间移动并激活 */
function bindArtifactTablistKeyboard() {
  const tablist = document.querySelector('.artifact-tabs');
  if (!tablist) {
    return;
  }
  tablist.addEventListener('keydown', (evt) => {
    if (!['ArrowRight', 'ArrowLeft', 'Home', 'End'].includes(evt.key)) {
      return;
    }
    evt.preventDefault();
    const current = ARTIFACT_TABS.findIndex((k) => el(artifactTabId(k)).classList.contains('on'));
    let next = current;
    if (evt.key === 'ArrowRight') next = (current + 1) % ARTIFACT_TABS.length;
    if (evt.key === 'ArrowLeft') next = (current + ARTIFACT_TABS.length - 1) % ARTIFACT_TABS.length;
    if (evt.key === 'Home') next = 0;
    if (evt.key === 'End') next = ARTIFACT_TABS.length - 1;
    const name = ARTIFACT_TABS[next];
    switchArtifact(name);
    el(artifactTabId(name)).focus();
  });
}

async function renderTableArtifact() {
  lastTableArtifact = null;
  el('btnExportTableCsv').hidden = true;
  const headers = el('tableHeaders').value.split(',').map(x => x.trim()).filter(Boolean);
  const rows = el('tableRows').value.split('\n').map(line => line.trim()).filter(Boolean)
    .map(line => line.split(',').map(c => c.trim()));
  try {
    const data = await API.artifactTable({ title: el('tableTitle').value, headers, rows });
    lastTableArtifact = data.artifact;
    renderArtifactTableOut(data);
    el('btnExportTableCsv').hidden = false;
  } catch (err) {
    el('tableResult').innerHTML = `<div class="issue error">${escapeHtml(err.message)}</div>`;
  }
}

async function renderFigureArtifact() {
  lastFigureArtifact = null;
  el('figureExport').hidden = true;
  const categories = el('figureCategories').value.split(',').map(x => x.trim()).filter(Boolean);
  const values = el('figureValues').value.split(',').map(x => x.trim()).filter(Boolean)
    .map(x => Number(x));
  try {
    const data = await API.artifactFigure({
      title: el('figureTitle').value, categories, values, unit: el('figureUnit').value.trim()
    });
    lastFigureArtifact = data.artifact;
    renderArtifactFigureOut(data);
    el('figureExport').hidden = false;
  } catch (err) {
    el('figureResult').innerHTML = `<div class="issue error">${escapeHtml(err.message)}</div>`;
  }
}

async function checkFormulaArtifact() {
  const defs = el('formulaDefs').value.split('\n').map(x => x.trim()).filter(Boolean)
    .map(line => {
      const i = line.indexOf('=');
      return i < 0 ? { symbol: line, meaning: '' }
                   : { symbol: line.slice(0, i).trim(), meaning: line.slice(i + 1).trim() };
    });
  try {
    const data = await API.artifactFormula({ formula: el('formulaInput').value, definitions: defs });
    renderArtifactFormulaOut(data);
  } catch (err) {
    el('formulaResult').innerHTML = `<div class="issue error">${escapeHtml(err.message)}</div>`;
  }
}

/* ---------------- 集中注册全部按钮事件（index.html 无 inline onclick） ---------------- */

/* 异步动作统一包 withBusy：请求期间禁用按钮显示"处理中…"，防重复提交 */
document.getElementById('btnRunDemo').addEventListener('click', () => withBusy('btnRunDemo', runDemo));
document.getElementById('btnUploadCorpus').addEventListener('click', () => withBusy('btnUploadCorpus', uploadCorpus));
document.getElementById('btnClearCorpus').addEventListener('click', clearCorpus);
document.getElementById('btnRunReview').addEventListener('click', () => withBusy('btnRunReview', runReview));
document.getElementById('btnRunRewrite').addEventListener('click', () => withBusy('btnRunRewrite', runRewrite));
document.getElementById('btnRunWrite').addEventListener('click', () => withBusy('btnRunWrite', runWrite));
document.getElementById('btnExportMarkdown').addEventListener('click', () => withBusy('btnExportMarkdown', exportWriteMarkdown));
document.getElementById('btnExportDocx').addEventListener('click', () => withBusy('btnExportDocx', () => exportWriteDocx('review')));
document.getElementById('btnExportDocxFinal').addEventListener('click', () => withBusy('btnExportDocxFinal', exportWriteDocxFinal));
document.getElementById('btnCheckDocument').addEventListener('click', () => withBusy('btnCheckDocument', checkCurrentDocument));
document.getElementById('btnExportSingleDocx').addEventListener('click', () => withBusy('btnExportSingleDocx', exportSingleDocx));
for (const [tabId, name] of [
  ['tabTable', 'table'], ['tabFigure', 'figure'], ['tabFormula', 'formula']
]) {
  document.getElementById(tabId).addEventListener('click', () => switchArtifact(name));
}
bindArtifactTablistKeyboard();
document.getElementById('btnRenderTable').addEventListener('click', () => withBusy('btnRenderTable', renderTableArtifact));
document.getElementById('btnExportTableCsv').addEventListener('click', exportTableCsv);
document.getElementById('btnRenderFigure').addEventListener('click', () => withBusy('btnRenderFigure', renderFigureArtifact));
document.getElementById('btnExportFigureSvg').addEventListener('click', exportFigureSvg);
document.getElementById('btnExportFigurePng').addEventListener('click', exportFigurePng);
document.getElementById('btnCheckFormula').addEventListener('click', () => withBusy('btnCheckFormula', checkFormulaArtifact));
document.getElementById('btnLearn').addEventListener('click', () => withBusy('btnLearn', learn));
document.getElementById('btnDiff').addEventListener('click', () => withBusy('btnDiff', runDiff));
document.getElementById('issues').addEventListener('click', handleIssueDecision);

/* 决策 43：成稿编辑器——模式切换 + 批注高亮与建议卡的事件委托 */
setOnFeedbackRecorded(() => { void refreshRecentFeedback(); });
document.getElementById('btnAnnotateView').addEventListener('click', () => setEditorMode('annotate'));
document.getElementById('btnEditMode').addEventListener('click', () => setEditorMode('edit'));
document.getElementById('annotateText').addEventListener('click', (evt) => {
  const mark = evt.target.closest('mark[data-anno-index]');
  if (mark) {
    showSuggestionCard(parseInt(mark.dataset.annoIndex, 10));
  }
});
document.getElementById('suggestionCard').addEventListener('click', (evt) => {
  const btn = evt.target.closest('button[data-action]');
  if (btn) {
    handleCardAction(btn.dataset.action, parseInt(btn.dataset.index, 10));
  }
});

/* 初始化：module 脚本执行时 DOM 已解析完成（自带 defer 语义），直接调用 */
function clearGeneratedResults() {
  clearMultiEditor();
  forgetEditor();
  lastFinal = '';
  lastGeneratedRecord = null;
  lastWriteAst = null;
  currentLint = null;
  el('out').classList.add('hidden');
  el('empty').classList.remove('hidden');
  el('writeResult').classList.add('hidden');
  el('multiEmpty').hidden = false;
  el('singleExport').hidden = true;
  el('writeExport').hidden = true;
  resetEditor('');
  setResultTab('editor');
  hideError();
}

document.addEventListener('workspace:new', clearGeneratedResults);
document.addEventListener('workspace:restore', async event => {
  const { draft, done } = event.detail;
  try {
  clearGeneratedResults();
  // A restored form is already installed by workspace.js. Do not overwrite its
  // chapter cache with the previous document's DOM before loading its genre.
  renderedChapterType = '';
  await refreshSectionOptions(true);
  await refreshCategorySelects();
  if (draft.payload?.category_id) {
    el(draft.kind === 'multi' ? 'writeCategory' : 'category').value = draft.payload.category_id;
  }
  setWriteMode(draft.kind);
  if (draft.data && draft.kind === 'single') renderGenerated(draft.data, draft.payload, draft.edited ?? draft.data.final_text);
  if (draft.data && draft.kind === 'multi') {
    lastWriteAst = draft.data.ast;
    renderWrite(draft.data);
    installMultiEditor(draft.data, draft.payload);
    el('multiEmpty').hidden = true;
    el('writeExport').hidden = false;
  }
  } finally { done(); }
});
initWorkspace();
initDocumentUpload();
initWritingSkill();
initProduction({ onAst: ast => { lastWriteAst = ast; }, refreshProfile });
initKb();
initResearch();
refreshSectionOptions(true);
refreshCorpusStats();
refreshProfile();
refreshRecentFeedback();
refreshRecentCorrections();
