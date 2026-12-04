/* Aaroh Theme Toggle, Sidebar Drawer, Monograms, Instant Résumé Matcher & Mail MCP Digest (CSP-clean) */
(() => {
  "use strict";

  const SKILLS = [
    "python", "pytorch", "tensorflow", "langchain", "langgraph", "rag", "llm", "genai",
    "generative ai", "fastapi", "docker", "kubernetes", "sql", "postgresql", "sqlite",
    "react", "typescript", "javascript", "aws", "gcp", "azure", "hugging face",
    "transformers", "agents", "agentic", "mcp", "vector database", "faiss", "chromadb",
    "nlp", "computer vision", "scikit-learn", "pandas", "git", "ci/cd", "mlops"
  ];

  let lastMatchedResume = { summary: "", skills: [], resume_text: "", filename: "" };
  let digestConfigState = {
    recipient_email: "",
    interval_minutes: 180,
    enabled: false,
    fresher_only: true,
    has_resume: false,
    resume_filename: "",
    resume_chars: 0,
    last_sent_at: "",
    next_send_at: "",
    last_status: "",
    last_jobs_count: 0,
    smtp_configured: false,
    dry_run: true,
  };

  function companyMonogram(name) {
    const words = String(name || "A").trim().split(/\s+/).filter(Boolean);
    if (!words.length) return "A";
    if (words.length === 1) return words[0].slice(0, 2).toUpperCase();
    return (words[0][0] + words[1][0]).toUpperCase();
  }

  function initThemeAndSidebar($) {
    const root = document.documentElement;
    const saved = localStorage.getItem("aaroh_theme");
    root.setAttribute("data-theme", saved === "light" || saved === "dark" ? saved : "dark");

    const toggleBtn = $("themeToggleBtn");
    if (toggleBtn) {
      toggleBtn.addEventListener("click", () => {
        const next = root.getAttribute("data-theme") === "dark" ? "light" : "dark";
        root.setAttribute("data-theme", next);
        localStorage.setItem("aaroh_theme", next);
      });
    }

    const menuBtn = $("menuToggleBtn");
    const sidebar = $("sidebar");
    if (menuBtn && sidebar) {
      menuBtn.addEventListener("click", () => sidebar.classList.toggle("open"));
      sidebar.addEventListener("click", (e) => {
        if ((e.target.closest(".tab-btn") || e.target.closest(".js-quick-view") || e.target.closest(".js-scroll-news")) && window.innerWidth <= 980) {
          sidebar.classList.remove("open");
        }
      });
    }

    initDevGate($);
  }

  function initDevGate($) {
    const devBtn = $("devModeBtn");
    const dialog = $("devGateDialog");
    const form = $("devGateForm");
    const input = $("devPasscodeInput");
    const errEl = $("devGateError");

    const syncState = (unlocked) => {
      document.body.classList.toggle("dev-unlocked", unlocked);
      if (devBtn) devBtn.textContent = unlocked ? "Dev Mode (Lock)" : "Developer";
    };

    syncState(sessionStorage.getItem("aaroh_dev_unlocked") === "1");

    devBtn?.addEventListener("click", () => {
      if (document.body.classList.contains("dev-unlocked")) {
        sessionStorage.removeItem("aaroh_dev_unlocked");
        syncState(false);
        window.aarohWorkspace?.showToast("Developer options locked.");
        return;
      }
      if (errEl) errEl.textContent = "";
      if (input) input.value = "";
      dialog?.showModal();
      input?.focus();
    });

    $("closeDevGateBtn")?.addEventListener("click", () => dialog?.close());

    form?.addEventListener("submit", (e) => {
      e.preventDefault();
      if ((input?.value || "").trim() === "5233") {
        sessionStorage.setItem("aaroh_dev_unlocked", "1");
        syncState(true);
        dialog?.close();
        window.aarohWorkspace?.showToast("Developer & VM options unlocked.");
      } else if (errEl) {
        errEl.textContent = "Incorrect developer key.";
      }
    });
  }

  function extractReadableTokens(text) {
    const low = String(text || "").toLowerCase();
    const skills = SKILLS.filter((sk) => low.includes(sk));
    const words = new Set((low.match(/[a-z][a-z0-9.+#/-]{2,}/g) || []).slice(0, 350));
    return { skills, words, raw: text };
  }

  function scoreClientFallback(resumeText, jobs) {
    const parsed = extractReadableTokens(resumeText);
    const ranked = (jobs || []).map((job) => {
      const jd = `${job.title || ""} ${job.company || ""} ${job.description || ""} ${(job.breakdown?.matched_skills || []).join(" ")}`.toLowerCase();
      const matchedSkills = parsed.skills.filter((sk) => jd.includes(sk));
      let overlap = 0;
      parsed.words.forEach((w) => {
        if (w.length >= 4 && jd.includes(w)) overlap += 1;
      });
      const sim = Math.min(98, Math.round(matchedSkills.length * 14 + Math.min(35, overlap * 1.6)));
      const score = Math.min(99, Math.max(sim, 35));
      const bd = {
        ...(job.breakdown || {}),
        similarity_score: sim,
        matched_skills: matchedSkills.length ? matchedSkills : (job.breakdown?.matched_skills || []),
      };
      return { ...job, match_score: score, breakdown: bd };
    });
    ranked.sort((a, b) => (b.breakdown?.similarity_score || 0) - (a.breakdown?.similarity_score || 0));
    return {
      detected_profile: {
        skills: parsed.skills,
        max_experience_years: 1.0,
        persisted: false,
        summary_preview: `Detected ${parsed.skills.length} skills locally (${parsed.skills.slice(0, 8).join(", ") || "AI/Python"})`,
      },
      items: ranked,
    };
  }

  function hydrateMailDigest(cfg, $) {
    if (!cfg || typeof cfg !== "object") return;
    digestConfigState = {
      ...digestConfigState,
      ...cfg,
      recipient_email: cfg.recipient_email ?? cfg.email ?? digestConfigState.recipient_email,
      interval_minutes: Number(cfg.interval_minutes ?? cfg.cadence_minutes ?? digestConfigState.interval_minutes) || 180,
      enabled: Boolean(cfg.enabled),
    };
    const email = digestConfigState.recipient_email || "";
    const interval = String(digestConfigState.interval_minutes || 180);
    const enabled = Boolean(digestConfigState.enabled);

    for (const id of ["mailDigestEmail", "outreachDigestEmail"]) {
      if ($(id)) $(id).value = email;
    }
    for (const id of ["mailDigestInterval", "outreachDigestInterval"]) {
      if ($(id)) $(id).value = interval;
    }
    for (const id of ["mailDigestToggle", "outreachDigestToggle"]) {
      if ($(id)) $(id).checked = enabled;
    }

    const modeTag = digestConfigState.dry_run || !digestConfigState.smtp_configured ? "Preview / Dry-Run" : "SMTP Live";
    const hrs = Math.round(Number(interval) / 60);
    const intervalLabel = Number(interval) < 60 ? `${interval}m` : `${hrs}h`;
    const badgeText = enabled ? `Digest ON · Every ${intervalLabel}` : `Digest Off · ${modeTag}`;
    const badgeCls = enabled ? "pill pill-ok" : "pill pill-muted";
    for (const id of ["mailDigestStatusBadge", "outreachDigestBadge"]) {
      if ($(id)) {
        $(id).textContent = badgeText;
        $(id).className = badgeCls;
      }
    }

    const parts = [];
    if (digestConfigState.has_resume) {
      parts.push(`Résumé: ${digestConfigState.resume_filename || "loaded"} (${digestConfigState.resume_chars || 0} chars)`);
    }
    if (digestConfigState.last_status) parts.push(`Last: ${digestConfigState.last_status}`);
    if (digestConfigState.last_sent_at) {
      parts.push(`Sent ${new Date(digestConfigState.last_sent_at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}`);
    }
    if (digestConfigState.next_send_at && enabled) {
      parts.push(`Next ${new Date(digestConfigState.next_send_at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}`);
    }
    const metaStr = parts.length
      ? parts.join(" · ")
      : `Email top résumé-matched AI jobs continuously via Mail MCP (${modeTag}).`;
    for (const id of ["mailDigestMeta", "outreachDigestMeta"]) {
      if ($(id)) $(id).textContent = metaStr;
    }
  }

  function renderDigestPreview(res, esc, safeUrl, $) {
    const jobs = res.top_jobs || res.jobs || res.items || [];
    const subject = res.subject || "Aaroh Résumé-Matched AI Jobs Digest";
    const bodyText = res.preview_text || res.body_text || res.text || "";
    const count = res.jobs_included ?? res.matched_count ?? jobs.length;
    const statusLine = `${res.status || "ok"}${res.dry_run ? " · DRY_RUN" : ""}${res.mcp_tool ? ` · ${res.mcp_tool}` : ""} · ${count} matched roles`;
    const html = `
      <div><strong>${esc(subject)}</strong> <span class="pill pill-info">${esc(statusLine)}</span></div>
      ${res.message ? `<div class="muted-text mt-6">${esc(res.message)}</div>` : ""}
      ${jobs.length ? `
        <ul class="jd-highlights mt-6">
          ${jobs.slice(0, 5).map((j) => {
            const href = safeUrl ? safeUrl(j.official_apply_url || j.url) : "";
            const sim = j.similarity_score ?? j.score ?? "";
            const skills = (j.matched_skills || []).slice(0, 4).join(", ");
            return `<li><strong>${esc(j.title)}</strong> @ ${esc(j.company)}${sim !== "" ? ` (${esc(Math.round(Number(sim)))}%)` : ""}${skills ? ` — <em>${esc(skills)}</em>` : ""}${href ? ` · <a href="${esc(href)}" target="_blank" rel="noopener noreferrer">Apply</a>` : ""}</li>`;
          }).join("")}
        </ul>
      ` : ""}
      ${bodyText && !jobs.length ? `<pre class="muted-text body-pre mt-6">${esc(bodyText.slice(0, 600))}</pre>` : ""}
    `;
    for (const id of ["mailDigestPreviewBox", "outreachDigestPreview"]) {
      const box = $(id);
      if (box) {
        box.innerHTML = html;
        box.classList.remove("hidden");
      }
    }
  }

  function wireMailDigestControls({ api, apiBase, authToken, esc, safeUrl, showToast, $ }) {
    const readPair = (primary) => {
      const email = ($(primary ? "mailDigestEmail" : "outreachDigestEmail")?.value || "").trim();
      const interval = Number($(primary ? "mailDigestInterval" : "outreachDigestInterval")?.value || 180);
      const enabled = Boolean($(primary ? "mailDigestToggle" : "outreachDigestToggle")?.checked);
      const fresherOnly = $("fresherOnlyToggle") ? $("fresherOnlyToggle").checked : true;
      const attached = $(primary ? "mailDigestFile" : "outreachDigestFile")?.files?.[0] || $("quickResumeFile")?.files?.[0] || null;
      return {
        recipient_email: email,
        interval_minutes: interval,
        enabled,
        fresher_only: fresherOnly,
        skills: lastMatchedResume.skills || [],
        resume_text: lastMatchedResume.resume_text || lastMatchedResume.summary || "",
        resume_filename: lastMatchedResume.filename || "",
        attachedFile: attached,
      };
    };

    const postMultipart = async (path, payload, extra) => {
      const fd = new FormData();
      if (payload.attachedFile) fd.append("file", payload.attachedFile);
      fd.append("recipient_email", payload.recipient_email);
      fd.append("interval_minutes", String(payload.interval_minutes));
      fd.append("enabled", String(payload.enabled));
      fd.append("fresher_only", String(payload.fresher_only));
      if (extra?.preview_only !== undefined) fd.append("preview_only", String(extra.preview_only));
      const headers = {};
      const tok = authToken();
      if (tok) headers.Authorization = `Bearer ${tok}`;
      const resp = await fetch(`${apiBase()}${path}`, { method: "POST", body: fd, headers });
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok) throw new Error(data.detail || `Digest error (${resp.status})`);
      return data;
    };

    const saveConfig = async (primary) => {
      const { attachedFile, ...jsonPayload } = readPair(primary);
      const saved = attachedFile
        ? await postMultipart("/api/mail-digest/config", { ...jsonPayload, attachedFile })
        : await api("/api/mail-digest/config", { method: "POST", json: jsonPayload });
      hydrateMailDigest(saved.config || saved, $);
      showToast(`Mail MCP Digest ${jsonPayload.enabled ? "scheduled" : "saved"} (Every ${Math.round(jsonPayload.interval_minutes / 60) || 1}h).`);
    };

    const sendNow = async (primary) => {
      const payload = readPair(primary);
      const { attachedFile, ...jsonPayload } = payload;
      const res = attachedFile
        ? await postMultipart("/api/mail-digest/send-now", payload, { preview_only: !payload.recipient_email })
        : await api("/api/mail-digest/send-now", {
            method: "POST",
            json: { ...jsonPayload, preview_only: !payload.recipient_email },
          });
      renderDigestPreview(res, esc, safeUrl, $);
      if (res.config) hydrateMailDigest(res.config, $);
      showToast(res.message || `Mail Digest: ${res.status || "preview ready"}`);
    };

    $("mailDigestForm")?.addEventListener("submit", (e) => {
      e.preventDefault();
      saveConfig(true).catch((err) => showToast(err.message, true));
    });
    $("outreachDigestForm")?.addEventListener("submit", (e) => {
      e.preventDefault();
      saveConfig(false).catch((err) => showToast(err.message, true));
    });
    $("mailDigestToggle")?.addEventListener("change", () => saveConfig(true).catch((err) => showToast(err.message, true)));
    $("outreachDigestToggle")?.addEventListener("change", () => saveConfig(false).catch((err) => showToast(err.message, true)));
    $("mailDigestSendBtn")?.addEventListener("click", () => sendNow(true).catch((err) => showToast(err.message, true)));
    $("outreachDigestSendBtn")?.addEventListener("click", () => sendNow(false).catch((err) => showToast(err.message, true)));
  }

  function wireQuickResumeMatcher({ apiBase, authToken, showToast, renderJobs, getPoolJobs, $ }) {
    const form = $("quickResumeForm");
    if (!form) return;

    form.addEventListener("submit", async (e) => {
      e.preventDefault();
      const fileInput = $("quickResumeFile");
      const file = fileInput?.files?.[0];
      if (!file) {
        showToast("Choose your .pdf, .docx, .txt, or .md resume first.", true);
        return;
      }
      const statusEl = $("quickResumeStatus");
      const persist = Boolean($("quickResumePersist")?.checked);
      const fresherOnly = $("fresherOnlyToggle") ? $("fresherOnlyToggle").checked : true;
      if (statusEl) statusEl.textContent = `Parsing ${file.name} & matching live jobs...`;

      const fd = new FormData();
      fd.append("file", file);
      fd.append("persist", String(persist));
      fd.append("fresher_only", String(fresherOnly));
      fd.append("limit", "80");

      const headers = {};
      const tok = authToken();
      if (tok) headers.Authorization = `Bearer ${tok}`;

      try {
        const resp = await fetch(`${apiBase()}/api/resume/match`, { method: "POST", body: fd, headers });
        if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
        const res = await resp.json();
        const det = res.detected_profile || {};
        lastMatchedResume = {
          summary: det.summary_preview || "",
          skills: det.skills || [],
          resume_text: det.resume_text || det.summary_preview || "",
          filename: file.name,
        };
        if (statusEl) {
          statusEl.textContent = `Matched ${res.items?.length || 0} roles · Skills: ${(det.skills || []).slice(0, 8).join(", ") || "Parsed"}`;
        }
        renderJobs(res.items || []);
        showToast(`Ranked ${res.items?.length || 0} jobs against ${file.name}!`);
      } catch (_err) {
        const text = await file.text().catch(() => "");
        if (!text || text.length < 40) {
          if (statusEl) statusEl.textContent = "Connect VM or upload a .txt/.md resume when offline.";
          showToast("Backend unreachable for binary PDF/DOCX parse; connect VM or use Profile tab.", true);
          return;
        }
        const localRes = scoreClientFallback(text, getPoolJobs());
        lastMatchedResume = {
          summary: localRes.detected_profile.summary_preview,
          skills: localRes.detected_profile.skills,
          resume_text: text.slice(0, 4000),
          filename: file.name,
        };
        if (statusEl) statusEl.textContent = `Client match: ${localRes.detected_profile.summary_preview}`;
        renderJobs(localRes.items || []);
        showToast(`Ranked ${localRes.items?.length || 0} snapshot jobs against ${file.name}!`);
      }
    });
  }

  window.AarohResumeMatcher = {
    companyMonogram,
    initThemeAndSidebar,
    wireQuickResumeMatcher,
    wireMailDigestControls,
    hydrateMailDigest,
    getLastResume: () => lastMatchedResume,
  };
})();
