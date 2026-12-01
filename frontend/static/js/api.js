/**
 * api.js — 与后端交互的唯一出口（ES module）。
 * 页面其他模块不直接写 fetch，方便统一处理错误。
 */

export const API = {
  /* ---- 账号（多用户内测）---- */
  async me() {
    return getJSON('/api/v1/auth/me');
  },
  async login(username, password) {
    return sendJSON('/api/v1/auth/login', 'POST', { username, password });
  },
  async logout() {
    return sendJSON('/api/v1/auth/logout', 'POST', {});
  },
  async users() {
    return getJSON('/api/v1/auth/users');
  },
  async registerUser(payload) {
    return sendJSON('/api/v1/auth/register', 'POST', payload);
  },
  async setUserEnabled(userId, enabled) {
    return sendJSON(`/api/v1/auth/users/${encodeURIComponent(userId)}/enabled`, 'POST', { enabled });
  },
  async resetUserPassword(userId, password) {
    return sendJSON(`/api/v1/auth/users/${encodeURIComponent(userId)}/password`, 'POST', { password });
  },
  /* 下载与备份走同一会话 Cookie；401 同样交给登录门处理 */
  async download(path) {
    const response = await fetch('/api/v1' + path);
    notifyUnauthorized(response);
    if (!response.ok) throw new Error(await parseErrorMessage(response, '下载失败'));
    return response.blob();
  },
  async restoreBackup(file) {
    const body = new FormData(); body.append('file', file);
    const response = await fetch('/api/v1/system/restore', { method: 'POST', body });
    notifyUnauthorized(response);
    if (!response.ok) throw new Error(await parseErrorMessage(response, '恢复失败'));
    return response.json();
  },
  request(path, method = 'GET', payload) {
    return method === 'GET' ? getJSON('/api/v1' + path) : sendJSON('/api/v1' + path, method, payload);
  },
  async importSocialSource(body) {
    const response = await fetch('/api/v1/research/social/import', {method:'POST', body});
    notifyUnauthorized(response);
    if (!response.ok) throw new Error(await parseErrorMessage(response, '原文导入失败'));
    return response.json();
  },
  async generate(payload) {
    return postJSON('/api/v1/generate', payload);
  },

  /**
   * 流式运行完整写作链路（SSE /api/v1/generate/stream）。
   * handlers: {onPlan, onDraftDelta}；返回 final 事件载荷（与 generate 相同结构）。
   * error 事件与网络失败抛 Error，消息沿用统一错误格式。
   */
  async generateStream(payload, handlers = {}) {
    return streamSSE('/api/v1/generate/stream', payload, (name, data) => {
      if (name === 'plan' && handlers.onPlan) {
        handlers.onPlan(data);
      } else if (name === 'draft_delta' && handlers.onDraftDelta) {
        handlers.onDraftDelta(data);
      }
    });
  },

  async review(payload) {
    return postJSON('/api/v1/review', payload);
  },

  async learnCorrection(payload) {
    return postJSON('/api/v1/corrections', payload);
  },

  async recentCorrections(limit = 10) {
    return getJSON(`/api/v1/corrections/recent?limit=${limit}`);
  },

  /* 迭代 3 反馈闭环：诊断采纳/驳回事件与词级 diff */
  async issueFeedback(payload) {
    return postJSON('/api/v1/feedback', payload);
  },

  async recentFeedback(limit = 5) {
    return getJSON(`/api/v1/feedback/recent?limit=${limit}`);
  },

  async diffTexts(payload) {
    return postJSON('/api/v1/diff', payload);
  },

  async uploadCorpus(payload) {
    return postJSON('/api/v1/corpus/upload', payload);
  },

  async parseDocument(file, signal, options = {}) {
    const body = new FormData();
    body.append('file', file);
    body.append('save_to_library', String(Boolean(options.saveToLibrary)));
    body.append('keep_original', String(Boolean(options.keepOriginal)));
    const response = await fetch('/api/v1/documents/parse', { method: 'POST', body, signal });
    notifyUnauthorized(response);
    if (!response.ok) throw new Error(await parseErrorMessage(response, `解析失败（HTTP ${response.status}）`));
    return response.json();
  },

  async corpusStats() {
    return getJSON('/api/v1/corpus/stats');
  },

  async clearCorpus() {
    return delJSON('/api/v1/corpus');
  },

  async rewrite(payload) {
    return postJSON('/api/v1/rewrite', payload);
  },

  async write(payload) {
    return postJSON('/api/v1/write', payload);
  },

  /* 逐章流式写作（SSE /api/v1/write/stream，决策 42）。
   * handlers: {onChapterSkipped, onChapterStart, onChapterFinal}；返回 final 载荷
   * （与同步 /write 相同结构），供调用方整体重渲染收尾。 */
  async writeStream(payload, handlers = {}) {
    return streamSSE('/api/v1/write/stream', payload, (name, data) => {
      if (name === 'chapter_skipped' && handlers.onChapterSkipped) {
        handlers.onChapterSkipped(data);
      } else if (name === 'chapter_start' && handlers.onChapterStart) {
        handlers.onChapterStart(data);
      } else if (name === 'chapter_final' && handlers.onChapterFinal) {
        handlers.onChapterFinal(data);
      }
    });
  },

  async exportMarkdown(ast) {
    return postJSON('/api/v1/export/markdown', { ast });
  },

  /* 迭代 3：DOCX 导出为 base64(JSON 契约)，调用方解码后走下载 */
  async exportDocx(ast) {
    const { mode = 'review', formula_format = 'word_native', source_mapping = [], title_text = '', validation_id = '', ...document } = ast;
    return postJSON('/api/v1/export/docx', { ast: document, mode, formula_format, source_mapping, title_text, validation_id });
  },

  /* ---- 第一部分改造：文体目录 / 知识库 / 提示词版本 ---- */
  async catalog() {
    return getJSON('/api/v1/catalog');
  },
  async createCategory(payload) {
    return postJSON('/api/v1/catalog/categories', payload);
  },
  async updateCategory(categoryId, payload) {
    return sendJSON(`/api/v1/catalog/categories/${encodeURIComponent(categoryId)}`, 'PUT', payload);
  },
  async deleteCategory(categoryId) {
    return sendJSON(`/api/v1/catalog/categories/${encodeURIComponent(categoryId)}`, 'DELETE');
  },
  async restoreCategory(categoryId) {
    return postJSON(`/api/v1/catalog/categories/${encodeURIComponent(categoryId)}/restore`, {});
  },
  async kbLibraries(categoryId = '') {
    const query = categoryId ? `?category_id=${encodeURIComponent(categoryId)}` : '';
    return getJSON('/api/v1/kb/libraries' + query);
  },
  async createKbLibrary(payload) {
    return postJSON('/api/v1/kb/libraries', payload);
  },
  async deleteKbLibrary(libraryId) {
    return sendJSON(`/api/v1/kb/libraries/${encodeURIComponent(libraryId)}`, 'DELETE');
  },
  async restoreKbLibrary(libraryId) {
    return postJSON(`/api/v1/kb/libraries/${encodeURIComponent(libraryId)}/restore`, {});
  },
  async purgeKbLibrary(libraryId, confirmName) {
    return postJSON(`/api/v1/kb/libraries/${encodeURIComponent(libraryId)}/purge`, { confirm_name: confirmName });
  },
  async kbItems(libraryId, type = '', status = '') {
    const params = new URLSearchParams();
    if (type) params.set('type', type);
    if (status) params.set('status', status);
    const query = params.toString();
    return getJSON(`/api/v1/kb/libraries/${encodeURIComponent(libraryId)}/items${query ? '?' + query : ''}`);
  },
  async addKbItem(libraryId, type, content) {
    return postJSON(`/api/v1/kb/libraries/${encodeURIComponent(libraryId)}/items`, { type, content });
  },
  async confirmKbItem(itemId) {
    return postJSON(`/api/v1/kb/items/${encodeURIComponent(itemId)}/confirm`, {});
  },
  async rejectKbItem(itemId) {
    return postJSON(`/api/v1/kb/items/${encodeURIComponent(itemId)}/reject`, {});
  },
  async deleteKbItem(itemId) {
    return sendJSON(`/api/v1/kb/items/${encodeURIComponent(itemId)}`, 'DELETE');
  },
  async restoreKbItem(itemId) {
    return postJSON(`/api/v1/kb/items/${encodeURIComponent(itemId)}/restore`, {});
  },
  async purgeKbItem(itemId, confirmName) {
    return postJSON(`/api/v1/kb/items/${encodeURIComponent(itemId)}/purge`, { confirm_name: confirmName });
  },
  async kbTrash() {
    return getJSON('/api/v1/kb/trash');
  },
  async publishSnapshot(libraryId, note) {
    return postJSON(`/api/v1/kb/libraries/${encodeURIComponent(libraryId)}/snapshot`, { note });
  },
  async kbSnapshots() {
    return getJSON('/api/v1/kb/snapshots');
  },
  async copySnapshot(snapshotId, name) {
    return postJSON(`/api/v1/kb/snapshots/${encodeURIComponent(snapshotId)}/copy`, { name });
  },
  async kbTitleCandidates(payload) {
    return postJSON('/api/v1/kb/title-candidates', payload);
  },
  async kbTransition(payload) {
    return postJSON('/api/v1/kb/transition', payload);
  },
  async kbExtract(payload) {
    return postJSON('/api/v1/kb/extract', payload);
  },
  async librarySources() {
    return getJSON('/api/v1/library');
  },
  async formulaEnvironment() {
    return getJSON('/api/v1/kb/formula-environment');
  },
  async promptsOverview() {
    return getJSON('/api/v1/prompts');
  },
  async promptDetail(scope, refId) {
    return getJSON(`/api/v1/prompts/${encodeURIComponent(scope)}/${encodeURIComponent(refId)}`);
  },
  async savePrompt(scope, refId, text) {
    return sendJSON(`/api/v1/prompts/${encodeURIComponent(scope)}/${encodeURIComponent(refId)}`, 'PUT', { text });
  },
  async restorePromptDefault(scope, refId) {
    return postJSON(`/api/v1/prompts/${encodeURIComponent(scope)}/${encodeURIComponent(refId)}/restore-default`, {});
  },
  async adoptPrompt(scope, refId, versionId) {
    return postJSON(`/api/v1/prompts/${encodeURIComponent(scope)}/${encodeURIComponent(refId)}/adopt`, { version_id: versionId });
  },
  async promptDiff(left, right, leftLabel, rightLabel) {
    return postJSON('/api/v1/prompts/diff', { left, right, left_label: leftLabel, right_label: rightLabel });
  },
  async backupPrompts() {
    return getJSON('/api/v1/prompts/backup');
  },
  async restorePrompts(payload) {
    return postJSON('/api/v1/prompts/backup', { payload });
  },

  async artifactTable(payload) {
    return postJSON('/api/v1/artifacts/table', payload);
  },

  async artifactFigure(payload) {
    return postJSON('/api/v1/artifacts/figure', payload);
  },

  async artifactFormula(payload) {
    return postJSON('/api/v1/artifacts/formula', payload);
  },

  async profile() {
    return getJSON('/api/v1/profile');
  },

  async llmStatus() {
    return getJSON('/api/v1/llm/status');
  },

  async genreDetail(type) {
    return getJSON('/api/v1/genres/' + encodeURIComponent(type));
  }
};

