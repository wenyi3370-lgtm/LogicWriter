/**
 * render.js / api.js 回归测试 — 真实 ES module import，无构建、无依赖。
 * 运行：node frontend/tests/render.test.mjs
 *
 * 覆盖：FE-01（remaining 字典渲染 / 修改清单）、TD-05（全局错误条）、
 * FE-03（escapeHtml 引号转义 / SVG 净化）、api.js 统一错误解析。
 *
 * 加载方式：render.js 顶层无 DOM 访问，先在 globalThis 挂 document 桩再 import；
 * 每组用例前重建桩（换一批全新的元素注册表），与原 vm 方案语义一致。
 */

import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

/* 元素注册表与元素桩：支持 classList 记录、style 与 set/removeAttribute */
const elements = new Map();

function makeEl(id) {
  return {
    id,
    innerHTML: '',
    textContent: '',
    value: '',
    style: {},
    attrs: {},
    classCalls: [],
    classList: {
      add: (c) => elements.get(id).classCalls.push(['add', c]),
      remove: (c) => elements.get(id).classCalls.push(['remove', c]),
      toggle: (c, force) => elements.get(id).classCalls.push(['toggle', c, force]),
    },
    setAttribute: (k, v) => { elements.get(id).attrs[k] = v; },
    removeAttribute: (k) => { delete elements.get(id).attrs[k]; },
  };
}

function freshDocument() {
  elements.clear();
  globalThis.document = {
    getElementById: (id) => {
      if (!elements.has(id)) elements.set(id, makeEl(id));
      return elements.get(id);
    },
  };
}

freshDocument();
const render = await import('../static/js/render.js');
const api = await import('../static/js/api.js');
const editor = await import('../static/js/editor.js');

/* ---------------- renderDraftSource：来源标注与回退原因 ---------------- */

{
  freshDocument();
  render.renderDraftSource({ draft_source: 'llm' });
  const chip = elements.get('draftSource');
  assert.equal(chip.textContent, '来源：模型');
  assert.equal(chip.style.display, 'inline-block');

  render.renderDraftSource({ draft_source: 'template', llm_error: { code: 'timeout', message: '模型服务超时' } });
  assert.match(chip.textContent, /模板（模型失败：timeout）/);
  assert.equal(chip.attrs.title, '模型服务超时');

  render.renderDraftSource({ draft_source: 'template' });
  assert.equal(chip.textContent, '来源：模板');
  assert.equal(chip.attrs.title, undefined);
  console.log('ok: renderDraftSource 标注模型/模板来源与回退原因');
}

/* ---------------- FE-03：escapeHtml 转义引号 ---------------- */

{
  assert.equal(
    render.escapeHtml('<a href="x">\'&</a>'),
    '&lt;a href=&quot;x&quot;&gt;&#39;&amp;&lt;/a&gt;'
  );
  console.log('ok: escapeHtml 转义 < > " \' &');
}

/* ---------------- FE-03：sanitizeSvg 净化客户端 SVG ---------------- */

{
  const clean = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><rect width="10" height="10"/></svg>';
  assert.equal(render.sanitizeSvg(clean), clean, '本服务自产的干净 SVG 不应被改动');

  const evil = '<svg onload="alert(1)"><script>alert(2)</script>' +
    '<a xlink:href="javascript:alert(3)"><text>hi</text></a>' +
    '<foreignObject><body>evil</body></foreignObject></svg>';
  const out = render.sanitizeSvg(evil);
  assert.match(out, /<svg/);
  assert.doesNotMatch(out, /onload|<script|javascript:|foreignObject/i);

  assert.equal(render.sanitizeSvg('不是 svg'), '');
  assert.equal(render.sanitizeSvg(''), '');
  console.log('ok: sanitizeSvg 剥离 script/on*/外链/foreignObject，非 SVG 返回空串');
}

/* ---------------- TD-05：showError 写全局可见错误条 ---------------- */

