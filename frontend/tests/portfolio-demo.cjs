// Reproducible demo using the real app and a temporary database. No provider key.
const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
const path = require('node:path');
const { chromium } = require('playwright');

const base = process.env.LW_TEST_URL || 'http://127.0.0.1:8915';
const root = path.resolve(__dirname, '../..');
const out = path.resolve(process.env.LW_DEMO_OUTPUT || path.join(root, '.agents/portfolio/demo'));
const record = process.argv.includes('--record');
const prepareTrial = process.argv.includes('--prepare-trial');
const pace = record ? 12000 : 0;

async function caption(page, text, anchor) {
  console.log(text);
  if (anchor) await page.locator(anchor).scrollIntoViewIfNeeded();
  if (!record) return;
  await page.evaluate(value => {
    let overlay = document.getElementById('demo-caption');
    if (!overlay) {
      overlay = document.createElement('div');
      overlay.id = 'demo-caption';
      overlay.style.cssText = 'position:fixed;bottom:16px;left:50%;transform:translateX(-50%);z-index:9999;'
        + 'background:#201936;color:white;padding:12px 24px;border-radius:8px;'
        + 'font:600 20px sans-serif;white-space:nowrap;pointer-events:none';
      document.body.append(overlay);
    }
    overlay.textContent = value;
  }, text);
  await new Promise(resolve => setTimeout(resolve, pace));
}

