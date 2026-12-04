/* Aaroh Agentic Playwright Crawler, Auto-Run Scheduler, HR Drafting & Cloud Connect Views (CSP-clean) */
(() => {
  "use strict";

  function isSkillsQuestion(item) {
    const q = `${item.section || ""} ${item.question || ""}`.toLowerCase();
    return /(skill|tech\s*stack|tools|frameworks|languages|keywords|competenc)/i.test(q);
  }

  function formatAnswerCell(item, esc) {
    const ans = String(item.answer || "");
    if (!isSkillsQuestion(item)) {
      return `<span>${esc(ans)}</span>`;
    }
    const chips = ans.split(",").map((s) => s.trim()).filter(Boolean).slice(0, 14);
    return `
      <div class="skills-answer-highlight">
        <span class="pill pill-ok">Comma-Separated Skills Filled</span>
        <code class="skills-csv-code">${esc(ans)}</code>
        ${chips.length ? `<div class="skills-row">${chips.map((c) => `<span class="skill-tag">${esc(c)}</span>`).join("")}</div>` : ""}
      </div>
    `;
  }

  function renderAgenticResult(container, res, apiBase, esc, safeUrl) {
    if (!container) return;
    container.classList.remove("hidden");
    const qa = res.answered_questions || [];
    const shotPath = res.screenshot_url ? `${apiBase}${res.screenshot_url}` : "";
    const pageHref = safeUrl(res.url);
    const sections = [...new Set(qa.map((item) => item.section || "General"))];
    const skillsItems = qa.filter(isSkillsQuestion);

    container.innerHTML = `
      <div class="card-head">
        <div>
          <strong>Agentic Crawler Result: ${esc(res.status || "done")}</strong>
          <div class="muted-text">${esc(res.message || "")}${res.status === "crawled_qa_ready" ? " · Note: Cloud server cannot open Chrome on your PC; run on local http://127.0.0.1:8090 for live Chrome auto-fill." : ""} · Steps: ${esc(res.steps_completed ?? 0)} · Filled: ${esc(res.filled_count ?? qa.length)}</div>
        </div>
        ${pageHref ? `<a class="btn btn-ghost btn-sm" href="${esc(pageHref)}" target="_blank" rel="noopener noreferrer">Open Tab URL</a>` : ""}
      </div>
      <div class="agentic-summary-strip">
        <span class="pill pill-info">Sections Filled: ${esc(sections.length)} (${esc(sections.slice(0, 5).join(", ") || "None")})</span>
        <span class="pill ${skillsItems.length ? "pill-ok" : "pill-muted"}">Skills Fields: ${esc(skillsItems.length)}</span>
        <span class="pill ${res.allow_auto_submit ? "pill-bad" : "pill-ok"}">ALLOW_AUTO_SUBMIT = ${res.allow_auto_submit ? "true" : "false"}</span>
      </div>
      ${qa.length ? `
        <div class="table-wrap mt-10">
          <table>
            <thead><tr><th>Section</th><th>Asked Question / Field</th><th>Filled Answer</th><th>Source</th></tr></thead>
            <tbody>
              ${qa.map((item) => `<tr>
                <td><span class="section-pill">${esc(item.section || "General")}</span></td>
                <td>${esc(item.question || "-")}</td>
                <td>${formatAnswerCell(item, esc)}</td>
                <td><span class="pill ${item.source === "profile" ? "pill-ok" : item.source === "project_fallback" ? "pill-warn" : "pill-info"}">${esc(item.source || "profile")}</span></td>
              </tr>`).join("")}
            </tbody>
          </table>
        </div>
      ` : `<p class="muted-text mt-10">No empty fillable questions needed changes on this step.</p>`}
      ${shotPath ? `<div class="mt-10"><img class="agentic-shot" src="${esc(shotPath)}" alt="Agentic Playwright staging screenshot" /></div>` : ""}
    `;
  }

  window.AarohAgenticViews = {
    applyAutoRunSnapshot(ar, $) {
      if (!ar) return;
      const toggle = $("autoRunToggle");
      const interval = $("autoRunInterval");
      const pill = $("autoRunStatusText");
      const dot = $("crawlerLiveDot");
      if (toggle) toggle.checked = Boolean(ar.enabled);
      if (interval && ar.interval_minutes) interval.value = String(ar.interval_minutes);
      if (dot) dot.classList.toggle("busy", Boolean(ar.busy || ar.enabled));
      if (pill) {
        const sum = ar.last_summary || {};
        const nextStr = ar.next_run_at ? ` · Next: ${new Date(ar.next_run_at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}` : "";
        const hi = sum.high_similarity_count != null ? ` · ${sum.high_similarity_count} high-sim fresher` : "";
        pill.textContent = ar.busy
          ? "Auto-Run: Discovering & matching..."
          : `Auto-Run: ${ar.enabled ? "ON" : "OFF"} (${ar.last_status || "idle"}${hi}${nextStr})`;
      }
      const wInterval = ar.walkin_interval_minutes || 360;
      if ($("walkinScheduleText")) {
        $("walkinScheduleText").textContent = `6-Hour Tavily Walk-In Scout (Every ${wInterval}m)`;
      }
      if ($("walkinLastRunText")) {
        const wSum = ar.walkin_last_summary || {};
        const wStatus = ar.walkin_last_status ? ` · ${ar.walkin_last_status}` : "";
        const wFound = wSum.walkins_found != null ? ` (${wSum.walkins_found} found)` : "";
        $("walkinLastRunText").textContent = ar.walkin_last_run_at
          ? `Last Tavily check: ${new Date(ar.walkin_last_run_at).toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" })}${wStatus}${wFound}`
          : `Last Tavily check: ${ar.walkin_last_status || "Pending"}`;
      }
      if ($("walkinNextRunText")) {
        $("walkinNextRunText").textContent = ar.walkin_next_run_at
          ? `Next: ${new Date(ar.walkin_next_run_at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}`
          : "Next: Every 6h";
      }
    },

    renderAutomationMeta(snap, { esc, pillClass, $ }) {
      const caps = snap.env_capabilities || {};
      const capRows = [
        ["Groq Router (ROUTER_KEY_1)", caps.groq_key_configured],
        ["OpenAI", caps.openai_key_configured],
        ["Inception", caps.inception_key_configured],
        ["Tavily Search", caps.tavily_key_configured],
        ["Firecrawl", caps.firecrawl_key_configured],
        ["Hunter Contacts", caps.hunter_key_configured],
        ["Telegram Bot", caps.telegram_configured],
        ["Gmail SMTP", caps.gmail_smtp_configured],
        ["DRY_RUN Gate", caps.dry_run],
        ["AUTO_SUBMIT Off", !caps.allow_auto_submit],
      ];
      $("envCapsGrid").innerHTML = capRows
        .map(([name, ok]) => `<div class="cap-item"><span>${esc(name)}</span><span class="${ok ? "pill pill-ok" : "pill pill-muted"}">${ok ? "Ready" : "Off"}</span></div>`)
        .join("");

      const quotas = snap.quotas || [];
      $("quotaTableWrap").innerHTML = quotas.length
        ? `<table><thead><tr><th>Quota Group</th><th>Period</th><th>Calls</th><th>Spend USD</th><th>Status</th></tr></thead><tbody>
            ${quotas.map((q) => `<tr><td><code>${esc(q.quota_key)}</code></td><td>${esc(q.period_key)}</td><td>${esc(q.calls_used)}</td><td>$${Number(q.spend_usd || 0).toFixed(4)}</td><td>${esc(q.disabled_reason || (q.cooldown_until ? "Cooldown" : "Healthy"))}</td></tr>`).join("")}
          </tbody></table>`
        : `<p class="muted-text p-10">No external quota usage recorded yet.</p>`;

      const runs = snap.runs || [];
      $("runsHistoryWrap").innerHTML = runs.length
        ? `<table><thead><tr><th>Run ID</th><th>Mode</th><th>Status</th><th>Providers</th><th>Action</th></tr></thead><tbody>
            ${runs.map((r) => `<tr>
              <td><code>${esc(r.run_id)}</code></td>
              <td>${esc(r.mode)}</td>
              <td><span class="${pillClass(r.status)}">${esc(r.status)}</span></td>
              <td>${esc(((r.summary || {}).providers_used || []).join(", ") || "-")}</td>
              <td>${r.status === "paused" || r.status === "partial" || r.status === "failed" ? `<button class="btn btn-secondary btn-sm js-resume-run" data-run-id="${esc(r.run_id)}" type="button">Resume</button>` : "-"}</td>
            </tr>`).join("")}
          </tbody></table>`
        : `<p class="muted-text p-10">No LangGraph runs recorded yet.</p>`;
    },

    async loadHiringNews({ api, esc, safeUrl, $ }) {
      const wrap = $("hiringNewsList");
      if (!wrap) return;
      const data = await api("/api/legacy/news");
      const items = [...(data.updates || []), ...(data.announcements || [])].slice(0, 24);
      if ($("hiringNewsCount")) $("hiringNewsCount").textContent = `${data.total ?? items.length} signals`;
      wrap.innerHTML = items.length
        ? items.map((u) => {
            const href = safeUrl(u.job_url || u.source_url || u.url);
            return `
              <article class="card">
                <div class="card-head">
                  <strong>${esc(u.title || u.company || "Hiring Signal")}</strong>
                  <span class="pill pill-info">${esc(u.portal || u.source || "Feed")}</span>
                </div>
                <div class="muted-text">${esc(u.company || "")} ${u.location ? `· ${esc(u.location)}` : ""}</div>
                <p class="muted-text m-0">${esc(u.excerpt || u.summary || u.quote || "")}</p>
                ${href ? `<div><a class="btn btn-ghost btn-sm" href="${esc(href)}" target="_blank" rel="noopener noreferrer">Open Signal</a></div>` : ""}
              </article>
            `;
          }).join("")
        : `<div class="card"><p class="muted-text">Run a full discovery cycle or scout sources to load hiring news announcements.</p></div>`;
    },

    async runAgenticApply({ api, apiBase, esc, safeUrl, showToast, $ }, payload) {
      const hosted = window.location.hostname.endsWith(".web.app") || window.location.hostname.endsWith(".firebaseapp.com");
      const resumeCtx = window.AarohResumeMatcher ? window.AarohResumeMatcher.getLastResume() : { summary: "", skills: [] };
      const body = { ...payload, resume_summary: resumeCtx.summary || "", skills: resumeCtx.skills || [] };
      showToast(`Launching Agentic Auto-Apply crawler for ${payload.title || payload.url}...`);
      let res;
      if (hosted) {
        res = await api("/api/agentic-apply/crawl", { method: "POST", json: body });
      } else {
        try {
          res = await api("/api/agentic-apply/run", { method: "POST", json: body });
        } catch (err) {
          if (/401|403|localhost/i.test(String(err.message || ""))) {
            res = await api("/api/agentic-apply/crawl", { method: "POST", json: body });
          } else {
            throw err;
          }
        }
      }
      const box = $("agenticResultBox");
      renderAgenticResult(box, res, apiBase(), esc, safeUrl);
      document.querySelectorAll(".tab-btn").forEach((b) => {
        const active = b.dataset.tab === "automation";
        b.classList.toggle("active", active);
        b.setAttribute("aria-selected", String(active));
      });
      document.querySelectorAll(".tab-panel").forEach((p) => p.classList.toggle("active", p.id === "tab-automation"));
      const bc = $("breadcrumbTitle");
      if (bc) bc.textContent = "Agentic Auto-Apply, Auto-Run & MCP";
      showToast(res.message || `Agentic status: ${res.status}`);
      return res;
    },

    wireAgenticControls({ api, apiBase, authToken, esc, safeUrl, showToast, refreshState, loadOutreachAndContacts, $ }) {
      const connectBtn = $("connectCloudBtn");
      if (connectBtn) {
        connectBtn.addEventListener("click", () => {
          $("cloudServerUrl").value = apiBase() || "https://34-59-2-73.sslip.io";
          $("cloudServerToken").value = authToken();
          $("connectDialog").showModal();
        });
      }
      if ($("closeConnectBtn")) $("closeConnectBtn").addEventListener("click", () => $("connectDialog").close());
      if ($("clearCloudBtn")) {
        $("clearCloudBtn").addEventListener("click", () => {
          sessionStorage.removeItem("aaroh_server");
          sessionStorage.removeItem("aaroh_token");
          $("connectDialog").close();
          refreshState().catch((e) => showToast(e.message, true));
        });
      }
      if ($("connectForm")) {
        $("connectForm").addEventListener("submit", async (e) => {
          e.preventDefault();
          sessionStorage.setItem("aaroh_server", $("cloudServerUrl").value.trim());
          sessionStorage.setItem("aaroh_token", $("cloudServerToken").value.trim());
          $("connectDialog").close();
          await refreshState().then(() => showToast("Connected to Aaroh backend!")).catch((err) => showToast(err.message, true));
        });
      }
      const arToggle = $("autoRunToggle");
      if (arToggle) {
        arToggle.addEventListener("change", async () => {
          try {
            const st = await api("/api/autorun/toggle", { method: "POST", json: { enabled: arToggle.checked } });
            window.AarohAgenticViews.applyAutoRunSnapshot(st, $);
            showToast(`Continuous Auto-Run ${st.enabled ? "enabled" : "paused"}.`);
          } catch (err) {
            arToggle.checked = !arToggle.checked;
            showToast(err.message, true);
          }
        });
      }
      const arInterval = $("autoRunInterval");
      if (arInterval) {
        arInterval.addEventListener("change", async () => {
          try {
            const st = await api("/api/autorun/configure", { method: "POST", json: { interval_minutes: Number(arInterval.value) } });
            window.AarohAgenticViews.applyAutoRunSnapshot(st, $);
            showToast(`Auto-Run interval set to ${st.interval_minutes} minutes.`);
          } catch (err) {
            showToast(err.message, true);
          }
        });
      }
      const arNow = $("autoRunNowBtn");
      if (arNow) {
        arNow.addEventListener("click", async () => {
          try {
            const st = await api("/api/autorun/run-now", { method: "POST" });
            window.AarohAgenticViews.applyAutoRunSnapshot(st, $);
            showToast("Full discovery cycle (JobSpy + ATS + Deep Resume Similarity) started.");
          } catch (err) {
            showToast(err.message, true);
          }
        });
      }
      const liBtn = $("linkedinQuickBtn");
      if (liBtn) {
        liBtn.addEventListener("click", async () => {
          try {
            showToast("Running LinkedIn JobSpy search & deep similarity sync...");
            const res = await api("/api/legacy/search-linkedin", { method: "POST", json: {} });
            await refreshState();
            showToast(`LinkedIn search complete (${res.synced_jobs || 0} synced).`);
          } catch (err) {
            showToast(err.message, true);
          }
        });
      }
      const verBtn = $("verifyLinksBtn");
      if (verBtn) {
        verBtn.addEventListener("click", async () => {
          try {
            showToast("Verifying active job links non-destructively...");
            await api("/api/legacy/verify-links", { method: "POST" });
            await refreshState();
            showToast("Link availability check completed.");
          } catch (err) {
            showToast(err.message, true);
          }
        });
      }
      const setupBtn = $("setupChromeBtn");
      if (setupBtn) {
        setupBtn.addEventListener("click", async () => {
          try {
            const res = await api("/api/agentic-apply/setup-chrome", { method: "POST" });
            showToast(res.message || "Chrome setup opened.");
          } catch (err) {
            showToast(err.message, true);
          }
        });
      }
      const directForm = $("directApplyForm");
      if (directForm) {
        directForm.addEventListener("submit", async (e) => {
          e.preventDefault();
          try {
            await window.AarohAgenticViews.runAgenticApply({ api, apiBase, esc, safeUrl, showToast, $ }, {
              url: $("directApplyUrl").value.trim(),
              title: $("directApplyTitle").value.trim(),
              company: $("directApplyCompany").value.trim(),
            });
          } catch (err) {
            showToast(err.message, true);
          }
        });
      }
      const hrForm = $("hrDraftForm");
      if (hrForm) {
        hrForm.addEventListener("submit", async (e) => {
          e.preventDefault();
          try {
            await api("/api/legacy/hr-draft", {
              method: "POST",
              json: {
                company: $("hrCompanyInput").value.trim(),
                role: $("hrRoleInput").value.trim(),
                recipient_email: $("hrEmailInput").value.trim(),
                recruiter_name: $("hrRecruiterInput").value.trim() || "Hiring Team",
              },
            });
            hrForm.reset();
            await loadOutreachAndContacts();
            showToast("Grounded HR outreach draft saved.");
          } catch (err) {
            showToast(err.message, true);
          }
        });
      }

      document.body.addEventListener("click", async (e) => {
        const applyBtn = e.target.closest(".js-agentic-apply");
        if (applyBtn) {
          try {
            const data = JSON.parse(applyBtn.dataset.job);
            await window.AarohAgenticViews.runAgenticApply({ api, apiBase, esc, safeUrl, showToast, $ }, data);
          } catch (err) {
            showToast(err.message, true);
          }
          return;
        }
        const hrSendBtn = e.target.closest(".js-hr-send");
        if (hrSendBtn) {
          try {
            const res = await api(`/api/legacy/hr-send/${encodeURIComponent(hrSendBtn.dataset.id)}`, { method: "POST", json: {} });
            showToast(`${res.status}: ${res.message || "Processed outreach"}`);
            await loadOutreachAndContacts();
          } catch (err) {
            showToast(err.message, true);
          }
        }
      });
    },
  };
})();
