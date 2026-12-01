/** Local document parsing with an editable preview and explicit import target. */
import { API } from './api.js';
import { el } from './render.js';
import { attachSource, flushDraft, navigate, setWriteMode, toast } from './workspace.js';

const MAX_BYTES = 10 * 1024 * 1024;
const LIMITS = { facts: 5000, reviewText: 100000, rewriteText: 100000, userArticles: 50000 };
const ALIASES = {
  literature_review: ['文献综述'], method: ['研究方法', '方法', '数据与方法'],
  results: ['实验结果', '实证结果', '实验实证结果', '研究结果', '结果'],
  discussion: ['讨论'], limitations: ['局限性', '研究局限'], research_question: ['研究问题'],
};
let parsed = null;
let controller = null;
let requestVersion = 0;

function busyWriting() {
  return ['btnRunDemo', 'btnRunWrite'].some(id => el(id).getAttribute('aria-busy') === 'true');
}

function status(message, error = false) {
  el('documentStatus').textContent = message;
  el('documentStatus').classList.toggle('error', error);
}

function cleanHeading(text) {
  return text.replace(/^#{1,6}\s*/, '').replace(/^(?:第[一二三四五六七八九十百\d]+[章节]\s*|[一二三四五六七八九十]+[、.．]\s*|\d+(?:\.\d+)*[、.．]?\s*)/, '')
    .replace(/[\s/／:：]/g, '').trim();
}

function chapterTargets() {
  return Array.from(document.querySelectorAll('#chapterInputs textarea')).map(node => ({
    id: node.id, section: node.dataset.section, label: document.querySelector(`label[for="${node.id}"]`).textContent,
  }));
}

function matchedSections(text) {
  const aliases = new Map();
  for (const chapter of chapterTargets()) {
    for (const name of [chapter.label, ...(ALIASES[chapter.section] || [])]) aliases.set(cleanHeading(name), chapter.id);
  }
  const boundaries = new Set((parsed?.sections || []).map(section => cleanHeading(section.heading)));
  const matches = new Map();
  let current = null;
  let ignored = 0;
  for (const line of text.split('\n')) {
    const key = cleanHeading(line);
    if (aliases.has(key)) { current = aliases.get(key); continue; }
    if (boundaries.has(key) || /^#{1,6}\s+/.test(line)) { current = null; continue; }
    if (current) matches.set(current, (matches.get(current) || '') + line + '\n');
    else ignored += line.trim().length;
  }
  return { matches: new Map(Array.from(matches).map(([id, value]) => [id, value.trim()]).filter(([, value]) => value)), ignored };
}

function mergedText(id, text) {
  const current = el(id).value.trim();
  if (el('documentImportMode').value === 'replace' || !current) return text.trim();
  return current + '\n\n' + text.trim();
}

function corpusText(text) {
  // One imported document is one article. Internal Markdown headings are
  // rendered as plain headings so the corpus uploader does not split it again.
  return '# ' + (parsed.title || '导入文章').replace(/\n/g, ' ') + '\n' + text.replace(/^#{1,6}\s+/gm, '').trim();
}

function importPlan() {
  const text = el('documentPreviewText').value.trim();
  const target = el('documentDestination').value;
  if (!text) return { error: '解析文字为空，请保留需要导入的内容。' };
  if (target === 'multiSections') {
    const { matches, ignored } = matchedSections(text);
    if (!matches.size) return { error: '没有匹配到当前文体的章节标题，请选择一个具体章节导入，或先调整预览中的标题。' };
    const values = Array.from(matches, ([id, value]) => [id, mergedText(id, value)]);
    if (values.some(([, value]) => value.length > 50000)) return { error: '导入后有章节超过 50000 字，请先删减或分批整理材料。' };
    return { values, hint: `匹配到 ${values.length} 个章节。` + (ignored ? `另有 ${ignored} 字未匹配，不会自动导入；请核对预览或改为指定章节。` : '请核对章节内容后确认。') };
  }
  const isCorpus = target === 'userArticles';
  const value = mergedText(target, isCorpus ? corpusText(text) : text);
  const limit = LIMITS[target] || 50000;
  if (value.length > limit) return { error: `导入后共 ${value.length} 字，超过该输入的 ${limit} 字上限。请在预览中删减，或选择其他导入位置。` };
  return { values: [[target, value]], hint: `导入后共 ${value.length} 字，上限 ${limit} 字。` +
    (isCorpus ? '确认后还需点击“加入个人语料库”才会入库。' : '请只将已确认的事实用作写作材料。') };
}

function updatePlan() {
  if (!parsed) return;
  const plan = importPlan();
  el('documentDestinationHint').textContent = plan.error || plan.hint;
  el('documentDestinationHint').classList.toggle('error', Boolean(plan.error));
  el('applyDocumentImport').disabled = Boolean(plan.error);
  const target = el('documentDestination').value;
  el('documentUseTitle').closest('label').hidden = !['facts', 'multiSections'].includes(target) && !target.startsWith('write');
  const count = el('documentPreviewText').value.length;
  el('documentStats').textContent = `${parsed.format.toUpperCase()} · ${count} 字` + (parsed.page_count ? ` · ${parsed.page_count} 页` : '');
}

function openDialog(target) {
  if (busyWriting()) { toast('文稿正在生成，请稍候再导入材料。'); return; }
  controller?.abort();
  requestVersion++;
  parsed = null;
  el('documentPreview').hidden = true;
  el('documentFile').value = '';
  status('尚未选择文档。扫描版 PDF 需要先做 OCR。');
  const select = el('documentDestination');
  select.replaceChildren();
  const options = [['facts', '单章写作 · 事实材料'], ['multiSections', '多章写作 · 按标题匹配章节'],
    ...chapterTargets().map(chapter => [chapter.id, '多章写作 · ' + chapter.label]),
    ['reviewText', '检查与润色 · 待检查文本'], ['rewriteText', '检查与润色 · 待修改文本'], ['userArticles', '个人语料库 · 文章内容']];
  for (const [value, label] of options) select.add(new Option(label, value));
  select.value = options.some(([value]) => value === target) ? target : 'facts';
  el('documentImportMode').value = 'append';
  el('documentUseTitle').checked = !el(target === 'facts' ? 'topic' : 'writeTopic').value.trim();
  el('documentDialog').showModal();
}

async function chooseFile(file) {
  if (!file) return;
  controller?.abort();
  const version = ++requestVersion;
  parsed = null;
  el('documentPreview').hidden = true;
  el('documentFile').value = '';
  if (!/\.(pdf|docx|txt|md)$/i.test(file.name)) { status('支持 PDF、Word（.docx）、TXT 和 Markdown。旧版 .doc 请另存为 .docx。', true); return; }
  if (!file.size) { status('这个文件为空，请选择有内容的文档。', true); return; }
  if (file.size > MAX_BYTES) { status('文件超过 10 MB，请拆分或压缩后上传。', true); return; }
  controller = new AbortController();
  status(`正在本机解析 ${file.name}…`);
  el('documentDrop').setAttribute('aria-busy', 'true');
  try {
    const result = await API.parseDocument(file, controller.signal, {
      saveToLibrary: el('saveDocumentLibrary').checked, keepOriginal: el('keepDocumentOriginal').checked,
    });
    if (version !== requestVersion || !el('documentDialog').open) return;
    parsed = result;
    el('documentFilename').textContent = result.filename;
    el('documentWarnings').textContent = result.warnings.join(' ');
    el('documentPreviewText').value = result.text;
    el('documentPreview').hidden = false;
    status('解析完成。请核对文字与导入位置，再确认导入。');
    updatePlan();
  } catch (error) {
    if (version === requestVersion && error.name !== 'AbortError') status(error.message, true);
  } finally {
    if (version === requestVersion) el('documentDrop').removeAttribute('aria-busy');
  }
}

function applyImport() {
  if (!parsed || busyWriting()) return;
  const plan = importPlan();
  if (plan.error) { status(plan.error, true); return; }
  const target = el('documentDestination').value;
  if (parsed.source_id) attachSource(parsed.source_id, target);
  const route = ['reviewText', 'rewriteText'].includes(target) ? 'review' : target === 'userArticles' ? 'corpus' : 'write';
  for (const [id, value] of plan.values) {
    el(id).value = value;
    el(id).dispatchEvent(new Event('input', { bubbles: true }));
  }
  if (route === 'write') {
    setWriteMode(target === 'facts' ? 'single' : 'multi');
    if (el('documentUseTitle').checked) el(target === 'facts' ? 'topic' : 'writeTopic').value = parsed.title;
    flushDraft();
  }
  if (target === 'reviewText' || target === 'rewriteText') {
    document.querySelector(`[data-review-mode="${target === 'reviewText' ? 'review' : 'rewrite'}"]`).click();
  }
  el('documentDialog').close();
  navigate(route);
  el(plan.values[0][0]).focus();
  toast(route === 'corpus' ? '文档已填入文章内容，确认后可加入语料库。' : '文档内容已导入，可以继续编辑。');
}

export function initDocumentUpload() {
  if (typeof window === 'undefined') return;
  document.addEventListener('click', event => {
    const trigger = event.target.closest('[data-import-document]');
    if (trigger) openDialog(trigger.dataset.importDocument);
  });
  el('documentFile').addEventListener('change', event => chooseFile(event.target.files[0]));
  const drop = el('documentDrop');
  drop.addEventListener('dragover', event => { event.preventDefault(); drop.classList.add('dragging'); });
  drop.addEventListener('dragleave', () => drop.classList.remove('dragging'));
  drop.addEventListener('drop', event => {
    event.preventDefault(); drop.classList.remove('dragging');
    if (event.dataTransfer.files.length !== 1) { status('请一次导入一个文档。', true); return; }
    void chooseFile(event.dataTransfer.files[0]);
  });
  for (const id of ['closeDocumentDialog', 'cancelDocumentImport']) el(id).addEventListener('click', () => el('documentDialog').close());
  el('documentDialog').addEventListener('close', () => {
    controller?.abort(); requestVersion++; parsed = null;
    drop.removeAttribute('aria-busy');
  });
  el('documentDialog').addEventListener('click', event => {
    if (event.target === el('documentDialog')) {
      const rect = el('documentDialog').getBoundingClientRect();
      if (event.clientX < rect.left || event.clientX > rect.right || event.clientY < rect.top || event.clientY > rect.bottom) el('documentDialog').close();
    }
  });
  el('documentDestination').addEventListener('change', updatePlan);
  el('documentImportMode').addEventListener('change', updatePlan);
  el('saveDocumentLibrary').addEventListener('change', () => {
    el('keepDocumentOriginal').disabled = !el('saveDocumentLibrary').checked;
    if (!el('saveDocumentLibrary').checked) el('keepDocumentOriginal').checked = false;
  });
  el('documentPreviewText').addEventListener('input', updatePlan);
  el('applyDocumentImport').addEventListener('click', applyImport);
  document.addEventListener('document:source', event => {
    openDialog('facts'); parsed = { ...event.detail, source_id: event.detail.id };
    el('documentFilename').textContent = parsed.filename;
    el('documentPreviewText').value = parsed.text;
    el('documentWarnings').textContent = parsed.warnings.join(' ');
    el('documentPreview').hidden = false;
    status('已从资料库打开，请核对导入位置。'); updatePlan();
  });
}
