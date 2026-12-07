const fs = require('fs');
const vm = require('vm');
const assert = require('assert/strict');

const html = fs.readFileSync('static/index.html', 'utf8');
const source = fs.readFileSync('static/app.js', 'utf8');
const elements = new Map();
function element() {
  return {value:'', innerHTML:'', textContent:'', style:{}, dataset:{}, hidden:false,
    classList:{add(){}, remove(){}, contains(){return false;}},
    appendChild(){}, remove(){}, setAttribute(){}, getAttribute(){return 'false';},
    reportValidity(){return true;}, click(){}};
}
for (const match of html.matchAll(/id="([^"]+)"/g)) elements.set(match[1], element());
const storage = new Map();
let calls = [];
let response = {items:[], total:0, counts:{}};
let copiedBrief = '';
const ctx = vm.createContext({
  document:{getElementById(id){return elements.get(id) || null;},
    addEventListener(){}, querySelectorAll(){return [];}, createElement:element},
  sessionStorage:{getItem:k=>storage.get(k),setItem:(k,v)=>storage.set(k,v),removeItem:k=>storage.delete(k)},
  localStorage:{getItem(){return 'dark';},setItem(){}},
  Headers, URL, URLSearchParams, AbortSignal, Date, console,
  navigator:{clipboard:{writeText:async text=>{copiedBrief=text;}}},
  fetch:async (url, options)=>{calls.push({url,options});return {ok:true,status:200,json:async()=>response};},
  setTimeout(){return 1;}, clearTimeout(){}, setInterval(){return 1;}, clearInterval(){},
  requestAnimationFrame:fn=>fn(), performance:{now:()=>Date.now()}
});
vm.runInContext(source, ctx, {filename:'static/app.js'});