{
  freshDocument();
  render.showError('请求失败（HTTP 500）');
  const box = elements.get('globalError');
  assert.match(box.innerHTML, /出错了/);
  assert.match(box.innerHTML, /请求失败（HTTP 500）/);
  assert.ok(
    box.classCalls.some(([op, cls]) => op === 'remove' && cls === 'hidden'),
    'showError 必须取消 globalError 的 hidden'
  );
  render.hideError();
  assert.ok(
    box.classCalls.some(([op, cls]) => op === 'add' && cls === 'hidden'),
    'hideError 应重新隐藏 globalError'
  );
  console.log('ok: showError/hideError 使用全局错误条');
}

/* ---------------- FE-01：renderRewrite 的修改清单与剩余问题 ---------------- */

{
  freshDocument();
  render.renderRewrite({
    before_risk: 30,
    after_risk: 12,
    change_count: 2,
    changes: [
      { category: 'defensiveness', original: '在当前口径下', replaced: '', count: 1, reason: '无必要防御性限定', auto: true },
      { category: 'vocabulary', original: '赋能', replaced: '支持', count: 1, reason: '命中替换表', auto: true },
    ],
    text_after: '技术支持治理。',
    /* 后端 rewriter.py 返回的是 {类别: [issue]} 字典，不是数组 */
    remaining: {
      logic: [{ type: 'logic', level: 'warning', message: '结果部分不应主动扩展到局限性' }],
      punctuation: [],
    },
  });

  const changesHtml = elements.get('rewriteChanges').innerHTML;
  assert.match(changesHtml, /在当前口径下/);
  assert.match(changesHtml, /\(删除\)/, '删除类修改显示后端给的 (删除) 标记');
  assert.doesNotMatch(changesHtml, /→ 删除 \(删除\)/, '不再出现「→ 删除 (删除)」');
  assert.match(changesHtml, /赋能/);
  assert.match(changesHtml, /支持/);

  const remainingHtml = elements.get('rewriteRemaining').innerHTML;
  assert.match(remainingHtml, /结果部分不应主动扩展到局限性/, '剩余问题按字典展开渲染');
  assert.match(remainingHtml, /\[逻辑\]/, '剩余问题带类别标签');
  assert.doesNotMatch(remainingHtml, /无剩余问题/);
  console.log('ok: renderRewrite 处理删除/替换清单与字典形 remaining');
}

{
  freshDocument();
  render.renderRewrite({
    before_risk: 0, after_risk: 0, change_count: 0, changes: [],
    text_after: '干净文本。', remaining: {},
  });
  assert.match(elements.get('rewriteChanges').innerHTML, /本次没有可安全执行的修改/);
  assert.match(elements.get('rewriteRemaining').innerHTML, /无剩余问题/, '空字典显示无剩余问题，不再误报有/无');
  console.log('ok: renderRewrite 空结果显示「无剩余问题」');
}

/* ---------------- renderReview / renderAstTree 冒烟 ---------------- */

{
  freshDocument();
  render.renderReview({
    risk_score: 18,
    categories: {
      punctuation: [{ type: 'punctuation', level: 'error', message: '检测到分号。' }],
      logic: [],
    },
    category_labels: { punctuation: 'Punctuation 标点', logic: 'Logic 章节逻辑' },
  });
  assert.match(elements.get('reviewIssues').innerHTML, /检测到分号。/);
  assert.match(elements.get('reviewIssues').innerHTML, /Punctuation 标点/);

  render.renderAstTree({
    sections: [{
      section: 'results', known: true,
      nodes: [
        { type: 'paragraph', text: '正文见表1。', citations: [1] },
        { type: 'figure', label: '图1', artifact: { title: '图', svg: '<svg onload="x(1)"><rect/></svg>' } },
      ],
    }],
    citations: [{ id: 1, title: '某研究' }],
  });
  const astHtml = elements.get('writeAst').innerHTML;
  assert.doesNotMatch(astHtml, /onload/, 'AST 中的 SVG 也要净化');
  assert.match(astHtml, /<svg/);
  console.log('ok: renderReview / renderAstTree 冒烟通过');
}

/* ---------------- api.js：统一错误格式解析 ---------------- */

