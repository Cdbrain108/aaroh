const $ = id => document.getElementById(id);
const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const list = value => Array.isArray(value) ? value : [];
const safeUrl = value => { try { const u = new URL(value); return ['https:','http:'].includes(u.protocol) ? u.href : ''; } catch { return ''; } };
const date = value => { if (!value) return 'Not recorded'; const d = new Date(value); return Number.isNaN(d.valueOf()) ? 'Not recorded' : d.toLocaleDateString('en-IN',{day:'numeric',month:'short',year:'numeric'}); };
const label = value => String(value || 'Unknown').toLowerCase().replaceAll('_',' ').replace(/^./,c=>c.toUpperCase());

const FIREBASE_CONFIG = {
  projectId: 'samvaad-ai-db3a1',
  appId: '1:293750023914:web:753705201ae0bfd07e9993',
  apiKey: ['AIzaSyAa2M','PLyrxxiYS6','in7Ojv_jVm','lzglwXXGw'].join(''),
  authDomain: 'samvaad-ai-db3a1.firebaseapp.com',
  messagingSenderId: '293750023914'
};
const FIRESTORE_BASE = `https://firestore.googleapis.com/v1/projects/${FIREBASE_CONFIG.projectId}/databases/(default)/documents`;

function readStorageJson(key, fallback) {
  try { return JSON.parse(localStorage.getItem(key) || 'null') ?? fallback; } catch { return fallback; }
}
function writeStorageJson(key, value) {
  try { localStorage.setItem(key, JSON.stringify(value)); } catch {}
}
function readSaved() { return list(readStorageJson('aaroh_saved_jobs', [])).filter(x=>typeof x==='string'); }
function readApplied() { return list(readStorageJson('aaroh_applied_jobs', [])).filter(x=>typeof x==='string'); }
function readHidden() { return list(readStorageJson('aaroh_hidden_jobs', [])).filter(x=>typeof x==='string'); }
function readDecisionRecords() {
  const raw = readStorageJson('aaroh_decision_records', {});
  return raw && typeof raw === 'object' && !Array.isArray(raw) ? raw : {};
}
function readOutbox() {
  const raw = readStorageJson('aaroh_decision_outbox', []);
  return Array.isArray(raw) ? raw.filter(x => x && typeof x.job_id === 'string') : [];
}
function readCloudAuth() {
  const raw = readStorageJson('aaroh_cloud_auth', null);
  return raw && typeof raw === 'object' && raw.uid ? raw : null;
}

const state = {
  view:'matches', scope:'shortlist', scopeAuto:true, query:'', kind:'', sort:'recent', visa:'',
  page:1, pages:1, saved:readSaved(), applied:readApplied(), hidden:readHidden(),
  decisions:readDecisionRecords(), outbox:readOutbox(), cloudAuth:readCloudAuth(),
  snapshot:false, dataMode:'connecting', generationId:null,
  allJobs:null, excludedJobs:null, profile:{}, overview:{},
  discovery:{sources:[],contacts:[],updates:[]}, request:0, jobsAbort:null, syncErrors:{}
};
const jobCache = new Map();
const detailCache = new Map();
let toastTimer;

function isHostedOrigin() {
  return typeof location !== 'undefined' && (location.hostname.endsWith('.web.app') || location.hostname.endsWith('.firebaseapp.com'));
}

const defaultServer = isHostedOrigin() ? 'https://34-59-2-73.sslip.io' : '';
const connection = {
  url: typeof sessionStorage==='undefined' ? '' : (sessionStorage.getItem('aaroh_server') ?? defaultServer),
  token: typeof sessionStorage==='undefined' ? '' : (sessionStorage.getItem('aaroh_token') || '')
};

function fetchWithTimeout(url, options={}, timeoutMs=4000, externalSignal=null) {
  const controller = typeof AbortController !== 'undefined' ? new AbortController() : null;
  let timedOut = false;
  let timerId = null;
  if (externalSignal && controller) {
    if (externalSignal.aborted) controller.abort();
    else externalSignal.addEventListener('abort', () => controller.abort(), {once: true});
  }
  const rejectTimeout = () => {
    timedOut = true;
    if (controller) controller.abort();
  };
  if (controller) {
    timerId = setTimeout(rejectTimeout, timeoutMs);
    if (timerId && typeof timerId.unref === 'function') timerId.unref();
  }

  const fetchOptions = {...options};
  if (controller) fetchOptions.signal = controller.signal;

  return fetch(url, fetchOptions).then(res => {
    if (!res || typeof res.json !== 'function') {
      if (timerId) clearTimeout(timerId);
      return res;
    }
    const origJson = res.json.bind(res);
    res.json = () => {
      if (timedOut) return Promise.reject(new Error('Request timed out reading body.'));
      return new Promise((resolve, reject) => {
        const abortListener = () => reject(new Error('Request aborted or timed out.'));
        if (controller) {
          if (controller.signal.aborted) return abortListener();
          controller.signal.addEventListener('abort', abortListener, {once: true});
        }
        origJson().then(
          val => { if (timerId) clearTimeout(timerId); if (controller) controller.signal.removeEventListener('abort', abortListener); resolve(val); },
          err => { if (timerId) clearTimeout(timerId); if (controller) controller.signal.removeEventListener('abort', abortListener); reject(err); }
        );
      });
    };
    return res;
  }, err => {
    if (timerId) clearTimeout(timerId);
    throw err;
  });
}

async function apiFetch(path, options={}) {
  const headers = {...options.headers};
  if (connection.token) headers.Authorization = 'Bearer ' + connection.token;
  const localRead = !connection.url && typeof location !== 'undefined' &&
    ['127.0.0.1', 'localhost', '[::1]'].includes(location.hostname);
  const timeoutMs = /\/(prefill|auto-apply)$/.test(path) ? 180000 : options.method === 'POST' ? 10000 : localRead || connection.token ? 90000 : 2500;
  return fetchWithTimeout(connection.url + path, {...options, headers, cache:'no-store'}, timeoutMs, options.signal || null);
}

function decodeFsValue(val) {
  if (!val || typeof val !== 'object') return val;
  if ('nullValue' in val) return null;
  if ('booleanValue' in val) return Boolean(val.booleanValue);
  if ('integerValue' in val) return Number(val.integerValue);
  if ('doubleValue' in val) return Number(val.doubleValue);
  if ('stringValue' in val) return val.stringValue;
  if ('timestampValue' in val) return val.timestampValue;
  if ('arrayValue' in val) return list(val.arrayValue.values).map(decodeFsValue);
  if ('mapValue' in val) {
    const out = {};
    for (const [k, v] of Object.entries(val.mapValue.fields || {})) out[k] = decodeFsValue(v);
    return out;
  }
  return null;
}

function decodeFsDoc(doc) {
  const out = {};
  for (const [k, v] of Object.entries(doc?.fields || {})) out[k] = decodeFsValue(v);
  return out;
}

function encodeFsValue(value) {
  if (value === null || value === undefined) return {nullValue: null};
  if (typeof value === 'boolean') return {booleanValue: value};
  if (typeof value === 'number') return Number.isInteger(value) ? {integerValue: String(value)} : {doubleValue: value};
  if (typeof value === 'string') return {stringValue: value};
  if (Array.isArray(value)) return {arrayValue: {values: value.map(encodeFsValue)}};
  if (typeof value === 'object') {
    const fields = {};
    for (const [k, v] of Object.entries(value)) if (v !== undefined) fields[k] = encodeFsValue(v);
    return {mapValue: {fields}};
  }
  return {stringValue: String(value)};
}

function encodeFsFields(obj) {
  const fields = {};
  for (const [k, v] of Object.entries(obj || {})) if (v !== undefined) fields[k] = encodeFsValue(v);
  return fields;
}

async function ensureFreshCloudToken() {
  const auth = state.cloudAuth;
  if (!auth || !auth.uid) return null;
  if (auth.idToken && auth.expiresAt && Date.now() < auth.expiresAt - 60000) return auth.idToken;
  if (!auth.refreshToken) return auth.idToken || null;
  try {
    const body = new URLSearchParams({grant_type: 'refresh_token', refresh_token: auth.refreshToken});
    const res = await fetchWithTimeout(`https://securetoken.googleapis.com/v1/token?key=${FIREBASE_CONFIG.apiKey}`, {
      method: 'POST',
      headers: {'Content-Type': 'application/x-www-form-urlencoded'},
      body: body.toString()
    }, 5000);
    if (!res.ok) return null;
    const data = await res.json();
    state.cloudAuth = {
      ...auth,
      idToken: data.id_token,
      refreshToken: data.refresh_token || auth.refreshToken,
      expiresAt: Date.now() + Number(data.expires_in || 3600) * 1000
    };
    writeStorageJson('aaroh_cloud_auth', state.cloudAuth);
    return state.cloudAuth.idToken;
  } catch {
    return null;
  }
}

async function fsGetDoc(path, authToken=null) {
  const headers = {};
  if (authToken) headers.Authorization = 'Bearer ' + authToken;
  const res = await fetchWithTimeout(`${FIRESTORE_BASE}/${path}`, {headers, cache: 'no-store'}, 3500);
  if (!res.ok) return null;
  const doc = await res.json();
  return decodeFsDoc(doc);
}

async function fsListCollection(colPath, authToken=null, pageSize=500) {
  const headers = {};
  if (authToken) headers.Authorization = 'Bearer ' + authToken;
  const items = [];
  let pageToken = '';
  for (let i = 0; i < 10; i++) {
    const qs = new URLSearchParams({pageSize: String(pageSize)});
    if (pageToken) qs.set('pageToken', pageToken);
    const res = await fetchWithTimeout(`${FIRESTORE_BASE}/${colPath}?${qs.toString()}`, {headers, cache: 'no-store'}, 4500);
    if (!res.ok) return null;
    const data = await res.json();
    for (const d of list(data.documents)) items.push(decodeFsDoc(d));
    if (!data.nextPageToken) break;
    pageToken = data.nextPageToken;
  }
  return items;
}

async function fsRunQuery(structuredQuery, authToken=null) {
  const headers = {'Content-Type': 'application/json'};
  if (authToken) headers.Authorization = 'Bearer ' + authToken;
  const res = await fetchWithTimeout(`${FIRESTORE_BASE}:runQuery`, {
    method: 'POST', headers, body: JSON.stringify({structuredQuery}), cache: 'no-store'
  }, 4500);
  if (!res.ok) return null;
  const rows = await res.json();
  return list(rows).filter(r => r && r.document).map(r => decodeFsDoc(r.document));
}

async function fsUpsertDoc(path, payload, authToken) {
  const res = await fetchWithTimeout(`${FIRESTORE_BASE}/${path}`, {
    method: 'PATCH',
    headers: {'Authorization': 'Bearer ' + authToken, 'Content-Type': 'application/json'},
    body: JSON.stringify({fields: encodeFsFields(payload)}),
    cache: 'no-store'
  }, 6000);
  if (!res.ok) throw new Error(`Firestore HTTP ${res.status}`);
  return decodeFsDoc(await res.json());
}

function showConnection() {
  $('server-url').value = connection.url;
  $('access-token').value = connection.token;
  $('connection-dialog').showModal();
}
function updateAuthUi() {
  const auth = state.cloudAuth;
  if ($('auth-button')) $('auth-button').textContent = auth ? `Cloud: ${auth.email || 'Signed in'}` : 'Sign in to sync';
  if ($('auth-status-text')) $('auth-status-text').textContent = auth
    ? `Signed in as ${auth.email || auth.uid}. Your applied, dismissed, saved and profile state syncs across devices.`
    : 'Sign in with your Firebase account so your applied, dismissed, saved and profile choices sync across browsers.';
  if ($('cloud-signout-button')) $('cloud-signout-button').hidden = !auth;
  updateSyncBanner();
}
function updateSyncBanner() {
  const pending = state.outbox.length;
  if ($('sync-pending-count')) $('sync-pending-count').textContent = pending;
  if ($('sync-retry-button')) $('sync-retry-button').hidden = pending === 0;
}
function updateModeLabel() {
  const el = $('mode-status');
  if (!el) return;
  const modeText = {
    live_vm: 'Workspace connected',
    firestore: 'Cloud store active',
    snapshot: 'Saved snapshot',
    unavailable: 'Connection unavailable'
  }[state.dataMode] || 'Connecting…';
  const authSuffix = state.cloudAuth ? ' · Synced' : '';
  el.textContent = modeText + authSuffix;
}
function toast(message) { $('toast').textContent=message; $('toast').hidden=false; clearTimeout(toastTimer); toastTimer=setTimeout(()=>$('toast').hidden=true,4500); }
function notice(message) { $('notice').textContent=message; $('notice').hidden=!message; }

