/** Manuscript-scoped research records. Raw skill documents never become facts. */
import { API } from './api.js';
import { el, escapeHtml as esc } from './render.js';
import { toast } from './workspace.js';

const empty = () => ({ id:'digital_governance', reference_ids:[], references:[], concept_terms:[], search_records:[], neighbors:[],
  evidence_design:'unspecified', approach:'empirical', format:'journal', comparison_result:'unconfirmed', topic_scope:'' });
let catalog;
let context = empty();
let version = 0;
let timer;

export function writingSkill() {
  if (typeof window === 'undefined' || el('writingSkill').value !== 'digital_governance') return undefined;
  return structuredClone(context);
}

function topic() {
  return el(document.querySelector('[data-write-mode="multi"]').classList.contains('on') ? 'writeTopic' : 'topic').value;
}

function commit(bindTopic = false) {
  if (bindTopic && context.topic_scope && context.topic_scope !== topic()) {
    context.search_records = []; context.neighbors = []; context.comparison_result = 'unconfirmed';
    el('skillComparison').value = 'unconfirmed'; evidenceRecords();
  }
  if (bindTopic) context.topic_scope = topic();
  el('skillContext').value = JSON.stringify(context);
  el('skillContext').dispatchEvent(new Event('input', {bubbles:true}));
  clearTimeout(timer); timer = setTimeout(() => { void safe(refreshStatus); }, 300);
}

async function safe(action) {
  try { await action(); } catch(error) { toast(error.message); }
}

export async function preflightWritingSkill(title) {
  if (!writingSkill()) return true;
  const report = await API.request('/writing-skills/digital-governance/prepare', 'POST', {topic:title, context});
  showStatus(report);
  if (report.ready) return true;
  el('skillReferencesDetail').open = true;
  el('skillWorkbench').scrollIntoView({behavior:'smooth',block:'start'});
  toast(report.warnings[0]);
  return false;
}

function showStatus(report) {
  const warnings = report.warnings.filter(item => !item.startsWith('尚无本题的检索记录'));
  el('skillStatus').textContent = `${report.references.length} 篇议题文献 · 检索记录 ${report.search_level} · 断言上限 ${report.claim_level}。${report.allowed_claim}。` + warnings.join(' ');
  el('skillStatus').classList.toggle('error', !report.ready);
}

async function refreshStatus() {
  const request = ++version;
  if (!writingSkill()) return;
  const report = await API.request('/writing-skills/digital-governance/prepare', 'POST', {topic:topic(), context});
  if (request === version) showStatus(report);
}

function references() {
  const query = el('skillReferenceSearch').value.toLowerCase().trim();
  el('skillReferenceCount').textContent = context.reference_ids.length + ' 篇';
  el('skillReferences').innerHTML = [...context.references, ...(catalog?.references || [])].filter(item =>
    (item.title + item.authors + (item.theme || '')).toLowerCase().includes(query)).map(item =>
    `<div class="skill-reference-row"><label class="skill-choice"><input type="checkbox" data-skill-reference="${esc(item.id)}" ${context.reference_ids.includes(item.id) ? 'checked' : ''} ${item.status === 'needs_check' ? 'disabled' : ''}><span><strong>${esc(item.title)}</strong><small>${esc(item.authors)} · ${item.year} · ${esc(item.publication)}${item.status === 'needs_check' ? ' · 待核，暂不引用' : ''}</small></span></label>${item.id.startsWith('user-') ? `<button class="text-button" data-skill-remove-reference="${esc(item.id)}">移除题录</button>` : ''}</div>`).join('');
}

function concepts() {
  el('skillConcepts').innerHTML = (catalog?.glossary || []).map(item => `<label class="skill-choice"><input type="checkbox" data-skill-concept="${esc(item.term)}" ${context.concept_terms.includes(item.term) ? 'checked' : ''}><span>${esc(item.term)}</span></label>`).join('');
  el('skillConceptNotes').innerHTML = (catalog?.glossary || []).filter(item => context.concept_terms.includes(item.term)).map(item =>
    `<article class="source-passage"><strong>${esc(item.term)}</strong><p>${esc(item.notes)}</p><small>来源为 skill 概念词典笔记，引用前请核对原始出处。</small></article>`).join('');
}