{
  const fakeRes = (body, ok = false, status = 500) => ({
    ok,
    status,
    json: async () => body,
  });

  /* 新格式：{"error":{code,message,details}} → message（details 首条 msg 拼接） */
  assert.equal(
    await api.parseErrorMessage(
      fakeRes({ error: { code: 'bad_request', message: '参数不合法', details: [{ msg: 'topic 太短' }] } }),
      '兜底文案'
    ),
    '参数不合法（topic 太短）'
  );
  /* message 缺失时回退到 code */
  assert.equal(
    await api.parseErrorMessage(fakeRes({ error: { code: 'not_found' } }), '兜底文案'),
    'not_found'
  );
  /* 旧版 detail 字段兼容 */
  assert.equal(
    await api.parseErrorMessage(fakeRes({ detail: '旧版错误' }), '兜底文案'),
    '旧版错误'
  );
  /* 非 JSON 响应体走状态码兜底 */
  assert.equal(
    await api.parseErrorMessage({ ok: false, status: 502, json: async () => { throw new Error('not json'); } }, '兜底'),
    '兜底'
  );
  console.log('ok: parseErrorMessage 解析统一错误格式并兼容旧 detail');
}

/* ---------------- api.js：SSE 帧解析（generateStream 的分帧依据） ---------------- */

{
  const parsed = api.parseSseFrame('event: draft_delta\ndata: {"text":"制度"}');
  assert.deepEqual(parsed, { name: 'draft_delta', data: { text: '制度' } });

  assert.equal(api.parseSseFrame('data: {"x":1}'), null, '缺 event 名的残帧跳过');
  assert.equal(api.parseSseFrame('event: final\ndata: not-json'), null, 'data 非 JSON 的残帧跳过');
  assert.equal(api.parseSseFrame(''), null, '空帧跳过');
  console.log('ok: parseSseFrame 解析事件帧并跳过残帧');
}

/* ---------------- renderProfile / renderPending 契约锁定 ---------------- */

{
  freshDocument();
  render.renderProfile({
    total_corrections: 2,
    disliked_patterns: [{ pattern: '口径', count: 3 }],
    preferences: [{ preference: '偏好具体数值', count: 1 }],
  });
  assert.equal(elements.get('profileCount').textContent, '2 次纠错');
  assert.match(elements.get('profileDisliked').innerHTML, /口径/);
  assert.match(elements.get('profilePrefs').innerHTML, /偏好具体数值/);
  console.log('ok: renderProfile 消费内层 profile 对象（回归：误传真信封显示 undefined）');
}

{
  freshDocument();
  render.renderPending();
  assert.match(elements.get('draft').textContent, /生成中/);
  assert.match(elements.get('final').textContent, /生成中/);
  assert.ok(
    elements.get('empty').classCalls.some(([op, cls]) => op === 'add' && cls === 'hidden'),
    'renderPending 隐藏空状态卡'
  );
  assert.ok(
    elements.get('out').classCalls.some(([op, cls]) => op === 'remove' && cls === 'hidden'),
    'renderPending 显示结果区'
  );
  console.log('ok: renderPending 长操作占位（成功后由 render* 整体覆盖）');
}

/* ---------------- main.js 冒烟导入：绑定阶段无运行时错误 ---------------- */
/* ---------------- 迭代 3 反馈闭环：renderLint 采纳/驳回按钮与决策态 ---------------- */

{
  freshDocument();
  const lint = {
    risk_score: 24,
    issues: [
      { type: 'defensive', level: 'warning', message: '发现防御性限定「在当前口径下」',
        rule_id: 'defensive:在当前口径下', start: 0, end: 7, suggestion: '删除「在当前口径下」' },
      { type: 'logic', level: 'warning', message: '结果章节不应扩展到局限',
        rule_id: 'logic:results:abcd1234', start: null, end: null, suggestion: null },
    ],
  };
  render.renderLint(lint);
  let html = elements.get('issues').innerHTML;
  assert.match(html, /data-issue-index="0"/);
  assert.match(html, /data-decision="accept"/);
  assert.match(html, /data-decision="reject"/);
  assert.match(html, /defensive:在当前口径下/);
  assert.match(html, /位置 0-7/);
  assert.match(html, /章节逻辑/);
  assert.doesNotMatch(html, /已采纳/, '未决策时不应显示决策态');

  render.renderLint(lint, new Map([[0, 'accepted'], [1, 'rejected']]));
  html = elements.get('issues').innerHTML;
  assert.match(html, /已采纳/);
  assert.match(html, /已驳回/);
  assert.match(html, /decided/);
  console.log('ok: renderLint 诊断条目带采纳/驳回按钮与决策态');

  freshDocument();
  render.renderLint({ risk_score: 0, issues: [{ type: 'sentence', level: 'error',
    message: '<script>alert(1)</script>', rule_id: 'sentence:ai_contrast' }] });
  html = elements.get('issues').innerHTML;
  assert.doesNotMatch(html, /<script>/, 'issue 文本必须转义');
  assert.match(html, /&lt;script&gt;/);
  console.log('ok: renderLint 转义诊断文本');
}

