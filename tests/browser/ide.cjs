const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright');
const assert=require('node:assert/strict');
(async()=>{
 const browser=await chromium.launch({headless:true,...(process.env.CHROME_PATH?{executablePath:process.env.CHROME_PATH}:{})});
 try {
  const page=await browser.newPage({viewport:{width:1440,height:1000}}), errors=[];
  page.on('pageerror',e=>errors.push(e.message));
  await page.goto(process.env.BB_CODE_UI_URL||'http://127.0.0.1:18799');
  await page.waitForFunction(()=>Boolean(window.bbIDE?.editor())).catch(async error=>{console.error('UI diagnostics:',errors,await page.locator('#status').textContent());throw error;});
  await page.locator('#tree [data-path="src"]').waitFor();
  assert.match(await page.title(),/Buildly Code/);
  assert(await page.locator('.brand-logo').evaluate(image=>image.complete&&image.naturalWidth>0));
  for(const path of ['src','src/a','src/a/b','src/a/b/c','src/a/b/c/d','src/a/b/c/d/e']) await page.locator(`#tree [data-path="${path}"]`).click();
  await page.locator('#tree [data-path="src/a/b/c/d/e/deep.py"]').click();
  await page.waitForFunction(()=>window.bbIDE.currentDocument()?.model.getValue().includes('value = 1'));
  await page.evaluate(()=>window.bbIDE.editor().setValue('value = 2\n'));
  await page.locator('#saveFile').click();
  await page.waitForFunction(()=>!window.bbIDE.hasUnsaved());
  assert.equal(await page.evaluate(async()=> (await (await fetch('/api/ide/file?path=src/a/b/c/d/e/deep.py')).json()).content),'value = 2\n');
  await page.locator('#quickOpen').click();
  await page.locator('#quickQuery').fill('calculator');
  await page.locator('[data-quick="calculator.py"]').click();
  await page.waitForFunction(()=>window.bbIDE.currentDocument()?.model.getValue().includes('def add'));
  await page.locator('[data-tab="src/a/b/c/d/e/deep.py"]').click();
  await page.waitForFunction(()=>window.bbIDE.currentDocument()?.model.getValue()==='value = 2\n');
  await page.evaluate(async()=>{const d=await (await fetch('/api/ide/file?path=src/a/b/c/d/e/deep.py')).json();await api('/api/ide/save',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({path:d.path,content:'value = 3\n',revision:d.revision})});window.bbIDE.editor().setValue('value = 4\n');});
  page.once('dialog',d=>d.accept());
  await page.locator('#saveFile').click();
  await page.waitForFunction(()=>document.querySelector('#status').textContent.includes('Save blocked'));
  assert.equal(await page.evaluate(()=>window.bbIDE.editor().getValue()),'value = 4\n');
  page.once('dialog',d=>d.accept());await page.locator('#reloadFile').click();
  await page.waitForFunction(()=>window.bbIDE.editor().getValue()==='value = 3\n');
  await page.reload();
  await page.waitForFunction(()=>window.bbIDE.currentDocument()?.model.getValue()==='value = 3\n').catch(async error=>{console.error('Restore diagnostics:',errors,await page.evaluate(()=>({status:document.querySelector('#status').textContent,tabs:document.querySelector('#editorTabs').textContent,prefs:JSON.stringify(localStorage)})));throw error;});
  assert.equal(await page.locator('#editorTabs [data-tab]').count(),2);
  await page.locator('#chooseProject').click();await page.locator('#libraryFolders [data-browse]').first().waitFor();await page.locator('#closeLibrary').click();
  await page.locator('#chatRoute').click();
  await page.locator('#providerStatus').filter({hasText:'Model discovery: pass'}).waitFor();
  assert.match(await page.locator('#chatRoute').textContent(),/^Local/);
  for(const provider of ['openai','anthropic','xai']){await page.locator(`[data-provider="${provider}"]`).click();await page.locator('#providerKey').fill('fixture-'+provider);await page.locator('#rememberKey').uncheck();await page.locator('#saveProviderKey').click();await page.locator('#providerStatus').filter({hasText:'Model discovery: pass'}).waitFor();assert.equal(await page.locator('#providerKey').inputValue(),'');}
  const data=await page.evaluate(async()=>JSON.stringify(await (await fetch('/api/providers')).json()));assert(!data.includes('fixture-'));
  await page.locator('#usageTab').click();await page.locator('#usageData table').first().waitFor();
  await page.locator('#closeProviders').click();
  await page.screenshot({path:process.env.BB_IDE_SCREENSHOT||'/tmp/bb-code-ide.png'});
  assert.deepEqual(errors,[]);
  console.log('PASS: deep Explorer, quick open, editing, conflict protection, restored tabs, project browser, three session credentials, local default, usage view; no JS errors');
 }finally{await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1});