function evidenceRecords() {
  el('skillEvidenceRecords').innerHTML = context.search_records.map((item, index) => `<div class="management-row"><div><strong>${esc(item.query)}</strong><small>${item.language === 'zh' ? '中文' : '英文'} · ${esc(item.searched_on)} · ${esc(item.url)}</small></div><button class="text-button" data-skill-remove-search="${index}">移除</button></div>`).join('') +
    context.neighbors.map((item, index) => `<div class="management-row"><div><strong>最近邻 ${esc(item.reference_id)}</strong><small>${esc(item.difference)}</small></div><button class="text-button" data-skill-remove-neighbor="${index}">移除</button></div>`).join('');
}

function restore() {
  try { context = { ...empty(), ...JSON.parse(el('skillContext').value || '{}') }; }
  catch { context = empty(); }
  el('skillPanel').hidden = !writingSkill();
  el('skillApproach').value = context.approach;
  el('skillEvidence').value = context.evidence_design;
  el('skillFormat').value = context.format;
  el('skillComparison').value = context.comparison_result;
  references(); concepts(); evidenceRecords();
  void safe(refreshStatus);
}

function dialog(title, body) {
  el('writingSkillDialogTitle').textContent = title;
  el('writingSkillDialogBody').innerHTML = body;
  el('writingSkillDialog').showModal();
}

const field = (name, label, type='text', max=500) => `<label>${label}<input name="${name}" type="${type}" required maxlength="${max}" ${type === 'number' ? 'min="1900" max="2100"' : ''}></label>`;

async function addRecord(kind) {
  if (kind !== 'reference' && context.topic_scope !== topic()) throw new Error('请先确认文献用于当前题目，再录入本题的检索与比较记录。');
  if (kind === 'reference' && (context.references.length >= 30 || context.reference_ids.length >= 40)) throw new Error('本稿已达到题录数量上限，请先移除不需要的选择。');
  if (kind === 'search' && context.search_records.length >= 20) throw new Error('本稿最多保留 20 条检索记录，请先移除重复记录。');
  let body;
  if (kind === 'reference') {
    body = `<p class="hint">填入你已核对的题录和来源网址。不会自动把它标成已读全文。</p>${field('title','文献题名','text',300)}${field('authors','作者','text',150)}${field('year','年份','number')}${field('publication','期刊或出版来源','text',200)}${field('url','可核对的来源网址','url')}<label>文献语言<select name="language"><option value="zh">中文</option><option value="en">英文</option></select></label>`;
  } else if (kind === 'search') {
    const today = new Intl.DateTimeFormat('sv-SE',{timeZone:'Asia/Shanghai'}).format(new Date());
    body = `${field('query','实际使用的检索词')}${field('url','检索结果或检索记录网址','url')}<label>日期<input name="searched_on" type="date" value="${today}" required></label><label>语言<select name="language"><option value="zh">中文</option><option value="en">英文</option></select></label><label>检索范围<select name="group"><option value="same_topic">同题研究</option><option value="adjacent">相邻概念</option><option value="theory">理论与情境</option><option value="english">英文研究</option></select></label>`;
  } else {
    const data = await API.request('/library');
    const selected = [...context.references, ...(catalog?.references || [])].filter(item => context.reference_ids.includes(item.id));
    if (!selected.length || !data.items.length) throw new Error('请先选入议题文献，并上传你核对过的原文到资料库。');
    body = `<p class="hint">请关联对应原文，并填写你实际读到的内容。资料关联不等于系统已独立确认阅读。</p><label>比较哪篇文献<select name="reference_id">${selected.map(item => `<option value="${esc(item.id)}">${esc(item.title)}</option>`).join('')}</select></label><label>已核对的原文<select name="library_id">${data.items.map(item => `<option value="${esc(item.id)}">${esc(item.filename)}</option>`).join('')}</select></label>${['object','mechanism','contribution','difference'].map((name,index) => `<label>${['研究对象与场景','理论与机制主张','该文的主要贡献','它做了什么，本文具体做什么'][index]}<textarea name="${name}" required minlength="2" maxlength="500"></textarea></label>`).join('')}`;
  }
  dialog(kind === 'reference' ? '添加文献题录' : kind === 'search' ? '记录实际检索' : '最近邻比较', `<form id="skillRecordForm">${body}<button class="primary compact" type="submit">保存记录</button></form>`);
  el('skillRecordForm').addEventListener('submit', event => {
    event.preventDefault();
    void safe(async () => {
      const record = Object.fromEntries(new FormData(event.target));
      const next = structuredClone(context);
      if (kind === 'reference') {
        record.id = 'user-' + crypto.randomUUID(); record.year = Number(record.year);
        next.references.push(record); next.reference_ids.push(record.id);
      } else if (kind === 'search') next.search_records.push(record);
      else next.neighbors = [...next.neighbors.filter(item => item.reference_id !== record.reference_id), record];
      await API.request('/writing-skills/digital-governance/prepare', 'POST', {topic:topic(), context:next});
      context = next; commit(kind === 'reference'); references(); evidenceRecords(); el('writingSkillDialog').close();
    });
  });
}