/* ---------------- 迭代 3 反馈闭环：renderDiff 词级差异视图 ---------------- */

{
  freshDocument();
  render.renderDiff({
    segments: [
      { op: 'equal', original: '本次调研覆盖 ', edited: '本次调研覆盖 ',
        original_start: 0, original_end: 7, edited_start: 0, edited_end: 7 },
      { op: 'replace', original: '3,264', edited: '3,872',
        original_start: 7, original_end: 12, edited_start: 7, edited_end: 12 },
      { op: 'equal', original: ' 家企业。', edited: ' 家企业。',
        original_start: 12, original_end: 17, edited_start: 12, edited_end: 17 },
    ],
    summary: { insert_ops: 0, delete_ops: 0, replace_ops: 1, chars_added: 5, chars_removed: 5 },
  });
  const html = elements.get('editedDiff').innerHTML;
  assert.match(html, /<span class="del">3,264<\/span>/);
  assert.match(html, /<span class="ins">3,872<\/span>/);
  assert.match(html, /新增 5 字 · 删除 5 字（共 1 处修改）/);
  console.log('ok: renderDiff 渲染删除/新增标记与摘要');

  freshDocument();
  render.renderDiff({
    segments: [{ op: 'equal', original: '一致文本', edited: '一致文本',
      original_start: 0, original_end: 4, edited_start: 0, edited_end: 4 }],
    summary: { insert_ops: 0, delete_ops: 0, replace_ops: 0, chars_added: 0, chars_removed: 0 },
  });
  assert.match(elements.get('editedDiff').innerHTML, /没有差异/);
  console.log('ok: renderDiff 无差异时给出提示');
}

/* ---------------- 迭代 3 反馈闭环：renderRecentFeedback 事件列表 ---------------- */

{
  freshDocument();
  render.renderRecentFeedback([]);
  assert.match(elements.get('recentFeedback').innerHTML, /尚无记录/);

  render.renderRecentFeedback([
    { id: 2, event_type: 'issue_rejected', section: 'results', document_type: 'academic_paper',
      payload: { rule_id: 'sentence:ai_contrast' }, created_at: '2026-10-11 10:00:00' },
    { id: 1, event_type: 'issue_accepted', section: 'method', document_type: 'academic_paper',
      payload: { rule_id: 'defensive:在当前口径下' }, created_at: '2026-10-11 09:00:00' },
  ]);
  const html = elements.get('recentFeedback').innerHTML;
  assert.match(html, /驳回 sentence:ai_contrast/);
  assert.match(html, /采纳 defensive:在当前口径下/);
  assert.match(html, /results · academic_paper/);
  console.log('ok: renderRecentFeedback 渲染事件类型/规则/场景');
}

/* ---------------- 迭代 3 决策 42：逐章流式渲染与事件分发 ---------------- */

{
  freshDocument();
  const block = render.renderWriteChapter('results', { lint: { risk_score: 12 }, final_text: '正文<b>内容' });
  assert.match(block, /data-write-section="results"/);
  assert.match(block, /结果/, '章节显示名来自 JS 标签表');
  assert.match(block, /风险 12/);
  assert.match(block, /正文&lt;b&gt;内容/, '成稿文本必须转义');
  console.log('ok: renderWriteChapter 渲染单章成稿块并转义');

  freshDocument();
  const pending = render.renderWriteChapterPending({ section: 'method', label: '研究方法', index: 2, total: 3 });
  assert.match(pending, /data-write-section="method"/);
  assert.match(pending, /生成中…（第 2\/3 章）/);
  const skip = render.renderWriteSkipped({
    section: 'x', reason: 'unknown_section', message: '章节 x 不在 academic_paper 的结构定义中，已跳过',
  });
  assert.match(skip, /跳过：章节 x/);
  console.log('ok: renderWriteChapterPending / renderWriteSkipped 渲染占位与跳过');
}

