const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const root = path.resolve(__dirname, '..');

function loadCloudHarness({ fetchImpl, locationHref = 'https://autoapply-jobs.web.app/', storage = {} } = {}) {
  const elements = {};
  const element = id => (elements[id] ||= {
    id, textContent: '', innerHTML: '', value: '', hidden: false, disabled: false, open: false,
    classList: { toggle() {}, add() {}, remove() {} },
    dataset: {},
    setAttribute() {},
    addEventListener() {},
    showModal() { this.open = true; },
    close() { this.open = false; },
    querySelectorAll: () => [],
    closest: () => null,
  });

  const memLocal = { ...storage };
  const memSession = {};
  const fetchFn = fetchImpl || (async () => ({
    ok: true, status: 200,
    headers: { get: () => 'application/json' },
    json: async () => ({ total: 0, needs_review: 0, excluded: 0, items: [], sources: [], contacts: [], updates: [], documents: [] }),
  }));

  const context = vm.createContext({
    console, URL, URLSearchParams, AbortController,
    location: new URL(locationHref),
    setTimeout, clearTimeout, setInterval, clearInterval,
    localStorage: {
      getItem: k => (k in memLocal ? memLocal[k] : null),
      setItem: (k, v) => { memLocal[k] = String(v); },
      removeItem: k => { delete memLocal[k]; },
    },
    sessionStorage: {
      getItem: k => (k in memSession ? memSession[k] : null),
      setItem: (k, v) => { memSession[k] = String(v); },
      removeItem: k => { delete memSession[k]; },
    },
    document: {
      hidden: false,
      getElementById: element,
      querySelectorAll: () => [],
      querySelector: () => null,
      addEventListener() {},
      documentElement: { dataset: {} },
      activeElement: { tagName: 'BODY' },
    },
    fetch: fetchFn,
  });

  const source = fs.readFileSync(path.join(root, 'static/workspace.js'), 'utf8')
    .replace(
      "await startWorkspace();",
      "globalThis.api={state,connection,fetchWithTimeout,bootstrap,fetchJobs,openDetails,markJobApplied,hideJob,undoJob,flushDecisionOutbox,isHostedOrigin,jobCache,detailCache};"
    );

  new vm.Script(source).runInContext(context);
  return { api: context.api, elements, memLocal };
}

test('fetchWithTimeout aborts slow res.json() body read cleanly', async () => {
  const slowFetch = async (_url, opts) => ({
    ok: true,
    status: 200,
    headers: { get: () => 'application/json' },
    json: () => new Promise((_resolve, reject) => {
      if (opts?.signal) {
        opts.signal.addEventListener('abort', () => reject(new Error('aborted')));
      }
    }),
  });
  const { api } = loadCloudHarness({ fetchImpl: slowFetch });
  const res = await api.fetchWithTimeout('https://example.com/data', {}, 35);
  await assert.rejects(() => res.json(), /timed out|aborted/i);
});

test('bootstrap preserves active scope, query, and page when preserveScope is true', async () => {
  const { api } = loadCloudHarness();
  api.state.scope = 'review';
  api.state.scopeAuto = false;
  api.state.query = 'pytorch';
  api.state.page = 3;

  await api.bootstrap({ preserveScope: true });
  assert.equal(api.state.scope, 'review');
  assert.equal(api.state.query, 'pytorch');
  assert.equal(api.state.page, 3);
});

test('decision actions queue into outbox on network failure and respect 401 failure', async () => {
  let mode = 'offline';
  const fetchImpl = async (url) => {
    const s = String(url);
    if (s.includes('firestore.googleapis.com')) {
      return { ok: false, status: 404, headers: { get: () => 'application/json' }, json: async () => ({}) };
    }
    if (s.includes('/applied') || s.includes('/dismiss') || s.includes('/undo')) {
      if (mode === 'offline') throw new Error('Network down');
      if (mode === 'unauthorized') return { ok: false, status: 401, headers: { get: () => 'application/json' }, json: async () => ({ detail: 'Unauthorized' }) };
      return { ok: true, status: 200, headers: { get: () => 'application/json' }, json: async () => ({ ok: true, status: 'APPLIED', decision_status: 'APPLIED', application_status: 'SELF_REPORTED' }) };
    }
    return {
      ok: true, status: 200,
      headers: { get: () => 'application/json' },
      json: async () => ({ total: 1, needs_review: 0, excluded: 0, items: [], sources: [], contacts: [], updates: [], total_count: 1 }),
    };
  };

  const { api } = loadCloudHarness({ fetchImpl });
  api.jobCache.set('job_sync_1', { job_id: 'job_sync_1', title: 'GenAI Engineer', company: 'Sarvam AI', portal: 'Lever', job_url: 'https://jobs.lever.co/sarvam/123' });

  await api.markJobApplied('job_sync_1');
  assert.ok(api.state.applied.includes('job_sync_1'));
  assert.equal(api.state.decisions.job_sync_1.decision, 'APPLIED');
  assert.equal(api.state.outbox.length, 1);

  mode = 'unauthorized';
  await api.flushDecisionOutbox();
  assert.equal(api.state.outbox.length, 1, '401 failure must keep decision queued in outbox');
  assert.ok(api.state.syncErrors.job_sync_1, '401 failure must record explicit sync error');

  mode = 'online';
  await api.flushDecisionOutbox();
  assert.equal(api.state.outbox.length, 0, 'successful server sync clears outbox');
});

test('openDetails loads full description from shard fallback and renders all four timestamps', async () => {
  const fullDesc = 'Detailed PyTorch RAG FastAPI engineering role description '.repeat(12);
  const fetchImpl = async (url) => {
    const s = String(url);
    if (s.includes('/data/details/sh.json')) {
      return {
        ok: true, status: 200,
        headers: { get: () => 'application/json' },
        json: async () => ({
          shard_job_9: {
            job_id: 'shard_job_9',
            description: fullDesc,
            description_source: 'full_jd',
            posted_at: '2026-11-20T10:00:00Z',
            created_at: '2026-11-21T08:00:00Z',
            verified_at: '2026-11-25T12:00:00Z',
            updated_at: '2026-11-26T06:00:00Z',
          }
        }),
      };
    }
    return {
      ok: false, status: 404,
      headers: { get: () => 'application/json' },
      json: async () => ({}),
    };
  };

  const { api, elements } = loadCloudHarness({ fetchImpl });
  api.state.snapshot = true;
  api.jobCache.set('shard_job_9', {
    job_id: 'shard_job_9',
    title: 'LLM Engineer <script>bad</script>',
    company: 'Krutrim',
    location: 'Bengaluru, India',
    job_url: 'https://jobs.lever.co/krutrim/9',
    description_preview: 'Short summary...',
    description_truncated: true,
    matched_skills: ['Python', 'PyTorch'],
    missing_skills: [],
    posted_at: '2026-11-20T10:00:00Z',
    created_at: '2026-11-21T08:00:00Z',
    verified_at: '2026-11-25T12:00:00Z',
    updated_at: '2026-11-26T06:00:00Z',
    availability_status: 'OPEN',
    eligibility_status: 'ELIGIBLE',
    employer_status: 'TARGET',
    shortlist_ready: true,
  });

  await api.openDetails('shard_job_9');
  const html = elements['detail-body'].innerHTML;
  assert.ok(html.includes('Detailed PyTorch RAG FastAPI engineering role description'));
  assert.ok(!html.includes('<script>bad</script>'));
  assert.ok(html.includes('Posted'));
  assert.ok(html.includes('Discovered'));
  assert.ok(html.includes('Verified open'));
  assert.ok(html.includes('Updated'));
});
