// Real public acquisition against an isolated database, with explicit test-user confirmation.
const { chromium } = require('playwright');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const base = process.env.LW_TEST_URL || 'http://127.0.0.1:8927';
const academic = process.env.LW_RESEARCH_KIND === 'academic';
const output = path.resolve(__dirname, academic ? '../../.agents/part2/browser-academic' : '../../.agents/part2/browser');
fs.mkdirSync(output, { recursive: true });
let activeBrowser;
let activePage;

(async () => {
  const browser = await chromium.launch({ headless: true, executablePath: process.env.LW_BROWSER_EXECUTABLE });
  activeBrowser = browser;
  const context = await browser.newContext({ viewport: { width: 1440, height: 1100 }, locale: 'zh-CN' });
  const marker = await context.request.get(base + '/__frontend_test_session');
  assert.ok(marker.ok() && (await marker.json()).isolated, 'Requires isolated test server');
  const page = await context.newPage();
  activePage = page;
  const errors = [];
  page.on('pageerror', e => errors.push(e.message));
  async function api(route, payload) {
    const r = payload === undefined ? await context.request.get(base + '/api/v1' + route) :
      await context.request.post(base + '/api/v1' + route, { data: payload });
    assert.ok(r.ok(), route + ' ' + await r.text());
    return r.json();
  }
  await page.goto(base, { waitUntil: 'networkidle' });
  await page.locator('#authUsername').fill('tester');
  await page.locator('#authPassword').fill('tester-pass-1');
  await page.locator('#authSubmit').click();
  await page.locator('#authGate').waitFor({ state: 'hidden' });
  const genre = academic ? 'academic' : 'institutional';
  const category = await api('/catalog/categories', { genre_id: genre, name: '真实公开资料测试' + Date.now() });
  const library = await api('/kb/libraries', { category_id: category.id, genre_id: genre, name: '公开资料试用库' });
  // A hash-only navigation reuses a catalog loaded before API-created test data.
  await page.goto(base + '/?research_e2e=' + Date.now() + '#kb', { waitUntil: 'networkidle' });
  await page.locator('#kbCategoryFilter option[value="' + category.id + '"]').waitFor({ state: 'attached' });
  await page.locator('#kbCategoryFilter').selectOption(category.id);
  await page.locator('#researchPanel summary').first().click();
  await page.locator('#researchLibrary option[value="' + library.id + '"]').waitFor({state:'attached'});
  await page.locator('#researchProvider').selectOption(academic ? 'crossref' : 'public_web');
  if (academic) await page.locator('#researchQuery').fill('数字化转型背景下基层政府公共服务能力提升路径研究');
  else await page.locator('#researchUrls').fill('https://www.gov.cn/zhengce/content/2022-06/23/content_5697299.htm');
  await page.locator('#researchLimit').fill('1');
  await page.locator('#researchStart').click();
  let sourceButton = page.locator('#researchSources [data-source-preview]').filter({ hasText: academic ? '基层政府' : '数字政府' }).first();
  await sourceButton.waitFor({ timeout: 90000 });
  if (academic) {
    await sourceButton.click();
    await page.locator('#researchAttachments [data-acquire-url]').first().click();
    await page.locator('#researchStart').click();
    sourceButton = page.locator('#researchSources p').filter({ hasText: '全文' }).locator('[data-source-preview]').first();
    try { await sourceButton.waitFor({ timeout: 120000 }); }
    catch (error) {
      const jobs = await api('/research/jobs?category_id=' + category.id);
      if (jobs.some(j => j.provider === 'public_web' && j.status === 'completed')) {
        await page.locator('#researchRefresh').click();
        await sourceButton.waitFor({timeout:10000});
      } else {
      const failed = jobs.find(j => j.provider === 'public_web' && j.status === 'failed' &&
        j.failures.every(f => ['network_error','http_error'].includes(f.code)));
      if (!failed) throw error;
      await page.locator(`[data-job-resume="${failed.id}"]`).click();
      await sourceButton.waitFor({timeout:90000});
      }
    }
  }
  const sourceId = await sourceButton.getAttribute('data-source-preview');
  await sourceButton.click();
  await page.locator('#researchText').filter({ hasText: academic ? '公共服务' : '国务院' }).waitFor();
  await page.locator('#researchLibrary').selectOption(library.id);
  await page.locator('#researchExtract').click();
  await page.locator('#researchCandidates input').first().waitFor();
  const items = await api('/kb/libraries/' + library.id + '/items');
  const material = items.find(i => i.content.type === 'material');
  const template = items.find(i => i.content.type === 'template' && i.content.kind === 'body' && i.content.text.endsWith('。'));
  const word = items.find(i => i.content.type === 'word');
  if (academic && !template) {
    assert.ok(material && word && items.every(i => i.status === 'pending'));
    const record = await api('/research/sources/' + sourceId);
    assert.equal(record.content_level, 'full_text');
    assert.ok(record.bibliographic_metadata.external_id && record.authors.length);
    await page.screenshot({path:path.join(output,'paper-preview-pending-review.png'),fullPage:true});
    const source = Object.fromEntries(['id','title','url','external_id','authors','publisher','published_at',
      'content_level','parse_status','reading_status','verification_status','raw_hash','content_hash','version',
      'bibliographic_metadata'].map(k=>[k,record[k]]));
    fs.writeFileSync(path.join(output,'evidence.json'),JSON.stringify({source, candidates:items.length,
      controlled_writing:'not_exercised_for_this_paper', reason:'PDF 分行候选需要人工筛选和标注正文原句式。尚未确认这些表达。'},null,2));
    console.log('PASS actual Crossref search -> selected open PDF -> linked metadata -> preview -> pending candidates; paper expressions still require human review');
    await browser.close(); return;
  }
  assert.ok(template && material && word, 'Actual source produces traceable pending candidates');
  assert.ok(items.every(i => i.status === 'pending'));
  for (const i of [material, template, word]) await page.locator(`[data-candidate-id="${i.id}"]`).check();
  await page.locator('#researchConfirm').click();
  await page.locator('#researchStatus').filter({ hasText: '所选条目已确认' }).waitFor();
  await page.locator('#researchPreview details summary').click();
  await page.locator('#researchTemplate').selectOption(template.id);
  const names = [];
  const pattern = template.content.text.split(/【([^】]+)】/).map((s, i) => {
    if (i % 2) { names.push(s); return '(.+?)'; }
    return s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  }).join('');
  const matched = template.content.source_excerpt.match(new RegExp('^' + pattern + '$'));
  assert.ok(matched, 'Candidate returns to exact original excerpt');
  const values = Object.fromEntries(names.map((n, i) => [n, matched[i + 1]]));
  for (const [name, value] of Object.entries(values)) await page.locator(`[data-slot-name="${name}"]`).fill(value);
  await page.locator('#researchCompose').click();
  await page.waitForFunction(() => document.getElementById('researchComposed').dataset.complete === 'true');
  const composed = await api('/research/compose', {template_id:template.id,source_id:sourceId,slot_values:values});
  assert.ok((await page.locator('#researchComposed').textContent()).includes(composed.body));
  assert.equal(composed.complete, true, JSON.stringify(composed.gaps));
  assert.ok(composed.source_mapping[0].source_location.includes('字符'));
  await page.screenshot({ path: path.join(output, 'source-to-controlled-writing.png'), fullPage: true });
  const second = await api('/catalog/categories', { genre_id: genre, name: '隔离类别' + Date.now() });
  assert.deepEqual(await api('/research/sources?category_id=' + second.id), []);
  const again = await api('/research/sources/' + sourceId + '/extract', { library_id: library.id });
  assert.equal((await api('/kb/libraries/' + library.id + '/items')).length, items.length);
  const backup = await context.request.get(base + '/api/v1/system/backup');
  assert.ok(backup.ok());
  fs.writeFileSync(path.join(output, 'workspace.sqlite3'), await backup.body());
  const record = await api('/research/sources/' + sourceId);
  fs.writeFileSync(path.join(output, 'evidence.json'), JSON.stringify({
    source: { id: sourceId, title: record.title, url: record.url, content_hash: record.content_hash,
      raw_hash: record.raw_hash, content_level: record.content_level, parse_status: record.parse_status,
      reading_status: record.reading_status, verification_status: record.verification_status,
      publication_role: record.publication_role, characters: record.text.length },
    candidates: items.length, confirmed_selection: [material.id, template.id, word.id],
    composed, repeated_import: again, errors,
    note: '隔离测试账号通过界面确认真实公开资料。此操作不是材料所有者的正式人工评审，也不是模型选型验收。'
  }, null, 2));
  assert.deepEqual(errors, []);
  console.log('PASS real public source -> preview -> pending -> explicit confirmation -> controlled writing -> sources; category isolation; duplicate import; backup');
  await browser.close();
})().catch(async e => {
  console.error(e);
  if (activePage) {
    await activePage.screenshot({path:path.join(output,'failure.png'),fullPage:true}).catch(()=>{});
    fs.writeFileSync(path.join(output,'failure.txt'),await activePage.locator('#researchStatus').textContent().catch(()=>''));
  }
  await activeBrowser?.close(); process.exit(1);
});