{
  /* writeStream：假 fetch + getReader 分块，验证事件分发与 final 返回
   * （generateStream 与 writeStream 共享同一 SSE 读循环，一并覆盖）。 */
  freshDocument();
  const frames = [
    'event: chapter_skipped\ndata: {"section":"x","reason":"unknown_section","message":"跳过"}\n\n',
    'event: chapter_start\ndata: {"section":"results","label":"实证结果","index":1,"total":1}\n\n',
    'event: chapter_final\ndata: {"section":"results","result":{"final_text":"正文"}}\n\n',
    'event: final\ndata: {"written":{}}\n\n',
  ];
  const encoder = new TextEncoder();
  let chunkIndex = 0;
  globalThis.fetch = async () => ({
    ok: true,
    body: {
      getReader: () => ({
        read: async () => (chunkIndex < frames.length
          ? { done: false, value: encoder.encode(frames[chunkIndex++]) }
          : { done: true, value: undefined }),
      }),
    },
  });
  const seen = [];
  try {
    const final = await api.API.writeStream({}, {
      onChapterSkipped: (d) => seen.push(['skipped', d.section]),
      onChapterStart: (d) => seen.push(['start', d.section]),
      onChapterFinal: (d) => seen.push(['chapterFinal', d.section]),
    });
    assert.deepEqual(seen, [['skipped', 'x'], ['start', 'results'], ['chapterFinal', 'results']]);
    assert.deepEqual(final, { written: {} });
  } finally {
    delete globalThis.fetch;
  }
  console.log('ok: writeStream 分发章节事件并返回 final（共享 SSE 循环）');
}

/* ---------------- 迭代 3 决策 43：编辑器批注与建议自动应用 ---------------- */

{
  const defensiveIssue = { type: 'defensive', level: 'warning', message: '发现防御性限定「在当前口径下」',
    rule_id: 'defensive:在当前口径下', start: 5, end: 11, suggestion: '删除「在当前口径下」' };
  const semiIssue = { type: 'punctuation', level: 'error', message: '发现分号',
    rule_id: 'punctuation:semicolon', start: 4, end: 5, suggestion: '分号改为句号' };
  const sentenceIssue = { type: 'sentence', level: 'warning', message: 'AI 对照句式',
    rule_id: 'sentence:ai_contrast', start: 0, end: 4, suggestion: '改写为直接陈述' };

  assert.ok(editor.canAutoApply(defensiveIssue), '删除类可机械应用');
  assert.ok(editor.canAutoApply(semiIssue), '标点类可机械应用');
  assert.ok(!editor.canAutoApply(sentenceIssue), '语义改写类不可机械应用');
  assert.ok(!editor.canAutoApply({ ...defensiveIssue, start: null }), '无定位不可应用');

  const text = '结果显示，在当前口径下成立；结论。';
  assert.equal(editor.applyIssueToText(text, defensiveIssue), '结果显示，成立；结论。');
  assert.equal(editor.applyIssueToText('结论成立；', semiIssue), '结论成立。');
  console.log('ok: 编辑器机械建议应用（删除/标点替换）与准入判定');
}

{
  const text = '在当前口径下，结论成立。';
  const issues = [
    { type: 'defensive', rule_id: 'defensive:在当前口径下', start: 0, end: 6, message: 'd' },
    { type: 'sentence', rule_id: 'sentence:ai_contrast', start: 3, end: 9, message: 's' },
  ];
  const html = editor.buildAnnotatedHtml(text, issues, new Map([[0, 'accepted']]));
  assert.match(html, /<mark class="anno accepted" data-anno-index="0">在当前口径下<\/mark>/);
  assert.doesNotMatch(html, /data-anno-index="1"/, '与已选区间重叠的批注跳过高亮');
  assert.match(html, /，结论成立。/);

  const escaped = editor.buildAnnotatedHtml('<b>高亮</b>文本',
    [{ type: 'format', rule_id: 'f', start: 0, end: 9, message: 'm' }], new Map());
  assert.match(escaped, /<mark class="anno" data-anno-index="0">&lt;b&gt;高亮&lt;\/b&gt;<\/mark>/);
  console.log('ok: 批注高亮渲染（决策态/重叠跳过/转义）');
}

