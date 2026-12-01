import { API } from './api.js';

const el = id => document.getElementById(id);
const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
let sourceId = '';
let referenceSourceId = '';
let confirmedTemplates = [];
let timer;
const category = () => el('kbCategoryFilter').value;
const call = (path, method = 'GET', payload) => API.request('/research' + path, method, payload);
const labels = {queued:'排队',running:'执行中',partial:'部分成功',failed:'失败',waiting_auth:'需要登录或权限',cancelled:'已取消',completed:'完成',interrupted:'服务中断，可恢复'};
const levels = {bibliography:'题录', abstract:'摘要', full_text:'全文', post:'帖子', comment:'评论', subtitle:'字幕', automatic_transcript:'自动转写'};
const parses = {parsed:'解析完成', partial:'部分解析'};
const versions = {publishedVersion:'正式发表版',acceptedVersion:'接收稿',submittedVersion:'投稿稿或预印本'};

async function refresh() {
  if (!category()) return;
  const [jobs, sources, libraries, uploads, adapters] = await Promise.all([
    call('/jobs?category_id=' + encodeURIComponent(category())),
    call('/sources?category_id=' + encodeURIComponent(category())), API.kbLibraries(category()), API.request('/library'), call('/adapters'),
  ]);
  const provider = el('researchProvider');
  for (const adapter of adapters.filter(a => a.actions.length)) {
    if (![...provider.options].some(o => o.value === adapter.id)) {
      const option = document.createElement('option'); option.value = adapter.id; option.textContent = ({open_access:'开放全文定位（输入 DOI）',paper_search_mcp:'学术检索（MCP / Crossref）'})[adapter.id] || adapter.id; provider.appendChild(option);
    }
  }
  el('researchJobs').innerHTML = jobs.map(j => `<p>${esc(j.provider)} · ${esc(labels[j.status])} · 已保存 ${j.source_ids.length} 条 · 检查点 ${j.cursor}
    ${j.failures.map(f => esc(f.message)).join(' ')}
    <button class="text-button" data-job-resume="${esc(j.id)}">恢复</button><button class="text-button" data-job-cancel="${esc(j.id)}">取消</button></p>`).join('');
  el('researchSources').innerHTML = sources.map(s => `<p><button class="text-button" data-source-preview="${esc(s.id)}">${esc(s.title || s.external_id)}</button> · ${esc(s.provider)} · ${esc(levels[s.content_level])} · ${esc(parses[s.parse_status] || s.parse_status)} · 未独立核验 · v${s.version} ${esc((s.warnings || []).join(' '))}</p>`).join('') || '<p class="hint">当前类别还没有暂存资料。</p>';
  const previous = el('researchLibrary').value;
  el('researchLibrary').innerHTML = libraries.map(l => `<option value="${esc(l.id)}">${esc(l.name)}</option>`).join('');
  if (libraries.some(l => l.id === previous)) el('researchLibrary').value = previous;
  el('researchUpload').innerHTML = (uploads.items || []).map(s => `<option value="${esc(s.id)}">${esc(s.payload?.filename || s.filename || s.id)}</option>`).join('');
  clearTimeout(timer);
  if (jobs.some(j => ['queued','running'].includes(j.status)) && location.hash === '#kb') timer = setTimeout(() => safe(refresh)(), 1500);
}

function safe(fn) {
  return async (...args) => { try { await fn(...args); } catch (e) { el('researchStatus').textContent = e.message; } };
}

async function preview(id) {
  sourceId = id;
  el('researchPreview').hidden = true;
  const s = await call('/sources/' + encodeURIComponent(id));
  if (sourceId !== id) return;
  el('researchPreview').hidden = false;
  el('researchPreview').dataset.sourceId = id;
  el('researchPreviewTitle').textContent = s.title;
  el('researchMetadata').textContent = `${s.provider} · ${s.url} · ${s.authors.join('、')} · ${s.publisher || '发布主体未登记'} · ${s.published_at || '发布时间未取得'} · ${levels[s.content_level]} · ${parses[s.parse_status] || s.parse_status} · 未独立核验 · ${s.publication_role === 'unknown' ? '原始发布或转载尚未核对' : s.publication_role}`;
  if (s.source_metadata?.parent_external_id) el('researchMetadata').textContent += ' · 原帖 ' + s.source_metadata.parent_external_id;
  const original = el('researchOriginalLink');
  original.href = '/api/v1/research/sources/' + encodeURIComponent(id) + '/original';
  original.hidden = s.source_metadata?.capture_method !== 'user_copy';
  el('researchText').textContent = (s.warnings || []).join('\n') + '\n' + (s.text || '仅取得题录，没有摘要或全文。');
  const cues = (s.positions || []).filter(p => typeof p.start_seconds === 'number');
  el('researchPositions').innerHTML = cues.length
    ? `<details><summary>查看字幕时间位置（${cues.length} 段）</summary>`
      + cues.slice(0, 100).map(p => `<p>${esc(p.locator)} · ${esc(p.text)}</p>`).join('')
      + (cues.length > 100 ? '<p class="hint">此处展示前 100 段，完整时间位置见原始副本。</p>' : '') + '</details>'
    : '';
  el('researchAttachments').innerHTML = (s.attachments || []).filter(a => a.url).map(a => `<button class="text-button" data-acquire-url="${esc(a.url)}">选择获取 ${esc(a.url)}${a.version ? ' · ' + esc(versions[a.version] || a.version) + ' · ' + esc(a.license || '该版本许可未取得') : ''}</button>`).join('');
  el('researchCandidates').innerHTML = '';
  el('researchComposed').textContent = '';
  await templates();
}

