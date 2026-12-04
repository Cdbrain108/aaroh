// Exercise both production bundles and their fetch/render paths without a backend.
const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const root = path.resolve(__dirname, '..');
const bundles = ['static/app.js', 'firebase_deploy/public/static/app.js'];
const jsonResponse = body => ({ ok: true, json: async () => body });

function harness(bundle, fetch, saved = '[]') {
  const elements = new Map();
  function element(id) {
    if (!elements.has(id)) elements.set(id, {
      innerHTML: '', textContent: '', style: {}, disabled: false,
      classList: { add() {}, remove() {}, toggle() {} },
    });
    return elements.get(id);
  }
  const errors = [];
  const context = vm.createContext({
    window: {}, URLSearchParams, fetch,
    console: { error: (...args) => errors.push(args), log() {} },
    localStorage: { getItem: () => saved, setItem() {} },
    document: { getElementById: element, querySelectorAll: () => [], addEventListener() {} },
  });
  vm.runInContext(fs.readFileSync(path.join(root, bundle), 'utf8'), context, { filename: bundle });
  return { context, element, errors, state: patch => {
    context.patch = patch;
    vm.runInContext('Object.assign(state, patch)', context);
  } };
}

function sample(overrides = {}) {
  return { job_id: 'role1', title: 'Forward Deployed Engineer', company: 'Example',
    track: 'india', matched_skills: '["Python","SQL"]', missing_skills: 'Docker, AWS',
    description: 'Build a useful search application.', portal: 'Lever',
    job_url: 'https://example.com/jobs/1', selection_score: 95, ...overrides };
}

for (const bundle of bundles) {
  test(`${bundle}: legacy skills do not crash grid or details`, async () => {
    const h = harness(bundle, async url => jsonResponse(url.includes('?')
      ? { items: [sample()], total: 1, page: 1, pages: 1 } : sample()));
    await h.context.fetchJobs();
    assert.match(h.element('jobs-grid').innerHTML, /skill-tag matched">Python/);
    assert.match(h.element('jobs-grid').innerHTML, /Req: Docker/);
    assert.equal(h.element('results-count').textContent, 'Showing 1 of 1 opportunities');
    await h.context.openJobDrawer('role1');
    assert.match(h.element('drawer-body').innerHTML, /✓ Python/);
    assert.match(h.element('drawer-body').innerHTML, /Review required/);
    assert.doesNotMatch(h.element('drawer-body').innerHTML, /Verified Active Opportunity/);
    assert.equal(h.errors.length, 0);
  });

  test(`${bundle}: null, object and damaged fields remain renderable`, () => {
    const h = harness(bundle, async () => {}, '{invalid saved json');
    for (const value of [null, {}, 6, false, '[bad', 'null', '[null,{},"Python"]']) {
      h.context.renderJobsGrid([sample({ matched_skills: value, missing_skills: value })]);
      assert.match(h.element('jobs-grid').innerHTML, /Forward Deployed Engineer/);
      assert.doesNotMatch(h.element('jobs-grid').innerHTML, /\[object Object\]/);
    }
  });

  test(`${bundle}: failed request resets misleading count and offers retry`, async () => {
    const h = harness(bundle, async () => { throw new Error('offline'); });
    await h.context.fetchJobs();
    assert.equal(h.element('results-count').textContent, 'Opportunities unavailable');
    assert.match(h.element('jobs-grid').innerHTML, /Retry/);
    assert.equal(h.element('next-page-btn').disabled, true);
    assert.equal(h.element('prev-page-btn').disabled, true);
  });

  test(`${bundle}: an older request cannot overwrite a newer filter`, async () => {
    const pending = [];
    const h = harness(bundle, () => new Promise(resolve => pending.push(resolve)));
    const first = h.context.fetchJobs();
    const second = h.context.fetchJobs();
    pending[1](jsonResponse({ items: [sample({ title: 'New result' })], total: 1, page: 1, pages: 1 }));
    await second;
    pending[0](jsonResponse({ items: [sample({ title: 'Stale result' })], total: 1, page: 1, pages: 1 }));
    await first;
    assert.match(h.element('jobs-grid').innerHTML, /New result/);
    assert.doesNotMatch(h.element('jobs-grid').innerHTML, /Stale result/);
  });

  test(`${bundle}: all exported jobs render without a list-type failure`, () => {
    const h = harness(bundle, async () => {});
    const jobs = JSON.parse(fs.readFileSync(path.join(root, 'firebase_deploy/public/data/jobs.json'))).items;
    h.context.renderJobsGrid(jobs);
    assert.equal((h.element('jobs-grid').innerHTML.match(/<article class="job-card"/g) || []).length, jobs.length);
  });
}

test('hosted snapshot: FDE, shortlist, remote, visa, detail and overview fallbacks', async () => {
  const items = [
    sample({ job_id: 'needs-review', remote_type: 'onsite', shortlist_ready: false }),
    sample({ job_id: 'verified', title: 'Solutions Engineer', track: 'international',
      remote_type: 'remote_worldwide', visa_sponsorship: 'YES', shortlist_ready: true }),
    sample({ job_id: 'closed', availability_status: 'CLOSED', shortlist_ready: true }),
    sample({ job_id: 'unrelated', title: 'Accountant', shortlist_ready: false }),
  ];
  const h = harness(bundles[1], async url => {
    if (url.startsWith('/api/')) return { ok: true, json: async () => { throw new SyntaxError('HTML fallback'); } };
    if (url === '/data/jobs.json') return jsonResponse({ items });
    if (url === '/data/overview.json') return jsonResponse({ total: 3, verified: 1, needs_review: 2 });
    console.log('CALLED URL:', url); throw new Error('Unexpected request ' + url);
  });
  h.state({ track: 'fde', scope: 'all' });
  await h.context.fetchJobs();
  assert.equal(h.element('results-count').textContent, 'Showing 2 of 2 opportunities');
  h.state({ scope: 'shortlist' });
  await h.context.fetchJobs();
  assert.equal(h.element('results-count').textContent, 'Showing 1 of 1 opportunities');
  assert.match(h.element('jobs-grid').innerHTML, /Solutions Engineer/);
  h.state({ scope: 'all', remote: 'onsite', visa: 'YES' });
  await h.context.fetchJobs();
  assert.equal(h.element('results-count').textContent, 'Showing 0 of 0 opportunities');
  await h.context.openJobDrawer('needs-review');
  assert.match(h.element('drawer-body').innerHTML, /✓ Python/);
  await h.context.fetchOverview();
  assert.equal(h.element('nav-total').textContent, 3);
  assert.equal(h.element('scope-shortlist-count').textContent, 1);
  assert.equal(h.errors.length, 0);
});