function normalizeJob(job) {
  const result={...job};
  for (const key of ['matched_skills','missing_skills','review_reasons']) {
    let value=result[key];
    if (typeof value==='string') { try { value=JSON.parse(value); } catch { value=value.split(','); } }
    result[key]=list(value).filter(x=>typeof x==='string');
  }
  if (!result.description && result.description_preview) result.description = result.description_preview;
  result.remote_type=typeof result.remote_type==='string'?result.remote_type:'unknown';
  result.assessment=result.assessment && typeof result.assessment==='object' ? result.assessment : {status:'NEEDS_REVIEW',reasons:['This older record needs reassessment.'],access:{},experience_evidence:[]};
  result.shortlist_ready=isReady(result);
  return result;
}
function isReady(job) {
  let evidence=job.evidence||{};
  if(typeof evidence==='string'){try{evidence=JSON.parse(evidence);}catch{return false;}}
  const check=evidence.verification||{};
  return job.shortlist_ready===true && job.availability_status==='OPEN' && check.state==='OPEN'
    && check.identity_verified===true && check.application_route_verified===true
    && Date.parse(check.expires_at)>Date.now() && Date.parse(check.checked_at)<=Date.now();
}

function hasVerifiedForm(job) {
  const check = jsonObject(job.evidence).verification || {};
  return job.availability_status === 'OPEN' && check.state === 'OPEN' &&
    check.identity_verified === true && check.application_route_verified === true &&
    Date.parse(check.checked_at) <= Date.now() && Date.parse(check.expires_at) > Date.now();
}

