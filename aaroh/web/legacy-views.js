/* Aaroh v2 & Legacy Archive Renderers, Walk-Ins, Orgs, HR Outreach, and Chrome Staging (CSP-clean) */
(() => {
  "use strict";

  function formatDateTimeBadge(iso) {
    if (!iso) return "";
    const dt = new Date(iso);
    if (Number.isNaN(dt.getTime())) return String(iso).slice(0, 16);
    return dt.toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
  }

  function renderSkeletonCards(container, count = 4) {
    if (!container) return;
    const item = `
      <article class="job-card skeleton-card" aria-hidden="true">
        <div class="sk-row"><div class="sk-avatar skeleton"></div><div class="sk-col"><div class="sk-line-lg skeleton"></div><div class="sk-line-sm skeleton"></div></div></div>
        <div class="sk-pills"><div class="sk-pill skeleton"></div><div class="sk-pill skeleton"></div><div class="sk-pill skeleton"></div></div>
        <div class="sk-line skeleton"></div>
      </article>
    `;
    container.innerHTML = Array.from({ length: count }, () => item).join("");
  }

  function renderV2JobCards(items, { esc, safeUrl, pillClass, $ }) {
    const list = $("jobsList");
    if (!items.length) {
      list.innerHTML = `
        <div class="card">
          <h3>No matching jobs in Aaroh v2 ledger yet</h3>
          <p class="muted-text">Click <strong>Sync Legacy Aaroh Workspace</strong> above, uncheck <strong>Fresher Only</strong>, or switch to <strong>Legacy Tracks (Archive)</strong>.</p>
        </div>
      `;
      return;
    }
    list.innerHTML = items
      .map((job) => {
        const bd = job.breakdown || {};
        const elig = job.match_eligibility || bd.eligibility || "review_needed";
        const score = job.match_score ?? bd.score ?? 0;
        const sim = bd.similarity_score != null ? Math.max(0, Math.min(100, Math.round(Number(bd.similarity_score)))) : null;
        const fresherFit = bd.fresher_fit || "undisclosed";
        const expNote = bd.jd_experience_evidence || "";
        const highlights = (bd.jd_highlights || []).slice(0, 2);
        const applyHref = safeUrl(job.official_apply_url);
        const skills = (bd.matched_skills || []).slice(0, 6);
        const projects = (bd.matching_projects || []).slice(0, 3);
        const unknowns = (bd.unknowns || []).slice(0, 3);
        const isApplyOk = job.apply_url_verification === "verified_official" && applyHref;
        const fresherLabel = fresherFit === "fresher_match" ? "Fresher Fit" : fresherFit === "experienced_only" ? "2+ YOE" : "YOE Undisclosed";
        const fresherCls = fresherFit === "fresher_match" ? "pill pill-ok" : fresherFit === "experienced_only" ? "pill pill-bad" : "pill pill-muted";
        const mono = window.AarohResumeMatcher ? window.AarohResumeMatcher.companyMonogram(job.company) : String(job.company || "A").slice(0, 2).toUpperCase();
        const postedStr = formatDateTimeBadge(job.posted_at || job.first_seen_at);
        const checkedStr = formatDateTimeBadge(job.last_checked_at);
        const verifiedCls = job.listing_verification === "verified_open" ? "ts-chip ts-verified" : "ts-chip";
        return `
          <article class="job-card" data-job-id="${esc(job.job_id)}">
            <div class="card-head">
              <div class="job-title-row">
                <div class="company-mark" aria-hidden="true">${esc(mono)}</div>
                <div>
                  <h3>${esc(job.title)}</h3>
                  <div class="muted-text">${esc(job.company)} · ${esc(job.location || "Location undisclosed")}</div>
                </div>
              </div>
              <div class="score-stack">
                <div class="score-badge">${esc(score)}/100</div>
                ${sim !== null ? `<span class="sim-pill">JD Sim ${esc(sim)}%</span>` : ""}
              </div>
            </div>
            ${sim !== null ? `
              <div class="sim-bar-wrap">
                <span class="sim-bar-label">JD Similarity</span>
                <progress class="sim-progress" value="${esc(sim)}" max="100" aria-label="JD similarity ${esc(sim)} percent"></progress>
                <span class="sim-pct">${esc(sim)}%</span>
              </div>
            ` : ""}
            <div class="badges-row">
              <span class="${pillClass(elig)}">${esc(elig)}</span>
              <span class="${fresherCls}" title="${esc(expNote)}">${esc(fresherLabel)}</span>
              <span class="${pillClass(job.listing_verification)}">${esc(job.listing_verification)}</span>
              <span class="pill pill-muted">${esc(job.work_mode || "unknown")}</span>
              <span class="pill pill-info">${esc(job.tracker_status || "new")}</span>
              ${bd.recency_bucket && bd.recency_bucket !== "unknown" ? `<span class="${pillClass(bd.recency_bucket)}">${esc(bd.recency_bucket)}</span>` : ""}
            </div>
            ${projects.length ? `<div class="skills-row">${projects.map((p) => `<span class="project-tag">Project: ${esc(p.split("—")[0].trim())}</span>`).join("")}</div>` : ""}
            ${skills.length ? `<div class="skills-row">${skills.map((s) => `<span class="skill-tag">${esc(s)}</span>`).join("")}</div>` : ""}
            ${highlights.length ? `<ul class="jd-highlights">${highlights.map((h) => `<li>${esc(h)}</li>`).join("")}</ul>` : ""}
            ${bd.tailored_pitch ? `<p class="muted-text m-0">${esc(bd.tailored_pitch)}</p>` : ""}
            <div class="card-timestamps">
              ${postedStr ? `<span class="ts-chip" title="Posted / Discovered time">&#128339; Posted: ${esc(postedStr)}</span>` : ""}
              <span class="${verifiedCls}" title="Last continuous live verification check">&#10003; Verified: ${esc(checkedStr || "Scheduled")}</span>
            </div>
            ${unknowns.length ? `<div class="unknowns-box"><strong>Needs check:</strong> ${esc(unknowns.join("; "))}</div>` : ""}
            <div class="card-actions">
              <button class="btn btn-secondary btn-sm js-inspect" data-job-id="${esc(job.job_id)}" type="button">Inspect Evidence</button>
              ${applyHref ? `<button class="btn btn-primary btn-sm js-agentic-apply" data-job='${esc(JSON.stringify({ job_id: job.job_id, title: job.title, company: job.company, url: applyHref }))}' type="button">Agentic Auto-Apply</button>` : ""}
              ${isApplyOk ? `<a class="btn btn-secondary btn-sm" href="${esc(applyHref)}" target="_blank" rel="noopener noreferrer">Official Apply</a>` : applyHref ? `<a class="btn btn-ghost btn-sm" href="${esc(applyHref)}" target="_blank" rel="noopener noreferrer">Open Listing</a>` : ""}
              <button class="btn btn-ghost btn-sm js-status" data-job-id="${esc(job.job_id)}" data-status="shortlisted" type="button">Shortlist</button>
              <button class="btn btn-ghost btn-sm js-status" data-job-id="${esc(job.job_id)}" data-status="applied" type="button">Mark Applied</button>
              <button class="btn btn-ghost btn-sm js-status" data-job-id="${esc(job.job_id)}" data-status="skipped" type="button">Skip</button>
            </div>
          </article>
        `;
      })
      .join("");
  }

  async function openEvidenceModal(jobId, { api, esc, safeUrl, pillClass, $ }) {
    const d = await api(`/jobs/${encodeURIComponent(jobId)}/evidence`);
    const bd = d.breakdown || {};
    $("modalTitle").textContent = `${d.title} — ${d.company}`;
    $("modalSubtitle").textContent = `${d.location || "Undisclosed"} · ${d.work_mode} · Status: ${d.tracker_status} · Checked ${d.last_checked_at || ""}`;
    const applyHref = safeUrl(d.official_apply_url);
    const sim = bd.similarity_score != null ? Math.max(0, Math.min(100, Math.round(Number(bd.similarity_score)))) : null;
    $("modalBody").innerHTML = `
      <div class="badges-row">
        <span class="${pillClass(d.match_eligibility)}">Eligibility: ${esc(d.match_eligibility || "review_needed")}</span>
        <span class="pill pill-ok">Score: ${esc(d.match_score ?? 0)} / 100</span>
        ${sim !== null ? `<span class="sim-pill">JD Similarity: ${sim}%</span>` : ""}
        ${bd.fresher_fit ? `<span class="pill pill-info">${esc(bd.fresher_fit)}${bd.jd_experience_evidence ? ` (${esc(bd.jd_experience_evidence)})` : ""}</span>` : ""}
        <span class="pill pill-info">Coverage: ${Math.round((d.known_evidence_coverage || 0) * 100)}%</span>
        <span class="${pillClass(d.listing_verification)}">Listing: ${esc(d.listing_verification)}</span>
        <span class="${pillClass(d.apply_url_verification)}">Apply URL: ${esc(d.apply_url_verification)}</span>
      </div>
      ${sim !== null ? `<div class="sim-bar-wrap"><span class="sim-bar-label">JD Match</span><progress class="sim-progress" value="${sim}" max="100"></progress><span class="sim-pct">${sim}%</span></div>` : ""}
      <div class="card">
        <h3>100-Point Deterministic Breakdown</h3>
        <div class="muted-text">Skills: ${bd.required_skill_points ?? 0}/40 · Role: ${bd.role_points ?? 0}/20 · Experience: ${bd.experience_points ?? 0}/20 · Location/Work: ${bd.location_work_points ?? 0}/15 · Preferred: ${bd.preferred_skill_points ?? 0}/5</div>
        ${(bd.matching_projects || []).length ? `<div class="mt-16"><strong>Matching Portfolio Projects:</strong> ${(bd.matching_projects || []).map((p) => `<span class="project-tag">${esc(p)}</span>`).join(" ")}</div>` : ""}
        ${bd.tailored_pitch ? `<p class="muted-text mt-6">${esc(bd.tailored_pitch)}</p>` : ""}
        ${(bd.jd_highlights || []).length ? `<div class="mt-16"><strong>Deep-Dive JD Requirements:</strong><ul class="jd-highlights">${bd.jd_highlights.map((h) => `<li>${esc(h)}</li>`).join("")}</ul></div>` : ""}
        ${(bd.eligibility_reasons || []).length ? `<div class="mt-16"><strong>Reasons:</strong><ul>${bd.eligibility_reasons.map((r) => `<li>${esc(r)}</li>`).join("")}</ul></div>` : ""}
        ${(bd.unknowns || []).length ? `<div class="unknowns-box"><strong>Unresolved Facts:</strong> ${esc(bd.unknowns.join(" | "))}</div>` : ""}
      </div>
      <div class="card">
        <h3>Résumé Citation Snippets</h3>
        ${(bd.resume_evidence || []).length ? `<ul>${bd.resume_evidence.map((s) => `<li>${esc(s)}</li>`).join("")}</ul>` : `<p class="muted-text">No résumé line snippets matched yet.</p>`}
      </div>
      <div class="card">
        <h3>Posting Evidence &amp; Observations (${(d.observations || []).length})</h3>
        ${(d.observations || []).map((o) => {
          const obsUrl = safeUrl(o.source_url);
          return `
          <div class="obs-row">
            <strong>${esc(o.source_type)}</strong> · Checked ${esc(o.checked_at)} ${obsUrl ? `· <a href="${esc(obsUrl)}" target="_blank" rel="noopener noreferrer">Source</a>` : ""}
            <ul>${(o.quotes || []).slice(0, 4).map((q) => `<li><code>${esc(q.field)}</code>: ${esc(q.statement)}</li>`).join("")}</ul>
          </div>`;
        }).join("") || `<p class="muted-text">${esc((d.description || "").slice(0, 600))}</p>`}
      </div>
      <div class="card-actions">
        ${applyHref ? `<a class="btn btn-primary btn-sm" href="${esc(applyHref)}" target="_blank" rel="noopener noreferrer">Open Official URL</a>` : ""}
        <button class="btn btn-secondary btn-sm js-modal-status" data-job-id="${esc(d.job_id)}" data-status="shortlisted" type="button">Shortlist</button>
        <button class="btn btn-secondary btn-sm js-modal-status" data-job-id="${esc(d.job_id)}" data-status="applied" type="button">Mark Applied</button>
        <button class="btn btn-ghost btn-sm js-modal-status" data-job-id="${esc(d.job_id)}" data-status="skipped" type="button">Skip</button>
      </div>
    `;
    $("evidenceDialog").showModal();
  }

  window.AarohLegacyViews = {
    renderSkeletonCards,
    renderV2JobCards,
    openEvidenceModal,

    async loadLegacyOpportunities({ api, state, esc, safeUrl, pillClass, $ }) {
      const list = $("jobsList");
      renderSkeletonCards(list, 4);
      const fresherEl = $("fresherOnlyToggle");
      const sortEl = $("sortFilter");
      const qVal = $("jobSearchInput").value.trim();
      let data;
      if (state.hostedSnapshot && Array.isArray(state.hostedSnapshot.legacy_jobs) && !sessionStorage.getItem("aaroh_token")) {
        const qLow = qVal.toLowerCase();
        const filtered = state.hostedSnapshot.legacy_jobs.filter((j) => {
          if (fresherEl?.checked && j.fresher_fit === "experienced_only") return false;
          return !qLow || `${j.title} ${j.company} ${j.location}`.toLowerCase().includes(qLow);
        });
        data = { available: true, items: filtered.slice(0, 24), page: 1, pages: 1, total: filtered.length };
      } else {
        const params = new URLSearchParams({
          track: state.legacyTrack,
          q: qVal,
          page: String(state.legacyPage),
          page_size: "24",
          fresher_only: String(fresherEl ? fresherEl.checked : true),
          sort: sortEl ? sortEl.value : "similarity",
        });
        data = await api(`/api/legacy/opportunities?${params}`);
      }
      const items = data.items || [];
      if (!data.available) {
        list.innerHTML = `<div class="card"><h3>Legacy SQLite not available</h3><p class="muted-text">Demo mode isolates legacy storage or <code>db/jobs_ledger.sqlite</code> is missing.</p></div>`;
        $("legacyPagination").classList.add("hidden");
        return;
      }
      if (!items.length) {
        list.innerHTML = `<div class="card"><h3>No legacy jobs match this track/filter</h3></div>`;
      } else {
        list.innerHTML = items
          .map((j) => {
            const href = safeUrl(j.job_url);
            const projects = (j.matching_projects || []).slice(0, 3);
            const highlights = (j.jd_highlights || []).slice(0, 2);
            const sim = j.similarity_score != null ? Math.max(0, Math.min(100, Math.round(Number(j.similarity_score)))) : null;
            const fresherLabel = j.fresher_fit === "fresher_match" ? "Fresher Fit" : j.fresher_fit === "experienced_only" ? "2+ YOE" : "YOE Undisclosed";
            const postedStr = formatDateTimeBadge(j.posted_at || j.first_seen_at || j.created_at);
            const checkedStr = formatDateTimeBadge(j.availability_checked_at || j.last_checked_at);
            const verifiedCls = String(j.availability_status || "").toUpperCase() === "VERIFIED_OPEN" ? "ts-chip ts-verified" : "ts-chip";
            return `
              <article class="job-card">
                <div class="card-head">
                  <div>
                    <h3>${esc(j.title)}</h3>
                    <div class="muted-text">${esc(j.company)} · ${esc(j.location || "India / Remote")} · ${esc(j.portal)}</div>
                  </div>
                  <div class="score-stack">
                    <div class="score-badge">${Math.round(j.selection_score || 0)}%</div>
                    ${sim !== null ? `<span class="sim-pill">JD Sim ${esc(sim)}%</span>` : ""}
                  </div>
                </div>
                ${sim !== null ? `
                  <div class="sim-bar-wrap">
                    <span class="sim-bar-label">JD Match</span>
                    <progress class="sim-progress" value="${esc(sim)}" max="100" aria-label="JD similarity ${esc(sim)} percent"></progress>
                    <span class="sim-pct">${esc(sim)}%</span>
                  </div>
                ` : ""}
                <div class="badges-row">
                  <span class="${pillClass(j.eligibility_status)}">${esc(j.eligibility_status || "NEEDS_REVIEW")}</span>
                  <span class="${j.fresher_fit === "fresher_match" ? "pill pill-ok" : "pill pill-muted"}" title="${esc(j.jd_experience_evidence || "")}">${esc(fresherLabel)}</span>
                  <span class="${pillClass(j.availability_status)}">${esc(j.availability_status || "UNKNOWN")}</span>
                  ${j.remote_type && j.remote_type !== "unknown" ? `<span class="pill pill-info">${esc(j.remote_type)}</span>` : ""}
                  ${j.opportunity_type ? `<span class="pill pill-muted">${esc(j.opportunity_type)}</span>` : ""}
                </div>
                ${projects.length ? `<div class="skills-row">${projects.map((p) => `<span class="project-tag">${esc(p)}</span>`).join("")}</div>` : ""}
                ${highlights.length ? `<ul class="jd-highlights">${highlights.map((h) => `<li>${esc(h)}</li>`).join("")}</ul>` : ""}
                <p class="muted-text m-0">${esc(j.tailored_pitch || j.description_excerpt || "")}</p>
                <div class="card-timestamps">
                  ${postedStr ? `<span class="ts-chip" title="Posted / Discovered time">&#128339; Posted: ${esc(postedStr)}</span>` : ""}
                  <span class="${verifiedCls}" title="Last continuous live verification check">&#10003; Verified: ${esc(checkedStr || "Pending")}</span>
                </div>
                <div class="card-actions">
                  ${href ? `<a class="btn btn-secondary btn-sm" href="${esc(href)}" target="_blank" rel="noopener noreferrer">Open Original</a>` : ""}
                  ${href ? `<button class="btn btn-primary btn-sm js-promote-legacy" data-job='${esc(JSON.stringify({ job_id: j.job_id, title: j.title, company: j.company, url: href, location: j.location, work_mode: j.remote_type || "unknown", description: j.description_excerpt || j.tailored_pitch || "" }))}' type="button">Save to v2 Shortlist</button>` : ""}
                  ${href ? `<button class="btn btn-secondary btn-sm js-agentic-apply" data-job='${esc(JSON.stringify({ job_id: j.job_id, title: j.title, company: j.company, url: href }))}' type="button">Agentic Auto-Apply</button>` : ""}
                  <button class="btn btn-ghost btn-sm js-stage-chrome" data-job-id="${esc(j.job_id)}" type="button">Stage in Chrome</button>
                </div>
              </article>
            `;
          })
          .join("");
      }
      $("legacyPagination").classList.remove("hidden");
      $("legacyPageInfo").textContent = `Page ${data.page} of ${data.pages} (${data.total} matches)`;
      $("legacyPrevBtn").disabled = data.page <= 1;
      $("legacyNextBtn").disabled = data.page >= data.pages;
    },

    async loadWalkins({ api, state, esc, safeUrl, pillClass, $ }) {
      const list = $("walkinsList");
      renderSkeletonCards(list, 3);
      const qVal = $("walkinSearchInput").value.trim();
      const verifiedOnly = $("walkinVerifiedOnly").checked;
      let data;
      if (state.hostedSnapshot && Array.isArray(state.hostedSnapshot.walkins)) {
        const qLow = qVal.toLowerCase();
        const filtered = state.hostedSnapshot.walkins.filter((w) => {
          if (state.walkinCity && !String(w.city || "").toLowerCase().includes(state.walkinCity.toLowerCase())) return false;
          if (verifiedOnly && String(w.verified_status || "").toLowerCase() !== "verified_active") return false;
          return !qLow || `${w.company} ${w.role_title} ${w.venue_address} ${w.city}`.toLowerCase().includes(qLow);
        });
        data = { items: filtered, total: state.hostedSnapshot.walkins.length };
      } else {
        const params = new URLSearchParams({
          city: state.walkinCity,
          q: qVal,
          verified_only: String(verifiedOnly),
        });
        data = await api(`/api/legacy/walkins?${params}`);
      }
      const items = data.items || [];
      if ($("walkinCountPill")) $("walkinCountPill").textContent = `${items.length} active drives`;
      if ($("navWalkinCount")) $("navWalkinCount").textContent = String(data.total ?? items.length);
      if (data.last_run_at && $("walkinLastRunText")) {
        $("walkinLastRunText").textContent = `Last Tavily check: ${new Date(data.last_run_at).toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" })}`;
      }
      if (!items.length) {
        list.innerHTML = `<div class="card"><h3>No active matching walk-in drives</h3><p class="muted-text">Click <strong>Scout Walk-Ins Now</strong> or widen your city filter. Synthetic retired walk-ins are excluded.</p></div>`;
        return;
      }
      list.innerHTML = items
        .map((w) => {
          const srcUrl = safeUrl(w.registration_url || w.source_url);
          const mapsUrl = safeUrl(w.maps_url);
          return `
            <article class="card">
              <div class="card-head">
                <div>
                  <h3>${esc(w.role_title)}</h3>
                  <div class="muted-text">${esc(w.company)} · ${esc(w.city || "India")}</div>
                </div>
                <span class="${pillClass(w.verified_status)}">${esc(w.verified_status)}</span>
              </div>
              <div class="muted-text"><strong>Date:</strong> ${esc(w.drive_dates)} · <strong>Time:</strong> ${esc(w.reporting_time)}</div>
              <div class="muted-text"><strong>Venue:</strong> ${esc(w.venue_address || "Not stated")}</div>
              ${(w.documents_required || []).length ? `<div class="skills-row">${w.documents_required.map((doc) => `<span class="skill-tag">${esc(doc)}</span>`).join("")}</div>` : ""}
              <p class="muted-text m-0">${esc(w.notes || "")}</p>
              <div class="card-actions">
                ${srcUrl ? `<a class="btn btn-primary btn-sm" href="${esc(srcUrl)}" target="_blank" rel="noopener noreferrer">Source / Registration</a>` : ""}
                ${mapsUrl ? `<a class="btn btn-secondary btn-sm" href="${esc(mapsUrl)}" target="_blank" rel="noopener noreferrer">Open Map</a>` : ""}
              </div>
            </article>
          `;
        })
        .join("");
    },

    async loadOrganizations({ api, state, esc, safeUrl, $ }) {
      const q = $("orgSearchInput").value.trim();
      const city = $("orgCityInput").value.trim();
      if (state?.hostedSnapshot && !sessionStorage.getItem("aaroh_token")) {
        const cos = (state.hostedSnapshot.companies || []).slice(0, 50);
        $("targetCompaniesList").innerHTML = cos.map((c) => `<div class="card"><strong>${esc(c.name)}</strong><div><code>${esc(c.domain || "")}</code></div></div>`).join("") || `<p class="muted-text">Connect VM token for full 1,099+ org directory.</p>`;
        $("v2SourcesTableWrap").innerHTML = `<p class="muted-text p-10">Connect VM token or open local workspace for live ETag poll metrics.</p>`;
        $("orgRosterWrap").innerHTML = `<p class="muted-text p-10">Connect VM token or open <code>http://127.0.0.1:8090</code> to search all 1,099+ organizations.</p>`;
        return;
      }
      const [roster, v2Sources] = await Promise.all([
        api(`/api/legacy/organizations?${new URLSearchParams({ q, city, limit: "60" })}`),
        api("/sources"),
      ]);

      const targets = roster.target_companies || [];
      $("targetCompaniesList").innerHTML = targets.length
        ? targets
            .map((t) => {
              const href = safeUrl(t.careers_url);
              return `
                <div class="card">
                  <strong>${esc(t.name)}</strong>
                  <div><code>${esc(t.board_key)}</code></div>
                  ${href ? `<a href="${esc(href)}" target="_blank" rel="noopener noreferrer" class="btn btn-ghost btn-sm">Careers</a>` : ""}
                </div>
              `;
            })
            .join("")
        : `<p class="muted-text">Target boards hidden in demo mode.</p>`;

      const sources = v2Sources.sources || [];
      $("v2SourcesTableWrap").innerHTML = sources.length
        ? `<table><thead><tr><th>Source</th><th>Provider</th><th>Count</th><th>ETag / Outcome</th><th>Last Checked</th></tr></thead><tbody>
            ${sources.map((s) => `<tr><td><code>${esc(s.source_id)}</code></td><td>${esc(s.provider)}</td><td>${esc(s.last_item_count)}</td><td>${esc(s.snapshot_completeness)} ${s.etag ? "· ETag" : ""}</td><td>${esc(s.last_checked_at || "")}</td></tr>`).join("")}
          </tbody></table>`
        : `<p class="muted-text p-10">Run discovery to record ATS source ETags and snapshots.</p>`;

      const orgs = roster.items || [];
      $("orgRosterWrap").innerHTML = orgs.length
        ? `<table><thead><tr><th>Organization</th><th>City</th><th>Portal &amp; Role</th><th>Directory Email (Unverified)</th><th>Link</th></tr></thead><tbody>
            ${orgs.map((o) => {
              const href = safeUrl(o.application_link);
              return `<tr>
                <td><strong>${esc(o.company_name)}</strong><br/><span class="muted-text">${esc(o.corporate_domain)}</span></td>
                <td>${esc(o.primary_city)}</td>
                <td>${esc(o.hiring_portal)}: ${esc(o.verified_active_role)}</td>
                <td><code>${esc(o.directory_email)}</code><br/><span class="pill pill-muted">${esc(o.email_provenance)}</span></td>
                <td>${href ? `<a href="${esc(href)}" target="_blank" rel="noopener noreferrer" class="btn btn-ghost btn-sm">Open</a>` : "-"}</td>
              </tr>`;
            }).join("")}
          </tbody></table>`
        : `<p class="muted-text p-10">No organizations matched your query.</p>`;
    },

    async loadOutreachAndContacts({ api, state, esc, safeUrl, pillClass, $ }) {
      if (state?.hostedSnapshot && !sessionStorage.getItem("aaroh_token")) {
        $("v2ContactsList").innerHTML = `<div class="card"><p class="muted-text">Employer contacts &amp; private HR drafts require your local workspace or VM Bearer token (click <strong>Connect VM</strong>).</p></div>`;
        $("legacyOutreachList").innerHTML = ``;
        return;
      }
      const [ctData, hrData] = await Promise.all([api("/contacts"), api("/api/legacy/hr-outreach")]);
      const contacts = ctData.contacts || [];
      $("v2ContactsList").innerHTML = contacts.length
        ? contacts
            .map((c) => {
              const href = safeUrl(c.source_url);
              return `
                <article class="card">
                  <div class="card-head">
                    <strong>${esc(c.channel_value)}</strong>
                    <span class="${pillClass(c.provenance)}">${esc(c.provenance)}</span>
                  </div>
                  <div class="muted-text">${esc(c.channel_type)} · Checked ${esc(c.checked_at)}</div>
                  ${href ? `<a href="${esc(href)}" target="_blank" rel="noopener noreferrer" class="btn btn-ghost btn-sm">Source Citation</a>` : ""}
                </article>
              `;
            })
            .join("")
        : `<div class="card"><p class="muted-text">No employer-published contacts cached yet.</p></div>`;

      $("dryRunBadge").textContent = hrData.dry_run ? "DRY_RUN=true (Safe Drafts Only)" : "SMTP Live Enabled";
      const drafts = hrData.items || [];
      $("legacyOutreachList").innerHTML = drafts.length
        ? drafts
            .map((d) => `
              <article class="card">
                <div class="card-head">
                  <div>
                    <strong>${esc(d.company)}</strong> — ${esc(d.recruiter_name)}
                    <div class="muted-text">${esc(d.email)} · ${esc(d.verification_status)}</div>
                  </div>
                  <span class="${pillClass(d.status)}">${esc(d.status)}</span>
                </div>
                <div><strong>${esc(d.email_subject)}</strong></div>
                <p class="muted-text body-pre">${esc((d.email_body || "").slice(0, 320))}${(d.email_body || "").length > 320 ? "..." : ""}</p>
                <div class="card-actions">
                  <button class="btn btn-secondary btn-sm js-hr-send" data-id="${esc(d.id)}" type="button">Send / Dry-Run Email</button>
                </div>
              </article>
            `)
            .join("")
        : `<div class="card"><p class="muted-text">No legacy HR outreach drafts found.</p></div>`;
    },

    async loadChromeSessions({ api, state, esc, pillClass, $ }) {
      if (state?.hostedSnapshot && !sessionStorage.getItem("aaroh_token")) {
        $("chromeSessionsWrap").innerHTML = `<p class="muted-text p-10">Cloud mode prepares Q&amp;A via headless crawler above. Open local <code>http://127.0.0.1:8090</code> to launch &amp; auto-fill your Chrome browser.</p>`;
        return;
      }
      const data = await api("/api/legacy/sessions");
      $("autoSubmitBadge").textContent = data.allow_auto_submit ? "WARNING: Auto Submit On" : "ALLOW_AUTO_SUBMIT = false";
      const items = data.items || [];
      $("chromeSessionsWrap").innerHTML = items.length
        ? `<table><thead><tr><th>Session</th><th>Company &amp; Role</th><th>Status</th><th>Updated</th></tr></thead><tbody>
            ${items.map((s) => `<tr>
              <td><code>${esc(s.session_id)}</code></td>
              <td><strong>${esc(s.company || "-")}</strong><br/><span class="muted-text">${esc(s.title || s.job_id)}</span></td>
              <td><span class="${pillClass(s.status)}">${esc(s.status)}</span></td>
              <td>${esc(s.updated_at || s.created_at || "")}</td>
            </tr>`).join("")}
          </tbody></table>`
        : `<p class="muted-text p-10">No Chrome staging sessions queued yet. Stage eligible legacy roles from the Shortlist &amp; Tracks tab.</p>`;
    },
  };
})();
