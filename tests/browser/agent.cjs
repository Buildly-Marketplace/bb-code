// Run against tests/browser/serve.py; PLAYWRIGHT_MODULE and CHROME_PATH are optional.
const {chromium} = require(process.env.PLAYWRIGHT_MODULE || 'playwright');
(async () => {
  const browser = await chromium.launch({headless:true, ...(process.env.CHROME_PATH ? {executablePath:process.env.CHROME_PATH} : {})});
  try {
    const page = await browser.newPage();
    const errors=[]; page.on('pageerror', e => errors.push(e.message));
    await page.goto(process.env.BB_CODE_UI_URL || 'http://127.0.0.1:18799');
    await page.waitForFunction(() => Boolean(window.bbIDE?.editor())).catch(async error => {console.error('UI diagnostics:',errors,await page.locator('#status').textContent());throw error;});
    await page.evaluate(() => window.initialWorkspaceLoad);
    await page.locator('#prompt').fill('Fix the calculator');
    await page.locator('#send').click();
    const chat = page.locator('#messages [data-chat-run]').first();
    await chat.getByRole('button',{name:'Allow once',exact:true}).waitFor({timeout:20000}).catch(async error => {
      console.error('Approval diagnostics:', errors, await page.innerText('#status'), await page.innerText('#messages'));
      throw error;
    });
    await page.locator('#agentLiveStatus').getByText('Your approval is needed',{exact:true}).waitFor();
    if(!await page.locator('.editor').evaluate(n=>n.classList.contains('bottom-collapsed'))) throw Error('Activity panel opened without request');
    await page.locator('#agentLiveStatus').getByRole('button',{name:'Activity & changes',exact:true}).click();
    if(await page.locator('.editor').evaluate(n=>n.classList.contains('bottom-collapsed'))) throw Error('Activity button did not open panel');
    const statusButton = page.locator('#agentLiveStatus').getByRole('button',{name:'Allow all for this task',exact:true});
    await statusButton.focus();
    await page.waitForTimeout(1200);
    if(!await statusButton.evaluate(n=>n===document.activeElement)) throw Error('Status refresh stole keyboard focus');
    await page.route('**/run-panel/runs', async route => {
      if(route.request().method() !== 'GET') return route.continue();
      const response = await route.fetch();
      const data = await response.json();
      for(const run of data.runs || []) {
        run.details.permissions = [];
        run.details.activity_at = Date.now()/1000 - 45;
        run.details.runtime_checked_at = Date.now()/1000;
        run.progress_message = 'Model thinking · waiting for the next response';
      }
      await route.fulfill({response,json:data});
    });
    await page.locator('#agentLiveStatus').getByText(/No new model or tool output for/).waitFor();
    await page.screenshot({path:'/tmp/bcode-live-progress.png'});
    await page.unroute('**/run-panel/runs');
    await page.route('**/run-panel/runs', route => route.abort());
    await page.locator('#agentLiveStatus').getByText('Connection interrupted · reconnecting',{exact:true}).waitFor();
    await page.unroute('**/run-panel/runs');
    await page.locator('#agentLiveStatus').getByText('Your approval is needed',{exact:true}).waitFor();
    if(!(await chat.locator('.agent-permission').textContent()).includes('<script>bad()</script>')) throw Error('Missing approval evidence');
    if(await chat.locator('script').count()) throw Error('Unescaped tool output');
    await page.locator('[data-panel="runs"]').click();
    const panel = page.locator('#agentRuns [data-panel-run]').first();
    if(await chat.getAttribute('data-chat-run') !== await panel.getAttribute('data-panel-run')) throw Error('Different executions in chat and Runs');
    await panel.getByRole('button',{name:'Allow once',exact:true}).click();
    await page.waitForFunction(() => document.querySelector('#messages .agent-status')?.textContent === 'completed');
    await chat.getByText('Review changes (1 files)',{exact:true}).click();
    if(!(await chat.textContent()).includes('return a + b')) throw Error('Missing diff');
    await page.locator('[data-panel="activity"]').click();
    await page.locator('.changed-row [data-agent-file="calculator.py"]').click();
    await page.waitForFunction(() => document.querySelector('#diffSurface')?.hidden === false);
    await page.waitForFunction(() => window.monaco?.editor.getDiffEditors().some(e => e.getModel()?.modified.getValue().includes('return a + b')));
    if(!await page.evaluate(() => monaco.editor.getDiffEditors()[0].getModifiedEditor().getOption(monaco.editor.EditorOption.readOnly))) throw Error('Agent diff is editable');
    await page.screenshot({path:'/tmp/bb-code-agent.png'});
    await page.reload();
    await page.locator('#messages [data-chat-run]').filter({hasText:'completed'}).waitFor();
    await page.locator('#prompt').fill('Cancel this run');
    await page.locator('#send').click();
    const cancelChat = page.locator('#messages [data-chat-run]').filter({hasText:'Cancel this run'});
    await cancelChat.getByRole('button',{name:'Cancel',exact:true}).click();
    await cancelChat.locator('.agent-status').filter({hasText:'cancelled'}).waitFor({timeout:20000});
    await page.locator('#prompt').fill('Approve the whole task');
    await page.locator('#send').click();
    await page.locator('#agentLiveStatus').getByText('Your approval is needed',{exact:true}).waitFor();
    page.once('dialog', d=>d.dismiss());
    await page.locator('#agentLiveStatus').getByRole('button',{name:'Allow all for this task',exact:true}).click();
    await page.locator('#agentLiveStatus').getByText('Your approval is needed',{exact:true}).waitFor();
    page.once('dialog', d=>d.accept());
    await page.locator('#agentLiveStatus').getByRole('button',{name:'Allow all for this task',exact:true}).click();
    await page.locator('#messages [data-chat-run]').filter({hasText:'Approve the whole task'}).locator('.agent-status').filter({hasText:'completed'}).waitFor();
    await page.locator('#agentLiveStatus').waitFor({state:'hidden'});
    await page.locator('[data-mode="plan"]').click();
    await page.locator('#prompt').fill('Give me a plan');
    await page.locator('#send').click();
    await page.getByText('Fixture advice only',{exact:true}).waitFor();
    if(await page.locator('#messages [data-chat-run]').count() !== 3) throw Error('Advice created a run');
    if(errors.length) throw Error(errors.join('\n'));
    console.log('PASS: shared chat/Runs approvals, escaping, completion, diff, reload, cancellation, advice-only mode; no JS errors');
  } finally {await browser.close()}
})().catch(e => {console.error(e);process.exitCode=1});