async function templates() {
  const lib = el('researchLibrary').value;
  const items = lib ? await API.kbItems(lib) : [];
  confirmedTemplates = items.filter(i => i.status === 'confirmed' && i.content.type === 'template');
  el('researchTemplate').innerHTML = confirmedTemplates
    .map(i => `<option value="${esc(i.id)}">${esc(i.content.text)}</option>`).join('');
  slotFields();
}

function renderCandidates(items) {
  el('researchCandidates').innerHTML = items.map(i => {
    const confirmed = i.status === 'confirmed';
    const type = ({template:'原句式',word:'词语',material:'资料'})[i.content.type] || i.content.type;
    return `<label class="document-title-option"><input type="checkbox" data-candidate-id="${esc(i.id)}"${confirmed ? ' checked disabled' : ''}>${esc(type)} · ${esc((i.content.text || i.content.term || i.content.title).slice(0,300))} · ${confirmed ? '已确认' : '待确认'}<small>${esc(i.content.source_excerpt || '')}</small></label>`;
  }).join('');
}

function slotFields() {
  const t = confirmedTemplates.find(i => i.id === el('researchTemplate').value);
  const names = [...new Set([...(t?.content.text || '').matchAll(/【([^】]+)】|\{\{([^}]+)\}\}/g)].map(m => m[1] || m[2]))];
  el('researchSlotFields').innerHTML = names.map((name,i) => `<label for="researchSlot${i}">${esc(name)}</label><input id="researchSlot${i}" data-slot-name="${esc(name)}" autocomplete="off">`).join('');
}

function socialFormState() {
  const platform = el('researchSocialPlatform').value;
  const type = el('researchSocialLevel');
  for (const option of type.options) {
    option.disabled = !['youtube','douyin'].includes(platform) && ['subtitle','automatic_transcript'].includes(option.value);
  }
  if ([...type.options].some(option => option.value === type.value && option.disabled)) type.value = 'post';
  const comment = type.value === 'comment';
  el('researchSocialCommentFields').hidden = !comment;
  el('researchSocialComment').disabled = !comment || platform === 'x';
  el('researchSocialParent').disabled = !comment || platform !== 'x';
  el('researchSocialPreview').hidden = !['youtube','reddit','x'].includes(platform) || comment;
  el('researchSocialMetadata').textContent = el('researchSocialPreview').hidden
    ? '从平台取得有权使用的原文后，可导入副本并保留原链接。'
    : '';
}

