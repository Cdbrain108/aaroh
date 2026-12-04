/**
 * Aaroh (आरोह) - Modern Indian Career Discovery & Handoff Platform
 * Client-Side Application Logic
 */

// Accept current API arrays and legacy SQLite/static-export text.
function stringList(value, commaSeparated = true) {
  for (let depth = 0; depth < 3 && typeof value === 'string'; depth++) {
    value = value.trim();
    if (/^(null|none|nan|nat)?$/i.test(value)) return [];
    try {
      value = JSON.parse(value);
    } catch {
      if (/^[\[{"]/.test(value)) return [];
      value = commaSeparated ? value.split(',') : [value];
      break;
    }
  }
  return Array.isArray(value)
    ? value.filter(item => typeof item === 'string' && item.trim()).map(item => item.trim())
    : [];
}

function normalizeJob(job) {
  const result = { ...job };
  for (const key of ['matched_skills', 'missing_skills', 'matching_projects', 'review_reasons', 'source_urls']) {
    result[key] = stringList(result[key], key !== 'source_urls' && key !== 'review_reasons');
  }
  result.shortlist_ready = result.shortlist_ready === true || result.shortlist_ready === 1;
  return result;
}

function jobItems(payload) {
  if (!payload || !Array.isArray(payload.items)) throw new Error('Invalid opportunities response');
  return payload.items.filter(job => job && typeof job === 'object' && !Array.isArray(job)).map(normalizeJob);
}

function isFdeJob(job) {
  return job.track === 'fde' || /forward[ -]deployed|fde|solutions engineer/i.test(job.title || '');
}

function isVisibleJob(job) {
  return !job.demo_record && !job.is_demo && !/^(test_|demo_)/.test(job.job_id || '') &&
    String(job.availability_status || '').toUpperCase() !== 'CLOSED' &&
    !['ARCHIVED_CLOSED', 'CLOSED'].includes(String(job.status || '').toUpperCase());
}

let jobsRequestId = 0;

// State Management
const state = {
  currentView: 'opportunities',
  scope: 'all',
  track: '',
  portal: '',
  remote: '',
  visa: '',
  sort: 'fit',
  searchQuery: '',
  page: 1,
  pageSize: 12,
  totalPages: 1,
  savedJobIds: stringList(localStorage.getItem('aaroh_saved_jobs')), 
  activeDrawerJobId: null,
};

// HTML Escaper for Safe DOM Injection
function escapeHtml(str) {
  if (!str) return '';
  return String(str)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#039;');
}

// Toast Notifications
function showToast(message, type = 'info') {
  const container = document.getElementById('toast-container');
  if (!container) return;

  const toast = document.createElement('div');
  toast.className = `toast toast-${type}`;
  
  let icon = 'ℹ️';
  if (type === 'success') icon = '✨';
  if (type === 'error') icon = '⚠️';

  toast.innerHTML = `<span>${icon}</span><span>${escapeHtml(message)}</span>`;
  container.appendChild(toast);

  setTimeout(() => {
    toast.style.opacity = '0';
    toast.style.transform = 'translateY(10px) scale(0.95)';
    toast.style.transition = 'all 0.25s ease';
    setTimeout(() => toast.remove(), 250);
  }, 3800);
}

// Intro Animation Management
function initIntro() {
  const introEl = document.getElementById('intro');
  const skipBtn = document.getElementById('skip-intro');
  if (!introEl) return;

  const seen = sessionStorage.getItem('aaroh_intro_seen');
  const prefersReduced = window.matchMedia('(prefers-reduced-motion: reduce)').matches;

  if (seen && !window.__replayIntro) {
    introEl.remove();
    return;
  }

  window.__replayIntro = false;
  introEl.hidden = false;

  const dismissIntro = () => {
    introEl.classList.add('dismissing');
    sessionStorage.setItem('aaroh_intro_seen', 'true');
    setTimeout(() => {
      introEl.remove();
    }, 600);
  };

  if (skipBtn) {
    skipBtn.addEventListener('click', dismissIntro);
  }

  // Auto dismiss after 2.6s
  setTimeout(dismissIntro, prefersReduced ? 1000 : 2800);
}

// Replay Intro Helper
function replayIntro() {
  window.__replayIntro = true;
  location.reload();
}

// Live IST Clock
function startClock() {
  const clockEl = document.getElementById('ist-clock');
  if (!clockEl) return;

  function update() {
    const now = new Date();
    const options = {
      timeZone: 'Asia/Kolkata',
      hour: '2-digit',
      minute: '2-digit',
      second: '2-digit',
      hour12: true
    };
    clockEl.textContent = new Intl.DateTimeFormat('en-IN', options).format(now) + ' IST';
  }
  update();
  setInterval(update, 1000);
}

// Theme Toggle
function initTheme() {
  const savedTheme = localStorage.getItem('aaroh_theme') || 'dark';
  document.documentElement.setAttribute('data-theme', savedTheme);

  const toggleBtn = document.getElementById('theme-toggle-btn');
  if (toggleBtn) {
    toggleBtn.addEventListener('click', () => {
      const current = document.documentElement.getAttribute('data-theme');
      const next = current === 'dark' ? 'light' : 'dark';
      document.documentElement.setAttribute('data-theme', next);
      localStorage.setItem('aaroh_theme', next);
      showToast(`Switched to ${next === 'dark' ? 'Forest Night' : 'Daylight'} theme`, 'info');
    });
  }
}

// View Routing & Track Navigation
function switchView(viewName) {
  state.currentView = viewName;

  // Update sidebar nav buttons
  document.querySelectorAll('.nav-item').forEach(btn => {
    if (btn.dataset.view === viewName) {
      btn.classList.add('active');
    } else {
      btn.classList.remove('active');
    }
  });

  // Update breadcrumb
  const breadcrumbEl = document.getElementById('breadcrumb-current');
  const titles = {
    opportunities: 'Opportunities',
    international: 'Beyond Borders (Worldwide Remote & Visa)',
    fde: 'Forward Deployed Engineer (FDE)',
    saved: 'Saved for Later',
    applications: 'Applications & Handoff Queue',
    sources: 'Source Health & Telemetry',
    profile: 'My Candidate Profile',
    settings: 'Preferences'
  };
  if (breadcrumbEl) {
    breadcrumbEl.textContent = titles[viewName] || 'Opportunities';
  }

  // Unified Workspace Handling:
  // For opportunities, international, fde, and saved, keep the rich Opportunities board active!
  const isJobView = ['opportunities', 'international', 'fde', 'saved'].includes(viewName);

  document.querySelectorAll('.tab-view').forEach(view => {
    if (isJobView) {
      if (view.id === 'view-opportunities') {
        view.classList.add('active-view');
        view.style.display = 'block';
      } else {
        view.classList.remove('active-view');
        view.style.display = 'none';
      }
    } else {
      if (view.id === `view-${viewName}`) {
        view.classList.add('active-view');
        view.style.display = 'block';
      } else {
        view.classList.remove('active-view');
        view.style.display = 'none';
      }
    }
  });

  // Dynamic Hero Banner update
  updateHeroBanner(viewName);

  // Update Track Chips
  updateTrackFilterChips(viewName);

  // Load specific data
  if (viewName === 'opportunities') {
    state.track = '';
    state.scope = 'all';
    state.page = 1;
    fetchJobs();
  } else if (viewName === 'international') {
    state.track = 'international';
    state.scope = 'all'; // Show all verified international openings
    state.page = 1;
    fetchJobs();
  } else if (viewName === 'fde') {
    state.track = 'fde';
    state.scope = 'all';
    state.page = 1;
    fetchJobs();
  } else if (viewName === 'saved') {
    state.track = '';
    state.scope = 'saved';
    state.page = 1;
    fetchJobs();
  } else if (viewName === 'applications') {
    fetchApplications();
  } else if (viewName === 'sources') {
    fetchSources();
  } else if (viewName === 'profile') {
    loadProfile();
  }

  // Close mobile sidebar if open
  const sidebar = document.getElementById('sidebar');
  if (sidebar) sidebar.classList.remove('open-mobile');
}

// Track Filter Chips Controller
function setTrackFilter(track) {
  if (track === 'international') {
    switchView('international');
  } else if (track === 'fde') {
    switchView('fde');
  } else if (track === '') {
    switchView('opportunities');
  } else {
    state.track = track;
    state.page = 1;
    updateTrackFilterChips(track);
    fetchJobs();
  }
}

function updateTrackFilterChips(trackOrView) {
  document.querySelectorAll('.filter-chip').forEach(chip => {
    const chipTrack = chip.dataset.track;
    if (
      (trackOrView === 'international' && chipTrack === 'international') ||
      (trackOrView === 'fde' && chipTrack === 'fde') ||
      ((trackOrView === 'opportunities' || trackOrView === '') && chipTrack === '') ||
      (chipTrack === trackOrView)
    ) {
      chip.classList.add('active');
    } else {
      chip.classList.remove('active');
    }
  });
}

function updateHeroBanner(viewName) {
  const eyebrow = document.querySelector('.hero-eyebrow');
  const title = document.querySelector('.hero-title');
  const desc = document.querySelector('.hero-desc');
  const banner = document.querySelector('.hero-banner');

  if (!banner || !title || !desc) return;

  if (viewName === 'international') {
    if (eyebrow) eyebrow.innerHTML = '<span style="display: inline-block; width: 6px; height: 6px; border-radius: 50%; background: #a5b4fc;"></span> GLOBAL CAREER HORIZONS · WORLDWIDE REMOTE &amp; CONFIRMED VISA';
    title.innerHTML = 'Beyond Borders.<br><em>Worldwide Remote &amp; Visa Sponsoring.</em>';
    desc.innerHTML = 'Verified global opportunities for Indian AI engineers: 100% worldwide remote contractor roles (work from India) or confirmed employer visa sponsorship in UAE, Germany, EU, Singapore &amp; Japan.';
    banner.style.background = 'linear-gradient(135deg, rgba(99, 102, 241, 0.22) 0%, rgba(16, 185, 129, 0.12) 100%)';
    banner.style.borderColor = 'rgba(99, 102, 241, 0.4)';
  } else if (viewName === 'fde') {
    if (eyebrow) eyebrow.innerHTML = '<span style="display: inline-block; width: 6px; height: 6px; border-radius: 50%; background: #fbbf24;"></span> ENTERPRISE CLIENT SOLUTIONS · AGENT ARCHITECTURE';
    title.innerHTML = 'Forward Deployed AI Engineer.<br><em>High-Conviction Production Systems.</em>';
    desc.innerHTML = 'Enterprise deployment of generative models, autonomous tool calling, LangGraph workflows, and RAG architectures for high-value client workflows.';
    banner.style.background = 'linear-gradient(135deg, rgba(245, 158, 11, 0.2) 0%, rgba(16, 185, 129, 0.1) 100%)';
    banner.style.borderColor = 'rgba(245, 158, 11, 0.4)';
  } else if (viewName === 'saved') {
    if (eyebrow) eyebrow.innerHTML = '<span style="display: inline-block; width: 6px; height: 6px; border-radius: 50%; background: var(--brand-gold);"></span> BOOKMARKED SHORTLIST';
    title.innerHTML = 'Saved for Later.<br><em>Your Curated Bookmarks.</em>';
    desc.innerHTML = 'Opportunities bookmarked in your browser for deliberate, structured application execution.';
    banner.style.background = 'linear-gradient(135deg, rgba(16, 185, 129, 0.12) 0%, rgba(6, 182, 212, 0.1) 100%)';
    banner.style.borderColor = 'rgba(16, 185, 129, 0.3)';
  } else {
    // Default Opportunities
    if (eyebrow) eyebrow.innerHTML = '<span style="display: inline-block; width: 6px; height: 6px; border-radius: 50%; background: var(--brand-gold);"></span> A LITTLE CLARITY. A BIG NEXT STEP.';
    title.innerHTML = 'Your next chapter.<br><em>A little closer.</em>';
    desc.innerHTML = 'A considered space for your career search. Rooted in India, open to the world. We extract truthful job facts with verified evidence.';
    banner.style.background = 'linear-gradient(135deg, rgba(16, 185, 129, 0.12) 0%, rgba(6, 182, 212, 0.08) 100%)';
    banner.style.borderColor = 'rgba(52, 211, 153, 0.25)';
  }
}

// Fetch Overview Counters
async function fetchOverview() {
  try {
    let data;
    try {
      const resp = await fetch('/api/dashboard/overview');
      if (!resp.ok) throw new Error('Failed to load stats');
      data = await resp.json();
      const status = document.getElementById('dashboard-connection-status');
      if (status) status.textContent = 'Live dashboard connected';
    } catch {
      const resp = await fetch('/data/overview.json');
      if (!resp.ok) throw new Error('Failed to load stats');
      data = await resp.json();
      const status = document.getElementById('dashboard-connection-status');
      if (status) status.textContent = 'Saved dashboard snapshot';
    }

    const totalEl = document.getElementById('metric-total');
    const verifiedEl = document.getElementById('metric-verified');
    const reviewEl = document.getElementById('metric-review');
    const stagedEl = document.getElementById('metric-staged');

    if (totalEl) totalEl.textContent = data.total ?? '—';
    if (verifiedEl) verifiedEl.textContent = data.verified ?? '—';
    if (reviewEl) reviewEl.textContent = data.needs_review ?? '—';
    if (stagedEl) stagedEl.textContent = data.staged ?? '0';

    const navTotalEl = document.getElementById('nav-total');
    if (navTotalEl) navTotalEl.textContent = data.total ?? '—';
    for (const [id, value] of [['nav-fde', data.fde_count], ['nav-intl-badge', data.international_count]]) {
      const element = document.getElementById(id);
      if (element && value != null) element.textContent = value;
    }

    // Update board tab badges
    const allBadge = document.getElementById('scope-all-count');
    const shortlistBadge = document.getElementById('scope-shortlist-count');
    const reviewBadge = document.getElementById('scope-review-count');
    if (allBadge) allBadge.textContent = data.total ?? '0';
    if (shortlistBadge) shortlistBadge.textContent = data.verified ?? '0';
    if (reviewBadge) reviewBadge.textContent = data.needs_review ?? '0';

    // Populate portal filter dropdown
    const portalFilter = document.getElementById('filter-portal');
    if (portalFilter && data.portals && portalFilter.options.length <= 1) {
      data.portals.forEach(p => {
        const opt = document.createElement('option');
        opt.value = p.name;
        opt.textContent = `${p.name} (${p.count})`;
        portalFilter.appendChild(opt);
      });
    }
  } catch (err) {
    console.error('Error fetching overview:', err);
  }
}

// Fetch Opportunities
async function fetchJobs() {
  const grid = document.getElementById('jobs-grid');
  const countEl = document.getElementById('results-count');
  if (!grid) return;
  const requestId = ++jobsRequestId;
  document.querySelectorAll('.board-scope-btn').forEach(btn => {
    btn.classList.toggle('active', btn.dataset.scope === state.scope);
  });
  if (countEl) countEl.textContent = 'Loading opportunities…';

  grid.innerHTML = '<div style="grid-column: 1/-1; text-align: center; padding: 4rem 1rem; color: var(--text-muted);"><div class="status-dot-pulse" style="margin: 0 auto 1rem;"></div>Loading opportunities with verified facts...</div>';

  try {
    const params = new URLSearchParams({
      page: state.page,
      page_size: state.pageSize,
      scope: state.scope,
      sort: state.sort
    });

    if (state.searchQuery) params.set('q', state.searchQuery);
    if (state.portal) params.set('portal', state.portal);
    if (state.track) params.set('track', state.track);
    if (state.remote) params.set('remote', state.remote);
    if (state.visa) params.set('visa', state.visa);
    if (state.scope === 'saved') params.set('ids', state.savedJobIds.join(','));

    let data;
    try {
      const resp = await fetch(`/api/dashboard/jobs?${params.toString()}`);
      if (!resp.ok) throw new Error('Backend route unavailable');
      data = await resp.json();
      if (requestId !== jobsRequestId) return;
      data.items = jobItems(data);
      window.__allJobsCache = data.items;
    } catch (apiErr) {
      const staticResp = await fetch('/data/jobs.json');
      if (!staticResp.ok) throw apiErr;
      const raw = await staticResp.json();
      if (requestId !== jobsRequestId) return;
      let all = jobItems(raw).filter(isVisibleJob);
      window.__allJobsCache = all;

      // Match the API: FDE is a role family; other tracks are geographic.
      if (state.track === 'fde') {
        all = all.filter(isFdeJob);
      } else if (state.track) {
        all = all.filter(j => (j.track || '').toLowerCase() === state.track);
      }
      if (state.remote) all = all.filter(j => j.remote_type === state.remote);
      if (state.visa) all = all.filter(j => j.visa_sponsorship === state.visa);

      if (state.portal) {
        all = all.filter(j => (j.portal || '').toLowerCase() === state.portal.toLowerCase());
      }

      if (state.searchQuery) {
        const q = state.searchQuery.toLowerCase();
        all = all.filter(j => 
          (j.title && j.title.toLowerCase().includes(q)) ||
          (j.company && j.company.toLowerCase().includes(q)) ||
          (j.location && j.location.toLowerCase().includes(q)) ||
          (j.description && j.description.toLowerCase().includes(q))
        );
      }

      if (state.scope === 'shortlist') {
        all = all.filter(j => j.shortlist_ready);
      } else if (state.scope === 'review') {
        all = all.filter(j => !j.shortlist_ready);
      } else if (state.scope === 'saved') {
        all = all.filter(j => state.savedJobIds.includes(j.job_id));
      }

      // STRICT RELIABLE CLIENT-SIDE SORTING
      if (state.sort === 'fit') {
        all.sort((a, b) => (b.selection_score || 0) - (a.selection_score || 0) || (b.id || 0) - (a.id || 0));
      } else if (state.sort === 'recent') {
        all.sort((a, b) => (b.id || 0) - (a.id || 0));
      } else if (state.sort === 'company') {
        all.sort((a, b) => (a.company || '').localeCompare(b.company || ''));
      } else if (state.sort === 'title') {
        all.sort((a, b) => (a.title || '').localeCompare(b.title || ''));
      }

      const total = all.length;
      const page = state.page || 1;
      const pageSize = state.pageSize || 12;
      const start = (page - 1) * pageSize;

      data = {
        items: all.slice(start, start + pageSize),
        total: total,
        page: page,
        pages: Math.max(1, Math.ceil(total / pageSize))
      };
    }

    if (requestId !== jobsRequestId) return;
    data.items = jobItems(data);
    state.totalPages = data.pages || 1;
    renderJobsGrid(data.items);

    if (countEl) {
      countEl.textContent = `Showing ${data.items ? data.items.length : 0} of ${data.total || 0} opportunities`;
    }

    const feedbackWrap = document.getElementById('search-feedback-wrap');
    if (feedbackWrap) {
      if (state.searchQuery) {
        feedbackWrap.innerHTML = `
          <div class="search-feedback-banner">
            <span>Found <strong>${data.total}</strong> opportunities matching &ldquo;<strong>${escapeHtml(state.searchQuery)}</strong>&rdquo; across titles, tech stacks, and locations</span>
            <button class="btn-clear-search-pill" onclick="clearSearchFilter()">Clear Search ✕</button>
          </div>`;
      } else {
        feedbackWrap.innerHTML = '';
      }
    }

    // Update pagination
    const pageLabel = document.getElementById('page-label');
    const prevBtn = document.getElementById('prev-page-btn');
    const nextBtn = document.getElementById('next-page-btn');

    if (pageLabel) pageLabel.textContent = `Page ${data.page} of ${state.totalPages}`;
    if (prevBtn) prevBtn.disabled = data.page <= 1;
    if (nextBtn) nextBtn.disabled = data.page >= state.totalPages;

  } catch (err) {
    if (requestId !== jobsRequestId) return;
    console.error('Jobs error:', err);
    if (countEl) countEl.textContent = 'Opportunities unavailable';
    for (const id of ['prev-page-btn', 'next-page-btn']) {
      const button = document.getElementById(id);
      if (button) button.disabled = true;
    }
    grid.innerHTML = `<div role="alert" style="grid-column: 1/-1; text-align: center; padding: 3rem; color: var(--brand-coral);"><p>Could not load opportunities. Please retry.</p><button class="btn btn-outline" onclick="fetchJobs()">Retry</button></div>`;
  }
}

// Render Jobs Grid
function renderJobsGrid(jobs) {
  const grid = document.getElementById('jobs-grid');
  if (!grid) return;

  if (jobs.length === 0) {
    const queryText = state.searchQuery ? ` matching "${escapeHtml(state.searchQuery)}"` : '';
    grid.innerHTML = `
      <div style="grid-column: 1/-1; text-align: center; padding: 4rem 1rem; color: var(--text-muted); background: var(--bg-card); border: 1px dashed var(--border-subtle); border-radius: var(--radius-md);">
        <p style="font-size: 1.1rem; color: var(--text-main); font-weight: 600; margin-bottom: 0.5rem;">No opportunities found${queryText}</p>
        <p style="font-size: 0.85rem; margin-bottom: 1.25rem;">Try searching for terms like &ldquo;AI&rdquo;, &ldquo;Python&rdquo;, &ldquo;Remote&rdquo;, or &ldquo;Bangalore&rdquo;.</p>
        <button class="btn btn-primary" onclick="clearSearchFilter()">Clear Search & View All Opportunities</button>
      </div>`;
    return;
  }

  grid.innerHTML = jobs.map(normalizeJob).map(job => {
    const isSaved = state.savedJobIds.includes(job.job_id);
    const score = Math.round(job.fit_score || job.selection_score || 0);
    const isInternational = (job.track || '').toLowerCase() === 'international';

    const matchedSkillsHtml = (job.matched_skills || []).slice(0, 4).map(sk => 
      `<span class="skill-tag matched">${escapeHtml(sk)}</span>`
    ).join('');

    const missingSkillsHtml = (job.missing_skills || []).slice(0, 2).map(sk => 
      `<span class="skill-tag missing">Req: ${escapeHtml(sk)}</span>`
    ).join('');

    return `
      <article class="job-card" data-job-id="${escapeHtml(job.job_id)}">
        <div class="job-card-top">
          <div class="job-tags-row">
            <span class="pill pill-portal">${escapeHtml(job.portal)}</span>
            <span class="pill ${isInternational ? 'pill-international' : 'pill-india'}">
              ${isInternational ? '🌍 Worldwide / Visa' : '🇮🇳 India Tech'}
            </span>
            ${job.shortlist_ready ? '<span class="pill pill-open">✓ Verified</span>' : '<span class="pill pill-review">Review Details</span>'}
          </div>
          <button class="bookmark-btn ${isSaved ? 'saved' : ''}" onclick="toggleSaveJob('${escapeHtml(job.job_id)}')" title="${isSaved ? 'Remove Bookmark' : 'Save Opportunity'}">
            <svg width="18" height="18" viewBox="0 0 24 24" fill="${isSaved ? 'currentColor' : 'none'}" stroke="currentColor" stroke-width="2"><path d="M6 4h12v17l-6-4-6 4z"/></svg>
          </button>
        </div>

        <h3 class="job-title">${escapeHtml(job.title)}</h3>
        <div class="job-company">
          <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="3" y="7" width="18" height="14" rx="2"/><path d="M8 7V3h8v4M3 12l9 3 9-3M12 12v5"/></svg>
          ${escapeHtml(job.company)}
        </div>

        <div class="job-meta-line">
          <div class="job-meta-item">
            <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M19 10c0 5-7 11-7 11S5 15 5 10a7 7 0 1 1 14 0z"/><circle cx="12" cy="10" r="2"/></svg>
            ${escapeHtml(job.location || 'Location Not Specified')}
          </div>
          <div class="job-meta-item">
            <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="9"/><path d="M12 6v6l4 2"/></svg>
            ${escapeHtml(job.date_posted || 'Recently')}
          </div>
        </div>

        <div class="job-score-row">
          <div>
            <div style="font-size: 0.68rem; text-transform: uppercase; color: var(--text-dim); font-weight: 700;">Selection Odds</div>
            <div class="score-badge ${score >= 70 ? '' : 'amber'}">${score}%</div>
          </div>
          <div class="score-factors">
            <span>Fresh: ${Math.round(job.freshness_score || 0)}%</span>
            <span>Exp: ${Math.round(job.experience_fit_score || 0)}%</span>
            <span>Stack: ${Math.round(job.stack_overlap_score || 0)}%</span>
          </div>
        </div>

        <div class="job-skills-wrap">
          ${matchedSkillsHtml}
          ${missingSkillsHtml}
        </div>

        <div class="job-card-actions">
          <button class="btn btn-outline" onclick="openJobDrawer('${escapeHtml(job.job_id)}')">
            Inspect Details
          </button>
          <button class="btn btn-primary btn-live-apply" onclick="runLiveApply('${escapeHtml(job.job_id)}')">
            ⚡ Live Apply in Chrome
          </button>
          <a href="${escapeHtml(job.job_url)}" target="_blank" rel="noopener noreferrer" class="btn-card-apply" title="Open official job application in new tab">
            View Link ↗
          </a>
        </div>
      </article>
    `;
  }).join('');
}

// Toggle Save Bookmark
function toggleSaveJob(jobId) {
  const idx = state.savedJobIds.indexOf(jobId);
  if (idx > -1) {
    state.savedJobIds.splice(idx, 1);
    showToast('Removed from saved opportunities', 'info');
  } else {
    state.savedJobIds.push(jobId);
    showToast('Saved to your bookmarks ✨', 'success');
  }
  localStorage.setItem('aaroh_saved_jobs', JSON.stringify(state.savedJobIds));

  const navSavedEl = document.getElementById('nav-saved');
  if (navSavedEl) navSavedEl.textContent = state.savedJobIds.length;

  if (state.scope === 'saved') {
    fetchJobs();
  } else {
    // Update active icon on card
    document.querySelectorAll(`.job-card[data-job-id="${jobId}"] .bookmark-btn`).forEach(btn => {
      const isSaved = state.savedJobIds.includes(jobId);
      btn.classList.toggle('saved', isSaved);
      const svg = btn.querySelector('svg');
      if (svg) svg.setAttribute('fill', isSaved ? 'currentColor' : 'none');
    });
  }
}

// Open Job Detail Drawer
async function openJobDrawer(jobId) {
  state.activeDrawerJobId = jobId;
  const backdrop = document.getElementById('drawer-backdrop');
  const titleEl = document.getElementById('drawer-title');
  const companyEl = document.getElementById('drawer-company');
  const bodyEl = document.getElementById('drawer-body');

  if (backdrop) backdrop.classList.add('open');
  if (bodyEl) bodyEl.innerHTML = '<div style="text-align: center; padding: 3rem; color: var(--text-muted);"><div class="status-dot-pulse" style="margin: 0 auto 1rem;"></div>Loading verified facts & extracted requisition details...</div>';

  try {
    let job;
    try {
      const resp = await fetch(`/api/dashboard/jobs/${encodeURIComponent(jobId)}`);
      if (!resp.ok) throw new Error('Job not found');
      job = normalizeJob(await resp.json());
    } catch (apiError) {
      job = (window.__allJobsCache || []).find(item => item.job_id === jobId);
      if (!job) {
        const resp = await fetch('/data/jobs.json');
        if (!resp.ok) throw apiError;
        job = jobItems(await resp.json()).find(item => item.job_id === jobId);
      }
      if (!job) throw new Error('Job not found');
      job = normalizeJob(job);
    }
    if (state.activeDrawerJobId !== jobId) return;

    if (titleEl) titleEl.textContent = job.title;
    if (companyEl) companyEl.textContent = `${job.company} · ${job.location || 'Remote'}`;

    let visaSection = '';
    if (job.visa_sponsorship || job.visa_evidence || job.remote_scope_text) {
      visaSection = `
        <div style="background: rgba(99, 102, 241, 0.08); border: 1px solid rgba(99, 102, 241, 0.25); border-radius: var(--radius-sm); padding: 1rem;">
          <h4 style="font-size: 0.82rem; font-weight: 700; color: #a5b4fc; text-transform: uppercase; margin-bottom: 0.4rem;">International Access & Visa Evidence</h4>
          <p style="font-size: 0.85rem; color: var(--text-main); margin-bottom: 0.5rem;"><strong>Visa Sponsorship:</strong> ${escapeHtml(job.visa_sponsorship || 'Unknown')}</p>
          ${job.visa_evidence ? `<blockquote style="font-size: 0.8rem; font-style: italic; border-left: 2px solid #a5b4fc; padding-left: 0.75rem; color: var(--text-muted); margin-bottom: 0.5rem;">"${escapeHtml(job.visa_evidence)}"</blockquote>` : ''}
          ${job.remote_scope_text ? `<p style="font-size: 0.8rem; color: var(--text-muted);"><strong>Remote Scope:</strong> ${escapeHtml(job.remote_scope_text)}</p>` : ''}
        </div>
      `;
    }

    let reviewReasonsHtml = '';
    if (job.review_reasons && job.review_reasons.length > 0) {
      reviewReasonsHtml = `
        <div style="background: rgba(245, 158, 11, 0.08); border: 1px solid rgba(245, 158, 11, 0.25); border-radius: var(--radius-sm); padding: 1rem;">
          <h4 style="font-size: 0.82rem; font-weight: 700; color: var(--brand-gold); text-transform: uppercase; margin-bottom: 0.4rem;">Verification Review Notes</h4>
          <ul style="padding-left: 1.25rem; font-size: 0.82rem; color: var(--text-muted);">
            ${job.review_reasons.map(r => `<li>${escapeHtml(r)}</li>`).join('')}
          </ul>
        </div>
      `;
    }

    if (bodyEl) {
      const isIntl = (job.track || '').toLowerCase() === 'international';
      const matchedChips = (job.matched_skills || []).map(sk => `<span class="skill-tag matched">✓ ${escapeHtml(sk)}</span>`).join('');
      const missingChips = (job.missing_skills || []).map(sk => `<span class="skill-tag missing">Req: ${escapeHtml(sk)}</span>`).join('');

      bodyEl.innerHTML = `
        <!-- PROMINENT HERO APPLY SECTION -->
        <div class="drawer-apply-hero">
          <div class="apply-hero-top">
            <div class="apply-portal-tag">
              <span class="pulse-indicator"></span>
              <span>Official Requisition · <strong>${escapeHtml(job.portal || 'Direct Site')}</strong></span>
            </div>
            <span class="pill ${job.shortlist_ready ? 'pill-open' : 'pill-review'}">${job.shortlist_ready ? '● Verified Active Opportunity' : 'Review required'}</span>
          </div>

          <div class="apply-hero-actions">
            <a href="${escapeHtml(job.job_url)}" target="_blank" rel="noopener noreferrer" class="btn-hero-apply" id="drawer-main-apply-link">
              <span>Apply Directly on ${escapeHtml(job.portal || 'Source')}</span>
              <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5"><path d="M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"/><polyline points="15 3 21 3 21 9"/><line x1="10" y1="14" x2="21" y2="3"/></svg>
            </a>
            <button class="btn-hero-copy" onclick="copyToClipboard('${escapeHtml(job.job_url)}', 'Direct application URL copied to clipboard! ✨')" title="Copy Direct Application Link">
              <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="9" y="9" width="13" height="13" rx="2" ry="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/></svg>
              <span>Copy Link</span>
            </button>
          </div>

          <div class="apply-hero-url-box">
            <span class="url-label">Direct Apply URL:</span>
            <a href="${escapeHtml(job.job_url)}" target="_blank" rel="noopener noreferrer" class="url-link" title="${escapeHtml(job.job_url)}">
              ${escapeHtml(job.job_url)}
            </a>
          </div>
        </div>

        <!-- QUICK FACTS STRIP -->
        <div class="drawer-facts-strip">
          <div class="drawer-fact-item">
            <span class="fact-label">Location</span>
            <span class="fact-value" title="${escapeHtml(job.location || 'Remote')}">${escapeHtml(job.location || 'Remote')}</span>
          </div>
          <div class="drawer-fact-item">
            <span class="fact-label">Portal Source</span>
            <span class="fact-value">${escapeHtml(job.portal || 'Direct')}</span>
          </div>
          <div class="drawer-fact-item">
            <span class="fact-label">Date Posted</span>
            <span class="fact-value">${escapeHtml(job.date_posted || 'Recently')}</span>
          </div>
          <div class="drawer-fact-item">
            <span class="fact-label">Track</span>
            <span class="fact-value">${isIntl ? 'Worldwide / Visa' : 'India Tech'}</span>
          </div>
        </div>

        ${reviewReasonsHtml}
        ${visaSection}

        <!-- 4-FACTOR BREAKDOWN -->
        <div>
          <h4 style="font-size: 0.8rem; text-transform: uppercase; color: var(--brand-mint); font-weight: 700; margin-bottom: 0.4rem;">4-Factor Algorithm Assessment</h4>
          <div style="display: grid; grid-template-columns: 1fr 1fr; gap: 0.75rem; background: rgba(0,0,0,0.3); padding: 0.85rem; border-radius: var(--radius-sm); font-size: 0.8rem;">
            <div>Overall Selection Odds: <strong style="color: var(--brand-mint);">${Math.round(job.selection_score || 0)}%</strong></div>
            <div>Posting Freshness: <strong>${Math.round(job.freshness_score || 0)}%</strong></div>
            <div>Experience Fit: <strong>${Math.round(job.experience_fit_score || 0)}%</strong></div>
            <div>Stack Match: <strong>${Math.round(job.stack_overlap_score || 0)}%</strong></div>
          </div>
        </div>

        <!-- SKILLS OVERVIEW -->
        ${(matchedChips || missingChips) ? `
          <div>
            <h4 style="font-size: 0.8rem; text-transform: uppercase; color: var(--text-dim); font-weight: 700; margin-bottom: 0.4rem;">Skills & Technical Fit</h4>
            <div style="display: flex; flex-wrap: wrap; gap: 6px;">
              ${matchedChips}
              ${missingChips}
            </div>
          </div>
        ` : ''}

        <!-- FULL VERIFIED JOB DESCRIPTION -->
        <div>
          <div style="display: flex; align-items: center; justify-content: space-between; margin-bottom: 0.5rem;">
            <h4 style="font-size: 0.8rem; text-transform: uppercase; color: var(--text-dim); font-weight: 700; margin: 0;">Full Verified Job Description</h4>
            <button class="btn btn-outline" style="padding: 0.25rem 0.65rem; font-size: 0.72rem;" onclick="copyJobDescription()">Copy JD 📋</button>
          </div>
          <div id="drawer-jd-text" style="font-size: 0.88rem; color: var(--text-muted); line-height: 1.65; white-space: pre-wrap; max-height: 380px; overflow-y: auto; background: rgba(0,0,0,0.25); padding: 1.25rem; border-radius: var(--radius-sm); border: 1px solid var(--border-subtle);">
            ${escapeHtml(job.description || 'No full description text available in database.')}
          </div>
        </div>

        <!-- PROVENANCE -->
        <div style="font-size: 0.75rem; color: var(--text-dim); display: flex; flex-direction: column; gap: 4px; padding: 0.75rem; background: rgba(0,0,0,0.15); border-radius: var(--radius-sm);">
          <div>Canonical Requisition ID: <code>${escapeHtml(job.canonical_requisition_id || job.job_id)}</code></div>
          <div>Description Source: <code>${escapeHtml(job.description_source || 'snippet')}</code></div>
          <div>First Seen: <code>${escapeHtml(job.created_at || 'Unknown')}</code></div>
        </div>
      `;
    }

    // Set drawer footer buttons
    const queueBtn = document.getElementById('drawer-queue-btn');
    const openLink = document.getElementById('drawer-open-link');

    if (queueBtn) {
      queueBtn.onclick = () => runLiveApply(job.job_id); queueBtn.innerHTML = '⚡ Live Apply in Chrome';
    }
    if (openLink) {
      if (job.job_url) {
        openLink.href = job.job_url;
        openLink.style.display = 'inline-flex';
      } else {
        openLink.style.display = 'none';
      }
    }

  } catch (err) {
    if (state.activeDrawerJobId !== jobId) return;
    if (bodyEl) bodyEl.innerHTML = `<div style="color: var(--brand-coral); padding: 2rem;">Error: ${escapeHtml(err.message)}</div>`;
  }
}

// Close Drawer
function closeJobDrawer() {
  const backdrop = document.getElementById('drawer-backdrop');
  if (backdrop) backdrop.classList.remove('open');
  state.activeDrawerJobId = null;
}

// Enqueue Job Session for Local Chrome Worker
async function enqueueJobSession(jobId) {
  try {
    const resp = await fetch(`/api/sessions/enqueue/${jobId}`, { method: 'POST' });
    if (!resp.ok) throw new Error('Failed to enqueue session');
    const data = await resp.json();

    showToast(`Job queued for your local Chrome agent! (Session: ${data.session_id || 'Active'})`, 'success');
    fetchOverview();
  } catch (err) {
    console.error('Enqueue error:', err);
    showToast(`Could not queue session: ${err.message}`, 'error');
  }
}

// Fetch Application Sessions
async function fetchApplications() {
  const listEl = document.getElementById('applications-table-body');
  if (!listEl) return;

  listEl.innerHTML = '<tr><td colspan="5" style="text-align: center; padding: 2rem; color: var(--text-muted);">Loading application sessions...</td></tr>';

  try {
    const resp = await fetch('/api/dashboard/sessions');
    if (!resp.ok) throw new Error('Failed to load application sessions');
    const data = await resp.json();

    const items = data.items || [];
    if (items.length === 0) {
      listEl.innerHTML = '<tr><td colspan="5" style="text-align: center; padding: 3rem; color: var(--text-muted);">No active application sessions. Click "Queue Chrome" on any opportunity to stage an application.</td></tr>';
      return;
    }

    listEl.innerHTML = items.map(s => {
      let badgeClass = 'pill-portal';
      if (s.status === 'STAGED') badgeClass = 'pill-india';
      if (s.status === 'QUEUED') badgeClass = 'pill-review';
      if (s.status === 'CONFIRMED_SUBMITTED') badgeClass = 'pill-open';

      return `
        <tr>
          <td><code style="font-size: 0.76rem;">${escapeHtml(s.session_id)}</code></td>
          <td><strong>${escapeHtml(s.title || 'Job Opportunity')}</strong><br><small style="color: var(--text-dim);">${escapeHtml(s.company || '')}</small></td>
          <td><span class="pill ${badgeClass}">${escapeHtml(s.status)}</span></td>
          <td><small>${escapeHtml(s.worker_id || 'Waiting for local worker')}</small></td>
          <td><small style="color: var(--text-dim);">${escapeHtml(s.created_at ? s.created_at.slice(0, 16).replace('T', ' ') : '—')}</small></td>
        </tr>
      `;
    }).join('');

  } catch (err) {
    listEl.innerHTML = `<tr><td colspan="5" style="text-align: center; color: var(--brand-coral); padding: 2rem;">Error: ${escapeHtml(err.message)}</td></tr>`;
  }
}

// Fetch Source Health Reports
async function fetchSources() {
  const container = document.getElementById('sources-grid');
  if (!container) return;

  container.innerHTML = '<div style="color: var(--text-muted); text-align: center; padding: 2rem;">Reading live telemetry reports from VM and local sources...</div>';

  try {
    const resp = await fetch('/api/dashboard/sources');
    if (!resp.ok) throw new Error('Failed to load source reports');
    const data = await resp.json();

    const items = data.items || [];
    if (items.length === 0) {
      container.innerHTML = '<div style="color: var(--text-muted); text-align: center; padding: 2rem;">No telemetry reports found yet.</div>';
      return;
    }

    container.innerHTML = items.map(src => {
      let statusColor = 'var(--brand-mint)';
      let statusLabel = 'HEALTHY';
      if (src.state === 'BLOCKED') {
        statusColor = 'var(--brand-coral)';
        statusLabel = 'BLOCKED / BOT DETECTION';
      } else if (src.state === 'ERROR') {
        statusColor = 'var(--brand-gold)';
        statusLabel = 'TRANSPORT ERROR';
      } else if (src.state === 'EMPTY') {
        statusColor = 'var(--text-dim)';
        statusLabel = 'ZERO LEADS RETURNED';
      }

      return `
        <article class="metric-card" style="border-left: 3px solid ${statusColor};">
          <div class="metric-header">
            <span class="metric-name">${escapeHtml(src.source)} (${escapeHtml(src.machine || 'pc')})</span>
            <span class="pill" style="color: ${statusColor}; border: 1px solid ${statusColor};">${statusLabel}</span>
          </div>
          <div style="display: flex; justify-content: space-between; margin: 0.5rem 0;">
            <div>
              <div style="font-size: 0.7rem; color: var(--text-dim);">Rows Returned</div>
              <strong style="font-size: 1.25rem;">${src.rows_returned || 0}</strong>
            </div>
            <div>
              <div style="font-size: 0.7rem; color: var(--text-dim);">Leads Ingested</div>
              <strong style="font-size: 1.25rem; color: var(--brand-mint);">${src.leads_ingested || 0}</strong>
            </div>
            <div>
              <div style="font-size: 0.7rem; color: var(--text-dim);">Duration</div>
              <strong>${(src.duration_seconds || 0).toFixed(1)}s</strong>
            </div>
          </div>
          ${src.error_text ? `<div style="font-size: 0.72rem; color: var(--brand-coral); background: rgba(244,63,94,0.08); padding: 4px 8px; border-radius: 4px; margin-top: 0.5rem;">${escapeHtml(src.error_text)}</div>` : ''}
          <div style="font-size: 0.68rem; color: var(--text-dim); margin-top: 0.5rem;">Last Run: ${escapeHtml(src.created_at || '—')}</div>
        </article>
      `;
    }).join('');

  } catch (err) {
    container.innerHTML = `<div style="color: var(--brand-coral); padding: 2rem;">Error: ${escapeHtml(err.message)}</div>`;
  }
}

// Load Candidate Profile
async function loadProfile() {
  try {
    const resp = await fetch('/api/candidate_profile');
    if (!resp.ok) return;
    const p = await resp.json();

    const info = p.personal_info || {};
    const prefs = p.career_preferences || {};

    const nameInput = document.getElementById('prof-name');
    const emailInput = document.getElementById('prof-email');
    const phoneInput = document.getElementById('prof-phone');
    const expInput = document.getElementById('prof-exp');
    const rolesInput = document.getElementById('prof-roles');
    const skillsInput = document.getElementById('prof-skills');
    const locInput = document.getElementById('prof-locations');

    if (nameInput) nameInput.value = info.full_name || 'Anuj Kesharwani';
    if (emailInput) emailInput.value = info.email || 'anujkeshari786@gmail.com';
    if (phoneInput) phoneInput.value = info.phone || '+91 8874987625';
    if (expInput) expInput.value = prefs.years_of_experience || 0;
    if (rolesInput) rolesInput.value = (prefs.target_roles || []).join(', ');
    if (skillsInput) skillsInput.value = (p.core_skills || []).join(', ');
    if (locInput) locInput.value = (prefs.preferred_locations || []).join(', ');

  } catch (err) {
    console.error('Error loading profile:', err);
  }
}

// Save Candidate Profile
async function saveProfile(e) {
  if (e) e.preventDefault();
  const btn = document.getElementById('save-profile-btn');
  if (btn) btn.disabled = true;

  try {
    const payload = {
      personal_info: {
        full_name: document.getElementById('prof-name')?.value || '',
        email: document.getElementById('prof-email')?.value || '',
        phone: document.getElementById('prof-phone')?.value || ''
      },
      career_preferences: {
        target_roles: (document.getElementById('prof-roles')?.value || '').split(',').map(s => s.trim()).filter(Boolean),
        years_of_experience: parseInt(document.getElementById('prof-exp')?.value || '0', 10),
        preferred_locations: (document.getElementById('prof-locations')?.value || '').split(',').map(s => s.trim()).filter(Boolean)
      },
      core_skills: (document.getElementById('prof-skills')?.value || '').split(',').map(s => s.trim()).filter(Boolean),
      portfolio_projects: [
        { name: "Artha AI", focus: "Financial Research Multi-Agent System" },
        { name: "AutoApply-MCP", focus: "Autonomous DOM Automation & Pipeline Discovery" },
        { name: "Samvaad AI", focus: "Bilingual Indic Voice Agent" },
        { name: "Argus", focus: "Vision-Language Autonomous Agent" }
      ]
    };

    const resp = await fetch('/api/candidate_profile', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload)
    });

    if (!resp.ok) throw new Error('Save failed');
    showToast('Candidate profile updated successfully! ✨', 'success');

  } catch (err) {
    showToast(`Failed to save profile: ${err.message}`, 'error');
  } finally {
    if (btn) btn.disabled = false;
  }
}

// Event Listeners Initialization
document.addEventListener('DOMContentLoaded', () => {
  initIntro();
  initTheme();
  startClock();
  fetchOverview();

  // Navigation Links
  document.querySelectorAll('.nav-item').forEach(btn => {
    btn.addEventListener('click', () => {
      const view = btn.dataset.view;
      if (view) switchView(view);
    });
  });

  // Mobile Menu Toggle
  const menuBtn = document.getElementById('menu-toggle-btn');
  const sidebar = document.getElementById('sidebar');
  if (menuBtn && sidebar) {
    menuBtn.addEventListener('click', () => {
      sidebar.classList.toggle('open-mobile');
    });
  }

  // Board Scope Buttons
  document.querySelectorAll('.board-scope-btn').forEach(btn => {
    btn.addEventListener('click', () => {
      document.querySelectorAll('.board-scope-btn').forEach(b => b.classList.remove('active'));
      btn.classList.add('active');
      state.scope = btn.dataset.scope || 'shortlist';
      state.page = 1;
      fetchJobs();
    });
  });

  // Search Input with Instant Clear & Enter Key Support
  const searchInput = document.getElementById('search-input');
  const searchClearBtn = document.getElementById('search-clear-btn');
  let searchTimeout = null;

  if (searchInput) {
    searchInput.addEventListener('input', (e) => {
      const val = e.target.value.trim();
      if (searchClearBtn) searchClearBtn.style.display = val ? 'block' : 'none';
      clearTimeout(searchTimeout);
      searchTimeout = setTimeout(() => {
        state.searchQuery = val;
        state.page = 1;
        fetchJobs();
      }, 250);
    });

    searchInput.addEventListener('keydown', (e) => {
      if (e.key === 'Enter') {
        clearTimeout(searchTimeout);
        state.searchQuery = searchInput.value.trim();
        state.page = 1;
        fetchJobs();
      }
    });
  }

  if (searchClearBtn) {
    searchClearBtn.addEventListener('click', () => {
      clearSearchFilter();
    });
  }

  // Keyboard shortcut: ⌘K or Ctrl+K to focus search
  window.addEventListener('keydown', (e) => {
    if ((e.metaKey || e.ctrlKey) && e.key === 'k') {
      e.preventDefault();
      if (searchInput) searchInput.focus();
    }
  });

  // Filter Dropdowns
  const portalFilter = document.getElementById('filter-portal');
  if (portalFilter) {
    portalFilter.addEventListener('change', (e) => {
      state.portal = e.target.value;
      state.page = 1;
      fetchJobs();
    });
  }

  const sortFilter = document.getElementById('filter-sort');
  if (sortFilter) {
    sortFilter.addEventListener('change', (e) => {
      state.sort = e.target.value;
      state.page = 1;
      fetchJobs();
    });
  }

  const remoteFilter = document.getElementById('filter-remote');
  if (remoteFilter) {
    remoteFilter.addEventListener('change', (e) => {
      state.remote = e.target.value;
      state.page = 1;
      fetchJobs();
    });
  }

  const visaFilter = document.getElementById('filter-visa');
  if (visaFilter) {
    visaFilter.addEventListener('change', (e) => {
      state.visa = e.target.value;
      state.page = 1;
      fetchJobs();
    });
  }

  // Pagination Controls
  const prevBtn = document.getElementById('prev-page-btn');
  if (prevBtn) {
    prevBtn.addEventListener('click', () => {
      if (state.page > 1) {
        state.page--;
        fetchJobs();
      }
    });
  }

  const nextBtn = document.getElementById('next-page-btn');
  if (nextBtn) {
    nextBtn.addEventListener('click', () => {
      if (state.page < state.totalPages) {
        state.page++;
        fetchJobs();
      }
    });
  }

  // Drawer Close
  const drawerCloseBtn = document.getElementById('drawer-close-btn');
  const drawerBackdrop = document.getElementById('drawer-backdrop');
  if (drawerCloseBtn) drawerCloseBtn.addEventListener('click', closeJobDrawer);
  if (drawerBackdrop) {
    drawerBackdrop.addEventListener('click', (e) => {
      if (e.target === drawerBackdrop) closeJobDrawer();
    });
  }

  // Profile Form Save
  const profileForm = document.getElementById('profile-form');
  if (profileForm) {
    profileForm.addEventListener('submit', saveProfile);
  }

  // Export CSV Button
  const exportBtn = document.getElementById('export-csv-btn');
  if (exportBtn) {
    exportBtn.addEventListener('click', () => {
      const url = `/api/dashboard/export?q=${encodeURIComponent(state.searchQuery)}&portal=${encodeURIComponent(state.portal)}&scope=${encodeURIComponent(state.scope)}`;
      window.location.href = url;
    });
  }

  // Preferences Actions
  const replayBtn = document.getElementById('replay-intro-btn');
  if (replayBtn) replayBtn.addEventListener('click', replayIntro);

  const clearSavedBtn = document.getElementById('clear-saved-btn');
  if (clearSavedBtn) {
    clearSavedBtn.addEventListener('click', () => {
      state.savedJobIds = [];
      localStorage.removeItem('aaroh_saved_jobs');
      const navSavedEl = document.getElementById('nav-saved');
      if (navSavedEl) navSavedEl.textContent = '0';
      showToast('Cleared all saved bookmarks', 'info');
      if (state.currentView === 'saved') fetchJobs();
    });
  }

  // Initial Load
  const navSavedEl = document.getElementById('nav-saved');
  if (navSavedEl) navSavedEl.textContent = state.savedJobIds.length;
  switchView('opportunities');
});

// Expose globals for inline HTML event handlers
window.fetchJobs = fetchJobs;
window.toggleSaveJob = toggleSaveJob;
window.openJobDrawer = openJobDrawer;
window.closeJobDrawer = closeJobDrawer;
window.enqueueJobSession = enqueueJobSession;

// Copy to Clipboard Utility
function copyToClipboard(text, msg) {
  if (!text) return;
  if (navigator.clipboard && navigator.clipboard.writeText) {
    navigator.clipboard.writeText(text).then(() => {
      showToast(msg || 'Copied to clipboard! ✨', 'success');
    }).catch(() => {
      prompt('Copy application URL:', text);
    });
  } else {
    prompt('Copy application URL:', text);
  }
}

// Copy full job description
function copyJobDescription() {
  const el = document.getElementById('drawer-jd-text');
  if (el) {
    copyToClipboard(el.innerText, 'Full Job Description copied! ✨');
  }
}

// Clear Search Filter
function clearSearchFilter() {
  const searchInput = document.getElementById('search-input');
  const searchClearBtn = document.getElementById('search-clear-btn');
  if (searchInput) searchInput.value = '';
  if (searchClearBtn) searchClearBtn.style.display = 'none';
  state.searchQuery = '';
  state.page = 1;
  fetchJobs();
}

window.copyToClipboard = copyToClipboard;
window.copyJobDescription = copyJobDescription;
window.clearSearchFilter = clearSearchFilter;

window.setTrackFilter = setTrackFilter;
window.updateHeroBanner = updateHeroBanner;
window.switchView = switchView;


// ==========================================================================
// Live DOM Agent & Direct URL Auto-Apply Handlers (Personal Browser Mode)
// ==========================================================================
async function runLiveApply(jobId) {
  const btn = document.querySelector(`.job-card[data-job-id="${jobId}"] .btn-live-apply`);
  const originalText = btn ? btn.innerHTML : '⚡ Live Apply in Chrome';

  // 1. Immediately locate target job URL
  let targetUrl = '';
  const cached = (window.__allJobsCache || []).find(j => j.job_id === jobId);
  if (cached && cached.job_url) {
    targetUrl = cached.job_url;
  } else {
    const linkEl = document.querySelector(`.job-card[data-job-id="${jobId}"] .btn-card-apply`);
    if (linkEl && linkEl.href) targetUrl = linkEl.href;
  }

  // 2. Open directly in the candidate's personal browser window
  if (targetUrl) {
    window.open(targetUrl, '_blank');
    showToast('🚀 Opened in your personal Chrome browser! Staging candidate details...', 'info');
  }

  if (btn) {
    btn.disabled = true;
    btn.innerHTML = '<span class="status-dot-pulse" style="display:inline-block; margin-right:4px;"></span> Pre-Filling in Chrome...';
  }

  // 3. Trigger live DOM agent
  try {
    let resp;
    try {
      resp = await fetch(`/api/apply_job/${jobId}`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' }
      });
    } catch (e) {
      resp = await fetch(`http://127.0.0.1:8000/api/apply_job/${jobId}`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' }
      });
    }

    if (resp && resp.ok) {
      showToast('✨ Form prefilled by Aaroh Agent! Review and click Submit.', 'success');
    }
  } catch (err) {
    console.log('Live Apply backend note:', err);
  } finally {
    if (btn) {
      btn.disabled = false;
      btn.innerHTML = originalText;
    }
  }
}

