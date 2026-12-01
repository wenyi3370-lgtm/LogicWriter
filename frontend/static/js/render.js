/**
 * render.js — 纯渲染函数。只负责把数据变成 DOM，不发请求、不读业务规则。
 */

const PROVENANCE_LABELS = {
  user_corpus: 'User 个人语料',
  domain_corpus: 'Domain 领域语料',
  general_corpus: 'General 通用学术语料',
  free_generation: 'Free Generation 自由生成'
};

const ARTIFACT_LABELS = {
  figure: '数据图 Figure',
  table: '表格 Table'
};

export function el(id) {
  return document.getElementById(id);
}

export function escapeHtml(str) {
  return String(str)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

/**
 * 客户端传入的 SVG 不受信任，插入 innerHTML 前必须净化：
 * 迭代剥离 script/foreignObject/iframe/use/动画元素、on* 事件属性和全部 href
 * （本服务自产的 SVG 不含这些内容，净化对正常产物无影响）；剥不干净就整体不放行。
 */
export function sanitizeSvg(svg) {
  let out = String(svg || '');
  if (!/<svg[\s>]/i.test(out)) return '';
  let before;
  do {
    before = out;
    out = out
      .replace(/<\s*(script|foreignObject|iframe|object|embed|animate|animatetransform|set|use)[^>]*>[\s\S]*?<\s*\/\s*\1\s*>/gi, '')
      .replace(/<\s*(script|foreignObject|iframe|object|embed|animate|animatetransform|set|use)[^>]*\/?\s*>/gi, '')
      .replace(/\son[a-z]+\s*=\s*("[^"]*"|'[^']*'|[^\s>]+)/gi, '')
      .replace(/\s(href|xlink:href)\s*=\s*("[^"]*"|'[^']*'|[^\s>]+)/gi, '');
  } while (out !== before);
  if (/<\s*(script|foreignObject)/i.test(out) || /\son[a-z]+\s*=/i.test(out)) return '';
  return out;
}

export function renderLogicPlan(plan, discourseFunction) {
  el('steps').innerHTML = plan
    .map((x, i) => `<div class="step"><small>STEP ${i + 1}</small><div>${escapeHtml(x)}</div></div>`)
    .join('');
  el('func').textContent = 'Discourse function: ' + discourseFunction;
}

export function renderCorpusHits(hits) {
  el('corpus').innerHTML = hits
    .map(x => {
      if (x.source === 'user_corpus') {
        return `<div class="corpus">
          <div><b>${escapeHtml(x.phrase)}</b><br><small>来自：${escapeHtml(x.title || '个人文章')} · User Corpus</small></div>
          <div>个人语料</div>
          <div>优先级最高</div>
        </div>`;
      }
      return `<div class="corpus">
        <div><b>${escapeHtml(x.phrase)}</b><br><small>${escapeHtml(x.function)}</small></div>
        <div>演示频次 ${x.frequency}</div>
        <div>${Math.round(x.quality * 100)}分</div>
      </div>`;
    })
    .join('');
}

export function renderDraft(draft) {
  el('draft').textContent = draft;
}

/* LLM 壳：初稿来源标注。llm_error 时明示回退原因，不静默。 */
export function renderDraftSource(data) {
  const chip = el('draftSource');
  chip.style.display = 'inline-block';
  let text = '来源：模板';
  if (data.draft_source === 'llm') {
    text = '来源：模型';
  } else if (data.llm_error && data.llm_error.code) {
    text = '来源：模板（模型失败：' + data.llm_error.code + '）';
  }
  chip.textContent = text;
  if (data.llm_error && data.llm_error.message) {
    chip.setAttribute('title', data.llm_error.message);
  } else {
    chip.removeAttribute('title');
  }
}

function renderIssue(x) {
  return `<div class="issue ${x.level === 'error' ? 'error' : ''}">${escapeHtml(x.message)}</div>`;
}

/* 迭代 3 反馈闭环：generate 结果的诊断条目带采纳/驳回按钮。
 * decisions 由 main.js 持有（index → 'accepted' | 'rejected'），
 * 重渲染（如新一轮 final）时保持已决策状态。Review 卡的纯文本 renderIssue
 * 不受影响——反馈只挂完整写作链路的产出。标签表同时供 editor.js 的建议卡复用。 */
export const ISSUE_TYPE_LABELS = {
  punctuation: '标点', format: '格式', sentence: '句式',
  defensive: '防御性', neologism: '造词', negative_constraint: '负面条件',
  logic: '章节逻辑', fabrication: '事实核对'
};

function renderFeedbackIssue(x, index, decisions) {
  const decision = decisions.get(index);
  const meta = [];
  if (x.type) meta.push(ISSUE_TYPE_LABELS[x.type] || x.type);
  if (x.rule_id) meta.push(x.rule_id);
  if (Number.isInteger(x.start) && Number.isInteger(x.end)) meta.push(`位置 ${x.start}-${x.end}`);
  const action = decision
    ? `<span class="fb-status ${decision === 'accepted' ? 'ok' : 'muted'}">${decision === 'accepted' ? '已采纳' : '已驳回'}</span>`
    : `<button class="ghost fb-btn" type="button" data-issue-index="${index}" data-decision="accept">采纳</button>
       <button class="ghost fb-btn" type="button" data-issue-index="${index}" data-decision="reject">驳回</button>`;
  return `<div class="issue ${x.level === 'error' ? 'error' : ''}${decision ? ' decided' : ''}" data-issue-row="${index}">
    ${escapeHtml(x.message)}
    ${meta.length ? `<div class="issue-meta">${meta.map(escapeHtml).join(' · ')}</div>` : ''}
    <div class="issue-actions">${action}</div>
  </div>`;
}

export function renderLint(lint, decisions = new Map()) {
  el('risk').textContent = lint.risk_score;
  el('issues').innerHTML = lint.issues.length
    ? lint.issues.map((x, i) => renderFeedbackIssue(x, i, decisions)).join('')
    : '<div class="issue" style="background:#ecfdf3;color:#027a48">未发现明显违规。</div>';
}

export function renderReview(result) {
  el('reviewResult').classList.remove('hidden');
  el('reviewRisk').textContent = result.risk_score;
  const blocks = Object.entries(result.categories)
    .map(([key, issues]) => {
      const label = result.category_labels[key] || key;
      const body = issues.length
        ? issues.map(renderIssue).join('')
        : '<div class="issue" style="background:#ecfdf3;color:#027a48">无问题</div>';
      return `<div class="feature"><b>${escapeHtml(label)}</b>${body}</div>`;
    })
    .join('');
  el('reviewIssues').innerHTML = blocks;
}

export function renderFinal(result) {
  el('final').textContent = result.final_text;
  el('edited').value = result.final_text;
}

export function renderProvenance(prov) {
  el('prov').innerHTML = Object.entries(prov)
    .map(([k, v]) => `<div><b>${v}%</b><small>${PROVENANCE_LABELS[k] || k}</small></div>`)
    .join('');
}

export function renderArtifactRequests(requests) {
  const card = el('artifactCard');
  if (!requests || !requests.length) {
    card.classList.add('hidden');
    return;
  }
  card.classList.remove('hidden');
  el('artifacts').innerHTML = requests
    .map(r => `<div class="issue"><b>${ARTIFACT_LABELS[r.type] || r.type}</b>：${escapeHtml(r.intent)}
      <br><small>状态：仅记录请求（request_only），不自动生成。</small></div>`)
    .join('');
}

export function renderLearned(data) {
  const prefs = data.learned_preferences.map(x => '• ' + escapeHtml(x)).join('<br>');
  const removed = data.removed_patterns.length
    ? '<br><br><b>识别出的删除模式：</b> ' + data.removed_patterns.map(escapeHtml).join('、')
    : '';
  el('learned').innerHTML = '<b>本次学习到（已持久化）：</b><br>' + prefs + removed;
}

export function renderRecentCorrections(items) {
  if (!items || !items.length) {
    el('recentCorrections').innerHTML = '尚无记录。';
    return;
  }
  el('recentCorrections').innerHTML = items
    .map(item => `<div class="feature"><b>#${item.id} · ${escapeHtml(item.created_at)}</b>
      <span>${item.learned_preferences.map(escapeHtml).join('；')}</span></div>`)
    .join('');
}

/* 迭代 3 反馈闭环：词级 diff 视图（equal 明文，删红划线、增绿加粗）与最近反馈列表 */
export function renderDiff(result) {
  const sum = result.summary;
  const total = sum.insert_ops + sum.delete_ops + sum.replace_ops;
  if (!total) {
    el('editedDiff').innerHTML = '<div class="hint">两次文本一致，没有差异。</div>';
    return;
  }
  const html = result.segments
    .map(seg => {
      if (seg.op === 'equal') return escapeHtml(seg.original);
      const from = seg.original ? `<span class="del">${escapeHtml(seg.original)}</span>` : '';
      const to = seg.edited ? `<span class="ins">${escapeHtml(seg.edited)}</span>` : '';
      return from + to;
    })
    .join('');
  el('editedDiff').innerHTML =
    `<div class="diffsum">新增 ${sum.chars_added} 字 · 删除 ${sum.chars_removed} 字（共 ${total} 处修改）</div>
     <div class="diffview">${html}</div>`;
}

const FEEDBACK_EVENT_LABELS = { issue_accepted: '采纳', issue_rejected: '驳回' };

export function renderRecentFeedback(items) {
  if (!items || !items.length) {
    el('recentFeedback').innerHTML = '尚无记录。';
    return;
  }
  el('recentFeedback').innerHTML = items
    .slice(0, 5)
    .map(ev => {
      const label = FEEDBACK_EVENT_LABELS[ev.event_type] || ev.event_type;
      const rule = (ev.payload && ev.payload.rule_id) || '';
      const where = [ev.section, ev.document_type].filter(Boolean).join(' · ');
      return `<div class="feature"><b>${escapeHtml(label)} ${escapeHtml(rule)}</b>
        <span>${escapeHtml(where)}${where ? ' · ' : ''}${escapeHtml(ev.created_at)}</span></div>`;
    })
    .join('');
}

export function renderCorpusStats(stats) {
  el('corpusCount').textContent = `${stats.segments} 条`;
}

export function renderCorpusStatus(message) {
  el('corpusStatus').innerHTML = message;
}

export function showResult() {
  el('empty').classList.add('hidden');
  el('out').classList.remove('hidden');
}

/**
 * 长操作（runDemo / runWrite）启动时先在结果区给占位，
 * 成功后由对应 render* 整体覆盖；失败时保留占位 + 顶部错误条说明。
 */
export function renderPending() {
  showResult();
  el('steps').innerHTML = '';
  el('func').textContent = '';
  el('corpus').innerHTML = '<div class="hint">生成中…</div>';
  el('draft').textContent = '生成中…';
  el('risk').textContent = '…';
  el('issues').innerHTML = '';
  el('final').textContent = '生成中…';
  el('prov').innerHTML = '';
  el('draftSource').style.display = 'none';
  el('editedDiff').innerHTML = '';
}

export function showError(message) {
  /* TD-05：错误写到页面顶部的全局错误条（始终可见），不再写进可能隐藏的容器。 */
  const box = el('globalError');
  box.classList.remove('hidden');
  box.innerHTML = `<div class="issue error"><b>出错了：</b>${escapeHtml(message)}</div>`;
}

export function hideError() {
  el('globalError').classList.add('hidden');
}

export function showReviewError(message) {
  el('reviewResult').classList.remove('hidden');
  el('reviewIssues').innerHTML = `<div class="issue error">${escapeHtml(message)}</div>`;
  el('reviewRisk').textContent = '-';
}

export function showCorpusError(message) {
  renderCorpusStatus(`<b style="color:#b42318">上传失败：</b>${escapeHtml(message)}`);
}

/* ---------------- v0.3-v0.7 新增渲染 ---------------- */

export function renderRewrite(result) {
  el('rewriteResult').classList.remove('hidden');
  el('rewriteRiskBefore').textContent = result.before_risk;
  el('rewriteRiskAfter').textContent = result.after_risk;
  el('rewriteCount').textContent = `${result.change_count} 处`;

  const changeLabel = { punctuation: '标点', format: '格式', vocabulary: '词汇', sentence_pattern: '句式', defensiveness: '防御性', logic: '逻辑', fabrication: '事实核对' };
  el('rewriteChanges').innerHTML = result.changes.length
    ? result.changes.map(c => `<div class="change">
        <span class="from">${escapeHtml(String(c.original))}</span> → <span class="to">${escapeHtml(String(c.replaced || '(删除)'))}</span>
        <small>[${changeLabel[c.category] || c.category}] ${escapeHtml(c.reason)} × ${c.count}</small>
      </div>`).join('')
    : '<div class="issue" style="background:#ecfdf3;color:#027a48">本次没有可安全执行的修改。</div>';

  /* 建议制 2.0：风格与禁用词类问题只建议、不自动改稿，逐条列出供人工决定。 */
  const proposals = Array.isArray(result.proposed_changes) ? result.proposed_changes : [];
  const proposalCount = proposals.reduce((sum, p) => sum + (p.count || 0), 0);
  el('rewriteProposalCount').textContent = `${proposalCount} 条`;
  el('rewriteProposals').innerHTML = proposals.length
    ? proposals.map(p => `<div class="change">
        <span class="from">${escapeHtml(String(p.original))}</span>
        <small>[建议 · ${changeLabel[p.category] || p.category}] ${escapeHtml(p.suggestion)} × ${p.count}</small>
      </div>`).join('')
    : '<div class="issue" style="background:#ecfdf3;color:#027a48">没有需要人工判断的修改建议。</div>';

  el('rewriteAfter').textContent = result.text_after;

  /* FE-01：后端 remaining 是 {类别: [issue]} 字典（不是数组），按类别展开渲染。 */
  const remaining = result.remaining || {};
  const remainingEntries = Array.isArray(remaining)
    ? [['', remaining]]
    : Object.entries(remaining).filter(([, issues]) => Array.isArray(issues) && issues.length);
  el('rewriteRemaining').innerHTML = remainingEntries.length
    ? remainingEntries.map(([key, issues]) => {
        const label = changeLabel[key];
        return issues.map(r =>
          `<div class="issue">${label ? `<b>[${escapeHtml(label)}]</b> ` : ''}${escapeHtml(r.message)}</div>`
        ).join('');
      }).join('')
    : '<div class="issue" style="background:#ecfdf3;color:#027a48">无剩余问题。</div>';
}

const WRITE_SECTION_LABELS = {
  literature_review: '文献综述', method: '研究方法', results: '结果',
  discussion: '讨论', limitations: '局限性', research_question: '研究问题'
};

export function setWriteSectionLabels(sections) {
  for (const [id, metadata] of Object.entries(sections)) WRITE_SECTION_LABELS[id] = metadata.label || id;
}

/* 决策 42：单章成稿块（renderWrite 与 writeStream 的 chapter_final 共用）。
 * data-write-section 供 main.js 就地把占位块替换为成稿块。 */
export function renderWriteChapter(name, chain) {
  const risk = chain.lint.risk_score;
  return `<div class="feature" data-write-section="${escapeHtml(name)}"><b>${escapeHtml(WRITE_SECTION_LABELS[name] || name)}
    <span class="chip" style="margin-left:6px">风险 ${risk}</span></b>
    <span>${escapeHtml(chain.final_text)}</span></div>`;
}

export function renderWriteChapterPending(info) {
  return `<div class="feature" data-write-section="${escapeHtml(info.section)}"><b>${escapeHtml(info.label || info.section)}</b>
    <span>生成中…（第 ${info.index}/${info.total} 章）</span></div>`;
}

export function renderWriteSkipped(item) {
  return `<div class="issue">跳过：${escapeHtml(item.message)}</div>`;
}

export function renderWrite(result) {
  el('writeResult').classList.remove('hidden');
  const stats = result.ast.stats;
  const statText = `${stats.section_count} 章 · ${stats.paragraph_count} 段`
    + (stats.artifact_count ? ` · ${stats.artifact_count} 个产物` : '');
  el('writeStats').textContent = statText;

  const names = Object.keys(result.written);
  el('writeSections').innerHTML = names
    .map(name => renderWriteChapter(name, result.written[name]))
    .join('') + (result.skipped_sections.length
    ? result.skipped_sections.map(renderWriteSkipped).join('')
    : '');

  renderAstTree(result.ast);

  el('writeProblems').innerHTML = result.problems.length
    ? result.problems.map(p => `<div class="issue">${escapeHtml(p.message)}</div>`).join('')
    : '<div class="issue" style="background:#ecfdf3;color:#027a48">无一致性问题。</div>';
}

export function renderAstTree(ast) {
  const sections = ast.sections.map(s => {
    const nodes = s.nodes.map(n => {
      if (n.type === 'paragraph') {
        const cite = n.citations.length ? `<span class="tag">引用 [${n.citations.join(',')}]</span>` : '';
        const text = n.text.length > 60 ? n.text.slice(0, 60) + '…' : n.text;
        return `<li>${cite}<span title="${escapeHtml(n.text)}">${escapeHtml(text)}</span></li>`;
      }
      if (n.type === 'table') {
        const rows = (n.artifact.rows || []).slice(0, 3).map(r =>
          `<tr>${r.map(c => `<td>${escapeHtml(c)}</td>`).join('')}</tr>`).join('');
        return `<li><span class="tag">${escapeHtml(n.label)}</span> <b>${escapeHtml(n.artifact.title || '表格')}</b>
          <table class="atable"><thead><tr>${(n.artifact.headers || []).map(h => `<th>${escapeHtml(h)}</th>`).join('')}</tr></thead><tbody>${rows}</tbody></table></li>`;
      }
      if (n.type === 'figure') {
        return `<li><span class="tag">${escapeHtml(n.label)}</span> <b>${escapeHtml(n.artifact.title || '数据图')}</b>
          <div class="asvg" role="img" aria-label="${escapeHtml(n.artifact.title || '数据图')}">${sanitizeSvg(n.artifact.svg)}</div></li>`;
      }
      if (n.type === 'formula') {
        return `<li><span class="tag">${escapeHtml(n.label)}</span>
          <span class="mono">${escapeHtml(n.artifact.formula || '')}</span></li>`;
      }
      return `<li><span class="tag">${escapeHtml(n.type)}</span></li>`;
    }).join('');
    return `<li class="known-${s.known}">
      <span class="tag">section${s.known ? '' : ' · 未知'}</span><b>${escapeHtml(s.section)}</b>
      <ul>${nodes || '<li><i>（空章节）</i></li>'}</ul>
    </li>`;
  }).join('');
  const citations = ast.citations.length
    ? `<li><span class="tag">references</span><b>参考文献 × ${ast.citations.length}</b><ul>${
        ast.citations.map(c => `<li>[${c.id}] ${escapeHtml(c.title || '')}</li>`).join('')
      }</ul></li>`
    : '';
  el('writeAst').innerHTML = `<ul>${sections}${citations}</ul>`;
}

function renderArtifactProblems(container, problems) {
  if (!problems || !problems.length) return '';
  return problems.map(p =>
    `<div class="issue">${escapeHtml(p.message)}</div>`).join('');
}

/* ---------------- v1.0 新增渲染 ---------------- */

export function renderProfile(profile) {
  el('profileCount').textContent = `${profile.total_corrections} 次纠错`;
  el('profileDisliked').innerHTML = profile.disliked_patterns.length
    ? profile.disliked_patterns.map(d =>
        `<div class="feature"><b>${escapeHtml(d.pattern)}</b><span>已删除 ${d.count} 次，个人语料命中时按权重降权</span></div>`).join('')
    : '<div class="hint">还没有用词偏好记录。在成稿页确认修改并选择学习后，这里会逐渐积累你的表达习惯。</div>';
  el('profilePrefs').innerHTML = profile.preferences.length
    ? '<b>累计偏好：</b>' + profile.preferences.map(p =>
        `${escapeHtml(p.preference)}${p.count > 1 ? `（×${p.count}）` : ''}`).join('；')
    : '';
}

export function renderArtifactTableOut(out) {
  el('tableResult').innerHTML = out.artifact.valid
    ? `<h3 class="title" style="margin-top:6px">${escapeHtml(out.artifact.title)}</h3>
       <table class="atable"><thead><tr>${out.artifact.headers.map(h => `<th>${escapeHtml(h)}</th>`).join('')}</tr></thead>
       <tbody>${out.artifact.rows.map(r => `<tr>${r.map(c => `<td>${escapeHtml(c)}</td>`).join('')}</tr>`).join('')}</tbody></table>`
    : `<div class="issue error">表格存在列数问题，未按有效表格渲染：</div>${renderArtifactProblems(el('tableResult'), out.problems)}`;
}

export function renderArtifactFigureOut(out) {
  el('figureResult').innerHTML =
    `<h3 class="title" style="margin-top:6px">${escapeHtml(out.artifact.title)}</h3>
     <div class="asvg" role="img" aria-label="${escapeHtml(out.artifact.title)}">${sanitizeSvg(out.artifact.svg)}</div>`;
}

export function renderArtifactFormulaOut(out) {
  const defs = out.artifact.definitions.map(d =>
    `<div class="symdef"><b>${escapeHtml(d.symbol)}</b><span>${escapeHtml(d.meaning)}</span></div>`).join('');
  const problems = out.problems.length
    ? out.problems.map(p => `<div class="issue">${escapeHtml(p.message)}</div>`).join('')
    : '<div class="issue" style="background:#ecfdf3;color:#027a48">变量定义完整，符号一致。</div>';
  el('formulaResult').innerHTML =
    `<div class="mono" style="margin-top:8px">${escapeHtml(out.artifact.formula)}</div>
     <h3 class="title" style="margin-top:12px">符号表</h3>${defs || '<div class="hint">无定义。</div>'}
     <h3 class="title" style="margin-top:12px">校验结果 ${out.artifact.valid ? '' : '（valid=false）'}</h3>${problems}`;
}
