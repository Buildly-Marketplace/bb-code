// Run against tests/browser/serve.py; PLAYWRIGHT_MODULE and CHROME_PATH are optional.
const {chromium} = require(process.env.PLAYWRIGHT_MODULE || 'playwright');
(async () => {
  const browser = await chromium.launch({headless:true, ...(process.env.CHROME_PATH ? {executablePath:process.env.CHROME_PATH} : {})});
  try {
    const page = await browser.newPage();
    const errors=[]; page.on('pageerror', e => errors.push(e.message));
    await page.goto(process.env.BB_CODE_UI_URL || 'http://127.0.0.1:18799');
    await page.locator('#prompt').fill('Fix the calculator');
    await page.locator('#send').click();
    const chat = page.locator('#messages [data-chat-run]').first();
    await chat.getByRole('button',{name:'Allow once',exact:true}).waitFor({timeout:20000});
    if(!(await chat.locator('.agent-permission').textContent()).includes('<script>bad()</script>')) throw Error('Missing approval evidence');
    if(await chat.locator('script').count()) throw Error('Unescaped tool output');
    await page.locator('[data-panel="runs"]').click();
    const panel = page.locator('#agentRuns [data-panel-run]').first();
    if(await chat.getAttribute('data-chat-run') !== await panel.getAttribute('data-panel-run')) throw Error('Different executions in chat and Runs');
    await panel.getByRole('button',{name:'Allow once',exact:true}).click();
    await page.waitForFunction(() => document.querySelector('#messages .agent-status')?.textContent === 'completed');
    await chat.getByText('Review changes (1 files)',{exact:true}).click();
    if(!(await chat.textContent()).includes('return a + b')) throw Error('Missing diff');
    await page.reload();
    await page.locator('#messages [data-chat-run]').filter({hasText:'completed'}).waitFor();
    await page.locator('#prompt').fill('Cancel this run');
    await page.locator('#send').click();
    const cancelChat = page.locator('#messages [data-chat-run]').filter({hasText:'Cancel this run'});
    await cancelChat.getByRole('button',{name:'Cancel',exact:true}).click();
    await cancelChat.locator('.agent-status').filter({hasText:'cancelled'}).waitFor({timeout:20000});
    await page.locator('[data-mode="plan"]').click();
    await page.locator('#prompt').fill('Give me a plan');
    await page.locator('#send').click();
    await page.getByText('Fixture advice only',{exact:true}).waitFor();
    if(await page.locator('#messages [data-chat-run]').count() !== 2) throw Error('Advice created a run');
    if(errors.length) throw Error(errors.join('\n'));
    console.log('PASS: shared chat/Runs approvals, escaping, completion, diff, reload, cancellation, advice-only mode; no JS errors');
  } finally {await browser.close()}
})().catch(e => {console.error(e);process.exitCode=1});