async function runQuickLiveUrlApply() {
  const input = document.getElementById('quick-live-url-input');
  if (!input) return;
  const url = input.value.trim();

  if (!url || (!url.startsWith('http://') && !url.startsWith('https://'))) {
    showToast('Please enter a valid job URL starting with https://', 'error');
    if (input) input.focus();
    return;
  }

  // 1. Open the job URL directly in the user's personal browser!
  window.open(url, '_blank');
  showToast('🚀 Opened in your personal Chrome browser! Live Agent is pre-filling details...', 'info');

  try {
    let resp;
    try {
      resp = await fetch('/api/apply_direct_url', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ url: url })
      });
    } catch (e) {
      resp = await fetch('http://127.0.0.1:8000/api/apply_direct_url', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ url: url })
      });
    }

    if (resp && resp.ok) {
      showToast('🎉 Form fields pre-filled in Chrome! Review and submit.', 'success');
    }
    input.value = '';
  } catch (err) {
    console.log('Direct apply backend note:', err);
  }
}

window.runLiveApply = runLiveApply;
window.runQuickLiveUrlApply = runQuickLiveUrlApply;



/* ==========================================================================
   Passcode 7440 Gate, Quick Chips & HR Outreach Logic
   ========================================================================== */
const PASSCODE_KEY = 'aaroh_passcode_auth';
const CORRECT_PASSCODE = '7440';