{
  const defensiveIssue = { type: 'defensive', rule_id: 'defensive:在当前口径下', start: 0, end: 6,
    message: '发现防御性限定', suggestion: '删除「在当前口径下」' };
  const sentenceIssue = { type: 'sentence', rule_id: 'sentence:ai_contrast', start: 0, end: 4,
    message: 'AI 对照句式', suggestion: '改写为直接陈述' };
  const card = editor.renderSuggestionCardHtml([defensiveIssue, sentenceIssue], new Map(), 0);
  assert.match(card, /data-action="apply"/, '机械类建议给应用按钮');
  assert.match(card, /删除「在当前口径下」/);
  const card2 = editor.renderSuggestionCardHtml([defensiveIssue, sentenceIssue], new Map([[1, 'rejected']]), 1);
  assert.doesNotMatch(card2, /data-action="apply"/, '语义类无应用按钮');
  assert.match(card2, /已驳回/);
  console.log('ok: 建议卡按类型给应用按钮与决策态');
}

/* ---------------- main.js 在 import 时集中注册按钮事件并触发三个初始化请求。
 * 用支持任意 id 的元素桩 + 假 fetch 挡掉网络，捕获两类问题：
 * 绑定目标 id 不存在（getElementById 返回 null）与自身 import 清单缺名。 */

{
  const bound = [];
  const markup = readFileSync(new URL('../index.html', import.meta.url), 'utf8');
  const ids = new Set(Array.from(markup.matchAll(/\bid="([^"]+)"/g), match => match[1]));
  const genericEl = (id) => ({
    id,
    addEventListener: (type) => bound.push(`${id}:${type}`),
    value: 'academic_paper',
    classList: { add() {}, remove() {}, toggle() {} },
    innerHTML: '',
    textContent: '',
    options: [],
  });
  globalThis.document = {
    getElementById: (id) => {
      assert.ok(ids.has(id), `实际页面缺少事件或渲染目标: ${id}`);
      return genericEl(id);
    },
    addEventListener: () => {},
    querySelector: () => null,
    querySelectorAll: () => [],
  };
  globalThis.fetch = async (url) => {
    throw new TypeError(`offline test: ${url}`);
  };
  try {
    await import('../static/js/main.js');
  } finally {
    delete globalThis.fetch;
  }
  for (const id of [
    'btnRunDemo', 'btnUploadCorpus', 'btnClearCorpus', 'btnRunReview', 'btnRunRewrite',
    'btnRunWrite', 'btnExportMarkdown', 'btnExportDocx', 'tabTable', 'tabFigure', 'tabFormula',
    'btnRenderTable', 'btnExportTableCsv', 'btnRenderFigure', 'btnExportFigureSvg',
    'btnExportFigurePng', 'btnCheckFormula', 'btnLearn', 'btnDiff', 'issues',
    'btnAnnotateView', 'btnEditMode', 'annotateText', 'suggestionCard', 'doctype',
  ]) {
    assert.ok(
      bound.some((entry) => entry.startsWith(id + ':')),
      `main.js 未绑定事件目标: ${id}`
    );
  }
  console.log('ok: main.js 冒烟导入，24 个绑定目标 + doctype 全部注册事件');
}

{
  freshDocument();
  render.renderRecentFeedback(Array.from({ length: 12 }, (_, i) => ({
    id: i, event_type: 'issue_accepted', section: 'results', document_type: 'academic_paper',
    payload: { rule_id: `rule-${i}` }, created_at: '2026-10-15',
  })));
  const html = elements.get('recentFeedback').innerHTML;
  assert.equal((html.match(/class="feature"/g) || []).length, 5);
  assert.match(html, /rule-4/);
  assert.doesNotMatch(html, /rule-5/);
  console.log('ok: 写作偏好中的最近反馈最多显示 5 条');
}

console.log('\n全部前端渲染回归测试通过。');
