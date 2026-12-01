// Logged-in UI acceptance against the same isolated server used by portfolio-demo.
const assert = require('node:assert/strict');
const {chromium} = require('playwright');

const base = process.env.LW_TEST_URL || 'http://127.0.0.1:8915';
const cues = Buffer.from('WEBVTT\n\n00:00:02.500 --> 00:00:06.700\n2024年采用访谈法分析公共服务。\n'
  + '\n00:00:07.000 --> 00:00:09.000\n公共服务数据来自公开记录。\n');

async function run() {
  const browser = await chromium.launch({headless:true, executablePath:process.env.LW_BROWSER_EXECUTABLE});
  try {
    const page = await browser.newPage();
    const marker = await page.request.get(base + '/__frontend_test_session');
    assert.ok(marker.ok() && (await marker.json()).isolated);
    async function post(route, data) {
      const response = await page.request.post(base + '/api/v1' + route, {data});
      assert.ok(response.ok(), route + ' ' + await response.text());
      return response.json();
    }
    await post('/auth/login', {username:'tester', password:'tester-pass-1'});
    const category = await post('/catalog/categories', {genre_id:'media',name:'字幕隔离验收 ' + Date.now()});
    const library = await post('/kb/libraries', {category_id:category.id,genre_id:'media',name:'字幕确认库'});
    await page.goto(base + '/#kb');
    await page.locator('#kbCategoryFilter').selectOption(category.id);
    await page.locator('#researchPanel summary').first().click();
    await page.getByText('导入平台原文或字幕', {exact:true}).click();
    await page.locator('#researchSocialPlatform').selectOption('youtube');
    await page.locator('#researchSocialLevel').selectOption('subtitle');
    await page.locator('#researchSocialUrl').fill('https://youtu.be/jNQXAC9IVRw');
    await page.locator('#researchSocialFile').setInputFiles({name:'test.vtt',mimeType:'text/vtt',buffer:cues});
    await page.getByRole('button',{name:'导入到当前类别'}).click();
    await page.locator('#researchPreview').waitFor();
    await page.getByText('查看字幕时间位置（2 段）', {exact:true}).click();
    await page.locator('#researchPositions').getByText('字幕时间 00:00:02.500 至 00:00:06.700', {exact:false}).waitFor();
    const [download] = await Promise.all([page.waitForEvent('download'),page.locator('#researchOriginalLink').click()]);
    assert.ok(download.suggestedFilename().endsWith('.vtt'));
    await page.locator('#researchLibrary').selectOption(library.id);
    await page.locator('#researchExtract').click();
    const candidates = page.locator('#researchCandidates input');
    await candidates.first().waitFor();
    assert.match(await page.locator('#researchCandidates').textContent(), /待确认/);
    for (const candidate of await candidates.all()) await candidate.check();
    await page.locator('#researchConfirm').click();
    await page.locator('#researchStatus').getByText('所选条目已确认', {exact:false}).waitFor();
    await page.getByText('用已确认原句式填槽试写', {exact:true}).click();
    const template = await page.locator('#researchTemplate option').filter({hasText:'访谈法'}).getAttribute('value');
    await page.locator('#researchTemplate').selectOption(template);
    await page.locator('#researchSlotFields input').fill('2024年');
    const [response] = await Promise.all([
      page.waitForResponse(res => res.url().endsWith('/api/v1/research/compose')),
      page.locator('#researchCompose').click(),
    ]);
    const result = await response.json();
    assert.ok(result.complete, JSON.stringify(result.gaps || result.detail));
    assert.deepEqual(result.source_mapping[0].fact_slot_source_map['年份'].timed_locations,
      ['字幕时间 00:00:02.500 至 00:00:06.700']);
    await page.locator('#researchComposed[data-complete="true"]').waitFor();
    assert.match(await page.locator('#researchComposed').textContent(), /字幕时间 00:00:02.500/);
    console.log('PASS: caption import, exact cue, original download, confirmation and source-bound composition');
  } finally {
    await browser.close();
  }
}

run().catch(error => {console.error(error);process.exitCode = 1;});
