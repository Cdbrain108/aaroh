/* Aaroh Unified Job Research MCP Frontend Controller (CSP-clean, zero inline handlers) */
(() => {
  "use strict";

  const state = {
    snapshot: null,
    hostedSnapshot: null,
    loadedPortfolioProjects: [],
    loadedSeedDomains: [],
    ledgerSource: "v2",
    legacyTrack: "all",
    legacyPage: 1,
    walkinCity: "",
    workbookPreview: null,
    activeStream: null,
  };

  const $ = (id) => document.getElementById(id);

  function esc(val) {
    return String(val ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function safeUrl(raw) {
    const s = String(raw || "").trim();
    if (!s) return "";
    try {
      const u = new URL(s, window.location.origin);
      return u.protocol === "https:" || u.protocol === "http:" ? u.href : "";
    } catch {
      return "";
    }
  }

  function showToast(msg, isError = false) {
    const stack = $("toastStack");
    if (!stack) return;
    const node = document.createElement("div");
    node.className = isError ? "toast error" : "toast";
    node.textContent = msg;
    stack.appendChild(node);
    setTimeout(() => node.remove(), 4200);
  }

  function isHostedOrigin() {
    return window.location.hostname.endsWith(".web.app") || window.location.hostname.endsWith(".firebaseapp.com");
  }

  function apiBase() {
    const saved = sessionStorage.getItem("aaroh_server");
    if (saved !== null && saved.trim()) return saved.trim().replace(/\/+$/, "");
    return isHostedOrigin() ? "https://34-59-2-73.sslip.io" : "";
  }

  function authToken() {
    return (sessionStorage.getItem("aaroh_token") || "").trim();
  }

  async function api(url, opts = {}) {
    const headers = { ...(opts.headers || {}) };
    const tok = authToken();
    if (tok) headers.Authorization = `Bearer ${tok}`;
    if (opts.json !== undefined) {
      headers["Content-Type"] = "application/json";
      opts.body = JSON.stringify(opts.json);
      delete opts.json;
    }
    const target = /^https?:\/\//i.test(url) ? url : `${apiBase()}${url}`;
    const resp = await fetch(target, { ...opts, headers });
    const text = await resp.text();
    let data = {};
    try {
      data = text ? JSON.parse(text) : {};
    } catch {
      data = { detail: text };
    }
    if (!resp.ok) {
      throw new Error(data.detail || `Request failed (${resp.status})`);
    }
    return data;
  }

  function pillClass(eligOrStatus) {
    const val = String(eligOrStatus || "").toLowerCase();
    if (["eligible", "verified_open", "verified_official", "verified_active", "applied", "completed", "ok"].includes(val)) {
      return "pill pill-ok";
    }
    if (["shortlisted", "priority_72h", "employer_published", "staged"].includes(val)) {
      return "pill pill-info";
    }
    if (["ineligible", "closed", "blocked_or_invalid", "failed"].includes(val)) {
      return "pill pill-bad";
    }
    return "pill pill-warn";
  }

  const deps = () => ({ api, state, esc, safeUrl, pillClass, $ });

  function renderV2JobCards(items) {
    return window.AarohLegacyViews.renderV2JobCards(items, deps());
  }

  function openEvidenceModal(jobId) {
    return window.AarohLegacyViews.openEvidenceModal(jobId, deps());
  }

  function applySnapshot(snap) {
    state.snapshot = snap;
    const c = snap.counts || {};
    const leg = snap.legacy || {};

    $("modeBadge").textContent = snap.demo ? "Demo Mode (Synthetic)" : "Local Persistent Mode";
    $("modeBadge").className = snap.demo ? "pill pill-warn" : "pill pill-ok";

    if (snap.profile) {
      const projCount = (snap.profile.portfolio_projects || []).length;
      const resumeFlag = snap.profile.resume_text ? "Résumé loaded" : "No résumé text";
      $("profileBadge").textContent = `${(snap.profile.roles || []).length} roles · ${resumeFlag}${projCount ? ` · ${projCount} projects` : ""}`;
      $("profileBadge").className = "pill pill-ok";
    } else {
      $("profileBadge").textContent = "Profile not loaded";
      $("profileBadge").className = "pill pill-warn";
    }

    if (leg.available) {
      $("legacyBadge").textContent = `Legacy SQLite: ${leg.total_jobs || 0} jobs · ${leg.walkin_count || 0} walk-ins`;
      $("legacyBadge").className = "pill pill-info";
      if (!snap.demo && (!snap.profile || (c.total || 0) === 0)) {
        $("legacySyncBanner").classList.remove("hidden");
        $("legacyBannerText").textContent =
          `Found ${leg.total_jobs || 0} legacy jobs, ${leg.walkin_count || 0} walk-in drives, ${leg.organizations_roster_count || 0} org directory rows, and ${leg.target_companies_count || 0} target AI boards + Resume.pdf.`;
      }
    } else {
      $("legacyBadge").textContent = snap.demo ? "Legacy disabled in demo" : "No legacy SQLite found";
      $("legacyBadge").className = "pill pill-muted";
    }

    $("kpiEligible").textContent = c.eligible ?? 0;
    $("kpiReview").textContent = c.review_needed ?? 0;
    $("kpiShortlisted").textContent = c.shortlisted ?? 0;
    $("kpiApplied").textContent = c.applied ?? 0;
    $("kpiWalkins").textContent = leg.walkin_count ?? (snap.walkins || []).length ?? 0;
    $("kpiLegacyTotal").textContent = leg.total_jobs ?? 0;
    if ($("navMatchCount")) $("navMatchCount").textContent = c.active ?? c.total ?? (snap.v2_jobs || []).length ?? 0;
    if ($("navWalkinCount")) $("navWalkinCount").textContent = leg.walkin_count ?? (snap.walkins || []).length ?? 0;

    if (snap.latest_run) {
      $("runStatusText").textContent = `${snap.latest_run.mode}: ${snap.latest_run.status}`;
    }

    const demoLock = Boolean(snap.demo);
    ["runLiveBtn", "runAtsBtn", "loadOriginalProfileBtn", "syncWorkspaceFullBtn", "telegramDigestBtn", "previewLegacyBtn"].forEach((id) => {
      const btn = $(id);
      if (btn) btn.disabled = demoLock;
    });

    hydrateProfileForm(snap.profile);
    if (window.AarohAgenticViews) {
      window.AarohAgenticViews.renderAutomationMeta(snap, { esc, pillClass, $ });
      if (snap.autorun) window.AarohAgenticViews.applyAutoRunSnapshot(snap.autorun, $);
    }
    if (snap.mail_digest && window.AarohResumeMatcher) {
      window.AarohResumeMatcher.hydrateMailDigest(snap.mail_digest, $);
    }
  }

  function hydrateProfileForm(prof) {
    if (!prof) return;
    state.loadedPortfolioProjects = prof.portfolio_projects || [];
    state.loadedSeedDomains = prof.seed_domains || [];
    $("profRoles").value = (prof.roles || []).join(", ");
    $("profSkills").value = (prof.skills || []).join(", ");
    $("profLocations").value = (prof.locations || []).join(", ");
    $("profWorkplace").value = prof.workplace || "any";
    $("profMaxExp").value = prof.max_experience_years ?? 1;
    $("profMinPay").value = prof.minimum_pay ?? "";
    $("profBoards").value = (prof.boards || []).join(", ");
    $("profResumeText").value = prof.resume_text || "";
    $("profCloudOptIn").checked = Boolean(prof.cloud_resume_explanation_opt_in);
    renderPortfolioProjects(state.loadedPortfolioProjects);
  }

  function renderPortfolioProjects(projects) {
    const wrap = $("portfolioProjectsList");
    if (!projects.length) {
      wrap.innerHTML = `<p class="muted-text">No portfolio projects loaded yet. Click <strong>Load Original Profile + Resume.pdf</strong> to import Artha Lens, Argus, and Samvaad AI.</p>`;
      return;
    }
    wrap.innerHTML = projects
      .map((p) => {
        const gh = safeUrl(p.github_url);
        return `
          <div class="project-card">
            <strong>${esc(p.name)}</strong>
            <div class="muted-text">${esc(p.tech_stack)}</div>
            <p class="proj-desc">${esc(p.impact_summary)}</p>
            ${gh ? `<a href="${esc(gh)}" target="_blank" rel="noopener noreferrer" class="btn btn-ghost btn-sm">GitHub</a>` : ""}
          </div>
        `;
      })
      .join("");
  }

  function isDefaultV2Filter() {
    return (
      state.ledgerSource === "v2" &&
      $("eligibilityFilter").value === "all" &&
      $("statusFilter").value === "all" &&
      $("recencyFilter").value === "all" &&
      $("sortFilter").value === "similarity" &&
      !$("jobSearchInput").value.trim()
    );
  }

  function buildV2JobsQuery() {
    const fresherEl = $("fresherOnlyToggle");
    const sortEl = $("sortFilter");
    return new URLSearchParams({
      eligibility: $("eligibilityFilter").value,
      status: $("statusFilter").value,
      recency: $("recencyFilter").value,
      fresher_only: String(fresherEl ? fresherEl.checked : false),
      sort: sortEl ? sortEl.value : "similarity",
      q: $("jobSearchInput").value.trim(),
      limit: "80",
    });
  }

  function renderSnapJobs(snap) {
    $("legacyPagination").classList.add("hidden");
    const fresherOnly = $("fresherOnlyToggle") ? $("fresherOnlyToggle").checked : true;
    const rows = (snap.v2_jobs || []).filter(
      (j) => !fresherOnly || (j.breakdown || {}).fresher_fit !== "experienced_only"
    );
    renderV2JobCards(rows.slice(0, 80));
  }

  async function tryPublicFeedFallback() {
    const pub = await fetch(`${apiBase()}/api/public/feed`);
    if (pub.ok) {
      const snap = await pub.json();
      state.hostedSnapshot = snap;
      applySnapshot({ ...snap, demo: false, env_capabilities: {} });
      $("modeBadge").textContent = "Live Cloud Feed (Upload Résumé Ready)";
      $("modeBadge").className = "pill pill-ok";
      await loadCurrentShortlistView();
      return snap;
    }
    return null;
  }

  async function refreshState() {
    if (window.AarohLegacyViews) window.AarohLegacyViews.renderSkeletonCards($("jobsList"), 3);

    const hostedPublicOnly = isHostedOrigin() && !authToken();
    if (hostedPublicOnly) {
      let renderedFast = false;
      try {
        const resp = await fetch("/data/aaroh_snapshot.json");
        if (resp.ok) {
          const snap = await resp.json();
          state.hostedSnapshot = snap;
          applySnapshot({ ...snap, demo: false, env_capabilities: {} });
          $("modeBadge").textContent = "Instant Snapshot (Syncing live feed...)";
          await loadCurrentShortlistView();
          renderedFast = true;
        }
      } catch (_) {}
      if (renderedFast) {
        tryPublicFeedFallback().catch(() => {});
        return state.hostedSnapshot;
      }
      const pubSnap = await tryPublicFeedFallback().catch(() => null);
      if (pubSnap) return pubSnap;
    }

    try {
      const snap = await api("/api/state");
      state.hostedSnapshot = null;
      applySnapshot(snap);

      const extras = [];
      if (!snap.autorun) {
        extras.push(api("/api/autorun/status").then((ar) => window.AarohAgenticViews?.applyAutoRunSnapshot(ar, $)).catch(() => {}));
      }
      if (!snap.mail_digest) {
        extras.push(api("/api/mail-digest/config").then((md) => window.AarohResumeMatcher?.hydrateMailDigest(md, $)).catch(() => {}));
      }
      if (Array.isArray(snap.v2_jobs) && isDefaultV2Filter()) {
        renderSnapJobs(snap);
      } else {
        extras.push(loadCurrentShortlistView());
      }
      if (extras.length) await Promise.all(extras);
      return snap;
    } catch (err) {
      try {
        const pubSnap = await tryPublicFeedFallback();
        if (pubSnap) return pubSnap;
      } catch (_) {}
      if (isHostedOrigin()) {
        const resp = await fetch("/data/aaroh_snapshot.json");
        if (resp.ok) {
          const snap = await resp.json();
          state.hostedSnapshot = snap;
          applySnapshot({ ...snap, demo: false, env_capabilities: {} });
          $("modeBadge").textContent = "Static Snapshot (Upload .txt/.md or Connect VM)";
          await loadCurrentShortlistView();
          return snap;
        }
      }
      throw err;
    }
  }

  async function loadCurrentShortlistView() {
    if (state.ledgerSource === "legacy") {
      await loadLegacyOpportunities();
    } else {
      await loadV2Jobs();
    }
  }

  async function loadV2Jobs() {
    $("legacyPagination").classList.add("hidden");
    if (state.hostedSnapshot) {
      const q = $("jobSearchInput").value.trim().toLowerCase();
      const statusVal = $("statusFilter").value;
      const eligVal = $("eligibilityFilter").value;
      const fresherOnly = $("fresherOnlyToggle") ? $("fresherOnlyToggle").checked : true;
      const rows = (state.hostedSnapshot.v2_jobs || []).filter((j) => {
        if (statusVal !== "all" && (j.tracker_status || "new") !== statusVal) return false;
        if (eligVal !== "all" && (j.match_eligibility || "review_needed") !== eligVal) return false;
        if (fresherOnly && (j.breakdown || {}).fresher_fit === "experienced_only") return false;
        return !q || `${j.title} ${j.company} ${j.location}`.toLowerCase().includes(q);
      });
      renderV2JobCards(rows.slice(0, 80));
      return;
    }
    if (window.AarohLegacyViews) window.AarohLegacyViews.renderSkeletonCards($("jobsList"), 3);
    const data = await api(`/jobs?${buildV2JobsQuery()}`);
    renderV2JobCards(data.items || []);
  }

  function loadLegacyOpportunities() {
    return window.AarohLegacyViews.loadLegacyOpportunities(deps());
  }

  async function loadWalkins() {
    const tasks = [window.AarohLegacyViews.loadWalkins(deps())];
    if (window.AarohAgenticViews && !state.hostedSnapshot) {
      tasks.push(window.AarohAgenticViews.loadHiringNews(deps()));
    } else if (state.hostedSnapshot?.hiring_news && $("hiringNewsList")) {
      const data = state.hostedSnapshot.hiring_news;
      const items = [...(data.updates || []), ...(data.announcements || [])].slice(0, 24);
      if ($("hiringNewsCount")) $("hiringNewsCount").textContent = `${data.total ?? items.length} signals`;
      $("hiringNewsList").innerHTML = items.length
        ? items.map((u) => `<article class="card"><div class="card-head"><strong>${esc(u.title || u.company || "Hiring Signal")}</strong><span class="pill pill-info">${esc(u.portal || u.source || "Feed")}</span></div><p class="muted-text m-0">${esc(u.excerpt || u.summary || u.quote || "")}</p></article>`).join("")
        : `<div class="card"><p class="muted-text">No hiring signals cached yet.</p></div>`;
    }
    await Promise.all(tasks);
  }

  function loadOrganizations() {
    return window.AarohLegacyViews.loadOrganizations(deps());
  }

  function loadOutreachAndContacts() {
    return window.AarohLegacyViews.loadOutreachAndContacts(deps());
  }

  function loadChromeSessions() {
    return window.AarohLegacyViews.loadChromeSessions(deps());
  }

  async function startRun(mode) {
    const cities = $("runCitiesInput").value.split(",").map((s) => s.trim()).filter(Boolean);
    $("runStatusText").textContent = `Starting ${mode}...`;
    $("crawlerLiveDot")?.classList.add("busy");
    $("liveSseLog").textContent = `[${new Date().toISOString()}] Queueing ${mode} run...\n`;
    const run = await api("/runs", { method: "POST", json: { mode, cities: cities.length ? cities : ["Bengaluru"] } });
    $("runStatusText").textContent = `${mode}: ${run.status}`;
    if (state.activeStream) state.activeStream.close();
    const es = new EventSource(`/runs/${encodeURIComponent(run.run_id)}/events`);
    state.activeStream = es;
    const append = (evName, ev) => {
      $("liveSseLog").textContent += `[${evName}] ${ev.data}\n`;
      $("liveSseLog").scrollTop = $("liveSseLog").scrollHeight;
    };
    es.addEventListener("stage_completed", (e) => append("stage_completed", e));
    es.addEventListener("run_finished", async (e) => {
      append("run_finished", e);
      es.close();
      $("crawlerLiveDot")?.classList.remove("busy");
      await refreshState();
      showToast(`Discovery run ${run.run_id} finished.`);
    });
    es.addEventListener("done", async (e) => {
      append("done", e);
      es.close();
      $("crawlerLiveDot")?.classList.remove("busy");
      await refreshState();
    });
    es.onerror = async () => {
      es.close();
      $("crawlerLiveDot")?.classList.remove("busy");
      await refreshState();
    };
  }

  function activateTab(target) {
    document.querySelectorAll(".tab-btn").forEach((b) => {
      const isMatch = b.dataset.tab === target;
      b.classList.toggle("active", isMatch);
      b.setAttribute("aria-selected", String(isMatch));
      if (isMatch && $("breadcrumbTitle") && b.dataset.title) {
        $("breadcrumbTitle").textContent = b.dataset.title;
      }
    });
    document.querySelectorAll(".tab-panel").forEach((p) => p.classList.toggle("active", p.id === `tab-${target}`));
    if (target === "walkins") return loadWalkins();
    if (target === "organizations") return loadOrganizations();
    if (target === "outreach") return loadOutreachAndContacts();
    if (target === "automation") return loadChromeSessions();
    return Promise.resolve();
  }

  function wireTabs() {
    document.querySelectorAll(".tab-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        document.querySelectorAll(".js-quick-view, .js-scroll-news").forEach((q) => q.classList.remove("active"));
        activateTab(btn.dataset.tab).catch((e) => showToast(e.message, true));
      });
    });

    document.querySelectorAll(".js-quick-view").forEach((btn) => {
      btn.addEventListener("click", () => {
        document.querySelectorAll(".js-quick-view, .js-scroll-news").forEach((q) => q.classList.remove("active"));
        btn.classList.add("active");
        const src = btn.dataset.source || "v2";
        state.ledgerSource = src;
        state.legacyPage = 1;
        document.querySelectorAll("#ledgerSourceToggle .seg-btn").forEach((b) => b.classList.toggle("active", b.dataset.source === src));
        $("legacyTrackBar").classList.toggle("hidden", src !== "legacy");
        if (src === "legacy" && btn.dataset.track) {
          state.legacyTrack = btn.dataset.track;
          document.querySelectorAll("#legacyTrackBar .chip").forEach((c) => c.classList.toggle("active", c.dataset.track === state.legacyTrack));
        } else if (btn.dataset.status) {
          $("statusFilter").value = btn.dataset.status;
          $("eligibilityFilter").value = "all";
        }
        activateTab("shortlist")
          .then(() => loadCurrentShortlistView())
          .catch((e) => showToast(e.message, true));
      });
    });

    document.querySelector(".js-scroll-news")?.addEventListener("click", (e) => {
      document.querySelectorAll(".js-quick-view, .js-scroll-news").forEach((q) => q.classList.remove("active"));
      e.currentTarget.classList.add("active");
      activateTab("walkins")
        .then(() => $("hiringNewsSection")?.scrollIntoView({ behavior: "smooth", block: "start" }))
        .catch((err) => showToast(err.message, true));
    });
  }

  function wireEvents() {
    wireTabs();
    if (window.AarohResumeMatcher) {
      window.AarohResumeMatcher.initThemeAndSidebar($);
      window.AarohResumeMatcher.wireQuickResumeMatcher({
        apiBase,
        authToken,
        showToast,
        renderJobs: renderV2JobCards,
        getPoolJobs: () => (state.hostedSnapshot?.v2_jobs || state.snapshot?.v2_jobs || []),
        $,
      });
      window.AarohResumeMatcher.wireMailDigestControls({ api, apiBase, authToken, esc, safeUrl, showToast, $ });
    }

    $("dismissBannerBtn").addEventListener("click", () => $("legacySyncBanner").classList.add("hidden"));

    const bindClick = (id, fn) => {
      const el = $(id);
      if (el) el.addEventListener("click", () => Promise.resolve().then(fn).catch((err) => showToast(err.message, true)));
    };
    const handleSync = async () => {
      showToast("Syncing Original Profile, Resume.pdf, 11 ATS Boards, and Legacy SQLite...");
      const snap = await api("/profiles/original/sync", { method: "POST", json: { limit: 120 } });
      applySnapshot(snap);
      $("legacySyncBanner").classList.add("hidden");
      await loadCurrentShortlistView();
      showToast(`Synced ${snap.counts?.total || 0} jobs & ${snap.counts?.companies || 0} companies into Aaroh v2!`);
    };
    bindClick("bannerSyncBtn", handleSync);
    bindClick("syncWorkspaceFullBtn", handleSync);
    bindClick("loadOriginalProfileBtn", async () => {
      const orig = await api("/profiles/original");
      hydrateProfileForm(orig);
      showToast(`Loaded Candidate Profile + Resume (${(orig.meta || {}).resume_chars || 0} chars) + ${(orig.boards || []).length} ATS boards. Click Save to apply.`);
    });
    bindClick("loadDemoProfileBtn", async () => {
      const snap = await api("/profiles/demo", { method: "POST" });
      applySnapshot(snap);
      await loadCurrentShortlistView();
      showToast("Loaded synthetic demo profile.");
    });
    bindClick("uploadResumeBtn", async () => {
      const file = $("resumeFileInput").files?.[0];
      if (!file) return showToast("Choose a PDF, DOCX, TXT, or MD résumé file first.", true);
      const fd = new FormData();
      fd.append("file", file);
      const parsed = await api("/profiles/resume", { method: "POST", body: fd });
      $("profResumeText").value = parsed.resume_text || "";
      if (parsed.extracted_skills?.length) $("profSkills").value = parsed.extracted_skills.join(", ");
      if (parsed.suggested_roles?.length) $("profRoles").value = parsed.suggested_roles.join(", ");
      showToast(`Extracted ${parsed.extracted_skills?.length || 0} skills from ${file.name}.`);
    });

    $("profileForm").addEventListener("submit", async (e) => {
      e.preventDefault();
      const splitList = (val) => val.split(",").map((s) => s.trim()).filter(Boolean);
      const existingProjects = state.loadedPortfolioProjects?.length
        ? state.loadedPortfolioProjects
        : (state.snapshot?.profile?.portfolio_projects || []);
      const existingSeedDomains = state.loadedSeedDomains?.length
        ? state.loadedSeedDomains
        : (state.snapshot?.profile?.seed_domains || []);
      const payload = {
        roles: splitList($("profRoles").value).slice(0, 20),
        skills: splitList($("profSkills").value).slice(0, 40),
        locations: splitList($("profLocations").value),
        workplace: $("profWorkplace").value,
        max_experience_years: Number($("profMaxExp").value || 1),
        minimum_pay: $("profMinPay").value ? Number($("profMinPay").value) : null,
        boards: splitList($("profBoards").value).slice(0, 50),
        seed_domains: existingSeedDomains,
        resume_text: $("profResumeText").value,
        portfolio_projects: existingProjects,
        cloud_resume_explanation_opt_in: $("profCloudOptIn").checked,
      };
      try {
        const snap = await api("/profiles", { method: "POST", json: payload });
        applySnapshot(snap);
        await loadCurrentShortlistView();
        showToast("Profile saved and matches recomputed.");
      } catch (err) {
        showToast(err.message, true);
      }
    });

    $("runLiveBtn").addEventListener("click", () => startRun("live").catch((e) => showToast(e.message, true)));
    $("runAtsBtn").addEventListener("click", () => startRun("ats_only").catch((e) => showToast(e.message, true)));
    $("runFixtureBtn").addEventListener("click", () => startRun("fixture").catch((e) => showToast(e.message, true)));

    $("telegramDigestBtn").addEventListener("click", async () => {
      try {
        const res = await api("/api/alerts/telegram-digest", { method: "POST" });
        showToast(`Telegram status: ${res.status || "ok"}${res.message ? " — " + res.message : ""}`);
      } catch (err) {
        showToast(err.message, true);
      }
    });

    $("ledgerSourceToggle").addEventListener("click", (e) => {
      const btn = e.target.closest(".seg-btn");
      if (!btn) return;
      state.ledgerSource = btn.dataset.source;
      state.legacyPage = 1;
      document.querySelectorAll("#ledgerSourceToggle .seg-btn").forEach((b) => b.classList.toggle("active", b === btn));
      $("legacyTrackBar").classList.toggle("hidden", state.ledgerSource !== "legacy");
      loadCurrentShortlistView().catch((err) => showToast(err.message, true));
    });

    $("legacyTrackBar").addEventListener("click", (e) => {
      const chip = e.target.closest(".chip");
      if (!chip) return;
      state.legacyTrack = chip.dataset.track;
      state.legacyPage = 1;
      document.querySelectorAll("#legacyTrackBar .chip").forEach((c) => c.classList.toggle("active", c === chip));
      loadLegacyOpportunities().catch((err) => showToast(err.message, true));
    });

    $("legacyPrevBtn").addEventListener("click", () => {
      if (state.legacyPage > 1) {
        state.legacyPage -= 1;
        loadLegacyOpportunities().catch((err) => showToast(err.message, true));
      }
    });
    $("legacyNextBtn").addEventListener("click", () => {
      state.legacyPage += 1;
      loadLegacyOpportunities().catch((err) => showToast(err.message, true));
    });

    $("refreshJobsBtn").addEventListener("click", () => {
      state.legacyPage = 1;
      loadCurrentShortlistView().catch((e) => showToast(e.message, true));
    });
    for (const filterId of ["sortFilter", "fresherOnlyToggle", "eligibilityFilter", "statusFilter", "recencyFilter"]) {
      const el = $(filterId);
      if (el) {
        el.addEventListener("change", () => {
          state.legacyPage = 1;
          loadCurrentShortlistView().catch((e) => showToast(e.message, true));
        });
      }
    }
    $("jobSearchInput").addEventListener("keydown", (e) => {
      if (e.key === "Enter") {
        e.preventDefault();
        state.legacyPage = 1;
        loadCurrentShortlistView().catch((err) => showToast(err.message, true));
      }
    });

    $("portalImportForm").addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        const snap = await api("/jobs/import", {
          method: "POST",
          json: {
            jobs: [{
              url: $("impUrl").value,
              title: $("impTitle").value,
              company: $("impCompany").value,
              location: $("impLocation").value,
              workplace: $("impWorkplace").value,
            }],
          },
        });
        applySnapshot(snap);
        await loadCurrentShortlistView();
        e.target.reset();
        showToast("Imported portal job as unverified_lead and scored against profile.");
      } catch (err) {
        showToast(err.message, true);
      }
    });

    $("walkinCityChips").addEventListener("click", (e) => {
      const chip = e.target.closest(".chip");
      if (!chip) return;
      state.walkinCity = chip.dataset.city;
      document.querySelectorAll("#walkinCityChips .chip").forEach((c) => c.classList.toggle("active", c === chip));
      loadWalkins().catch((err) => showToast(err.message, true));
    });
    $("walkinVerifiedOnly").addEventListener("change", () => loadWalkins().catch((err) => showToast(err.message, true)));
    $("walkinSearchInput").addEventListener("input", () => loadWalkins().catch((err) => showToast(err.message, true)));
    $("refreshWalkinsBtn").addEventListener("click", async () => {
      try {
        showToast("Scouting Tavily + live walk-in sources...");
        let res;
        try {
          res = await api("/api/walkins/autorun-now", { method: "POST" });
        } catch (err) {
          if (/404|405/.test(String(err.message || ""))) {
            res = await api("/api/legacy/walkins/refresh", { method: "POST" });
          } else {
            throw err;
          }
        }
        if (res.autorun && window.AarohAgenticViews) {
          window.AarohAgenticViews.applyAutoRunSnapshot(res.autorun, $);
        }
        const foundMsg = res.walkins_found != null ? `Walk-in scout complete: ${res.walkins_found} found (${res.upserted || 0} updated).` : (res.message || "Walk-in scout complete.");
        showToast(foundMsg);
        await loadWalkins();
      } catch (err) {
        showToast(err.message, true);
      }
    });

    $("orgFilterBtn").addEventListener("click", () => loadOrganizations().catch((e) => showToast(e.message, true)));

    $("previewXlsxBtn").addEventListener("click", async () => {
      const file = $("xlsxFileInput").files?.[0];
      if (!file) return showToast("Select an .xlsx workbook first.", true);
      const fd = new FormData();
      fd.append("file", file);
      try {
        const prev = await api("/migrations/workbook/preview", { method: "POST", body: fd });
        state.workbookPreview = prev;
        $("migrationOutput").textContent = JSON.stringify(prev.summary, null, 2) + (prev.conflicts?.length ? `\nConflicts: ${JSON.stringify(prev.conflicts, null, 2)}` : "");
        $("commitXlsxBtn").classList.remove("hidden");
      } catch (err) {
        showToast(err.message, true);
      }
    });

    $("commitXlsxBtn").addEventListener("click", async () => {
      if (!state.workbookPreview) return;
      try {
        const res = await api("/migrations/workbook/commit", { method: "POST", json: state.workbookPreview });
        $("migrationOutput").textContent = JSON.stringify(res, null, 2);
        $("commitXlsxBtn").classList.add("hidden");
        await refreshState();
        showToast(`Committed ${res.committed_jobs} jobs cleanly.`);
      } catch (err) {
        showToast(err.message, true);
      }
    });

    $("previewLegacyBtn").addEventListener("click", async () => {
      try {
        const res = await api("/migrations/legacy-sqlite/preview", {
          method: "POST",
          json: { path: $("legacyDbPathInput").value.trim(), limit: 150 },
        });
        $("migrationOutput").textContent = JSON.stringify({ total_source_rows: res.total_source_rows, ...res.summary }, null, 2);
      } catch (err) {
        showToast(err.message, true);
      }
    });

    $("closeModalBtn").addEventListener("click", () => $("evidenceDialog").close());
    if (window.AarohAgenticViews) {
      window.AarohAgenticViews.wireAgenticControls({ ...deps(), apiBase, authToken, showToast, refreshState, loadOutreachAndContacts });
    }

    const runSafely = (fn) => Promise.resolve().then(fn).catch((err) => showToast(err.message, true));
    document.body.addEventListener("click", (e) => {
      const inspectBtn = e.target.closest(".js-inspect");
      if (inspectBtn) return runSafely(() => openEvidenceModal(inspectBtn.dataset.jobId));

      const statusBtn = e.target.closest(".js-status, .js-modal-status");
      if (statusBtn) {
        return runSafely(async () => {
          const snap = await api(`/jobs/${encodeURIComponent(statusBtn.dataset.jobId)}/status`, { method: "PATCH", json: { status: statusBtn.dataset.status } });
          applySnapshot(snap);
          await loadCurrentShortlistView();
          if (statusBtn.classList.contains("js-modal-status")) await openEvidenceModal(statusBtn.dataset.jobId);
          showToast(`Marked as ${statusBtn.dataset.status}.`);
        });
      }

      const promoteBtn = e.target.closest(".js-promote-legacy");
      if (promoteBtn) {
        return runSafely(async () => {
          const payload = JSON.parse(promoteBtn.dataset.job);
          const res = await api("/api/research-chat/save", { method: "POST", json: { ...payload, origin: "Legacy SQLite Archive", tracker_status: "shortlisted" } });
          showToast(`Saved ${payload.title} into Aaroh v2 Shortlist!`);
          await refreshState();
          if (res.job?.job_id) await openEvidenceModal(res.job.job_id);
        });
      }

      const stageBtn = e.target.closest(".js-stage-chrome");
      if (stageBtn) {
        return runSafely(async () => {
          const res = await api(`/api/legacy/stage/${encodeURIComponent(stageBtn.dataset.jobId)}`, { method: "POST" });
          showToast(`Staged in Chrome queue (${res.session?.session_id}). ALLOW_AUTO_SUBMIT=false.`);
        });
      }

      const resumeBtn = e.target.closest(".js-resume-run");
      if (resumeBtn) {
        return runSafely(async () => {
          await api(`/runs/${encodeURIComponent(resumeBtn.dataset.runId)}/resume`, { method: "POST" });
          await refreshState();
          showToast("Resumed run.");
        });
      }
    });
  }

  window.aarohWorkspace = {
    api,
    apiBase,
    refreshState,
    openEvidenceModal,
    showToast,
  };

  document.addEventListener("DOMContentLoaded", () => {
    wireEvents();
    refreshState().catch((err) => showToast(err.message, true));
  });
})();