function initPasscodeGate() {
  const gateEl = document.getElementById('passcode-gate');
  const inputEl = document.getElementById('passcode-input');
  const submitBtn = document.getElementById('passcode-submit-btn');
  const errorEl = document.getElementById('passcode-error');

  if (!gateEl) return;

  const savedAuth = localStorage.getItem(PASSCODE_KEY);
  if (savedAuth === CORRECT_PASSCODE) {
    gateEl.classList.add('unlocked');
    return;
  }

  function verify() {
    const val = (inputEl ? inputEl.value : '').trim();
    if (val === CORRECT_PASSCODE) {
      localStorage.setItem(PASSCODE_KEY, CORRECT_PASSCODE);
      if (errorEl) errorEl.style.display = 'none';
      gateEl.classList.add('unlocked');
      showToast('Passcode Verified! Welcome back, Anuj.', 'success');
    } else {
      if (errorEl) errorEl.style.display = 'flex';
      if (inputEl) {
        inputEl.value = '';
        inputEl.focus();
      }
    }
  }

  if (submitBtn) submitBtn.addEventListener('click', verify);
  if (inputEl) {
    inputEl.addEventListener('keydown', (e) => {
      if (e.key === 'Enter') verify();
    });
    setTimeout(() => inputEl.focus(), 300);
  }
}