(async()=>{
  assert.ok(html.includes('/static/app.js') && html.includes('/static/styles.css'));
  assert.equal(ctx.safeSourceUrl('javascript:alert(1)'), '#');
  storage.set('agent_access_key','secret');
  await ctx.agentFetch('/api/research/runs');
  assert.equal(calls.at(-1).options.headers.get('Authorization'),'Bearer secret');
  elements.get('source-filter').value='OpenAI';
  response={items:[],total:0,counts:{Approved:3}};
  await ctx.loadTopics();
  assert.ok(calls.at(-1).url.includes('source=OpenAI'));
  assert.equal(elements.get('stat-approved').textContent,'3');
  assert.equal(elements.get('page-next').disabled,true);
  response={items:[{id:1,title:'<Unsafe title>',summary:'Example',status:'Needs Verification',confidence:'low',source_url:'https://openai.com/example'}],total:21,counts:{'Needs Verification':21}};
  await ctx.loadTopics();
  assert.equal(elements.get('page-next').disabled,false);
  assert.ok(elements.get('topics-list-container').innerHTML.includes('&lt;Unsafe title&gt;'));
  assert.ok(!elements.get('topics-list-container').innerHTML.includes('How the agent found this'));
  assert.ok(!elements.get('topics-list-container').innerHTML.includes('trace-timeline'));
  assert.ok(!elements.get('topics-list-container').innerHTML.includes('Copy content brief'));
  assert.ok(!elements.get('topics-list-container').innerHTML.includes('Refresh brief'));
  // A counted status queue must not inherit hidden search/date criteria.
  elements.get('global-search').value='unrelated phrase';
  ctx.handleSearch('unrelated phrase');
  elements.get('date-from').value='2099-01-01';
  ctx.setTopicFilter('Needs Verification');
  await ctx.loadTopics();
  const queueRequest = new URL(calls.at(-1).url, 'http://localhost');
  assert.equal(queueRequest.searchParams.get('status'), 'Needs Verification');
  assert.equal(queueRequest.searchParams.get('q'), '');
  assert.equal(queueRequest.searchParams.get('source'), '');
  assert.equal(queueRequest.searchParams.has('since'), false);
  assert.equal(elements.get('global-search').value, '');
  // Make active criteria visible and allow recovery from an empty result.
  ctx.handleSearch('no matching article');
  response={items:[],total:0,counts:{'Needs Verification':77}};
  await ctx.loadTopics();
  assert.ok(elements.get('active-filters').textContent.includes('no matching article'));
  assert.ok(elements.get('topics-list-container').innerHTML.includes('Clear filters and show this queue'));
  await ctx.clearTopicFilters();
  assert.equal(new URL(calls.at(-1).url,'http://localhost').searchParams.get('q'),'');
  // Reproduce username autofill arriving between a successful page and Next.
  response={items:[{id:21,title:'Second page topic',status:'Needs Verification'}],total:84,counts:{'Needs Verification':77,Verified:7}};
  await ctx.loadTopics();
  elements.get('global-search').value='reader@example.test';
  ctx.handleSearch('reader@example.test', {type:'input'});
  await ctx.changePage(1);
  let pagingRequest = new URL(calls.at(-1).url,'http://localhost');
  assert.equal(pagingRequest.searchParams.get('q'),'');
  assert.equal(pagingRequest.searchParams.get('page'),'2');
  assert.equal(elements.get('global-search').value,'');
  assert.ok(elements.get('page-label').textContent.includes('Page 2 of 5'));
  // Genuine typed/pasted searches (including email addresses) still work.
  ctx.handleSearch('reader@example.test', {type:'input',inputType:'insertFromPaste'});
  await ctx.loadTopics();
  assert.equal(new URL(calls.at(-1).url,'http://localhost').searchParams.get('q'),'reader@example.test');
  await ctx.changePage(1);
  assert.equal(new URL(calls.at(-1).url,'http://localhost').searchParams.get('q'),'reader@example.test');
  await ctx.clearTopicFilters();
  // A shrinking result set must not leave "Page 2 of 1" on screen.
  await ctx.changePage(1);
  response={items:[],total:0,counts:{}};
  await ctx.loadTopics();
  assert.ok(elements.get('page-label').textContent.includes('Page 1 of 1'));
  assert.equal(elements.get('page-prev').disabled,true);
  calls=[];
  response={status:'started'};
  await ctx.triggerResearch(7);
  assert.ok(calls.some(c=>c.url==='/api/research/run?max_topics=7'));
  response={state:'partial',running:false,error:'one article failed',counts:{}};
  await ctx.checkInitialProgress();
  if (process.argv.includes('--live')) {
    const live = await fetch('http://127.0.0.1:8000/api/topics?status=Needs+Verification&page=1&page_size=20');
    assert.equal(live.status,200);
    response = await live.json();
    assert.ok(response.total > 0 && response.items.length > 0);
    await ctx.clearTopicFilters();
    assert.ok(elements.get('topics-list-container').innerHTML.includes('class="glass-panel topic-card"'));
    assert.ok(elements.get('page-label').textContent.includes(`${response.total} topics`));
    console.log(`Live API rendering check passed: ${response.items.length} cards from ${response.total} matching topics.`);
    ctx.setTopicFilter('Pending');
    for (let page=1;page<=5;page++) {
      const res=await fetch(`http://127.0.0.1:8000/api/topics?status=Pending&page=${page}&page_size=20`);
      assert.equal(res.status,200);
      response=await res.json();
      assert.ok(response.items.length>0);
      if (page===1) await ctx.loadTopics();
      else {
        elements.get('global-search').value='reader@example.test';
        ctx.handleSearch('reader@example.test',{type:'input'});
        await ctx.changePage(1);
      }
      assert.ok(elements.get('page-label').textContent.includes(`Page ${page} of 5`));
      assert.ok(elements.get('topics-list-container').innerHTML.includes('class="glass-panel topic-card"'));
      assert.equal(new URL(calls.at(-1).url,'http://localhost').searchParams.get('q'),'');
    }
    console.log('Live pagination passed: all five inbox pages retain their query despite simulated credential autofill.');
  }
  console.log('Dashboard tests passed: assets, escaping, content cards, authentication, pagination, counts, and topic limits.');
})().catch(err=>{console.error(err);process.exitCode=1;});