let activeJob = null;

export function currentJob() { return activeJob; }

export async function cancelCurrentJob() {
  if (!activeJob) return;
  const id = activeJob.id;
  await API.request(`/tasks/${encodeURIComponent(id)}/cancel`, 'POST', {});
  if (activeJob?.id === id) activeJob.cancelled = true;
}

export async function runDurableTask(kind, payload, handlers = {}, resumeId = null) {
  if (activeJob) throw new Error('请等待当前写作任务结束或先取消。');
  const started = resumeId ? await API.request(`/tasks/${encodeURIComponent(resumeId)}/resume`, 'POST', {}) :
    await API.request('/tasks', 'POST', { kind, payload });
  const job = { id: started.id, cancelled: false, started: Date.now() };
  activeJob = job;
  let cursor = 0;
  document.dispatchEvent(new CustomEvent('task:progress', { detail: { ...job, status: 'queued', stage: '准备写作任务' } }));
  try {
    for (;;) {
      if (job.cancelled) throw new Error('任务已请求停止；已完成章节保留，可稍后继续。当前模型调用仍可能计入用量。');
      const state = await API.request(`/tasks/${encodeURIComponent(job.id)}?after=${cursor}`);
      document.dispatchEvent(new CustomEvent('task:progress', { detail: { ...job, ...state } }));
      for (const event of state.events) {
        cursor = Math.max(cursor, event.sequence);
        if (event.event === 'plan') handlers.onPlan?.(event.data);
        if (event.event === 'draft_delta') handlers.onDraftDelta?.(event.data);
        if (event.event === 'chapter_start') handlers.onChapterStart?.(event.data);
        if (event.event === 'chapter_final') handlers.onChapterFinal?.(event.data);
        if (event.event === 'chapter_skipped') handlers.onChapterSkipped?.(event.data);
      }
      if (state.status === 'completed') return state.result;
      if (['failed', 'cancelled', 'interrupted'].includes(state.status)) throw new Error(state.error || state.stage);
      await new Promise(resolve => setTimeout(resolve, 400));
    }
  } finally {
    if (activeJob === job) activeJob = null;
    document.dispatchEvent(new CustomEvent('task:finished', { detail: { id: job.id } }));
  }
}

