/* Aaroh Research Chat & Live Site Scanner Controller (CSP-clean) */
(() => {
  "use strict";

  const chatState = {
    selectedSites: [],
    previousQuery: "",
    sources: [],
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

  async function api(url, opts = {}) {
    if (window.aarohWorkspace && typeof window.aarohWorkspace.api === "function") {
      return window.aarohWorkspace.api(url, opts);
    }
    const headers = { ...(opts.headers || {}) };
    if (opts.json !== undefined) {
      headers["Content-Type"] = "application/json";
      opts.body = JSON.stringify(opts.json);
      delete opts.json;
    }
    const resp = await fetch(url, { ...opts, headers });
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok) throw new Error(data.detail || `Chat error (${resp.status})`);
    return data;
  }

  function renderSelectedSites() {
    const wrap = $("chatSelectedSites");
    if (!wrap) return;
    wrap.innerHTML = chatState.selectedSites.length
      ? chatState.selectedSites
          .map((u) => `<button class="chip active js-remove-site" data-url="${esc(u)}" type="button">${esc(u.replace(/^https?:\/\//, "").slice(0, 28))} &times;</button>`)
          .join("")
      : `<span class="muted-text">Click up to 5 scan-ready sources below to target a crawl.</span>`;
  }

  function renderSources(sources) {
    const wrap = $("chatSourceList");
    if (!wrap) return;
    wrap.innerHTML = sources
      .map((s) => {
        const selected = chatState.selectedSites.includes(s.url);
        return `
          <div class="source-row">
            <div>
              <strong>${esc(s.name)}</strong>
              <div class="muted-text">${esc(s.kind)} · ${esc(s.origin)}${s.location ? " · " + esc(s.location) : ""}</div>
            </div>
            ${
              s.scan
                ? `<button class="btn btn-sm ${selected ? "btn-primary" : "btn-secondary"} js-toggle-site" data-url="${esc(s.url)}" type="button">${selected ? "Selected" : "Select"}</button>`
                : `<span class="pill pill-muted">Manual</span>`
            }
          </div>
        `;
      })
      .join("");
  }

  async function loadSources(q = "") {
    try {
      const data = await api(`/api/research-chat/sources?${new URLSearchParams({ q })}`);
      chatState.sources = data.sources || [];
      $("chatSourceCount").textContent = data.total ?? chatState.sources.length;
      renderSources(chatState.sources);
    } catch (_err) {
      $("chatSourceCount").textContent = "0";
      const wrap = $("chatSourceList");
      if (wrap) wrap.innerHTML = `<p class="muted-text p-10">Connect VM token or open local <code>http://127.0.0.1:8090</code> to browse &amp; scan all live sources.</p>`;
    }
  }

  function appendUserMessage(text) {
    const feed = $("chatMessages");
    const div = document.createElement("div");
    div.className = "chat-msg user";
    div.textContent = text;
    feed.appendChild(div);
    feed.scrollTop = feed.scrollHeight;
  }

  function appendBotResponse(res) {
    const feed = $("chatMessages");
    const box = document.createElement("div");
    box.className = "chat-msg";
    const cards = res.jobs || [];
    const reports = res.reports || [];

    const cardsHtml = cards
      .map((j) => {
        const href = safeUrl(j.apply_url || j.url);
        const skills = (j.matched_skills || []).slice(0, 6);
        const projects = (j.matching_projects || []).slice(0, 3);
        const highlights = (j.jd_highlights || []).slice(0, 2);
        return `
          <article class="card mt-8">
            <div class="card-head">
              <div>
                <strong>${esc(j.title)}</strong>
                <div class="muted-text">${esc(j.company)} · ${esc(j.location || "Undisclosed")} · <em>${esc(j.origin)}</em></div>
              </div>
              <div class="score-stack">
                <span class="pill pill-info">${j.score != null ? `${esc(j.score)}/100` : j.legacy_score ? `${Math.round(j.legacy_score)}% legacy` : esc(j.listing)}</span>
                ${j.similarity != null ? `<span class="sim-pill">JD Sim ${Math.round(Number(j.similarity))}%</span>` : ""}
              </div>
            </div>
            <div class="badges-row">
              <span class="pill pill-muted">${esc(j.listing)}</span>
              <span class="pill pill-muted">${esc(j.apply_status)}</span>
              ${j.experience ? `<span class="pill pill-muted">${esc(j.experience)}</span>` : ""}
              ${j.tracker && j.tracker !== "new" ? `<span class="pill pill-ok">${esc(j.tracker)}</span>` : ""}
            </div>
            ${projects.length ? `<div class="skills-row">${projects.map((p) => `<span class="project-tag">${esc(p)}</span>`).join("")}</div>` : ""}
            ${skills.length ? `<div class="skills-row">${skills.map((s) => `<span class="skill-tag">${esc(s)}</span>`).join("")}</div>` : ""}
            ${highlights.length ? `<ul class="jd-highlights">${highlights.map((h) => `<li>${esc(h)}</li>`).join("")}</ul>` : ""}
            ${j.excerpt ? `<p class="muted-text m-0">${esc(j.excerpt)}</p>` : ""}
            <div class="card-actions">
              ${j.detail ? `<button class="btn btn-secondary btn-sm js-chat-inspect" data-job-id="${esc(j.job_id)}" type="button">Inspect Evidence</button>` : ""}
              ${
                j.saveable
                  ? `<button class="btn btn-primary btn-sm js-chat-save" data-card='${esc(JSON.stringify({ job_id: j.job_id, title: j.title, company: j.company, url: j.apply_url || j.url, location: j.location, work_mode: j.work_mode, description: j.excerpt, origin: j.origin }))}' type="button">Save to Shortlist &amp; Review</button>`
                  : ""
              }
              ${href ? `<a class="btn btn-ghost btn-sm" href="${esc(href)}" target="_blank" rel="noopener noreferrer">${j.apply_url ? "Official Apply" : "Open Source"}</a>` : ""}
            </div>
          </article>
        `;
      })
      .join("");

    const reportsHtml = reports
      .map(
        (r) => `
          <div class="unknowns-box report-note">
            <strong>Crawl report:</strong> ${esc(r.url)} — ${esc(r.postings)} postings, ${r.boards?.length || 0} ATS boards
            ${r.issues?.length ? `<div class="muted-text">Issues: ${esc(r.issues.join(", "))}</div>` : ""}
          </div>
        `
      )
      .join("");

    box.innerHTML = `
      <div><strong>${esc(res.answer || "Done.")}</strong></div>
      ${res.route && res.route !== "local_deterministic" ? `<div class="muted-text">Route: <code>${esc(res.route)}</code></div>` : ""}
      ${cardsHtml}
      ${reportsHtml}
    `;
    feed.appendChild(box);
    feed.scrollTop = feed.scrollHeight;
  }

  async function sendChat(mode = "search", messageOverride = null) {
    const input = $("chatInput");
    const msg = (messageOverride ?? input.value).trim();
    if (!msg) return;
    if (!messageOverride) input.value = "";
    appendUserMessage(mode === "scan" ? `[Scan ${chatState.selectedSites.length} sites] ${msg}` : msg);
    try {
      const payload = {
        message: msg,
        previous_query: chatState.previousQuery,
        mode,
        sites: mode === "scan" ? chatState.selectedSites : [],
        use_ai: Boolean($("chatUseAiToggle")?.checked),
      };
      const res = await api("/api/research-chat", { method: "POST", json: payload });
      chatState.previousQuery = res.query || msg;
      appendBotResponse(res);
    } catch (err) {
      window.aarohWorkspace?.showToast(err.message, true);
    }
  }

  let sourcesLoaded = false;

  async function ensureSourcesLoaded() {
    if (sourcesLoaded) return;
    sourcesLoaded = true;
    await loadSources("");
  }

  document.addEventListener("DOMContentLoaded", () => {
    renderSelectedSites();
    const chatTabBtn = document.querySelector('.tab-btn[data-tab="chat"]');
    chatTabBtn?.addEventListener("click", () => {
      ensureSourcesLoaded().catch(() => {});
    });
    if (typeof window.requestIdleCallback === "function") {
      window.requestIdleCallback(() => ensureSourcesLoaded().catch(() => {}), { timeout: 2000 });
    } else {
      setTimeout(() => ensureSourcesLoaded().catch(() => {}), 1200);
    }

    let searchTimer = null;
    $("chatSourceSearch")?.addEventListener("input", (e) => {
      const val = e.target.value.trim();
      clearTimeout(searchTimer);
      searchTimer = setTimeout(() => {
        loadSources(val).catch((err) => window.aarohWorkspace?.showToast(err.message, true));
      }, 220);
    });

    $("chatForm")?.addEventListener("submit", (e) => {
      e.preventDefault();
      sendChat("search");
    });

    $("chatScanBtn")?.addEventListener("click", () => {
      const msg = $("chatInput").value.trim() || "Find early-career AI / ML roles";
      sendChat("scan", msg);
    });

    $("chatQuickPrompts")?.addEventListener("click", (e) => {
      const btn = e.target.closest(".quick-prompt");
      if (btn) sendChat("search", btn.dataset.prompt);
    });

    document.body.addEventListener("click", async (e) => {
      const toggleBtn = e.target.closest(".js-toggle-site");
      if (toggleBtn) {
        const url = toggleBtn.dataset.url;
        const idx = chatState.selectedSites.indexOf(url);
        if (idx >= 0) {
          chatState.selectedSites.splice(idx, 1);
        } else if (chatState.selectedSites.length < 5) {
          chatState.selectedSites.push(url);
        } else {
          window.aarohWorkspace?.showToast("Select up to 5 sites at a time.", true);
        }
        renderSelectedSites();
        renderSources(chatState.sources);
        return;
      }

      const removeBtn = e.target.closest(".js-remove-site");
      if (removeBtn) {
        chatState.selectedSites = chatState.selectedSites.filter((u) => u !== removeBtn.dataset.url);
        renderSelectedSites();
        renderSources(chatState.sources);
        return;
      }

      const inspectBtn = e.target.closest(".js-chat-inspect");
      if (inspectBtn) {
        try {
          await window.aarohWorkspace?.openEvidenceModal(inspectBtn.dataset.jobId);
        } catch (err) {
          window.aarohWorkspace?.showToast(err.message, true);
        }
        return;
      }

      const saveBtn = e.target.closest(".js-chat-save");
      if (saveBtn) {
        try {
          const card = JSON.parse(saveBtn.dataset.card);
          const res = await api("/api/research-chat/save", {
            method: "POST",
            json: { ...card, tracker_status: "shortlisted" },
          });
          saveBtn.textContent = "Saved!";
          saveBtn.disabled = true;
          await window.aarohWorkspace?.refreshState();
          if (res.job?.job_id) await window.aarohWorkspace?.openEvidenceModal(res.job.job_id);
        } catch (err) {
          window.aarohWorkspace?.showToast(err.message, true);
        }
      }
    });
  });
})();
