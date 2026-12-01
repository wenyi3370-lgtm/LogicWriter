// Current editor -> server provenance inspection. Isolated DB only, no model.
const {chromium} = require('playwright');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const base = process.env.LW_TEST_URL || 'http://127.0.0.1:8938';
const output = path.resolve('docs/acceptance/evidence-completion-2026-10-25/editor');
fs.mkdirSync(output, {recursive:true});
(async () => {
  const browser = await chromium.launch({headless:true, executablePath:process.env.LW_BROWSER_EXECUTABLE});
  try {
    const context = await browser.newContext({viewport:{width:1440,height:1100}});
    const marker = await context.request.get(base + '/__frontend_test_session');
    assert.ok(marker.ok() && (await marker.json()).isolated);
    const page = await context.newPage();
    const errors=[]; page.on('pageerror', e => errors.push(e.message));
    await page.goto(base);
    await page.locator('#authUsername').fill('tester');
    await page.locator('#authPassword').fill('tester-pass-1');
    await page.locator('#authSubmit').click();
    await page.locator('#authGate').waitFor({state:'hidden'});
    async function post(route, data) {
      const r=await context.request.post(base+'/api/v1'+route,{data});
      assert.ok(r.ok(),route+' '+await r.text()); return r.json();
    }
    const cat=await post('/catalog/categories',{genre_id:'academic',name:'终稿界面回归'+Date.now()});
    const lib=await post('/kb/libraries',{category_id:cat.id,genre_id:'academic',name:'TEST确认库'});
    for(const [type,content] of [
      ['template',{kind:'title',text:'核对稿',source_title:'TEST原文',source_location:'1'}],
      ['template',{kind:'title',text:'结果说明',source_title:'TEST原文',source_location:'1'}],
      ['template',{kind:'body',text:'方法采用访谈法。',source_title:'TEST原文',source_location:'1'}],
      ['word',{term:'访谈法',source_title:'TEST原文',source_location:'1'}],
    ]) {
      const item=await post('/kb/libraries/'+lib.id+'/items',{type,content});
      await post('/kb/items/'+item.id+'/confirm',{});
    }
    await page.goto(base+'/?final_editor='+Date.now()+'#write',{waitUntil:'networkidle'});
    await page.evaluate(async cat => {
      // Mount the real editor component with a deliberately incomplete TEST
      // manuscript, then use actual controls and API checks below.
      const {installMultiEditor}=await import('/static/js/production.js');
      installMultiEditor({document_type:'academic_paper',ast:{document_type:'academic_paper',citations:[],sections:[
        {section:'results',title:'结果说明',nodes:[{type:'paragraph',text:'方法采用访谈法。',citations:[]}]}]}},
        {topic:'核对稿',category_id:cat,sections:{results:'访谈法'}});
      document.getElementById('writeResult').classList.remove('hidden');
      document.getElementById('writeExport').hidden=false;
    },cat.id);
    const title=page.locator('[data-edit-title="results"]');
    // The component may be mounted in the multi pane while the initial view is
    // single. Existing mode control shows that pane without desktop input.
    const mode=page.locator('[data-write-mode="multi"]');
    if(await mode.count()) await mode.click();
    await page.locator('#writeTopic').fill('核对稿');
    await page.locator('#writeCategory').selectOption(cat.id);
    await title.fill('结果说明');
    await page.locator('#writeExport summary').click();
    await page.locator('#btnCheckDocument').click();
    await page.locator('#writeSourceCheck').filter({hasText:'缺少必要章节'}).waitFor();
    assert.ok((await page.locator('#writeSourceCheck').textContent()).includes('当前稿件有待处理项'));
    await title.fill('无来源标题');
    await page.locator('#btnCheckDocument').click();
    await page.locator('#writeSourceCheck').filter({hasText:'未匹配'}).waitFor();
    await page.screenshot({path:path.join(output,'current-document-source-check.png'),fullPage:true});
    assert.deepEqual(errors,[]);
    fs.writeFileSync(path.join(output,'result.json'),JSON.stringify({authenticated:true,isolated:true,
      chapter_title_edit:true,current_text_rechecked:true,missing_sections_block_final:true,
      unsourced_title_blocked:true,page_errors:errors},null,2));
    console.log('PASS logged-in editor: chapter title edits, current source report, missing sections and unsourced title remain gaps');
  } finally {await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
