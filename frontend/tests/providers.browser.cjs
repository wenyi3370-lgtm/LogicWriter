// Live provider reads through the logged-in UI. Requires an explicitly isolated test server.
const { chromium } = require('playwright');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const base = process.env.LW_TEST_URL || 'http://127.0.0.1:8934';
const output = path.resolve('.agents/provider-followup/browser');
fs.mkdirSync(output, { recursive: true });

(async () => {
  const browser = await chromium.launch({headless: true, executablePath: process.env.LW_BROWSER_EXECUTABLE});
  try {
    const context = await browser.newContext({viewport: {width: 1440, height: 1100}});
    const marker = await context.request.get(base + '/__frontend_test_session');
    assert.ok(marker.ok() && (await marker.json()).isolated, 'Requires isolated test server');
    const page = await context.newPage();
    async function api(route, data) {
      const response = data === undefined ? await context.request.get(base + '/api/v1' + route) :
        await context.request.post(base + '/api/v1' + route, {data});
      assert.ok(response.ok(), route + ' ' + await response.text());
      return response.json();
    }
    await page.goto(base);
    await page.locator('#authUsername').fill('tester');
    await page.locator('#authPassword').fill('tester-pass-1');
    await page.locator('#authSubmit').click();
    await page.locator('#authGate').waitFor({state: 'hidden'});
    const category = await api('/catalog/categories', {genre_id: 'academic', name: '接入实测' + Date.now()});
    await api('/kb/libraries', {category_id: category.id, genre_id: 'academic', name: '真实资料核对库'});
    await page.goto(base + '/?provider_test=' + Date.now() + '#kb', {waitUntil: 'networkidle'});
    await page.locator('#kbCategoryFilter').selectOption(category.id);
    await page.locator('#researchPanel summary').first().click();
    await page.locator('#researchProvider option[value="paper_search_mcp"]').waitFor({state: 'attached'});
    const evidence = [];
    for (const provider of ['paper_search_mcp', 'open_access', 'semantic_scholar']) {
      await page.locator('#researchProvider').selectOption(provider);
      await page.locator('#researchQuery').fill(provider === 'semantic_scholar' ? 'Array programming with NumPy' : '10.1038/s41586-020-2649-2');
      await page.locator('#researchLimit').fill('1');
      await page.locator('#researchStart').click();
      let result;
      await expectPoll(async () => {
        const jobs = await api('/research/jobs?category_id=' + category.id);
        result = jobs.find(j => j.provider === provider);
        return result && ['completed','failed','partial','waiting_auth'].includes(result.status);
      }, 100000);
      assert.equal(result.status, 'completed', JSON.stringify(result.failures));
      const source = await api('/research/sources/' + result.source_ids[0]);
      assert.ok(['abstract','bibliography'].includes(source.content_level));
      if (provider !== 'semantic_scholar') assert.equal(source.title, 'Array programming with NumPy');
      assert.equal(source.verification_status, 'not_verified');
      assert.equal(source.confirmation_status, 'pending');
      if (provider === 'paper_search_mcp') assert.equal(source.bibliographic_metadata.transport, 'mcp');
      if (provider === 'semantic_scholar' && source.provider !== provider) {
        assert.equal(source.provider, 'openalex'); assert.ok(source.warnings.some(w => w.includes('429')));
      }
      await page.locator('#researchRefresh').click();
      await page.locator(`[data-source-preview="${source.id}"]`).click();
      await page.waitForFunction(id => document.getElementById('researchPreview').dataset.sourceId === id, source.id);
      await page.screenshot({path: path.join(output, provider + '.png'), fullPage: true});
      evidence.push({requested_provider: provider, actual_provider: source.provider, title: source.title,
        content_level: source.content_level, text_length: source.text.length, warnings: source.warnings,
        attachments: source.attachments, metadata: source.bibliographic_metadata, job_status: result.status});
      if (provider === 'open_access') {
        const attachment = source.attachments.find(a => a.url === 'https://arxiv.org/pdf/2006.10256');
        assert.ok(attachment, 'OpenAlex must return the actual open preprint location');
        await page.locator(`[data-acquire-url="${attachment.url}"]`).click();
        await page.locator('#researchStart').click();
        let fullJob;
        await expectPoll(async () => {
          fullJob = (await api('/research/jobs?category_id=' + category.id)).find(j => j.provider === 'public_web');
          return fullJob && ['completed','partial','failed','waiting_auth'].includes(fullJob.status);
        }, 120000);
        assert.equal(fullJob.status, 'completed', JSON.stringify(fullJob.failures));
        const full = await api('/research/sources/' + fullJob.source_ids[0]);
        assert.equal(full.content_level, 'full_text');
        assert.ok(full.text.length > 5000 && full.positions.length > 20);
        assert.equal(full.bibliographic_metadata.external_id, source.external_id);
        assert.equal(full.license, attachment.license);
        assert.equal(full.bibliographic_metadata.selected_attachment.version, 'submittedVersion');
        assert.equal(full.confirmation_status, 'pending');
        const original = await context.request.get(base + '/api/v1/research/sources/' + full.id + '/original');
        assert.ok(original.ok() && (await original.body()).subarray(0,4).toString() === '%PDF');
        await page.locator('#researchRefresh').click();
        await page.locator(`[data-source-preview="${full.id}"]`).click();
        await page.waitForFunction(id => document.getElementById('researchPreview').dataset.sourceId === id, full.id);
        await page.screenshot({path:path.join(output, 'open_access_fulltext.png'),fullPage:true});
        evidence.push({requested_provider:'selected_oa_fulltext',actual_provider:full.provider,title:full.title,
          content_level:full.content_level,text_length:full.text.length,positions:full.positions.length,
          url:full.url,license:full.license,version:full.bibliographic_metadata.selected_attachment.version,
          original_pdf:true,confirmation_status:full.confirmation_status,job_status:fullJob.status});
        await page.locator('#researchUrls').fill('');
      }
    }
    fs.writeFileSync(path.join(output, 'results.json'), JSON.stringify(evidence, null, 2));
    console.log('PASS logged-in UI: MCP DOI, OpenAlex OA lookup and selected original PDF, Semantic Scholar or explicit 429 fallback; no automatic confirmation');
  } finally { await browser.close(); }
})().catch(error => { console.error(error); process.exitCode = 1; });

async function expectPoll(check, timeout) {
  const start = Date.now();
  while (Date.now() - start < timeout) {
    if (await check()) return;
    await new Promise(resolve => setTimeout(resolve, 1200));
  }
  throw new Error('Timed out waiting for provider task');
}
