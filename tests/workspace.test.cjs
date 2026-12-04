const test=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const path=require('node:path');
const root=path.resolve(__dirname,'..');
function harness(fetch=async()=>({ok:true,json:async()=>({items:[]})})){
  const elements=new Map();
  function element(id){if(!elements.has(id))elements.set(id,{textContent:'',innerHTML:'',hidden:false,value:'',dataset:{},classList:{add(){},remove(){},toggle(){}},addEventListener(){},setAttribute(){},focus(){},showModal(){this.open=true},close(){this.open=false}});return elements.get(id);}
  const context=vm.createContext({console,URL,URLSearchParams,fetch,setTimeout,clearTimeout,setInterval,clearInterval,localStorage:{getItem(){return null},setItem(){}},document:{getElementById:element,querySelectorAll:()=>[],querySelector:()=>element('scope-tabs'),addEventListener(){},documentElement:{dataset:{}},activeElement:{tagName:'BODY'}}});
  const source=fs.readFileSync(path.join(root,'static/workspace.js'),'utf8').replace("await startWorkspace();","globalThis.api={state,filterSnapshot,normalizeJob,renderJobs,renderContacts,renderSources,renderUpdates,fetchJobs,bootstrap,startWorkspace,safeUrl,esc,switchView,isReady,loadSnapshotJobs,connection,apiFetch,getData};");
  vm.runInContext(source,context);
  return {...context.api,element};
}
const job=(id,status='ELIGIBLE',patch={})=>({job_id:id,title:'AI Engineer',company:'Example',location:'India',portal:'Official',remote_type:'onsite',visa_sponsorship:'UNKNOWN',availability_status:'OPEN',opportunity_type:'job',matched_skills:['Python','PyTorch'],missing_skills:[],assessment:{status,summary:'Requirements checked',minimum_experience:0,experience_evidence:[],entry_evidence:['Freshers welcome']},...patch});

test('a slow initial overview preserves the view selected while loading', async()=>{
  let finish;
  const pending=new Promise(resolve=>{finish=resolve;});
  const h=harness(async url=>({ok:true,json:async()=>url.endsWith('/overview')?pending:{items:[]}}));
  const start=h.startWorkspace();
  h.state.view='organizations';
  finish({total:1,needs_review:0});
  await start;
  assert.equal(h.state.view,'organizations');
});