export function initResearch() {
  if (!el('researchPanel')) return;
  el('researchPanel').addEventListener('toggle', safe(async () => { if (el('researchPanel').open) await refresh(); }));
  el('researchRefresh').addEventListener('click', safe(refresh));
  el('kbCategoryFilter').addEventListener('change', safe(async () => {
    sourceId = ''; el('researchPreview').hidden = true; await refresh();
  }));
  el('researchStart').addEventListener('click', safe(async () => {
    const job = await call('/jobs', 'POST', {category_id:category(), provider:el('researchProvider').value,
      query:el('researchQuery').value, urls:el('researchUrls').value.split('\n').map(v=>v.trim()).filter(Boolean),
      limit:Number(el('researchLimit').value), reference_source_id: referenceSourceId});
    await call('/jobs/' + job.id + '/run', 'POST', {}); await refresh();
  }));
  el('researchJobs').addEventListener('click', safe(async e => {
    const b = e.target.closest('button'); if (!b) return;
    const id = b.dataset.jobResume || b.dataset.jobCancel;
    if (id) { await call('/jobs/' + id + (b.dataset.jobResume ? '/resume' : '/cancel'), 'POST', {}); await refresh(); }
  }));
  el('researchSources').addEventListener('click', safe(async e => {
    const b = e.target.closest('[data-source-preview]'); if (b) await preview(b.dataset.sourcePreview);
  }));
  el('researchAttachments').addEventListener('click', e => {
    const b = e.target.closest('[data-acquire-url]'); if (!b) return;
    el('researchProvider').value = 'public_web'; el('researchUrls').value = b.dataset.acquireUrl;
    referenceSourceId = sourceId;
    el('researchStatus').textContent = '已选链接，点击“检索或获取”取得可访问原文。';
  });
  el('researchUrls').addEventListener('input', () => { referenceSourceId = ''; });
  el('researchImport').addEventListener('click', safe(async () => {
    const s = await call('/sources/from-upload','POST',{category_id:category(), upload_id:el('researchUpload').value}); await refresh(); await preview(s.id);
  }));
  for (const id of ['researchSocialPlatform','researchSocialLevel','researchSocialUrl']) {
    el(id).addEventListener('change', socialFormState);
  }
  socialFormState();
  el('researchSocialPreview').addEventListener('click', safe(async () => {
    const platform = el('researchSocialPlatform').value;
    const link = el('researchSocialUrl').value;
    el('researchSocialMetadata').textContent = '正在查看公开题录…';
    try {
      const info = await call('/social/preview','POST',{platform, original_url:link});
      if (platform !== el('researchSocialPlatform').value || link !== el('researchSocialUrl').value) return;
      el('researchSocialMetadata').textContent = [info.title, info.author, '仅预览题录，未保存'].filter(Boolean).join(' · ');
    } catch (e) {
      if (platform === el('researchSocialPlatform').value && link === el('researchSocialUrl').value) {
        el('researchSocialMetadata').textContent = e.message;
      }
    }
  }));
  el('researchSocialForm').addEventListener('submit', safe(async e => {
    e.preventDefault();
    const data = new FormData(e.currentTarget);
    data.set('category_id', category());
    const button = e.currentTarget.querySelector('button[type=submit]');
    button.disabled = true;
    try {
      const source = await API.importSocialSource(data);
      await refresh();
      if (source.category_id === category()) await preview(source.id);
      el('researchStatus').textContent = '原始副本已暂存，可核对原文并提取候选。';
    } finally {
      button.disabled = false;
    }
  }));
  el('researchExtract').addEventListener('click', safe(async () => {
    const result = await call('/sources/' + sourceId + '/extract','POST',{library_id:el('researchLibrary').value});
    const ids = new Set([result.material_id,...result.candidate_ids]);
    const items = (await API.kbItems(el('researchLibrary').value)).filter(i=>ids.has(i.id));
    renderCandidates(items);
    el('researchStatus').textContent = '来源已保存，候选尚待逐项确认。';
  }));
  el('researchConfirm').addEventListener('click', safe(async () => {
    const ids = [...el('researchCandidates').querySelectorAll('input:checked:not(:disabled)')].map(i=>i.dataset.candidateId);
    if (!ids.length) { el('researchStatus').textContent = '请先勾选已核对的条目。'; return; }
    await call('/sources/' + sourceId + '/confirm','POST',{library_id:el('researchLibrary').value,item_ids:ids});
    const shown = new Set([...el('researchCandidates').querySelectorAll('input')].map(i=>i.dataset.candidateId));
    renderCandidates((await API.kbItems(el('researchLibrary').value)).filter(i=>shown.has(i.id)));
    el('researchStatus').textContent = '所选条目已确认，可进入当前类别受控写作。事实仍未独立核验。'; await templates();
  }));
  el('researchLibrary').addEventListener('change', safe(templates));
  el('researchTemplate').addEventListener('change', slotFields);
  el('researchCompose').addEventListener('click', safe(async () => {
    const slotValues = Object.fromEntries([...el('researchSlotFields').querySelectorAll('input')].map(i=>[i.dataset.slotName,i.value]));
    const result = await call('/compose','POST',{template_id:el('researchTemplate').value, source_id:sourceId,slot_values:slotValues});
    el('researchComposed').dataset.complete = String(result.complete);
    el('researchComposed').innerHTML = `<p><strong>${result.complete ? '表达与来源检查通过' : '仍有缺口'}</strong></p><p>${esc(result.body)}</p>` +
      result.gaps.map(g=>`<p class="hint">${esc(g)}</p>`).join('') +
      result.source_mapping.map(m=>`<details open><summary>第${m.sentence_id}句来源</summary><p>原句式 ${esc(m.original_template)}</p><p>来源 ${esc(m.source_document)} · ${esc(m.source_location)}</p><p>事实槽 ${esc(Object.entries(m.slot_values).map(([k,v])=>k+' = '+v).join('、'))}</p>`
        + Object.entries(m.fact_slot_source_map || {}).filter(([, place]) => place.timed_locations?.length)
          .map(([slot, place]) => `<p>${esc(slot)} · ${esc(place.timed_locations.join('、'))}</p>`).join('')
        + '<p class="hint">固定表达沿用已确认原句式，事实来自本次确认资料，尚未独立核验。</p></details>').join('');
  }));
}
