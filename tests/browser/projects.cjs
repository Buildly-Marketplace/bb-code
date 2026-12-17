const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright');
const assert=require('node:assert/strict');const path=require('node:path');
(async()=>{const browser=await chromium.launch({headless:true,...(process.env.CHROME_PATH?{executablePath:process.env.CHROME_PATH}:{})});try{
 const page=await browser.newPage({viewport:{width:1440,height:1000}}),errors=[];page.on('pageerror',e=>errors.push(e.message));
 await page.goto(process.env.BB_CODE_UI_URL||'http://127.0.0.1:18799');await page.waitForFunction(()=>Boolean(window.bbIDE?.editor()));
 const workspace=await page.evaluate(async()=> (await (await fetch('/api/workspace')).json()).root),parent=path.dirname(workspace);
 await page.locator('#chooseProject').click();
 for(const [name,folder] of [['Clients','clients'],['Brands','brands']]){await page.locator('#addGroup').click();await page.locator('#groupLabel').fill(name);await page.locator('#groupPath').fill(path.join(parent,folder));await page.locator('#groupForm button[type=submit]').click();await page.locator('#libraryRoots .group-open').filter({hasText:name}).waitFor();}
 assert.equal(await page.locator('#libraryRoots .group-open').count(),2);
 await page.locator('#libraryRoots .group-open').filter({hasText:'Clients'}).click();
 await page.locator('#libraryNewFolder').click();await page.locator('#organizePath').fill('Acme/apps');await page.locator('#organizeForm button[type=submit]').click();await page.locator('#libraryFolders [data-browse]').filter({hasText:'Acme'}).waitFor();
 await page.screenshot({path:'/tmp/bb-code-project-groups.png'});
 await page.locator('#closeLibrary').click();
 await page.locator('#tree [data-path="notes.txt"]').click({button:'right'});await page.locator('#organizeDestination').fill('renamed-notes.txt');await page.locator('#organizeForm button[type=submit]').click();await page.locator('#tree [data-path="renamed-notes.txt"]').waitFor();
 await page.locator('[title="MCP connections"]').click();await page.locator('#mcpName').fill('Buildly');await page.locator('#mcpUrl').fill('https://fixture.example/mcp');await page.locator('#mcpForm button[type=submit]').click();await page.locator('#mcpStatus').filter({hasText:'Saved.'}).waitFor();
 await page.locator('#mcpTest').click();await page.locator('#mcpStatus').filter({hasText:'connected'}).waitFor();await page.locator('#mcpEnable').click();await page.locator('#mcpList').filter({hasText:'Enabled for this project'}).waitFor();
 await page.locator('#mcpDisable').click();await page.locator('#mcpList').filter({hasText:'Disabled for this project'}).waitFor();await page.screenshot({path:'/tmp/bb-code-mcp.png'});
 await page.locator('#closeMcp').click();await page.reload();await page.waitForFunction(()=>Boolean(window.bbIDE?.editor()));await page.locator('#chooseProject').click();await page.locator('#libraryRoots .group-open').first().waitFor();assert.equal(await page.locator('#libraryRoots .group-open').count(),2);
 await page.locator('#libraryRoots .group-open').filter({hasText:'Clients'}).click();
 await page.waitForFunction(p=>document.querySelector('#libraryPath').value===p,path.join(parent,'clients'));
 await page.locator('#libraryCreate').click();
 await page.locator('#newProjectName').fill('First project');
 await page.locator('#newProjectForm button[type=submit]').click();
 await page.locator('#libraryDialog').waitFor({state:'hidden'});
 await page.waitForFunction(p=>document.querySelector('#cwdDisplay').textContent.includes(p),'First project');
 const created=path.join(parent,'clients','First project');
 assert.equal(require('node:fs').readFileSync(path.join(created,'.git','HEAD'),'utf8').trim(),'ref: refs/heads/main');
 assert.deepEqual(errors,[]);console.log('PASS: persistent multiple groups, nested folder creation, file rename, MCP configuration, test, enable/disable; no JS errors');
}finally{await browser.close()}})().catch(e=>{console.error(e);process.exitCode=1});
