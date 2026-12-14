const {chromium}=require(process.env.PLAYWRIGHT_MODULE || 'playwright');
(async()=>{
 const browser=await chromium.launch({headless:true,...(process.env.CHROME_PATH?{executablePath:process.env.CHROME_PATH}:{})});
 try{
  const page=await browser.newPage({viewport:{width:1440,height:960}});const errors=[];page.on('pageerror',e=>errors.push(e.message));
  await page.goto(process.env.BB_CODE_UI_URL || 'http://127.0.0.1:18799');
  await page.waitForFunction(()=>window.bbIDE?.editor());
  const root=await page.evaluate(async()=> (await (await fetch('/api/workspace')).json()).root);
  const long='**The workspace owner is demo-admin.**\n\n'+Array.from({length:45},(_,i)=>`Paragraph ${i+1}: This answer flows in the chat timeline without an inner vertical scrollbar.`).join('\n\n');
  const run={id:'continuity-test',label:'Did you set up an admin account?',status:'completed',progress:100,progress_message:'completed',summary:long,files_changed:[],provider:'opencode',details:{repository:root,task:'Did you set up an admin account?',tools:[],verification:'Recorded operations completed; review the diff and test coverage.'}};
  await page.route('**/run-panel/runs/continuity-test/activity',route=>route.fulfill({json:{run,tools:[],changes:[]}}));
  await page.route('**/run-panel/runs',route=>route.fulfill({json:{runs:[run]}}));
  const card=page.locator('#messages [data-chat-run="continuity-test"]');await card.waitFor();
  await card.locator('.agent-output strong').getByText('The workspace owner is demo-admin.',{exact:true}).waitFor();
  if(await card.locator('details').count())throw Error('Empty tools/diff sections shown for conversational answer');
  if((await card.innerText()).includes('Recorded operations completed'))throw Error('Irrelevant verification boilerplate');
  const layout=await card.evaluate(node=>{
   const answer=node.querySelector('.agent-output');const messages=document.querySelector('#messages');
   return {answerHeight:answer.clientHeight,answerScroll:answer.scrollHeight,overflow:getComputedStyle(answer).overflowY,messagesScroll:messages.scrollHeight,messagesHeight:messages.clientHeight};
  });
  if(layout.answerHeight<1000 || layout.answerScroll>layout.answerHeight+2 || layout.overflow!=='visible')throw Error('Nested answer scrollbar: '+JSON.stringify(layout));
  if(layout.messagesScroll<=layout.messagesHeight)throw Error('Timeline does not scroll');
  await page.locator('#messages').evaluate(n=>n.scrollTop=0);
  await page.waitForTimeout(1800);
  if(await page.locator('#messages').evaluate(n=>n.scrollTop)>5)throw Error('Polling moved a reader away from older text');
  await page.screenshot({path:'/tmp/bcode-chat-continuity.png'});
  if(errors.length)throw Error(errors.join('\n'));
  console.log('PASS: Markdown answer, single chat scroll, preserved reading position, no empty tools/diff or duplicate completion text');
 }finally{await browser.close()}
})().catch(e=>{console.error(e);process.exitCode=1});