test('default view excludes senior and uncertain records regardless of score',()=>{
  const h=harness();const data=h.filterSnapshot([job('eligible'),job('senior','INELIGIBLE',{selection_score:99}),job('unknown','NEEDS_REVIEW',{selection_score:100})],{scope:'eligible',page:1,sort:'fit'});
  assert.equal(data.total,1);assert.equal(data.items[0].job_id,'eligible');
});
test('remote and sponsorship filters require explicit evidence',()=>{
  const h=harness();const data=[job('india','ELIGIBLE',{remote_type:'remote_india'}),job('us','INELIGIBLE',{remote_type:'remote_region_locked'}),job('sponsored','ELIGIBLE',{track:'international',visa_sponsorship:'YES'}),job('onsite')];
  assert.equal(h.filterSnapshot(data,{scope:'eligible',page:1,remote:'any_remote'}).items[0].job_id,'india');
  assert.equal(h.filterSnapshot(data,{scope:'eligible',page:1,track:'international',visa:'YES'}).items[0].job_id,'sponsored');
});
test('research and government categories remain distinct',()=>{
  const h=harness();const data=[job('research','ELIGIBLE',{opportunity_type:'research'}),job('gov','ELIGIBLE',{opportunity_type:'government'}),job('fellow','ELIGIBLE',{opportunity_type:'fellowship'})];
  assert.equal(h.filterSnapshot(data,{scope:'eligible',page:1,kind:'research_any'}).total,2);
  assert.equal(h.filterSnapshot(data,{scope:'eligible',page:1,kind:'government_any'}).items[0].job_id,'gov');
});
test('pagination, search and saved filters work together',()=>{
  const h=harness();const data=Array.from({length:30},(_,i)=>job('job'+i,'ELIGIBLE',{id:i,title:'AI Python Intern'}));
  const second=h.filterSnapshot(data,{scope:'eligible',page:2,q:'Python Intern',sort:'recent'});assert.equal(second.items.length,12);assert.equal(second.pages,3);
  h.state.saved=['job2'];assert.equal(h.filterSnapshot(data,{scope:'saved',page:1}).items[0].job_id,'job2');
});
test('renderer escapes untrusted content and does not call matching a selection probability',()=>{
  const h=harness();h.renderJobs([job('x','ELIGIBLE',{title:'<img src=x onerror=alert(1)>',company:'<script>bad</script>'})]);
  const html=h.element('jobs-grid').innerHTML;assert.match(html,/&lt;img/);assert.doesNotMatch(html,/<script>|Selection Odds|%/);assert.match(html,/Requirements checked/);
  assert.equal(h.safeUrl('javascript:alert(1)'),'');
});
test('snapshot fallback renders a typed record after API returns HTML',async()=>{
  const h=harness(async url=>url.startsWith('/api/')?{ok:true,json:async()=>{throw Error('HTML')}}:{ok:true,json:async()=>({items:[job('x')]})});
  await h.fetchJobs();assert.equal(h.state.snapshot,true);assert.match(h.element('jobs-grid').innerHTML,/No roles meet all saved preferences/);assert.match(h.element('results-count').textContent,/0 opportunities/);
});
test('source failures and unknown contacts are visible, not called verified',()=>{
  const h=harness();h.state.discovery={sources:[{id:'x',name:'Institute',url:'https://example.com',state:'ERROR',error:'HTTP 403',category:'research'}],contacts:[{name:'Hiring Team',company:'Example',role:'Unknown',source_url:'https://example.com',hiring_status:'UNCONFIRMED',email:'hiring@example.com'}]};
  h.renderSources();assert.match(h.element('sources-section').innerHTML,/HTTP 403/);
  h.renderContacts();assert.match(h.element('contacts-section').innerHTML,/No sourced contacts yet/);assert.doesNotMatch(h.element('contacts-section').innerHTML,/VERIFIED/);
});
test('malformed skill values cannot crash rendering',()=>{
  const h=harness();const normalized=h.normalizeJob(job('bad','NEEDS_REVIEW',{matched_skills:'[]',missing_skills:{unexpected:true}}));h.renderJobs([normalized]);assert.match(h.element('jobs-grid').innerHTML,/AI Engineer/);
});
test('source and notice links only use safe web protocols',()=>{const h=harness();for(const value of ['javascript:alert(1)','data:text/html,hello','file:///secret','bad-url'])assert.equal(h.safeUrl(value),'');});
test('the shipped HTML has every script-referenced element and responsive themes',()=>{
  const html=fs.readFileSync(path.join(root,'static/workspace.html'),'utf8');const js=fs.readFileSync(path.join(root,'static/workspace.js'),'utf8');
  const dynamic=new Set(['settings-form']);for(const match of js.matchAll(/\$\('([^']+)'\)/g))if(!dynamic.has(match[1]))assert.ok(html.includes('id="'+match[1]+'"'),match[1]);
  const css=fs.readFileSync(path.join(root,'static/workspace.css'),'utf8');assert.match(css,/@media\(max-width:680px\)/);assert.match(css,/prefers-reduced-motion/);assert.match(css,/data-theme=dark/);
});

test('expired snapshot evidence loses both readiness and dashboard count',async()=>{
  const h=harness();const check={state:'OPEN',identity_verified:true,application_route_verified:true,checked_at:new Date(Date.now()-60000).toISOString(),expires_at:new Date(Date.now()-1).toISOString()};
  h.state.snapshot=true;h.state.allJobs=[job('expired','ELIGIBLE',{contract_version:'vacancy-v1',shortlist_ready:true,employer:{status:'TARGET'},evidence:{verification:check}})];
  assert.equal(h.isReady(h.state.allJobs[0]),false);
  await h.loadSnapshotJobs();assert.equal(h.element('stat-matches').textContent,0);assert.equal(h.element('stat-review').textContent,1);
});

test('an older snapshot shows current employer forms separately from strict matches', async()=>{
  const item=job('posting','NEEDS_REVIEW',{job_url:'https://example.com/jobs/open',evidence:{verification:{
    state:'OPEN',identity_verified:true,application_route_verified:true,checked_at:new Date(Date.now()-60000).toISOString(),
    expires_at:new Date(Date.now()+3600000).toISOString(),application_url:'https://example.com/jobs/open/apply'}}});
  const h=harness(async url=>({ok:true,json:async()=> url.includes('overview')?{total:0,needs_review:1}:{items:[item]}}));
  h.state.snapshot=true;
  await h.bootstrap();
  assert.equal(h.element('tab-match-count').textContent,0);
  assert.equal(h.state.overview.verified_forms,1);
  assert.equal(h.element('tab-forms-count').textContent,1);
  h.renderJobs([h.normalizeJob(item)]);
  assert.match(h.element('jobs-grid').innerHTML,/Apply on site/);
  assert.match(h.element('jobs-grid').innerHTML,/127\.0\.0\.1:8086\/#job=posting/);
});
test('configured API credentials do not fall back to public data on auth failure',async()=>{
  const calls=[];const h=harness(async(url,options)=>{calls.push([url,options]);return {ok:false,status:401};});
  h.connection.url='https://workspace.example';h.connection.token='fixture-token';
  await assert.rejects(()=>h.getData('/api/dashboard/overview','/data/overview.json'),/access token/);
  assert.equal(calls.length,1);assert.equal(calls[0][1].headers.Authorization,'Bearer fixture-token');assert.equal(h.state.snapshot,false);
});
test('snapshot matching uses the API search aliases and fit score',()=>{
  const h=harness();const data=[job('one','ELIGIBLE',{location:'Bengaluru',title:'Generative AI Engineer',fit_score:5}),job('two','ELIGIBLE',{location:'Bengaluru',title:'Generative AI Engineer',fit_score:90})];
  const result=h.filterSnapshot(data,{scope:'eligible',page:1,q:'Bangalore GenAI',sort:'fit'});assert.equal(result.total,2);assert.equal(result.items[0].job_id,'two');
});