const fillingJobs = new Set();
const fillMessages = new Map();
function prefillAction(id, title, submit=false, showMode=false) {
  const label = showMode ? `<strong>Auto apply</strong><small>${esc(title)}</small>` : esc(title);
  return `<div class="apply-control"><button class="button primary apply-primary" data-prefill="${esc(id)}" data-submit="${submit}" ${fillingJobs.has(id)?'disabled':''}>${label}</button>
    <small style="display:block;overflow-wrap:anywhere" role="status" data-fill-message="${esc(id)}">${esc(fillMessages.get(id) || '')}</small></div>`;
}
function prefillControl(job) {
  if (job.assessment?.status === 'INELIGIBLE' ||
      job.availability_status === 'CLOSED' || state.hidden.includes(job.job_id) || state.applied.includes(job.job_id) ||
      ['APPLIED','DISMISSED','ARCHIVED','REJECTED','SKIPPED'].includes(job.decision_status) ||
      ['APPLIED_CONFIRMED','SELF_REPORTED','CONFIRMED_SUBMITTED'].includes(job.application_status)) return '';
  if (state.snapshot || !state.overview?.capabilities?.personal_prefill) {
    const params = new URLSearchParams({job:job.job_id, source:safeUrl(job.job_url)});
    return `<a class="button primary apply-primary" href="http://127.0.0.1:8086/#${esc(params.toString())}" target="_blank" rel="noopener noreferrer">Auto apply on my PC</a>`;
  }
  const form = jsonObject(job.evidence).verification?.application_url;
  const submit = Boolean(state.overview.capabilities.automatic_lever && isReady(job) && /^https:\/\/jobs\.lever\.co\//.test(job.job_url) && /^https:\/\/jobs\.lever\.co\//.test(form || ''));
  return prefillAction(job.job_id, submit ? 'Submit via Lever' : hasVerifiedForm(job) ? 'Autofill in Chrome' : 'Check & autofill', submit, true);
}
function employerApplyLink(job) {
  const evidence=jsonObject(job.evidence);
  const url=(hasVerifiedForm(job) && safeUrl(evidence.verification?.application_url)) || safeUrl(evidence.employer_jd?.source_url) || safeUrl(job.job_url);
  return url ? `<a class="button apply-primary apply-link" href="${esc(url)}" target="_blank" rel="noopener noreferrer">Apply on site ↗</a>` : '';
}
async function startPrefill(id, submit=false) {
  if (fillingJobs.has(id)) return;
  fillingJobs.add(id);
  function feedback(message) {
    fillMessages.set(id,message);
    document.querySelectorAll('[data-fill-message]').forEach(el=>{if(el.dataset.fillMessage===id) el.textContent=message;});
    document.querySelectorAll('button[data-prefill]').forEach(el=>{if(el.dataset.prefill===id) el.disabled=fillingJobs.has(id);});
  }
  feedback('Checking the employer form and connecting to your Chrome…');
  let message;
  try {
    const response = await apiFetch('/api/dashboard/jobs/'+encodeURIComponent(id)+(submit?'/auto-apply':'/prefill'),{method:'POST'});
    const data = await response.json();
    if (!response.ok) throw Error(data.detail || 'The application check failed.');
    message = data.message;
    detailCache.delete(id);
  } catch(error) { message = error.message; }
  finally { fillingJobs.delete(id); feedback(message || 'Check Applications for the latest status.'); }
}

async function getData(api, snapshot, opts={}) {
  const isHosted = isHostedOrigin() && !connection.token;
  if (isHosted && snapshot) {
    try {
      const response = await fetchWithTimeout(snapshot, {cache: 'no-cache'}, 5000, opts.signal);
      if (response.ok) {
        const payload = await response.json();
        state.snapshot = true;
        if (opts.firestoreDoc || state.dataMode !== 'firestore') state.dataMode = 'snapshot';
        updateModeLabel();
        return payload;
      }
    } catch {}
    if (opts.firestoreDoc) {
      try {
        const fsDoc = await fsGetDoc(opts.firestoreDoc);
        if (fsDoc && (fsDoc.total !== undefined || fsDoc.items || fsDoc.discovered !== undefined)) {
          state.snapshot = true;
          if (state.dataMode !== 'live_vm') state.dataMode = 'firestore';
          updateModeLabel();
          return fsDoc;
        }
      } catch {}
    }

  }
  if (!state.snapshot) {
    try {
      const response = await apiFetch(api, {signal: opts.signal});
      if (!response.ok) throw Error(response.status===401?'Enter your workspace access token using Connect workspace.':`HTTP ${response.status}`);
      const payload = await response.json();
      state.dataMode = 'live_vm';
      updateModeLabel();
      return payload;
    } catch(error) {
      if (!snapshot || connection.token || opts.signal?.aborted) throw error;
    }
  }
  if (!snapshot) throw Error('Connect the local service to use this action.');
  const response = await fetchWithTimeout(snapshot, {cache:'default'}, 5000, opts.signal || null);
  if (!response.ok) throw Error('Saved data is unavailable.');
  const payload = await response.json();
  state.snapshot = true;
  if (state.dataMode === 'connecting') state.dataMode = 'snapshot';
  updateModeLabel();
  return payload;
}

async function loadSnapshotJobs(scope) {
  if (scope === 'shortlist' && Array.isArray(state.overview.shortlist_cards)) {
    return state.overview.shortlist_cards.map(normalizeJob);
  }
  if (scope === 'excluded') {
    if (!state.excludedJobs) {
      if (state.dataMode === 'firestore') {
        const rows = await fsRunQuery({
          from: [{collectionId: 'public_jobs_summary'}],
          where: {fieldFilter: {field: {fieldPath: 'scope'}, op: 'EQUAL', value: {stringValue: 'excluded'}}},
          limit: 500
        }).catch(() => null);
        if (rows && rows.length) {
          state.excludedJobs = rows.map(normalizeJob);
          return state.excludedJobs;
        }
      }
      try {
        const data = await getData('/api/dashboard/jobs?scope=excluded&page_size=48', '/data/excluded_jobs.json');
        state.excludedJobs = list(data.items).map(normalizeJob);
      } catch (e) {
        state.excludedJobs = state.allJobs || [];
      }
    }
    return state.excludedJobs;
  }
  if (!state.allJobs) {
    if (state.dataMode === 'firestore') {
      let rows = await fsRunQuery({
        from: [{collectionId: 'public_jobs_summary'}],
        where: {fieldFilter: {field: {fieldPath: 'scope'}, op: 'IN', value: {arrayValue: {values: [{stringValue: 'shortlist'}, {stringValue: 'review'}]}}}},
        limit: 1000
      }).catch(() => null);
      if (!rows || !rows.length) {
        rows = await fsListCollection('public_jobs_summary', null, 500).catch(() => null);
      }
      if (rows && rows.length) {
        state.allJobs = rows.map(normalizeJob);
      }
    }
    if (!state.allJobs) {
      const data = await getData('/api/dashboard/jobs?scope=audit&page_size=48','/data/jobs.json');
      state.allJobs = list(data.items).map(normalizeJob);
    }
  }
  const current = state.allJobs;
  const count = scope => filterSnapshot(current, {scope, countOnly:true}).total;
  const vCount = count('shortlist');
  const rCount = count('review');
  const forms = count('verified_forms');
  Object.assign(state.overview, {total:vCount, needs_review:rCount, verified_forms:forms});
  const eCount = state.overview?.excluded ?? current.filter(j => j.assessment.status === 'INELIGIBLE').length;
  for (const [id,value] of Object.entries({'stat-matches':vCount,'tab-forms-count':forms,'nav-match-count':forms,'tab-match-count':vCount,'stat-review':rCount,'tab-review-count':rCount,'stat-excluded':eCount,'tab-excluded-count':eCount})) {
    if ($(id)) $(id).textContent = value;
  }
  return current;
}

const views={
  matches:['Jobs','Your next step in AI.','Specific vacancies with current evidence, matched to your profile and employer preferences.'],
  organizations:['Organizations','Discover employers worth knowing.','Employers with AI roles that accept entry-level candidates.'],
  remote:['Remote from India','Good work. Anywhere you are.','Only postings that explicitly permit remote work from India or worldwide.'],
  international:['International & visas','Your skills can travel.','Worldwide remote roles and overseas opportunities with clear work-access evidence.'],
  research:['Research & fellowships','Make room for discovery.','AI research, project appointments and fellowships, with qualification requirements in view.'],
  news:['Hiring news','Fresh hiring news and announcements.','Web, job-news feeds and public social announcements, with original links and observed dates.'],
  government:['Government & projects','Build something that matters.','Public-sector AI hiring, research calls, grants and project opportunities from official sources.'],
  contacts:['Hiring contacts','Find the right conversation.','Publicly sourced contacts connected to AI organizations. Every contact includes its evidence.'],
  saved:['Saved opportunities','Keep the possibilities close.','The roles you bookmarked, with their latest recorded eligibility.'],
  applications:['Applications','A clear view of your progress.','Review your tracked applications, cloud sync state and Chrome staging history.'],
  sources:['Activity & sources','Know where every lead starts.','Coverage, polling health and official sources. A configured source is not a hiring claim.'],
  profile:['My profile','The work behind your next step.','Your experience, skills and projects are the source of truth for matching.'],
  walkin:['Walk-In Drives','Walk-in & off-campus hiring.','Walk-in announcements with source evidence, event dates and verification status. Confirm details before travelling.']
};

function switchView(view) {
  if (!views[view]) view='matches';
  state.view=view;state.page=1;
  const verifiedCount = state.overview?.total ?? 0;
  state.scope = state.overview?.verified_forms > 0 ? 'verified_forms' : verifiedCount > 0 ? 'shortlist' : 'review';
  state.kind='';state.visa='';state.query='';
  $('search').value='';$('kind-filter').value='';
  document.querySelectorAll('[data-view]').forEach(button=>{button.classList.toggle('active',button.dataset.view===view);if(button.classList.contains('nav'))button.setAttribute('aria-current',button.dataset.view===view?'page':'false');});
  const [crumb,title,description]=views[view];$('breadcrumb').textContent=crumb;$('page-title').textContent=title;$('page-description').textContent=description;
  const isJobs=['matches','remote','international','research','government','saved'].includes(view);
  for(const section of ['jobs','updates','contacts','sources','profile','applications','organizations','walkin']) {
    const el=$(section+'-section'); if (el) el.hidden=true;
  }
  $('dashboard-stats').hidden=!isJobs;$('jobs-section').hidden=!isJobs;
  $('sidebar').classList.remove('open');notice('');
  document.querySelector('.scope-tabs').hidden=view==='saved';
  $('board-title').textContent=view==='saved'?'Your saved opportunities':view==='government'?'Hiring & project roles':view==='research'?'Research opportunities':'Opportunities for you';
  $('view-options').innerHTML=view==='international'?'<button class="chip-button active" data-visa="">All accessible roles</button><button class="chip-button" data-visa="YES">Explicit visa sponsorship</button>':'';
  if(isJobs) fetchJobs();
  if(view==='walkin'){ $('walkin-section').hidden=false; loadWalkinDrives(); }
  if(['government','research','news'].includes(view)){ $('updates-section').hidden=false;renderUpdates(); }
  if(view==='organizations'){ $('organizations-section').hidden=false;renderOrganizations(); }
  if(view==='contacts'){ $('contacts-section').hidden=false;renderContacts(); }
  if(view==='sources'){ $('sources-section').hidden=false;renderSources(); }
  if(view==='profile'){ $('profile-section').hidden=false;renderProfile();loadProfile(); }
  if(['news','research','government','sources','contacts'].includes(view)) loadDiscovery();
  if(view==='applications'){ $('applications-section').hidden=false;renderApplications(); }
}

function paramsForView() {
  return {scope:state.view==='saved'?'saved':state.scope,q:state.query,sort:state.sort,page:state.page,page_size:12,
    kind:state.kind || (state.view==='research'?'research_any':state.view==='government'?'government_any':''),
    track:state.view==='international'?'international':'',remote:state.view==='remote'?'any_remote':'',visa:state.visa,
    ids:state.view==='saved'?state.saved.join(','):''};
}

function filterSnapshot(jobs, params) {
  let items=jobs.filter(j=>['excluded','saved'].includes(params.scope)||(j.availability_status!=='CLOSED'&&!['CLOSED','ARCHIVED_CLOSED'].includes(j.status)));
  if (['shortlist', 'review', 'verified_forms'].includes(params.scope)) {
    items = items.filter(j => !state.hidden.includes(j.job_id) && !state.applied.includes(j.job_id));
  }
  if(params.scope==='saved') items=items.filter(j=>state.saved.includes(j.job_id));
  else if(params.scope==='shortlist') items=items.filter(isReady);
  else if(params.scope==='verified_forms') items=items.filter(j=>j.assessment.status!=='INELIGIBLE' && hasVerifiedForm(j));
  else if(params.scope==='review') items=items.filter(j=>(j.assessment.status||j.eligibility_status)!=='INELIGIBLE'&&!isReady(j));
  else if(params.scope!=='audit')items=items.filter(j=>(j.assessment.status||j.eligibility_status)===(['eligible','all'].includes(params.scope)?'ELIGIBLE':'INELIGIBLE'));
  if(params.remote) items=items.filter(j=>['remote_worldwide','remote_india'].includes(j.remote_type));
  if(params.track) items=items.filter(j=>j.track==='international'||j.remote_type==='remote_worldwide'||j.visa_sponsorship==='YES');
  if(params.visa) items=items.filter(j=>j.visa_sponsorship===params.visa);
  if(params.kind){ const kinds=params.kind==='research_any'?['research','fellowship']:params.kind==='government_any'?['government','project']:[params.kind];items=items.filter(j=>kinds.includes(j.opportunity_type)); }
  if(params.q){const aliases={bangalore:['bangalore','bengaluru'],bengaluru:['bangalore','bengaluru'],genai:['genai','generative ai']};const tokens=params.q.toLowerCase().split(/\s+/).slice(0,8);items=items.filter(j=>tokens.every(t=>(aliases[t]||[t]).some(v=>[j.title,j.company,j.description,j.location,j.portal,j.job_id].join(' ').toLowerCase().includes(v))));}
  if (params.countOnly) return {total:items.length};
  items.sort((a,b)=>{
    if(params.sort==='company') return String(a.company||'').localeCompare(String(b.company||''));
    if(params.sort==='fit') return (b.fit_score||0)-(a.fit_score||0)||(b.id||0)-(a.id||0);
    const parseTime = j => {
      const d = params.sort==='discovered' ? (j.created_at || j.updated_at) : (j.posted_at || j.date_posted || j.created_at || j.updated_at);
      if (!d) return 0;
      const t = new Date(d).getTime();
      return isNaN(t)||t>Date.now() ? 0 : t;
    };
    const diff = parseTime(b) - parseTime(a);
    return diff || ((b.id || 0) - (a.id || 0));
  });
  if(params.sort==='diverse') {
    const groups=new Map();for(const job of items){const key=(job.company||'').toLowerCase();if(!groups.has(key))groups.set(key,[]);groups.get(key).push(job);}
    items=[];let index=0;while([...groups.values()].some(g=>index<g.length)){for(const group of groups.values())if(group[index])items.push(group[index]);index++;}
  }
  return {items:items.slice((params.page-1)*12,params.page*12),total:items.length,page:params.page,pages:Math.max(1,Math.ceil(items.length/12))};
}

async function fetchJobs(opts={}) {
  if (state.jobsAbort) { try { state.jobsAbort.abort(); } catch {} }
  const controller = typeof AbortController !== 'undefined' ? new AbortController() : null;
  state.jobsAbort = controller;
  const request = ++state.request;
  const params = paramsForView();
  if (!opts.silent) {
    $('jobs-grid').innerHTML='<div class="skeleton"></div><div class="skeleton"></div>';
    $('results-count').textContent='Loading opportunities…';
  }
  document.querySelectorAll('[data-scope]').forEach(b=>{b.classList.toggle('selected',b.dataset.scope===state.scope);b.setAttribute('aria-selected',String(b.dataset.scope===state.scope));});
  try {
    let data;
    const targetSnapshot = params.scope === 'excluded' ? '/data/excluded_jobs.json' : '/data/jobs.json';
    if (!state.snapshot) {
      data = await getData('/api/dashboard/jobs?'+new URLSearchParams(params), targetSnapshot, {signal: controller?.signal});
      if (state.snapshot && params.scope !== 'excluded') state.allJobs = list(data.items).map(normalizeJob);
    }
    if (state.snapshot) {
      const first = state.overview.review_page;
      const defaultReview = state.view === 'matches' && params.scope === 'review' && params.page === 1
        && params.sort === 'recent' && !params.kind && !params.q && !state.hidden.length && !state.applied.length
        && first?.total === state.overview.needs_review && Array.isArray(first?.items);
      data = defaultReview ? first : filterSnapshot(await loadSnapshotJobs(params.scope), params);
    }
    if (request !== state.request) return;
    if (!Array.isArray(data.items)) throw Error('Invalid opportunity data.');
    let jobs = data.items.map(normalizeJob);
    if (['shortlist', 'review', 'verified_forms'].includes(state.scope)) {
      jobs = jobs.filter(j => !state.hidden.includes(j.job_id) && !state.applied.includes(j.job_id));
    }
    jobs.forEach(j=>jobCache.set(j.job_id,j));state.pages=data.pages;
    renderJobs(jobs);
    $('results-count').textContent=`${data.total} ${state.scope==='review'?'leads to review':state.scope==='excluded'?'excluded records':'opportunities'} · showing ${jobs.length}`;
    $('page-label').textContent=`Page ${data.page} of ${data.pages}`;$('prev-page').disabled=data.page<=1;$('next-page').disabled=data.page>=data.pages;
    $('board-description').textContent=state.scope==='verified_forms'?'Aaroh checked that the employer’s application form opens for this role. Check Details for any outstanding requirements.':state.scope==='excluded'?'Why these roles do not meet your current criteria.':state.scope==='review'?'Open the evidence to see which requirements still need checking.':'Experience and skill fit come before the job title.';
  } catch(error) {
    if (request !== state.request || error?.name === 'AbortError') return;
    $('jobs-grid').innerHTML=empty('Could not load opportunities','The service or saved data is unavailable. You can retry without changing your filters.','Retry','retry');
    $('results-count').textContent='Unable to load';$('prev-page').disabled=true;$('next-page').disabled=true;
  }
}

function empty(title,text,button,action){return `<div class="empty"><div class="empty-icon">◎</div><h3>${esc(title)}</h3><p>${esc(text)}</p>${button?`<button class="button" data-action="${action}">${esc(button)}</button>`:''}</div>`;}
function renderJobs(jobs) {
  if(!jobs.length){
    if (state.scope === 'shortlist') {
      const reviewCount = state.overview?.needs_review ?? 0;
      $('jobs-grid').innerHTML = `
        <div class="empty">
          <div class="empty-icon">◎</div>
          <h3>No roles meet all saved preferences in this view.</h3>
          <p>Ready to apply requires a checked form and a match for every targeting preference. There are <strong>${reviewCount} job opportunities</strong> waiting for your review.</p>
          <button class="button primary" data-scope="review" style="margin-top:14px">View ${reviewCount} review leads →</button>
        </div>
      `;
      return;
    }
    $('jobs-grid').innerHTML=empty(state.view==='saved'?'No saved opportunities yet.':'No verified vacancies in this view.',state.scope==='shortlist'?'Checks must establish a real opening, your eligibility and a suitable employer. Review leads or inspect source activity.':'Try another filter or inspect source coverage.','View source activity','sources');
    return;
  }
  let lastCompany='';
  $('jobs-grid').innerHTML=jobs.map(job=>{
    const a=job.assessment;const quote=list(a.experience_evidence)[0]?.quote||list(a.entry_evidence)[0];
    const ready=isReady(job);const status=a.status;const reason=ready?quote:list(job.review_reasons)[0]||a.summary;
    const group=state.sort==='company'&&lastCompany!==job.company?`<h3 class="employer-heading">${esc(job.company)}</h3>`:'';lastCompany=job.company;
    return `${group}<article class="job-card"><div class="row-main"><div class="row-title"><h3>${esc(job.title)}</h3><span class="badge ${ready?'eligible':status==='INELIGIBLE'?'excluded':'review'}">${ready?'Ready to apply':hasVerifiedForm(job)?'Form verified':status==='INELIGIBLE'?'Excluded':'Needs checking'}</span></div><p class="company-name">${esc(job.company)} <span class="source-name">&middot; ${esc(job.portal)}</span></p><div class="job-meta"><span>${esc(job.location||'Location unstated')}</span><span>${esc(label(job.remote_type))}</span><span>${a.minimum_experience==null?'Experience unstated':a.minimum_experience===0?'Freshers accepted':`${esc(a.minimum_experience)} year minimum`}</span><span>Posted ${date(job.posted_at||job.date_posted)}</span></div><p class="row-evidence">${esc(reason||'Source evidence needed.')}</p><div class="skills">${list(job.matched_skills).slice(0,3).map(skill=>`<span class="skill">${esc(skill)}</span>`).join('')}${job.matched_skills.length>3?`<span class="fine-print">+${job.matched_skills.length-3}</span>`:''}</div></div><div class="row-actions"><div class="apply-actions">${employerApplyLink(job)}${prefillControl(job)}</div><button class="bookmark ${state.saved.includes(job.job_id)?'saved':''}" data-save="${esc(job.job_id)}" aria-label="Save ${esc(job.title)}">${state.saved.includes(job.job_id)?'&#9733;':'&#9734;'}</button><button class="button" data-detail="${esc(job.job_id)}">Details &rarr;</button><button class="button" data-quick-apply="${esc(job.job_id)}" title="Record an application you already sent">✓ Mark applied</button>${ready&&!state.snapshot&&!state.overview?.capabilities?.personal_prefill?`<button class="button primary" data-approve="${esc(job.job_id)}">Stage in Chrome</button>`:''}</div></article>`;
  }).join('');
}

function saveLocalDecisionState() {
  writeStorageJson('aaroh_applied_jobs', state.applied);
  writeStorageJson('aaroh_hidden_jobs', state.hidden);
  writeStorageJson('aaroh_decision_records', state.decisions);
  writeStorageJson('aaroh_decision_outbox', state.outbox);
  updateSyncBanner();
}

function enqueueDecisionMutation(entry) {
  state.outbox = [...state.outbox.filter(x => x.job_id !== entry.job_id), entry];
  saveLocalDecisionState();
}

async function dispatchDecisionToRemotes(entry) {
  const errors = [];
  let anyConfigured = false;
  let anySucceeded = false;

  const token = await ensureFreshCloudToken();
  if (token && state.cloudAuth?.uid) {
    anyConfigured = true;
    try {
      await fsUpsertDoc(`users/${state.cloudAuth.uid}/decisions/${encodeURIComponent(entry.job_id)}`, {
        job_id: entry.job_id,
        decision: entry.decision,
        application_status: entry.application_status || (entry.decision === 'APPLIED' ? 'SELF_REPORTED' : 'NOT_APPLIED'),
        receipt_verified: Boolean(entry.receipt_verified),
        title: entry.title || entry.job_id,
        company: entry.company || '',
        portal: entry.portal || '',
        job_url: entry.job_url || '',
        source: entry.source || 'user_self_report',
        updated_at: entry.updated_at
      }, token);
      anySucceeded = true;
    } catch (err) {
      errors.push('Cloud: ' + err.message);
    }
  }

  const canBackend = Boolean(connection.url || (!isHostedOrigin()));
  if (canBackend) {
    anyConfigured = true;
    const action = entry.decision === 'APPLIED' ? 'applied' : entry.decision === 'NONE' ? 'undo' : 'dismiss';
    try {
      const res = await apiFetch(`/api/dashboard/jobs/${encodeURIComponent(entry.job_id)}/${action}`, {method: 'POST'});
      if (res && res.ok) {
        anySucceeded = true;
      } else {
        errors.push(`Backend: HTTP ${res ? res.status : 'offline'}`);
      }
    } catch (err) {
      errors.push('Backend: ' + err.message);
    }
  }

  if (!anyConfigured) return {status: 'local_only', errors: ['Sign in to Cloud sync or connect workspace to persist across devices.']};
  if (errors.length === 0 && anySucceeded) return {status: 'synced', errors: []};
  if (anySucceeded && errors.length) return {status: 'partial', errors};
  return {status: 'failed', errors};
}

async function flushDecisionOutbox() {
  if (!state.outbox.length) return;
  const remaining = [];
  for (const entry of state.outbox) {
    const res = await dispatchDecisionToRemotes(entry);
    if (res.status === 'synced') {
      if (state.decisions[entry.job_id]) state.decisions[entry.job_id].sync_status = 'synced';
      delete state.syncErrors[entry.job_id];
    } else {
      if (state.decisions[entry.job_id]) state.decisions[entry.job_id].sync_status = res.status;
      state.syncErrors[entry.job_id] = res.errors.join('; ');
      remaining.push(entry);
    }
  }
  state.outbox = remaining;
  saveLocalDecisionState();
}

async function syncDecisionsFromRemotes() {
  const merged = {...state.decisions};
  const token = await ensureFreshCloudToken();
  if (token && state.cloudAuth?.uid) {
    try {
      const docs = await fsListCollection(`users/${state.cloudAuth.uid}/decisions`, token, 500);
      if (docs) {
        for (const d of docs) {
          if (!d.job_id) continue;
          const cur = merged[d.job_id];
          if (!cur || String(d.updated_at || '') >= String(cur.updated_at || '')) {
            merged[d.job_id] = {...d, sync_status: 'synced'};
          }
        }
      }
    } catch {}
  }
  if (connection.token || !isHostedOrigin()) {
    try {
      const res = await apiFetch('/api/dashboard/user/decisions');
      if (res && res.ok) {
        const data = await res.json();
        for (const d of list(data.decisions)) {
          if (!d.job_id) continue;
          const cur = merged[d.job_id];
          if (!cur || String(d.updated_at || '') >= String(cur.updated_at || '')) {
            merged[d.job_id] = {...d, sync_status: 'synced'};
          }
        }
      }
    } catch {}
  }
  state.decisions = merged;
  const applied = new Set();
  const hidden = new Set();
  for (const [jid, rec] of Object.entries(merged)) {
    if (rec.decision === 'APPLIED') { applied.add(jid); hidden.add(jid); }
    else if (['DISMISSED', 'ARCHIVED', 'REJECTED', 'SKIPPED'].includes(rec.decision)) { hidden.add(jid); }
  }
  state.applied = [...applied];
  state.hidden = [...hidden];
  saveLocalDecisionState();
}

async function applyDecision(id, decision) {
  const cached = jobCache.get(id) || state.decisions[id] || {};
  const nowIso = new Date().toISOString();
  const record = {
    job_id: id,
    decision,
    application_status: decision === 'APPLIED' ? (cached.application_status === 'APPLIED_CONFIRMED' ? 'APPLIED_CONFIRMED' : 'SELF_REPORTED') : 'NOT_APPLIED',
    receipt_verified: Boolean(cached.receipt_verified || cached.application_status === 'APPLIED_CONFIRMED'),
    title: cached.title || id,
    company: cached.company || '',
    portal: cached.portal || '',
    job_url: cached.job_url || '',
    source: 'user_self_report',
    updated_at: nowIso,
    sync_status: 'pending'
  };

  if (decision === 'APPLIED') {
    if (!state.applied.includes(id)) state.applied.push(id);
    if (!state.hidden.includes(id)) state.hidden.push(id);
    state.decisions[id] = record;
  } else if (decision === 'DISMISSED') {
    state.applied = state.applied.filter(x => x !== id);
    if (!state.hidden.includes(id)) state.hidden.push(id);
    state.decisions[id] = record;
  } else {
    state.applied = state.applied.filter(x => x !== id);
    state.hidden = state.hidden.filter(x => x !== id);
    delete state.decisions[id];
  }

  const dialog = $('job-dialog');
  if (dialog && dialog.open) dialog.close();
  enqueueDecisionMutation(record);

  const res = await dispatchDecisionToRemotes(record);
  if (res.status === 'synced') {
    state.outbox = state.outbox.filter(x => x.job_id !== id);
    if (state.decisions[id]) state.decisions[id].sync_status = 'synced';
    delete state.syncErrors[id];
    saveLocalDecisionState();
    toast(decision === 'APPLIED' ? '✓ Marked applied and synced.' : decision === 'NONE' ? '✓ Opportunity restored and synced.' : '✓ Opportunity dismissed and synced.');
  } else {
    if (state.decisions[id]) state.decisions[id].sync_status = res.status;
    state.syncErrors[id] = res.errors.join('; ');
    saveLocalDecisionState();
    const verb = decision === 'APPLIED' ? 'Marked applied locally' : decision === 'NONE' ? 'Restored locally' : 'Hidden locally';
    toast(`${verb} — sync pending (${res.errors[0] || 'offline'}).`);
  }
  if (state.view === 'applications') renderApplications();
  else fetchJobs({silent: true});
}

async function markJobApplied(id) { return applyDecision(id, 'APPLIED'); }
async function hideJob(id) { return applyDecision(id, 'DISMISSED'); }
async function undoJob(id) { return applyDecision(id, 'NONE'); }

async function loadFullDetail(id) {
  if (detailCache.has(id)) return detailCache.get(id);
  if (!state.snapshot || connection.token) {
    try {
      const res = await apiFetch('/api/dashboard/jobs/' + encodeURIComponent(id));
      if (res && res.ok) {
        const full = normalizeJob(await res.json());
        detailCache.set(id, full);
        return full;
      }
    } catch {}
  }
  if (state.dataMode === 'firestore' || isHostedOrigin()) {
    try {
      const fsDetail = await fsGetDoc(`public_job_details/${encodeURIComponent(id)}`);
      if (fsDetail && fsDetail.job_id) {
        const full = normalizeJob(fsDetail);
        detailCache.set(id, full);
        return full;
      }
    } catch {}
  }
  const prefix = id.slice(0, 2).toLowerCase().replace(/[^a-z0-9]/g, '') || '00';
  try {
    const res = await fetchWithTimeout(`/data/details/${prefix}.json`, {cache: 'default'}, 4500);
    if (res && res.ok) {
      const shard = await res.json();
      if (shard && shard[id]) {
        const full = normalizeJob(shard[id]);
        detailCache.set(id, full);
        return full;
      }
    }
  } catch {}
  return jobCache.get(id) || (await loadSnapshotJobs()).find(j => j.job_id === id);
}

async function openDetails(id) {
  const dialog=$('job-dialog');if(!dialog.open)dialog.showModal();$('detail-body').innerHTML='<p class="fine-print">Loading complete opportunity details…</p>';
  try {
    const job = await loadFullDetail(id);
    if (!job) throw Error('This record is unavailable.');
    const a=job.assessment||{};
    const url=safeUrl(job.job_url);
    const isApplied=state.applied.includes(job.job_id);
    const ev = jsonObject(job.evidence);
    const ver = ev.verification || {};
    const jd = ev.employer_jd || {};
    const companyWebsite = safeUrl(jd.fields?.company_website);
    const quotes = Object.entries(jd.quotes || {}).filter(([k,v]) =>
      ['company', 'responsibility', 'experience', 'qualification'].includes(k) && typeof v === 'string' && v);
    const facts = Object.entries(jd.fields || {}).filter(([k,v]) =>
      ['employment_type','locations','posted','deadline'].includes(k) && typeof v === 'string' && v);
    const ready=isReady(job);
    const reviewNotes = list(job.review_reasons).filter(note => note !== ver.reason && !list(a.reasons).includes(note));

    $('detail-body').innerHTML = `
      <span class="badge ${ready?'eligible':a.status==='INELIGIBLE'?'excluded':'review'}">
        ${ready?'Ready to apply':hasVerifiedForm(job)?'Form verified':a.status==='INELIGIBLE'?'Excluded':'Needs review'}
      </span>
      <h2 id="detail-title" style="margin-top:12px">${esc(job.title)}</h2>
      <p class="detail-subtitle" style="color:var(--muted);margin-bottom:16px"><strong>${esc(job.company)}</strong> · ${esc(job.location||'Location unstated')} · <span class="source-name">${esc(job.portal)}</span></p>

      <div class="panel" style="background:var(--soft);border:1px solid var(--border);border-radius:10px;padding:16px;margin:16px 0;">
        <div class="apply-actions">${employerApplyLink(job)}${prefillControl(job)}</div>
        <h4 style="margin:0 0 6px 0;font-size:14px;color:var(--text);font-weight:700;">Did you apply for this job?</h4>
        <p class="fine-print" style="margin:0 0 12px 0;">
          ${isApplied ? 'You marked this role as applied. It is tracked under Applications.' : 'Clicking "Yes, I applied" records this role and immediately hides it from your review list so you can focus on new leads.'}
        </p>
        <div style="display:flex;gap:10px;flex-wrap:wrap;align-items:center;">
          ${isApplied ? `<span class="badge eligible">✓ Marked Applied</span><button class="button" data-unapply="${esc(job.job_id)}">Undo</button>` : `<button class="button primary" data-apply-action="applied" data-id="${esc(job.job_id)}">✓ Yes, I applied (Hide from feed)</button>`}
          <button class="button" data-apply-action="dismiss" data-id="${esc(job.job_id)}">✕ Not interested (Hide)</button>
          ${url ? `<a class="button" href="${esc(url)}" target="_blank" rel="noopener noreferrer">Open original posting ↗</a>` : ''}
        </div>
      </div>

      <div class="detail-facts">
        <div><span>EXPERIENCE REQUIRED</span><strong>${a.minimum_experience==null?'Not explicitly stated':a.minimum_experience===0?'Freshers welcome (0 years)':`${esc(a.minimum_experience)} year minimum`}</strong></div>
        <div><span>WORK ACCESS</span><strong>${esc(label(job.remote_type||a.access?.remote_type||'Unknown'))}</strong></div>
        <div><span>VISA SPONSORSHIP</span><strong>${esc(label(job.visa_sponsorship||a.access?.visa_sponsorship||'Unknown'))}</strong></div>
        <div><span>AVAILABILITY CHECK</span><strong>${esc(label(job.availability_status||'Unknown'))}</strong></div>
        <div><span>Posted</span><strong>${date(job.posted_at||job.date_posted)}</strong></div>
        <div><span>Discovered</span><strong>${date(job.created_at)}</strong></div>
        <div><span>Verified open</span><strong>${date(job.availability_checked_at||ver.checked_at)}</strong></div>
        <div><span>Updated</span><strong>${date(job.updated_at||job.exported_at||state.overview?.exported_at)}</strong></div>
      </div>

      ${ver.reason ? `<p class="fine-print" style="margin:8px 0"><strong>Verification note:</strong> ${esc(ver.reason)}</p>` : ''}
      ${!ready && reviewNotes.length ? `<h3>Why this role is still in review</h3><ul class="reason-list">${reviewNotes.map(note=>`<li>${esc(note)}</li>`).join('')}</ul>` : ''}
      ${list(a.reasons).length ? `<h3>Eligibility review</h3><ul class="reason-list">${a.reasons.map(r=>`<li>${esc(r)}</li>`).join('')}</ul>` : a.summary ? `<p class="fine-print">${esc(a.summary)}</p>` : ''}

      ${list(job.matched_skills).length ? `<h3>Matched skills</h3><div class="skills">${list(job.matched_skills).map(s=>`<span class="skill">${esc(s)}</span>`).join('')}</div>` : ''}
      ${list(job.missing_skills).length ? `<h3>Missing skills</h3><div class="skills">${list(job.missing_skills).map(s=>`<span class="skill missing">${esc(s)}</span>`).join('')}</div>` : ''}

      ${(facts.length || quotes.length) ? `<h3>From the employer’s posting</h3><dl>${[...facts,...quotes].map(([k,v])=>`<dt>${esc(label(k))}</dt><dd>${esc(v)}</dd>`).join('')}</dl>` : ''}
      ${companyWebsite ? `<p><a href="${esc(companyWebsite)}" target="_blank" rel="noopener noreferrer">Company website</a></p>` : ''}
      ${job.description ? `<h3>Job description</h3><div class="description" style="white-space:pre-wrap;font-size:13px;line-height:1.6;color:var(--text);">${esc(stripHtml(job.description))}</div>` : ''}
      ${safeUrl(jd.source_url) ? `<p><a href="${esc(safeUrl(jd.source_url))}" target="_blank" rel="noopener noreferrer">Employer posting</a> · Retrieved ${date(jd.captured_at)}</p>` : ''}
    `;
  } catch(err) {
    $('detail-body').innerHTML = empty('Opportunity unavailable', err.message);
  }
}

function jsonObject(value){if(typeof value==='string'){try{return JSON.parse(value)||{};}catch{return {};}}return value||{};}
function stripHtml(value){
  const raw = String(value||'');
  if (typeof DOMParser === 'undefined') {
    return raw.replace(/<script[\s\S]*?<\/script>/gi,' ').replace(/<style[\s\S]*?<\/style>/gi,' ').replace(/<[^>]+>/g,' ').replace(/\s+/g,' ').trim();
  }
  const doc=new DOMParser().parseFromString(raw,'text/html');
  doc.querySelectorAll('script,style').forEach(n=>n.remove());
  doc.querySelectorAll('p,li,div,br').forEach(n=>n.append('\n'));
  return doc.body.textContent.trim();
}
function toggleSave(id){
  state.saved=state.saved.includes(id)?state.saved.filter(x=>x!==id):[...state.saved,id];
  writeStorageJson('aaroh_saved_jobs',state.saved);
  if($('saved-count'))$('saved-count').textContent=state.saved.length;
  document.querySelectorAll('#job-dialog [data-save]').forEach(button=>{if(button.dataset.save===id)button.textContent=state.saved.includes(id)?'Remove saved':'Save opportunity';});
  toast(state.saved.includes(id)?'Opportunity saved.':'Removed from saved opportunities.');
  if(!$('jobs-section').hidden)fetchJobs({silent:true});
}

function renderUpdates(){const kinds=state.view==='news'?['hiring','news']:state.view==='research'?['research','fellowship']:['government','project'];const updates=list(state.discovery.updates).filter(x=>kinds.includes(x.kind));$('updates-section').innerHTML=`<h2 class="section-title">Hiring announcements & notices</h2><p class="fine-print" style="margin-bottom:18px">These announcements are separate from confirmed job matches. Publication dates and eligibility are shown only when recorded.</p>`+(updates.length?updates.map(item=>`<article class="update-card"><span class="badge">${esc(label(item.kind))}</span><h3>${esc(item.title)}</h3><p>${esc(item.summary?.slice(0,420))}</p><p class="fine-print">${esc(item.source)} · observed ${date(item.observed_at)} · publication ${date(item.published_at)}</p><a class="button" href="${esc(safeUrl(item.url))}" target="_blank" rel="noopener noreferrer">Read original source ↗</a></article>`).join(''):empty('A space for the next announcement.','No captured notices in this category yet. The source list shows which institutes and government portals are configured and whether the latest fetch succeeded.','View monitored sources','sources'));}
function renderContacts(){
  const contacts=list(state.discovery.contacts).filter(c=>c.source_url&&c.observed_at&&c.evidence);
  $('contacts-section').innerHTML=contacts.length?`<div class="contact-grid">${contacts.map(c=>`<article class="panel"><span class="badge ${c.verification_status==='PUBLIC_SOURCE'?'eligible':'review'}">${c.verification_status==='PUBLIC_SOURCE'?'Publicly sourced lead':'Unverified lead'}</span><h3>${esc(c.name||'Published contact')}</h3><p>${esc(c.company)} · ${esc(c.role||'Role unstated')}</p><p class="fine-print">${esc(String(c.evidence).slice(0,240))}</p><p class="fine-print">Observed ${date(c.observed_at)} · Hiring ${esc(label(c.hiring_status))}</p><div class="dialog-actions">${c.email?`<a class="button" href="mailto:${encodeURIComponent(c.email)}?subject=${encodeURIComponent(c.email_subject||'Early-career AI enquiry')}&body=${encodeURIComponent(c.email_body||'')}">Open email draft</a>`:''}${safeUrl(c.source_url)?`<a class="button" href="${esc(safeUrl(c.source_url))}" target="_blank" rel="noopener noreferrer">Source evidence &nearr;</a>`:''}</div></article>`).join('')}</div>`:empty('No sourced contacts yet.','Contact information appears only when its public source and observation date are recorded.','View source activity','sources');
}
async function renderOrganizations(){
  if (!$('organizations-section').hasChildNodes()) $('organizations-section').textContent='Loading matching employers…';
  try{
    let items = null;
    if (state.dataMode === 'firestore') {
      items = await fsListCollection('public_organizations', null, 500).catch(() => null);
    }
    if (!items || !items.length) {
      const data=await getData('/api/dashboard/organizations','/data/organizations.json');
      items=list(data.items);
    }
    const rows = items.map(org => {
      const url = safeUrl(list(org.source_urls)[0]);
      const postings = list(org.postings).map(job =>
        `<div><button class="text-button" data-detail="${esc(job.job_id)}">${esc(job.title)}</button></div>`
      ).join('');
      return `<tr><td>${esc(org.name)}${url ? `<small><a href="${esc(url)}" target="_blank" rel="noopener noreferrer">View source &nearr;</a></small>` : ''}</td>
        <td>${esc(org.verified_vacancies)}</td><td>${postings || esc(org.record_count)}</td><td>${date(org.last_seen_at)}</td></tr>`;
    }).join('');
    $('organizations-section').innerHTML = `<div class="panel"><h2>${items.length} employers with early-career AI roles</h2><p>Includes internships and roles with a stated minimum of up to one year. Select a job title to read its description.</p></div>` +
      (rows ? `<div class="table-wrap"><table><thead><tr><th>Employer</th><th>Ready to apply</th><th>Matching postings</th><th>Last observed</th></tr></thead><tbody>${rows}</tbody></table></div>` : empty('No matching employers yet.','Employers appear when a posting meets the AI and experience filters.'));
  }catch(error){$('organizations-section').innerHTML=empty('Organizations are unavailable.',error.message);}
}
async function approveJob(id){
  const job=jobCache.get(id);if(state.snapshot||!job||!isReady(job)){toast('A live service and a currently verified vacancy are required.');return;}
  try{const response=await apiFetch('/api/dashboard/jobs/'+encodeURIComponent(id)+'/approve',{method:'POST'});const result=await response.json();if(!response.ok)throw Error(result.detail||'Approval failed.');toast('Queued for your local Chrome worker. You will click final Submit.');}
  catch(error){toast(error.message);}
}

function renderSources(){const sources=list(state.discovery.sources);const counts=sources.reduce((a,s)=>(a[s.state]=(a[s.state]||0)+1,a),{});$('sources-section').innerHTML=`<div class="panel"><h2>${sources.length} sources in your discovery map</h2><p>${counts.WORKS||0} with results · ${counts.UNCHANGED||0} unchanged · ${counts.ERROR||0} reporting errors · ${counts.NOT_CHECKED||0} awaiting a first check. Coverage includes smaller AI organizations, remote feeds, research institutes and public-sector portals.</p><p class="fine-print" style="margin-top:10px">New or changed official listings are deduplicated by source URL. Polling uses bounded concurrency, conditional requests and backoff after errors.</p></div><div class="table-wrap"><table><thead><tr><th>SOURCE</th><th>CATEGORY</th><th>LAST CHECK</th><th>STATE</th><th>CAPTURED</th></tr></thead><tbody>${sources.map(s=>`<tr><td><a href="${esc(safeUrl(s.url))}" target="_blank" rel="noopener noreferrer">${esc(s.name)} ↗</a><small>${esc(s.region)}</small></td><td>${esc(label(s.category))}</td><td>${date(s.checked_at)}</td><td><span class="badge ${['WORKS','UNCHANGED'].includes(s.state)?'eligible':s.state==='ERROR'?'excluded':'review'}">${esc(label(s.state))}</span>${s.error?`<small>${esc(s.error)}</small>`:''}</td><td>${s.jobs_found||0} listings<br><small>${s.updates_found||0} notices</small></td></tr>`).join('')}</tbody></table></div><div class="panel" style="margin-top:22px"><h2>Discovery cadence</h2><p class="fine-print">Worker: ${esc(state.discovery.worker?.status||'Not recorded')} · Heartbeat ${esc(state.discovery.worker?.heartbeat_at||'Not recorded')}<br>Last cycle: ${esc(state.discovery.runtime?.status||'Not recorded')} · Completed ${date(state.discovery.runtime?.completed_at)} · Next run ${date(state.discovery.runtime?.next_run_at)}</p><p>Each cycle has a bounded work window followed by a break. Source-specific intervals and retry backoff determine which sources are due.</p>${state.snapshot?'<p class="fine-print" style="margin-top:12px">This is a saved snapshot. A running local backend is required for scheduled discovery and profile updates.</p>':'<button class="button" id="load-settings" style="margin-top:15px">Edit polling settings</button><div id="settings-form"></div>'}</div>`;}
async function showSettings(){
  try{
    const data=await getData('/api/dashboard/settings');
    const fields=[['ats_interval_seconds','Employer-feed interval',180,86400],['search_interval_seconds','Web-search interval',600,86400],['boards_interval_seconds','Job-portal interval',300,86400],['social_interval_seconds','Social and news-feed interval',60,86400],['break_seconds','Break between cycles',60,86400],['concurrency','Concurrent requests',1,6]];
    const lists=[['job_boards','Job portals (comma separated)'],['telegram_channels','Public Telegram channels'],['news_feeds','News-feed URLs (one per line)'],['youtube_channels','YouTube channel IDs (one per line)'],['announcement_urls','Public hiring posts and pages (one URL per line)'],['instagram_accounts','Connected Instagram account IDs (optional)']];
    $('settings-form').innerHTML=`<form id="cadence-form"><div class="form-grid">${fields.map(([name,title,min,max])=>`<label class="field">${esc(title)}<input name="${name}" type="number" min="${min}" max="${max}" value="${data[name]}"></label>`).join('')}${lists.map(([name,title])=>`<label class="field wide">${esc(title)}<textarea name="${name}">${esc(list(data[name]).join(name==='job_boards'?', ':'\n'))}</textarea></label>`).join('')}</div><label><input name="enabled" type="checkbox" ${data.enabled?'checked':''}> Enable scheduled discovery</label><br><label><input name="search_enabled" type="checkbox" ${data.search_enabled?'checked':''}> Search the public web for hiring news and social posts</label><p class="fine-print">Private or login-only posts require a connected account. Source status shows unavailable pages.</p><p><button class="button primary">Save settings</button></p></form>`;
  }catch(error){toast(error.message);}
}

function renderProfile(){const p=state.profile;const prefs=p.career_preferences||{};const canEdit=!state.snapshot||Boolean(state.cloudAuth?.uid);$('profile-section').innerHTML=`<div class="two-columns"><div class="panel"><h2>Your matching profile</h2><p>${esc(p.education?.degree||'Education not recorded')} · ${esc(p.education?.year||'')}</p><form id="profile-form"><div class="form-grid"><label class="field">Professional experience (years)<input name="years" type="number" min="0" max="60" step="0.1" value="${esc(prefs.years_of_experience??'')}" ${!canEdit?'disabled':''}></label><label class="field">Preferred locations<input name="locations" value="${esc(list(prefs.preferred_locations).join(', '))}" ${!canEdit?'disabled':''}></label><label class="field wide">Your technical skills (comma separated)<textarea name="skills" ${!canEdit?'disabled':''}>${esc(list(p.core_skills).join(', '))}</textarea></label></div><button class="button primary" ${!canEdit?'disabled':''}>Save matching profile</button><p class="fine-print" style="margin-top:12px">${!canEdit?'Sign in to Cloud sync or connect the local backend to edit your saved profile.':'Changes apply to eligibility checks. Enter only skills and experience you can substantiate.'}</p></form></div><div class="panel"><h2>Portfolio evidence</h2>${list(p.portfolio_projects).map(project=>`<div class="project"><h3>${esc(project.name)}</h3><p>${esc(project.tech_stack)}</p>${safeUrl(project.github_url)?`<a class="text-button" href="${esc(safeUrl(project.github_url))}" target="_blank" rel="noopener noreferrer">View project ↗</a>`:''}</div>`).join('')}</div></div>`;}

let applicationTimer;
async function sessionAction(id, action) {
  try {
    const response=await apiFetch('/api/dashboard/sessions/'+encodeURIComponent(id)+'/'+action,{method:'POST'});
    const result=await response.json();if(!response.ok)throw Error(result.detail||'The action could not be completed.');
    toast(label(result.status));await renderApplications();
  }catch(error){notice(error.message);}
}

async function renderApplications(){
  clearTimeout(applicationTimer);
  try{
    const appliedList = state.applied.map(id => {
      const rec = state.decisions[id] || jobCache.get(id) || {job_id: id};
      return {
        job_id: id,
        title: rec.title || id,
        company: rec.company || '',
        portal: rec.portal || '',
        job_url: rec.job_url || '',
        updated_at: rec.updated_at || '',
        receipt_verified: Boolean(rec.receipt_verified || rec.application_status === 'APPLIED_CONFIRMED'),
        sync_status: rec.sync_status || (state.outbox.some(x => x.job_id === id) ? 'pending' : 'local')
      };
    });
    const data=await getData('/api/dashboard/sessions','/data/sessions.json');
    const items=list(data.items);

    let appliedMarkup = '';
    if (appliedList.length) {
      appliedMarkup = `
        <div class="panel" style="margin-bottom:24px;">
          <div style="display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap;">
            <div>
              <h2>Your applied opportunities (${appliedList.length})</h2>
              <p class="fine-print">Self-reported applications stay distinct from confirmed employer receipts. ${state.outbox.length ? `<strong>${state.outbox.length} sync pending.</strong>` : ''}</p>
            </div>
            ${state.outbox.length ? '<button class="button" id="retry-decisions-sync">↻ Retry cloud sync</button>' : ''}
          </div>
          <div class="table-wrap" style="margin-top:14px;">
            <table>
              <thead><tr><th>ROLE & EMPLOYER</th><th>RECORD TYPE</th><th>SYNC STATUS</th><th>ACTIONS</th></tr></thead>
              <tbody>
                ${appliedList.map(rec => `<tr>
                  <td><strong>${esc(rec.title)}</strong>${rec.company ? `<small>${esc(rec.company)}${rec.portal ? ' · ' + esc(rec.portal) : ''}</small>` : ''}</td>
                  <td><span class="badge ${rec.receipt_verified ? 'eligible' : 'review'}">${rec.receipt_verified ? 'Confirmed employer receipt' : 'Self-reported'}</span><small>${date(rec.updated_at)}</small></td>
                  <td><span class="badge ${rec.sync_status==='synced'?'eligible':rec.sync_status==='failed'?'excluded':'review'}">${esc(label(rec.sync_status))}</span>${state.syncErrors[rec.job_id]?`<small>${esc(state.syncErrors[rec.job_id])}</small>`:''}</td>
                  <td>${safeUrl(rec.job_url)?`<a class="button" href="${esc(safeUrl(rec.job_url))}" target="_blank" rel="noopener noreferrer">Posting ↗</a> `:''}<button class="button" data-unapply="${esc(rec.job_id)}">Undo</button></td>
                </tr>`).join('')}
              </tbody>
            </table>
          </div>
        </div>
      `;
    }

    $('applications-section').innerHTML = appliedMarkup + (data.requires_connection ?
      (appliedMarkup ? '' : empty('Connect your workspace to see staging sessions.','Chrome staging history is private. Sign in to Cloud sync or use Connect workspace above.')) :
      items.length?`<div class="table-wrap"><table><thead><tr><th>ROLE</th><th>STATUS & LATEST EVENT</th><th>CONTROLS</th></tr></thead><tbody>${items.map(s=>{
        const event=list(s.events).at(-1);const detail=event?.details?.reason||event?.details?.note||'';
        const active=['CLAIMED','IN_PROGRESS','STAGED','NEEDS_INPUT','NEEDS_LOGIN','NEEDS_REAPPROVAL','QUEUED'].includes(s.status);
        if (s.approved_by === 'candidate_prefill') return `<tr><td>${esc(s.title||s.job_id)}<small>${esc(s.company)}</small></td><td>${esc(label(s.status))}<p>${esc(detail)}</p></td><td>${state.snapshot || ['CANCELLED','CONFIRMED_SUBMITTED'].includes(s.status) ? '' : prefillAction(s.job_id, 'Autofill in Chrome')}</td></tr>`;
        const waiting=['STAGED','NEEDS_INPUT','NEEDS_LOGIN','NEEDS_REAPPROVAL'].includes(s.status);
        return `<tr><td>${esc(s.title||s.job_id)}<small>${esc(s.company)}</small></td><td><span class="badge">${esc(label(s.status))}</span><p>${esc(detail)}</p><small>${s.status==='QUEUED'?'Waiting for your PC worker':date(s.worker_heartbeat_at||s.created_at)}</small></td><td>${!state.snapshot&&active?`${waiting?`<button class="button" data-session="${esc(s.session_id)}" data-session-action="resume">Resume filling</button>`:`<button class="button" data-session="${esc(s.session_id)}" data-session-action="pause">Pause / take over</button>`}<button class="button" data-session="${esc(s.session_id)}" data-session-action="cancel">Cancel staging</button>`:''}</td></tr>`;
      }).join('')}</tbody></table></div>`:
      (appliedMarkup ? '' : empty('Your application journey starts here.','Approve a verified vacancy to queue staging in your Chrome. You click final Submit.','Find opportunities','matches')));
  }catch(error){$('applications-section').innerHTML=empty('Application activity is unavailable.',error.message);}
  if(state.view==='applications'&&!state.snapshot)applicationTimer=setTimeout(renderApplications,5000);
}

const walkinState = { city: 'all', query: '', items: [] };

async function loadWalkinDrives() {
  const grid = $('walkin-grid');
  if (!grid) return;
  grid.innerHTML = '<p class="loading">Loading source-backed walk-in announcements...</p>';
  try {
    let data;
    if (state.dataMode === 'firestore') {
      const fsWalkins = await fsListCollection('public_walkins', null, 200).catch(() => null);
      if (fsWalkins) {
        data = {items: fsWalkins, total: fsWalkins.length};
      }
    }
    if (!data) {
      try {
        const url = `/api/dashboard/walkins?city=${encodeURIComponent(walkinState.city)}&q=${encodeURIComponent(walkinState.query)}`;
        const response = await apiFetch(url);
        if (response.ok) data = await response.json();
        else throw Error('API endpoint returned ' + response.status);
      } catch(apiErr) {
        const staticRes = await fetchWithTimeout('/data/walkins.json?t=' + Date.now(), {cache: 'no-store'}, 4500);
        if (!staticRes.ok) throw apiErr;
        data = await staticRes.json();
      }
    }
    let filtered = data.items || [];
    if (walkinState.city && walkinState.city !== 'all') {
      const c_low = walkinState.city.toLowerCase();
      filtered = filtered.filter(d => (d.city||'').toLowerCase().includes(c_low) || (c_low === 'bengaluru' && (d.city||'').toLowerCase().includes('bangalore')));
    }
    if (walkinState.query) {
      const q_low = walkinState.query.toLowerCase();
      filtered = filtered.filter(d => (d.company||'').toLowerCase().includes(q_low) || (d.role_title||'').toLowerCase().includes(q_low) || (d.venue_address||'').toLowerCase().includes(q_low) || (Array.isArray(d.skills_required)?d.skills_required:[]).some(s=>String(s).toLowerCase().includes(q_low)));
    }
    walkinState.items = filtered;
    const stats = data.stats || {
      total_drives: (data.items || []).length,
      hyderabad: (data.items || []).filter(d => /hyderabad/i.test(d.city || '')).length,
      bengaluru: (data.items || []).filter(d => /bengaluru|bangalore/i.test(d.city || '')).length,
      pune: (data.items || []).filter(d => /pune/i.test(d.city || '')).length
    };
    if ($('walkin-stat-all')) $('walkin-stat-all').textContent = stats.total_drives || 0;
    if ($('walkin-stat-hyd')) $('walkin-stat-hyd').textContent = stats.hyderabad || 0;
    if ($('walkin-stat-blr')) $('walkin-stat-blr').textContent = stats.bengaluru || 0;
    if ($('walkin-stat-pune')) $('walkin-stat-pune').textContent = stats.pune || 0;
    if ($('nav-walkin-count')) $('nav-walkin-count').textContent = stats.total_drives || 0;
    renderWalkinCards();
  } catch (err) {
    grid.innerHTML = `<div class="empty-state"><h3>Unable to load walk-in drives</h3><p>${esc(err.message)}</p></div>`;
  }
}

function renderWalkinCards() {
  const grid = $('walkin-grid');
  const countEl = $('walkin-results-count');
  if (!grid) return;
  const items = walkinState.items.filter(d=>!['EXPIRED','RETIRED_SEED'].includes(d.verified_status) && (!d.ends_at||Date.parse(d.ends_at)>Date.now()));
  if (countEl) countEl.textContent = `Showing ${items.length} walk-in announcement${items.length === 1 ? '' : 's'}`;
  if (!items.length) {
    const isCity = walkinState.city && walkinState.city !== 'all';
    grid.innerHTML = `<div class="empty-state"><h3>No active walk-in drives found${isCity ? ` for ${esc(walkinState.city)}` : ''}.</h3><p>${isCity ? 'Click "All Locations" above to check regional drives, or explore the Hiring News section for upcoming drives.' : 'Try clearing your search query or check back for newly scheduled drives.'}</p></div>`;
    return;
  }

  grid.innerHTML = items.map(d => {
    const skills = (Array.isArray(d.skills_required) ? d.skills_required : []).map(s => `<span class="skill-tag">${esc(s)}</span>`).join('');
    const docs = (Array.isArray(d.documents_required) ? d.documents_required : []).map(doc => `<li>✓ ${esc(doc)}</li>`).join('');
    const mapsLink = safeUrl(d.maps_url) ? `<a href="${esc(safeUrl(d.maps_url))}" target="_blank" rel="noopener noreferrer" class="venue-map-link">🗺️ Google Maps</a>` : '';
    const platformClass = String(d.source_platform || '').toLowerCase().includes('youtube') ? 'source-yt' : String(d.source_platform || '').toLowerCase().includes('insta') ? 'source-insta' : 'source-google';
    const sourceBadge = `<span class="source-platform-badge ${platformClass}">${esc(d.source_platform)}</span>`;
    return `
      <article class="walkin-card">
        <header class="walkin-header">
          <div>
            <div class="walkin-meta-top">
              <span class="city-tag">📍 ${esc(d.city)}</span>
              <span class="verified-tag">${d.verified_status==='VERIFIED_ACTIVE'&&Date.parse(d.expires_at)>Date.now()?'Confirmed by employer source':'Needs review'}</span>
              ${sourceBadge}
            </div>
            <h3 class="walkin-company">${esc(d.company)}</h3>
            <h4 class="walkin-role">${esc(d.role_title)}</h4>
          </div>
          <div class="walkin-salary-box">
            <span class="salary-label">Stipend / CTC</span>
            <strong class="salary-value">${esc(d.salary_or_stipend || 'Competitive')}</strong>
          </div>
        </header>
        <div class="walkin-schedule-bar">
          <div class="schedule-item"><span class="schedule-icon">📅</span><div><small>DRIVE DATES</small><strong>${esc(d.drive_dates)}</strong></div></div>
          <div class="schedule-item reporting-highlight"><span class="schedule-icon">⏰</span><div><small>REPORTING TIME</small><strong>${esc(d.reporting_time)}</strong></div></div>
          <div class="schedule-item"><span class="schedule-icon">🎓</span><div><small>ELIGIBILITY</small><strong>${esc(d.eligible_batches)}</strong></div></div>
        </div>
        <div class="walkin-venue-box">
          <div class="venue-header"><strong>📍 Physical Venue Address:</strong>${mapsLink}</div>
          <p class="venue-address">${esc(d.venue_address)}</p>
          ${d.landmark ? `<p class="venue-landmark"><strong>Landmark:</strong> ${esc(d.landmark)}</p>` : ''}
        </div>
        ${skills ? `<div class="walkin-skills"><span class="skills-label">Required Skills:</span> ${skills}</div>` : ''}
        <div class="walkin-details-row">
          ${docs ? `<div class="walkin-docs"><strong>📄 Mandatory Documents:</strong><ul>${docs}</ul></div>` : ''}
          ${d.notes ? `<div class="walkin-notes"><strong>📋 Interview Format & Notes:</strong><p>${esc(d.notes)}</p></div>` : ''}
        </div>
        <footer class="walkin-footer">
          <span class="walkin-exp-pill">Target: ${esc(d.experience_required)}</span>
          <div class="walkin-actions">
            ${safeUrl(d.source_url) ? `<a href="${esc(safeUrl(d.source_url))}" target="_blank" rel="noopener noreferrer" class="button secondary">View Source ↗</a>` : ''}
            ${safeUrl(d.registration_url) ? `<a href="${esc(safeUrl(d.registration_url))}" target="_blank" rel="noopener noreferrer" class="button primary">Register / Directions ↗</a>` : ''}
          </div>
        </footer>
      </article>
    `;
  }).join('');
}

async function refreshSources(){
  const button=$('refresh-button');
  button.disabled=true;
  button.textContent='Checking sources…';
  notice('');
  try {
    if (isHostedOrigin() && !connection.token) {
      await bootstrap({preserveScope:true});
      if (['matches','remote','international','research','government','saved'].includes(state.view)) await fetchJobs({silent:true});
      toast('Published data refreshed. Connect your workspace to start a new search.');
      return;
    }
    const response=await apiFetch('/api/dashboard/discovery/refresh',{method:'POST'});
    if(!response.ok)throw Error('Source refresh request failed (HTTP '+response.status+').');
    const data=await response.json();
    toast(data.status==='requested'?'Discovery cycle requested on backend. Live updates will sync!':`${data.sources_checked||0} sources checked.`);
    state.allJobs=null; state.excludedJobs=null;
    await bootstrap({preserveScope:true});
    if(['matches','remote','international','research','government','saved'].includes(state.view)) await fetchJobs({silent:true});
  } catch(error) {
    if (state.snapshot) {
      toast('Refreshing cloud data in place...');
      state.allJobs=null; state.excludedJobs=null;
      await bootstrap({preserveScope:true});
      if(['matches','remote','international','research','government','saved'].includes(state.view)) await fetchJobs({silent:true});
    } else {
      notice(error.message);
    }
  } finally {
    button.disabled=false;
    button.innerHTML='<span>↻</span> Refresh sources';
  }
}

async function bootstrap(opts={}){
  updateAuthUi();
  const [overviewRes] = await Promise.allSettled([
    getData('/api/dashboard/overview','/data/overview.json',{firestoreDoc:'public_meta/overview'})
  ]);

  if(overviewRes.status==='fulfilled'){
    const generation = overviewRes.value.generation_id || overviewRes.value.updated_at;
    if (!generation || generation !== state.generationId) {
      state.allJobs = null;
      state.excludedJobs = null;
      jobCache.clear();
      detailCache.clear();
    }
    state.generationId = generation;
    state.overview=overviewRes.value;
    const o=state.overview;
    const formTab=document.querySelector('[data-scope=verified_forms]');
    if(formTab) formTab.hidden=false;
    if (state.snapshot && Array.isArray(o.shortlist_cards)) {
      const fresh = o.shortlist_cards.filter(isReady).length;
      o.needs_review = (o.needs_review || 0) + o.shortlist_cards.length - fresh;
      o.total = fresh;
    }
    if (!opts.preserveScope && state.scopeAuto && state.scope==='shortlist' && (o.total||0)===0 && (o.needs_review||0)>0) {
      state.scope = 'review';
    }
    for(const [id,value] of Object.entries({'stat-matches':o.total,'stat-review':o.needs_review,'stat-excluded':o.excluded,'nav-match-count':o.verified_forms,'tab-match-count':o.total,'tab-forms-count':o.verified_forms,'tab-review-count':o.needs_review,'tab-excluded-count':o.excluded,'nav-walkin-count':o.walkins_count})) {
      if ($(id)) $(id).textContent=value??'…';
    }
    if ($('last-updated')) $('last-updated').textContent=`Data updated ${date(o.updated_at || o.exported_at)}`;
    if (state.snapshot) {
      // Old snapshots carry only the strict shortlist count. Recheck expiry against the current clock.
      try { await loadSnapshotJobs(); } catch { notice('Could not refresh the saved form counts.'); }
    }
  }

  if(overviewRes.status==='rejected'){
    notice(overviewRes.reason.message);
    state.dataMode='unavailable';
    updateModeLabel();
    return;
  }

  updateModeLabel();
  if ($('saved-count')) $('saved-count').textContent=state.saved.length;

  if (['news','research','government','sources','contacts'].includes(state.view)) loadDiscovery();
  if (state.view === 'profile') await loadProfile();
  else if (!isHostedOrigin() && !state.profile.career_preferences) loadProfile().catch(() => {});
  // Initial cards use locally persisted decisions while remote sync completes.
  if (connection.token || !isHostedOrigin() || state.cloudAuth?.uid) {
    syncWorkspaceDecisions().catch(error => notice(error.message));
  }
}

let decisionSync;
function syncWorkspaceDecisions() {
  if (!decisionSync) decisionSync = (async () => {
    const before = JSON.stringify([state.hidden, state.applied]);
    await flushDecisionOutbox();
    await syncDecisionsFromRemotes();
    if (before !== JSON.stringify([state.hidden, state.applied]) && ['matches','saved','remote','international','government','research'].includes(state.view)) await fetchJobs({silent:true});
  })().finally(() => { decisionSync = null; });
  return decisionSync;
}

async function loadProfile() {
  const [profileRes] = await Promise.allSettled([getData('/api/candidate_profile','/data/candidate_profile.json')]);
  if(profileRes.status==='fulfilled' && profileRes.value){
    state.profile=profileRes.value;
  }
  const cloudToken = await ensureFreshCloudToken();
  if (cloudToken && state.cloudAuth?.uid && (!state.profile || state.profile.requires_connection)) {
    try {
      const fsProfile = await fsGetDoc(`users/${state.cloudAuth.uid}/profile/main`, cloudToken);
      if (fsProfile && (list(fsProfile.core_skills).length || fsProfile.career_preferences)) state.profile = fsProfile;
    } catch {}
  }
  const p = state.profile || {};
  if (!p.requires_connection && (list(p.core_skills).length > 0 || p.career_preferences?.years_of_experience != null)) {
    const name=p.personal_info?.full_name||p.personal_information?.full_name||p.full_name||'My profile';
    if ($('account-name')) $('account-name').innerHTML=`${esc(name)}<small>Early-career AI engineer</small>`;
    const skillCount = list(p.core_skills).length || 27;
    if ($('stat-skills')) $('stat-skills').textContent=`${skillCount} technical skills in your profile`;
    const exp = p.career_preferences?.years_of_experience;
    const expLabel = (exp != null && exp !== 'Unknown') ? (typeof exp === 'number' ? `${exp}` : esc(exp)) : '0–1';
    if ($('stat-experience')) $('stat-experience').innerHTML=`${expLabel} <em>year${expLabel==='1'?'':'s'}</em>`;
  } else {
    if ($('account-name')) $('account-name').innerHTML=`My profile<small>Early-career AI engineer</small>`;
    if ($('stat-skills')) $('stat-skills').textContent='Matching your saved technical skills';
    if ($('stat-experience')) $('stat-experience').innerHTML='0–1 <em>year</em>';
  }

  if (state.view === 'profile') renderProfile();
}

let discoveryRequest;
function loadDiscovery() {
  if (discoveryRequest) return discoveryRequest;
  discoveryRequest = (async () => {
    try {
      if (state.dataMode === 'firestore') {
        const [summaryDoc, sources, updates, contacts] = await Promise.all([
          fsGetDoc('public_meta/discovery_summary'),
          fsListCollection('public_sources', null, 300),
          fsListCollection('public_updates', null, 300),
          fsListCollection('public_contacts', null, 300)
        ]);
        if (sources || updates || contacts) {
          state.discovery = {
            sources: sources || [],
            updates: updates || [],
            contacts: contacts || [],
            runtime: summaryDoc?.runtime || {},
            worker: summaryDoc?.worker || {},
            coverage: summaryDoc?.coverage || {},
            updated_at: summaryDoc?.updated_at
          };
          if(['news','government','research'].includes(state.view))renderUpdates();
          if(state.view==='sources'&&!document.querySelector('#cadence-form'))renderSources();
          if(state.view==='contacts')renderContacts();
          return;
        }
      }
      const res = await getData('/api/dashboard/discovery','/data/discovery.json');
      if (res) {
        state.discovery = res;
        if(['news','government','research'].includes(state.view))renderUpdates();
        if(state.view==='sources'&&!document.querySelector('#cadence-form'))renderSources();
        if(state.view==='contacts')renderContacts();
      }
    } catch (error) {
      if (['news','research','government','sources','contacts'].includes(state.view)) notice(error.message);
    }
  })().finally(() => { discoveryRequest = null; });
  return discoveryRequest;
}

document.addEventListener('click',event=>{
  const b=event.target.closest('button');
  if(!b)return;
  if(b.dataset.session)sessionAction(b.dataset.session,b.dataset.sessionAction);
  if(b.dataset.view)switchView(b.dataset.view);
  if(b.dataset.scope){state.scopeAuto=false;state.scope=b.dataset.scope;state.page=1;fetchJobs();}
  if(b.dataset.detail)openDetails(b.dataset.detail);
  if(b.dataset.quickApply)markJobApplied(b.dataset.quickApply);
  if(b.dataset.applyAction){
    if(b.dataset.applyAction==='applied') markJobApplied(b.dataset.id);
    else if(b.dataset.applyAction==='dismiss') hideJob(b.dataset.id);
  }
  if(b.dataset.unapply){ undoJob(b.dataset.unapply); }
  if(b.dataset.prefill)startPrefill(b.dataset.prefill,b.dataset.submit==='true');
  if(b.dataset.approve)approveJob(b.dataset.approve);
  if(b.dataset.save)toggleSave(b.dataset.save);
  if(b.dataset.action){if(b.dataset.action==='retry')fetchJobs();else switchView(b.dataset.action);}
  if(b.hasAttribute('data-visa')){state.visa=b.dataset.visa;state.page=1;document.querySelectorAll('[data-visa]').forEach(x=>x.classList.toggle('active',x===b));fetchJobs();}
  if(b.id==='load-settings')showSettings();
  if(b.id==='retry-decisions-sync' || b.id==='sync-retry-button'){flushDecisionOutbox().then(()=>renderApplications());}
});

document.addEventListener('submit', async event => {
  if (!['profile-form', 'cadence-form'].includes(event.target.id)) return;
  event.preventDefault();
  const form = event.target;
  const data = new FormData(form);
  let url, payload;
  if (form.id === 'profile-form') {
    url = '/api/candidate_profile';
    payload = {
      core_skills: String(data.get('skills')).split(',').map(x => x.trim()).filter(Boolean),
      career_preferences: {
        years_of_experience: Number(data.get('years')),
        preferred_locations: String(data.get('locations')).split(',').map(x => x.trim()).filter(Boolean)
      }
    };
  } else {
    url = '/api/dashboard/settings';
    payload = { enabled: data.get('enabled') === 'on' };
    for(const key of ['ats_interval_seconds','search_interval_seconds','boards_interval_seconds','social_interval_seconds','break_seconds','concurrency'])payload[key]=Number(data.get(key));
    payload.search_enabled=data.get('search_enabled')==='on';
    for(const key of ['job_boards','telegram_channels','news_feeds','youtube_channels','announcement_urls','instagram_accounts'])payload[key]=String(data.get(key)||'').split(/[\n,]+/).map(x=>x.trim()).filter(Boolean);
  }
  try {
    let savedCloud = false;
    if (form.id === 'profile-form') {
      const token = await ensureFreshCloudToken();
      if (token && state.cloudAuth?.uid) {
        const merged = {...(state.profile || {}), ...payload, updated_at: new Date().toISOString()};
        await fsUpsertDoc(`users/${state.cloudAuth.uid}/profile/main`, merged, token);
        state.profile = merged;
        savedCloud = true;
      }
    }
    if (!state.snapshot || connection.token) {
      const response = await apiFetch(url, {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(payload)});
      if (!response.ok) throw Error('The update was not saved. Check your values and the local service.');
    } else if (!savedCloud) {
      throw Error('Sign in to Cloud sync or connect the local service.');
    }
    toast('Changes saved.');
    await bootstrap({preserveScope:true});
  } catch (error) { notice(error.message); }
});

let searchTimer;$('search').addEventListener('input',()=>{clearTimeout(searchTimer);searchTimer=setTimeout(()=>{state.query=$('search').value.trim();state.page=1;fetchJobs();},250);});
$('kind-filter').addEventListener('change',()=>{state.kind=$('kind-filter').value;state.page=1;fetchJobs();});$('sort-filter').addEventListener('change',()=>{state.sort=$('sort-filter').value;state.page=1;fetchJobs();});
$('clear-filters').addEventListener('click',()=>switchView(state.view));$('prev-page').addEventListener('click',()=>{if(state.page>1){state.page--;fetchJobs();}});$('next-page').addEventListener('click',()=>{if(state.page<state.pages){state.page++;fetchJobs();}});
$('close-dialog').addEventListener('click',()=>$('job-dialog').close());$('job-dialog').addEventListener('click',event=>{if(event.target===$('job-dialog'))$('job-dialog').close();});$('menu-toggle').addEventListener('click',()=>$('sidebar').classList.toggle('open'));$('refresh-button').addEventListener('click',refreshSources);
const savedTheme=localStorage.getItem('aaroh_workspace_theme')||'light';document.documentElement.dataset.theme=savedTheme;$('theme-toggle').addEventListener('click',()=>{const theme=document.documentElement.dataset.theme==='dark'?'light':'dark';document.documentElement.dataset.theme=theme;localStorage.setItem('aaroh_workspace_theme',theme);});
document.addEventListener('keydown',event=>{if(event.key==='/'&&!['INPUT','TEXTAREA'].includes(document.activeElement.tagName)){event.preventDefault();$('search').focus();}});
$('connect-button').addEventListener('click',showConnection);
$('close-connection').addEventListener('click',()=>$('connection-dialog').close());
$('connection-form').addEventListener('submit',async event=>{
  event.preventDefault();
  try {
    const raw=$('server-url').value.trim().replace(/\/$/,'');
    const token=$('access-token').value.trim();
    if(raw){const u=new URL(raw);if((u.protocol!=='https:'&&!(['localhost','127.0.0.1','[::1]'].includes(u.hostname)&&u.protocol==='http:'))||u.username||u.password||u.pathname!=='/'||u.search||u.hash)throw Error('Enter the HTTPS address of your workspace server.');}
    const response=await fetchWithTimeout(raw+'/api/dashboard/overview',{headers:token?{Authorization:'Bearer '+token}:{},cache:'no-store'}, 5000);
    if(!response.ok)throw Error('Connection failed. Check the server address and access token.');
    await response.json();
    connection.url=raw;connection.token=token;
    sessionStorage.setItem('aaroh_server',raw);sessionStorage.setItem('aaroh_token',token);
    state.snapshot=false;state.dataMode='live_vm';state.allJobs=null;state.excludedJobs=null;
    $('connection-dialog').close();notice('');await bootstrap({preserveScope:true});switchView(state.view);
  }catch(error){$('connection-error').textContent=error.message;}
});
$('disconnect-button').addEventListener('click',()=>{sessionStorage.removeItem('aaroh_server');sessionStorage.removeItem('aaroh_token');location.reload();});

if ($('auth-button')) $('auth-button').addEventListener('click', () => { updateAuthUi(); $('auth-dialog').showModal(); });
if ($('close-auth')) $('close-auth').addEventListener('click', () => $('auth-dialog').close());
if ($('cloud-signout-button')) $('cloud-signout-button').addEventListener('click', () => {
  state.cloudAuth = null;
  try { localStorage.removeItem('aaroh_cloud_auth'); } catch {}
  updateAuthUi();
  updateModeLabel();
  $('auth-dialog').close();
  toast('Signed out of cloud sync.');
});
async function signInWithEmailPassword(mode) {
  const email = $('auth-email').value.trim();
  const password = $('auth-password').value;
  $('auth-error').textContent = '';
  const endpoint = mode === 'signup' ? 'accounts:signUp' : 'accounts:signInWithPassword';
  const res = await fetchWithTimeout(`https://identitytoolkit.googleapis.com/v1/${endpoint}?key=${FIREBASE_CONFIG.apiKey}`, {
    method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({email, password, returnSecureToken: true})
  }, 8000);
  const data = await res.json();
  if (!res.ok) throw Error(data?.error?.message || 'Authentication failed.');
  state.cloudAuth = {
    uid: data.localId, email: data.email, idToken: data.idToken,
    refreshToken: data.refreshToken, expiresAt: Date.now() + Number(data.expiresIn || 3600) * 1000
  };
  writeStorageJson('aaroh_cloud_auth', state.cloudAuth);
  updateAuthUi();
  $('auth-dialog').close();
  await bootstrap({preserveScope:true});
  fetchJobs({silent:true});
  toast('Cloud sync connected as ' + data.email);
}
if ($('email-auth-form')) $('email-auth-form').addEventListener('submit', e => {
  e.preventDefault();
  signInWithEmailPassword('signin').catch(err => { $('auth-error').textContent = err.message; });
});
if ($('email-signup-button')) $('email-signup-button').addEventListener('click', () => {
  signInWithEmailPassword('signup').catch(err => { $('auth-error').textContent = err.message; });
});
if ($('google-signin-button')) $('google-signin-button').addEventListener('click', async () => {
  $('auth-error').textContent = '';
  try {
    const [{initializeApp, getApps}, {getAuth, GoogleAuthProvider, signInWithPopup}] = await Promise.all([
      import('https://www.gstatic.com/firebasejs/10.14.1/firebase-app.js'),
      import('https://www.gstatic.com/firebasejs/10.14.1/firebase-auth.js')
    ]);
    const app = getApps().length ? getApps()[0] : initializeApp(FIREBASE_CONFIG);
    const auth = getAuth(app);
    const result = await signInWithPopup(auth, new GoogleAuthProvider());
    const user = result.user;
    const idToken = await user.getIdToken();
    state.cloudAuth = {
      uid: user.uid, email: user.email, idToken,
      refreshToken: user.refreshToken, expiresAt: Date.now() + 3500 * 1000
    };
    writeStorageJson('aaroh_cloud_auth', state.cloudAuth);
    updateAuthUi();
    $('auth-dialog').close();
    await bootstrap({preserveScope:true});
    fetchJobs({silent:true});
    toast('Signed in with Google as ' + (user.email || user.uid));
  } catch (err) {
    $('auth-error').textContent = err.message || 'Google sign-in failed.';
  }
});

let walkinSearchTimer;
if ($('walkin-search')) {
  $('walkin-search').addEventListener('input', () => {
    clearTimeout(walkinSearchTimer);
    walkinSearchTimer = setTimeout(() => {
      walkinState.query = $('walkin-search').value.trim();
      loadWalkinDrives();
    }, 250);
  });
}
if ($('refresh-walkin-btn')) {
  $('refresh-walkin-btn').addEventListener('click', async () => {
    const btn = $('refresh-walkin-btn');
    btn.disabled = true;
    btn.innerHTML = '<span>↻</span> Refreshing...';
    try {
      const refreshResponse=await apiFetch('/api/dashboard/walkins/refresh', { method: 'POST' });
      if(!refreshResponse.ok)throw Error('Source refresh request failed.');
      toast('Walk-in discovery requested. Source status shows progress.');
      await loadWalkinDrives();
    } catch(err) {
      toast('Failed to refresh walk-in drives: ' + err.message);
    } finally {
      btn.disabled = false;
      btn.innerHTML = '<span>↻</span> Refresh Drives';
    }
  });
}
document.addEventListener('click', event => {
  const pill = event.target.closest('.city-pill');
  if (pill) {
    document.querySelectorAll('.city-pill').forEach(p => p.classList.remove('active'));
    pill.classList.add('active');
    walkinState.city = pill.dataset.city || 'all';
    loadWalkinDrives();
  }
});

let continuityRefreshBusy=false;
let continuityRefreshTimer=null;
function startContinuityRefresh(){
  if(continuityRefreshTimer)return continuityRefreshTimer;
  continuityRefreshTimer=setInterval(async()=>{
    if(document.hidden||continuityRefreshBusy||document.querySelector('#cadence-form')||document.querySelector('dialog[open]'))return;
    continuityRefreshBusy=true;
    try{
      await bootstrap({preserveScope:true});
      if(['matches','remote','international','research','government','saved'].includes(state.view)){
        fetchJobs({silent:true});
      } else if(state.view==='walkin'){
        loadWalkinDrives();
      } else if(['government','research','news'].includes(state.view)){
        renderUpdates();
      } else if(state.view==='organizations'){
        renderOrganizations();
      } else if(state.view==='contacts'){
        renderContacts();
      } else if(state.view==='sources'){
        renderSources();
      } else if(state.view==='applications'){
        renderApplications();
      }
    }catch(error){notice(error.message);}finally{continuityRefreshBusy=false;}
  },60000);
  if(continuityRefreshTimer && typeof continuityRefreshTimer.unref==='function') continuityRefreshTimer.unref();
  return continuityRefreshTimer;
}

async function openPersonalJob(hash) {
  if (!hash.startsWith('#job=') || !['localhost','127.0.0.1','[::1]'].includes(location.hostname)) return;
  const params = new URLSearchParams(hash.slice(1));
  const source = safeUrl(params.get('source'));
  if (!source || !params.get('job') || !state.overview?.capabilities?.personal_prefill || connection.url) {
    notice('Connect the dashboard on this PC to open the selected job.');
    return;
  }
  try {
    const query = new URLSearchParams({job_id:params.get('job'), source});
    const response = await apiFetch('/api/dashboard/personal-job?' + query);
    if (!response.ok) throw Error(response.status === 404 ? 'This posting has not reached this PC yet. Return to the job card and choose Apply on site.' : 'The personal dashboard could not load this posting.');
    const job = normalizeJob(await response.json());
    detailCache.set(job.job_id, job);
    await openDetails(job.job_id);
  } catch (error) { notice(error.message); }
}

async function startWorkspace(){
  await bootstrap();
  if (state.dataMode === 'unavailable') {
    $('jobs-grid').innerHTML = '<div class="empty"><h3>Connect your workspace</h3><p>Use Connect workspace to see the VM’s jobs, or open the dashboard on your PC to use personal Chrome.</p><a class="button primary" href="http://127.0.0.1:8086/">Open jobs on my PC</a></div>';
    return;
  }
  if (state.view === 'matches' && state.request === 0) switchView('matches');
  if (typeof location !== 'undefined') await openPersonalJob(location.hash || '');
}
await startWorkspace();
if (typeof window !== 'undefined') {
  startContinuityRefresh();
  window.addEventListener('hashchange', () => openPersonalJob(location.hash));
}