async function run() {
  await fs.mkdir(out, {recursive: true});
  const material = await fs.readFile(path.join(root, 'docs/portfolio/demo-material.txt'), 'utf8');
  const [title, ...lines] = material.trim().split(/\r?\n/).filter(Boolean);
  const browser = await chromium.launch({headless: true, executablePath: process.env.LW_BROWSER_EXECUTABLE});
  const context = await browser.newContext({
    viewport: {width: 1440, height: 1000}, locale: 'zh-CN',
    ...(record ? {recordVideo: {dir: out, size: {width: 1440, height: 1000}}} : {}),
  });
  let page;
  try {
    const marker = await context.request.get(base + '/__frontend_test_session');
    assert.ok(marker.ok() && (await marker.json()).isolated, 'Use the isolated demo/test server.');
    async function api(route, options) {
      const response = await context.request.fetch(base + '/api/v1' + route, options);
      assert.ok(response.ok(), route + ' ' + await response.text());
      return response.json();
    }
    const post = (route, data) => api(route, {method: 'POST', data});
    await post('/auth/login', {username: 'tester', password: 'tester-pass-1'});
    const cat = await post('/catalog/categories', {genre_id: 'institutional', name: '政务服务演示 ' + Date.now()});
    const lib = await post('/kb/libraries', {category_id: cat.id, genre_id: 'institutional', name: '演示专用知识库'});
    page = await context.newPage();
    const errors = [];
    page.on('pageerror', error => errors.push(error.message));
    await page.goto(base + '/#library', {waitUntil:'networkidle'});
    await caption(page, 'LogicWriter · 从资料到可追溯的 Word 文稿（合成演示材料）');
    await page.locator('[data-view="library"] [data-import-document]').click();
    await page.locator('#keepDocumentOriginal').check();
    await page.locator('#documentFile').setInputFiles({
      name: '政务服务简报.txt', mimeType: 'text/plain', buffer: Buffer.from(material),
    });
    await page.locator('#documentPreview').waitFor();
    await caption(page, '上传材料，预览系统解析的正文', '#documentPreview');
    await page.locator('#applyDocumentImport').click();
    await page.locator('[data-nav="kb"]').click();
    await page.locator('#kbCategoryFilter').selectOption(cat.id);
    await page.locator('#researchPanel summary').first().click();
    await page.getByText('导入已上传材料', {exact: true}).click();
    await page.locator('#researchUpload option').filter({hasText: '政务服务简报'}).waitFor({state: 'attached'});
    await page.locator('#researchImport').click();
    await page.locator('#researchPreview').waitFor();
    const sourceId = await page.locator('#researchPreview').getAttribute('data-source-id');
    const source = await api('/research/sources/' + sourceId);
    await caption(page, '导入当前分类。原文、解析状态和待核验状态分开保存', '#researchPreviewTitle');
    await page.locator('#researchLibrary').selectOption(lib.id);
    await page.locator('#researchExtract').click();
    await page.locator('#researchCandidates input').first().waitFor();
    const items = await api('/kb/libraries/' + lib.id + '/items');
    const templates = lines.map(line => items.find(i => i.content.type === 'template' && i.content.source_excerpt === line));
    const document = items.find(i => i.content.type === 'material');
    const word = items.find(i => i.content.type === 'word');
    assert.ok(templates.every(Boolean) && document && word);
    assert.ok(items.every(item => item.status === 'pending'));
    await caption(page, '系统提取条目。原句式、词语和资料先处于待确认状态', '#researchCandidates');
    for (const item of [...templates, document, word]) {
      await page.locator(`[data-candidate-id="${item.id}"]`).check();
    }
    await page.locator('#researchConfirm').click();
    await page.locator('#researchStatus').filter({hasText: '所选条目已确认'}).waitFor();
    await caption(page, '核对原文后，确认本次要用的资料和原句式', '#researchConfirm');
    await page.locator('#researchPreview details summary').click();
    await page.locator('#researchTemplate').selectOption(templates[1].id);
    await page.locator('#researchSlotFields input').fill('68%');
    await page.locator('#researchCompose').click();
    await page.locator('#researchComposed[data-complete="true"]').waitFor();
    assert.match(await page.locator('#researchComposed').textContent(), /68%/);
    const composed = await post('/research/compose', {
      template_id: templates[1].id, source_id: sourceId, slot_values: {百分比: '68%'},
    });
    assert.equal(composed.body, lines[1]);
    await caption(page, '试写时填入原文已有的数值，逐句显示原句式和原文位置', '#researchComposed');

    // Seed a real saved manuscript using the four confirmed source sentences.
    const titleTemplate = await post('/kb/libraries/' + lib.id + '/items', {
      type: 'template', content: {kind: 'institution_title', text: title, source_title: source.title, source_location: '原文标题'},
    });
    await post('/kb/items/' + titleTemplate.id + '/confirm', {});
    const documentType = 'institution_publicity';
    const sections = ['news_lead', 'main_body', 'background', 'closing'].map((id, index) => ({
      id, text: index === 1 ? composed.body : lines[index],
    }));
    const {ast} = await post('/manuscripts/compose', {document_type: documentType, sections});
    const chapters = Object.fromEntries(sections.map(section => [section.id, section.text]));
    const id = 'portfolio-demo-' + Date.now();
    await api('/manuscripts/' + id, {method: 'PUT', data: {payload: {
      kind: 'multi', title, payload: {category_id: cat.id, document_type: documentType, sections: chapters},
      data: {document_type: documentType, ast, written: {}, skipped_sections: [], problems: []},
      form: {mode: 'multi', fields: {doctype: 'institutional', writeTopic: title}, chapters: {[documentType]: chapters}},
    }}});
    await page.goto(base + '/?portfolio=#drafts', {waitUntil: 'networkidle'});
    await page.locator(`#allDrafts [data-draft-id="${id}"]`).click();
    await page.waitForFunction(id => document.getElementById('writeCategory').value === id, cat.id);
    await page.locator('#writeExport summary').click();
    await page.locator('#btnCheckDocument').click();
    await page.locator('#writeSourceCheck').filter({hasText: '当前来源检查通过'}).waitFor();
    await caption(page, '打开已保存文稿，检查标题、正文和事实来源', '#writeSourceCheck');
    const [download] = await Promise.all([
      page.waitForEvent('download'), page.locator('#btnExportDocxFinal').click(),
    ]);
    await download.saveAs(path.join(out, 'demo-verified.docx'));
    await caption(page, '校验通过后，下载附有来源的 Word 稿', '#writeSourceCheck');
    if (prepareTrial) {
      assert.deepEqual(errors, []);
      console.log('Trial draft is ready: ' + title + ' (' + id + ')');
      return;
    }
    await page.locator('[data-edit-section="main_body"]').fill(lines[1].replace('68%', '93%'));
    await caption(page, '将 68% 改为原文没有提供的 93%', '[data-edit-section="main_body"]');
    if (!(await page.locator('#btnCheckDocument').isVisible())) {
      await page.locator('#writeExport summary').click();
    }
    await page.locator('#btnCheckDocument').click();
    await page.locator('#writeSourceCheck').filter({hasText: '来源未核实'}).waitFor({timeout: 10000});
    const [blocked] = await Promise.all([
      page.waitForResponse(response => response.url().endsWith('/api/v1/export/docx')),
      page.locator('#btnExportDocxFinal').click(),
    ]);
    assert.equal(blocked.status(), 409, 'Edited manuscript should be blocked');
    await page.locator('#writeSourceCheck').filter({hasText: '来源未核实'}).waitFor();
    await caption(page, '重新核对时发现无来源的数字，终稿导出被拦截', '#writeSourceCheck');
    assert.deepEqual(errors, []);
    await fs.writeFile(path.join(out, 'demo-result.json'), JSON.stringify({
      isolated: true, fixture: 'synthetic', external_model: false, confirmation: true,
      composed_value: '68%', docx_downloaded: true, unsupported_edit: '93%', final_export_status: 409,
    }, null, 2) + '\n');
    console.log('PASS: upload, confirmation, controlled composition, Word download, edited claim blocked');
  } catch (error) {
    if (page) {
      const status = await page.locator('#globalError, #writeSourceCheck, #saveIndicator').allTextContents();
      console.error('Visible check status:', status);
      await page.screenshot({path: path.join(out, 'demo-failure.png')});
    }
    throw error;
  } finally {
    const video = page?.video();
    await context.close();
    if (video) await video.saveAs(path.join(out, 'logicwriter-demo.webm'));
    await browser.close();
  }
}

run().catch(error => { console.error(error); process.exitCode = 1; });