export function initWritingSkill() {
  if (typeof window === 'undefined') return;
  el('writingSkill').addEventListener('change', () => { restore(); commit(); });
  el('closeWritingSkillDialog').addEventListener('click', () => el('writingSkillDialog').close());
  for (const [id,key] of [['skillApproach','approach'],['skillEvidence','evidence_design'],['skillFormat','format'],['skillComparison','comparison_result']]) {
    el(id).addEventListener('change', () => { context[key] = el(id).value; commit(); });
  }
  el('skillReferenceSearch').addEventListener('input', references);
  document.addEventListener('change', event => {
    const ref = event.target.dataset.skillReference;
    const concept = event.target.dataset.skillConcept;
    if (ref) {
      if (event.target.checked && context.reference_ids.length >= 40) { event.target.checked = false; toast('本稿最多选入 40 篇文献。'); return; }
      context.reference_ids = event.target.checked ? [...new Set([...context.reference_ids,ref])] : context.reference_ids.filter(id => id !== ref); commit(true); references();
      document.querySelector(`[data-skill-reference="${CSS.escape(ref)}"]`)?.focus({preventScroll:true});
    }
    if (concept) {
      if (event.target.checked && context.concept_terms.length >= 12) { event.target.checked = false; toast('请先聚焦最多 12 个核心概念。'); return; }
      context.concept_terms = event.target.checked ? [...new Set([...context.concept_terms,concept])] : context.concept_terms.filter(term => term !== concept); commit(); concepts();
      document.querySelector(`[data-skill-concept="${CSS.escape(concept)}"]`)?.focus({preventScroll:true});
    }
  });
  document.addEventListener('click', event => {
    const b = event.target.closest('button'); if (!b) return;
    if (b.dataset.skillAction) void safe(() => addRecord(b.dataset.skillAction));
    if (b.dataset.skillConfirmTopic !== undefined) { commit(true); references(); }
    if (b.dataset.skillRemoveReference) {
      const id = b.dataset.skillRemoveReference;
      context.references = context.references.filter(item => item.id !== id);
      context.reference_ids = context.reference_ids.filter(item => item !== id);
      context.neighbors = context.neighbors.filter(item => item.reference_id !== id);
      commit(); references(); evidenceRecords();
    }
    if (b.dataset.skillRemoveSearch !== undefined) { context.search_records.splice(Number(b.dataset.skillRemoveSearch),1); commit(); evidenceRecords(); }
    if (b.dataset.skillRemoveNeighbor !== undefined) { context.neighbors.splice(Number(b.dataset.skillRemoveNeighbor),1); commit(); evidenceRecords(); }
    if (b.dataset.skillDocument !== undefined) void safe(async () => {
      const source = await API.request('/writing-skills/digital-governance/sources/' + b.dataset.skillDocument);
      dialog(source.path.split('/').at(-1), `<pre class="source-passage">${esc(source.text)}</pre>`);
    });
  });
  document.addEventListener('workspace:restore', restore);
  document.addEventListener('workspace:new', () => { context = empty(); el('skillContext').value = ''; restore(); });
  for (const id of ['topic','writeTopic']) el(id).addEventListener('input', () => { clearTimeout(timer); timer = setTimeout(() => void safe(refreshStatus), 400); });
  void safe(async () => {
    catalog = await API.request('/writing-skills/digital-governance');
    el('skillDocuments').innerHTML = catalog.files.map((item,index) => item.path.endsWith('.md') ? `<button class="text-button" data-skill-document="${index}">${esc(item.path.split('/').at(-1))}</button>` : '').join('');
    restore();
  });
}