/**
 * 解析单个 SSE 帧（"event: 名字\ndata: {...}"）。缺 event 名或 data 非 JSON
 * 时返回 null（调用方跳过残帧），避免半截帧打断渲染。
 */
export function parseSseFrame(frame) {
  let name = '';
  let data = '';
  for (const line of frame.split('\n')) {
    if (line.startsWith('event:')) {
      name = line.slice(6).trim();
    } else if (line.startsWith('data:')) {
      data += line.slice(5).trim();
    }
  }
  if (!name || !data) {
    return null;
  }
  try {
    return { name, data: JSON.parse(data) };
  } catch (err) {
    return null;
  }
}

/**
 * 共享 SSE 读循环（决策 38 generate/stream 与决策 42 write/stream 同构）：
 * 分帧 → parseSseFrame → onEvent(name, data)；error 事件抛 Error，
 * final 事件收集为返回值（缺失视为流中断）。
 */
async function streamSSE(url, payload, onEvent) {
  const res = await fetch(url, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
  notifyUnauthorized(res);
  if (!res.ok) {
    throw new Error(await parseErrorMessage(res, `请求失败（HTTP ${res.status}）`));
  }
  if (!res.body) {
    throw new Error('当前浏览器不支持流式响应');
  }
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';
  let finalData = null;
  const dispatch = (frame) => {
    const parsed = parseSseFrame(frame);
    if (!parsed) return;
    if (parsed.name === 'error') {
      throw new Error((parsed.data.error && parsed.data.error.message) || '流式链路执行失败');
    }
    if (parsed.name === 'final') {
      finalData = parsed.data;
    } else {
      onEvent(parsed.name, parsed.data);
    }
  };
  try {
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      let sep;
      while ((sep = buffer.indexOf('\n\n')) >= 0) {
        const frame = buffer.slice(0, sep);
        buffer = buffer.slice(sep + 2);
        dispatch(frame);
      }
    }
  } catch (err) {
    try { reader.cancel(); } catch (e) { /* 连接已断，忽略 */ }
    throw err;
  }
  if (finalData === null) {
    throw new Error('流式响应中断，未收到最终结果');
  }
  return finalData;
}