// Quick Filter Chips Handler
function initQuickChips() {
  const chips = document.querySelectorAll('[data-filter-chip]');
  chips.forEach(chip => {
    chip.addEventListener('click', () => {
      chips.forEach(c => c.classList.remove('active'));
      chip.classList.add('active');

      const chipType = chip.dataset.filterChip;
      state.page = 1;

      if (chipType === 'all') {
        state.track = '';
        state.scope = 'all';
        state.searchQuery = '';
      } else if (chipType === 'fde') {
        state.track = 'fde';
        state.scope = 'all';
      } else if (chipType === 'highfit') {
        state.scope = 'shortlist';
        state.track = '';
      } else if (chipType === 'remote') {
        state.track = 'international';
        state.scope = 'all';
      } else if (chipType === 'india') {
        state.track = '';
        state.searchQuery = 'India';
      }
      fetchJobs();
    });
  });
}

// HR Outreach Data & Render
let allHrLeads = [];

async function loadHrLeads() {
  try {
    const resp = await fetch('/data/hr_leads.json');
    if (resp.ok) {
      const data = await resp.json();
      allHrLeads = data.items || [];
      renderHrLeads(allHrLeads);
    }
  } catch (err) {
    console.error('Error loading HR leads:', err);
  }
}

function renderHrLeads(leads) {
  const grid = document.getElementById('hr-leads-grid');
  const countEl = document.getElementById('hr-count');
  if (!grid) return;

  if (countEl) countEl.textContent = leads.length;

  if (leads.length === 0) {
    grid.innerHTML = '<div style="grid-column: 1/-1; text-align: center; padding: 4rem; color: var(--text-muted);">No matching HR leads found.</div>';
    return;
  }

  grid.innerHTML = leads.map(l => {
    const initials = (l.company || 'AI').substring(0, 2).toUpperCase();
    return `
      <div class="hr-card">
        <div class="hr-header">
          <div class="hr-avatar">${escapeHtml(initials)}</div>
          <div style="flex: 1; min-width: 0;">
            <h4 style="font-size: 1.05rem; font-weight: 700; color: var(--text-main); margin-bottom: 0.2rem; white-space: nowrap; overflow: hidden; text-overflow: ellipsis;">${escapeHtml(l.company)}</h4>
            <p style="font-size: 0.82rem; color: var(--brand-mint); font-weight: 600;">${escapeHtml(l.recruiter_name)} &middot; <span style="color: var(--text-muted); font-weight: 400;">${escapeHtml(l.recruiter_title || 'Technical Recruiter')}</span></p>
          </div>
          <span style="background: rgba(16, 185, 129, 0.15); color: var(--brand-mint); font-size: 0.7rem; font-weight: 700; padding: 0.2rem 0.5rem; border-radius: 6px;">VERIFIED</span>
        </div>

        <div style="display: flex; align-items: center; justify-content: space-between; background: var(--bg-surface); border: 1px solid var(--border-subtle); border-radius: 8px; padding: 0.5rem 0.75rem;">
          <span style="font-family: var(--font-mono); font-size: 0.82rem; color: var(--brand-gold); overflow: hidden; text-overflow: ellipsis;">${escapeHtml(l.email)}</span>
          <button class="btn btn-outline" style="padding: 0.25rem 0.6rem; font-size: 0.75rem;" onclick="navigator.clipboard.writeText('${escapeHtml(l.email)}'); showToast('Copied ${escapeHtml(l.email)}', 'success')">Copy</button>
        </div>

        <div class="hr-reason-box">
          <strong style="color: var(--brand-gold); display: block; font-size: 0.75rem; text-transform: uppercase; margin-bottom: 0.25rem;">Reason for Outreach:</strong>
          ${escapeHtml(l.reason || 'Actively hiring for Generative AI & Autonomous Agent roles. Direct fit for candidate\'s LangGraph and MCP skillset.')}
        </div>

        <div style="display: flex; gap: 0.75rem; margin-top: auto;">
          <a href="mailto:${escapeHtml(l.email)}?subject=${encodeURIComponent(l.email_subject || 'Application: AI / FDE Engineer - Anuj Kesharwani')}&body=${encodeURIComponent(l.email_body || '')}" class="btn btn-primary" style="flex: 1; text-align: center; text-decoration: none; font-size: 0.82rem; padding: 0.6rem 0.8rem;">
            Draft Cold Email &rarr;
          </a>
        </div>
      </div>
    `;
  }).join('');
}

// Global initialization extensions
document.addEventListener('DOMContentLoaded', () => {
  initPasscodeGate();
  initQuickChips();
  loadHrLeads();

  // HR nav button
  const hrNavBtn = document.querySelector('[data-view="hroutreach"]');
  if (hrNavBtn) {
    hrNavBtn.addEventListener('click', () => {
      switchView('hroutreach');
      loadHrLeads();
    });
  }

  // HR search input
  const hrSearch = document.getElementById('hr-search-input');
  if (hrSearch) {
    hrSearch.addEventListener('input', (e) => {
      const q = e.target.value.toLowerCase().trim();
      const filtered = allHrLeads.filter(l => 
        (l.company && l.company.toLowerCase().includes(q)) ||
        (l.recruiter_name && l.recruiter_name.toLowerCase().includes(q)) ||
        (l.email && l.email.toLowerCase().includes(q)) ||
        (l.reason && l.reason.toLowerCase().includes(q))
      );
      renderHrLeads(filtered);
    });
  }
});