/* 统一错误格式：{"error": {"code", "message", "details?"}}；兼容旧版 detail 字段。 */
export async function parseErrorMessage(res, fallback) {
  try {
    const body = await res.json();
    if (body.error) {
      let msg = body.error.message || body.error.code || fallback;
      const details = body.error.details;
      if (Array.isArray(details) && details.length && details[0] && details[0].msg) {
        msg = msg + '（' + details[0].msg + '）';
      }
      return msg;
    }
    if (body.detail !== undefined) {
      return typeof body.detail === 'string' ? body.detail : JSON.stringify(body.detail);
    }
  } catch (e) { /* 保留状态码兜底 */ }
  return fallback;
}

/* 401 统一处理：通知登录门（auth.js 监听），避免各调用点重复分支。 */
function notifyUnauthorized(res) {
  if (res && res.status === 401) {
    document.dispatchEvent(new CustomEvent('auth:expired'));
  }
}

async function postJSON(url, payload) {
  return sendJSON(url, 'POST', payload);
}

async function getJSON(url) {
  const res = await fetch(url);
  notifyUnauthorized(res);
  if (!res.ok) {
    throw new Error(await parseErrorMessage(res, `请求失败（HTTP ${res.status}）`));
  }
  return res.json();
}

async function delJSON(url) {
  const res = await fetch(url, { method: 'DELETE' });
  notifyUnauthorized(res);
  if (!res.ok) {
    throw new Error(await parseErrorMessage(res, `请求失败（HTTP ${res.status}）`));
  }
  return res.json();
}

async function sendJSON(url, method, payload) {
  const res = await fetch(url, {
    method,
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload)
  });
  notifyUnauthorized(res);
  if (!res.ok) {
    throw new Error(await parseErrorMessage(res, `请求失败（HTTP ${res.status}）`));
  }
  return res.json();
}
