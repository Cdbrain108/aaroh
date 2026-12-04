"""Live DOM Playwright applier for staging approved job applications in the user's Chrome."""
from __future__ import annotations

import asyncio
import os
import re
import sys
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from dotenv import load_dotenv
from pydantic import BaseModel, Field

try:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

from db.database import add_dom_log, get_all_jobs, get_job_by_id, update_job_status
from modules.candidate import load_candidate_profile, resume_metadata
from modules.staging_checks import (
    AGENTIC_DOM_DISTILLER_JS as DOM_DISTILLER_JS,
    clean_numeric_value,
    experience_option,
    format_skills_csv,
    is_skills_field,
    is_tag_skill_element,
    may_click,
    observed_receipt,
    select_best_option,
    verify_field,
)

load_dotenv()

RESUME_PATH = ""  # Resolve the selected profile document at staging time.
CANDIDATE_PATH = os.path.join(BASE_DIR, "config", "candidate_profile.json")
CHROME_PROFILE_DIR = os.path.abspath(os.getenv("CHROME_USER_DATA_DIR", os.path.join(BASE_DIR, "chrome_profile")))
# Final employer submission always belongs to the candidate's physical browser click.
ALLOW_AUTO_SUBMIT = False
SNAPSHOTS_DIR = os.path.join(BASE_DIR, "db", "live_snapshots")
os.makedirs(SNAPSHOTS_DIR, exist_ok=True)


def verify_candidate_resume(path: Optional[str] = None) -> Tuple[bool, str, str]:
    """Verify existence, minimum size (>10KB), and SHA256 of candidate resume."""
    try:
        metadata = resume_metadata(path)
        return True, metadata["path"], f"Valid resume ({metadata['bytes']} bytes, sha256={metadata['sha256'][:8]}...)"
    except ValueError as exc:
        return False, os.path.abspath(path) if path else "", str(exc)


async def capture_live_frame(page, job_id: str) -> None:
    """Save a real-time snapshot of the browser viewport for dashboard preview."""
    try:
        await page.screenshot(path=os.path.join(SNAPSHOTS_DIR, f"{job_id}.png"), full_page=False)
    except Exception:
        pass


ANTIGRAVITY_STYLES_JS = """
() => {
  if (document.getElementById('antigravity-visual-styles')) return;
  const style = document.createElement('style');
  style.id = 'antigravity-visual-styles';
  style.textContent = `
    .agy-target-active { transition: all 0.25s ease !important; border: 3px solid #06b6d4 !important; box-shadow: 0 0 18px rgba(6,182,212,0.7) !important; border-radius: 6px !important; outline: none !important; }
    .agy-target-verified { transition: all 0.3s ease !important; border: 2px solid #10b981 !important; box-shadow: 0 0 10px rgba(16,185,129,0.5) !important; }
    #agy-floating-badge { position: fixed; z-index: 1000000; background: #0f172a; color: #38bdf8; font: 600 12px/1.2 system-ui,sans-serif; padding: 6px 12px; border-radius: 20px; border: 1.5px solid #06b6d4; pointer-events: none; display: flex; align-items: center; gap: 6px; }
    #agy-hud-bar { position: fixed; top: 0; left: 0; right: 0; height: 48px; z-index: 999999; background: rgba(15,23,42,0.95); border-bottom: 2px solid #06b6d4; font: 500 12px/1.2 system-ui,sans-serif; display: flex; align-items: center; justify-content: space-between; padding: 0 20px; color: #e2e8f0; }
    .agy-hud-title { display: flex; align-items: center; gap: 10px; font-size: 13px; font-weight: 700; color: #38bdf8; }
    .agy-hud-status { font-size: 12px; color: #94a3b8; }
    .agy-hud-badge { background: rgba(6,182,212,0.15); color: #22d3ee; padding: 4px 10px; border-radius: 12px; border: 1px solid rgba(6,182,212,0.4); font-size: 11px; font-weight: 600; }
  `;
  document.head.appendChild(style);
  if (!document.getElementById('agy-hud-bar')) {
    const hud = document.createElement('div');
    hud.id = 'agy-hud-bar';
    hud.innerHTML = '<div class="agy-hud-title"><span>⚡</span><span>ANTIGRAVITY AGENT</span><span class="agy-hud-badge">LIVE CHROMIUM</span></div><div id="agy-hud-action-text" class="agy-hud-status">Initializing agentic session...</div><div id="agy-hud-controls"></div>';
    document.body.appendChild(hud);
  }
}
"""


class FormAction(BaseModel):
    agent_id: str = Field(..., description="The data-agent-id assigned to the interactive element")
    action_type: str = Field(..., description="Action to perform: fill, fill_tags, select, upload_resume, or click")
    value: str = Field(default="", description="Value to enter, select, or file path")
    field_label: Optional[str] = Field(default="", description="Extracted label of the field")
    frame_index: Optional[int] = Field(default=None, description="Frame index if inside an iframe")


class StepDecision(BaseModel):
    page_status: str = Field(..., description="Current modal status: in_progress, application_submitted, or needs_human_review")
    actions: List[FormAction] = Field(default_factory=list, description="Sequence of actions for this step")
    reasoning: str = Field(..., description="Explanation of why actions were chosen based on DOM analysis")


def heuristic_step_decision(
    distilled_elements: List[Dict[str, Any]],
    profile: Dict[str, Any],
    tailored_pitch: str,
    allow_submit: bool = False,
) -> StepDecision:
    """Deterministic decision function mapping candidate profile & matched skills to form fields."""
    if allow_submit or ALLOW_AUTO_SUBMIT:
        return StepDecision(page_status="needs_human_review", actions=[], reasoning="Auto-submit is disabled.")

    actions: List[FormAction] = []
    p_info = profile.get("personal_info", {})
    prefs = profile.get("career_preferences", {})
    custom = profile.get("custom_answers", {})
    edu = profile.get("education", {})
    full_name = str(p_info.get("full_name") or "").strip()
    first_name = full_name.split()[0] if full_name else ""
    last_name = full_name.split()[-1] if " " in full_name else ""
    notice = str(custom.get("notice_period") or "")
    skills_csv = format_skills_csv(
        profile.get("matched_skills"),
        profile.get("core_skills") or profile.get("skills") or [],
        limit=12,
    )

    submit_button_id: Optional[str] = None
    next_button_id: Optional[str] = None
    next_frame_idx: Optional[int] = None
    has_form_fields = any(
        el["tag"] in {"input", "textarea", "select"}
        and (el["type"] in {"text", "email", "tel", "file", "number", "url"} or el["tag"] in {"textarea", "select"})
        for el in distilled_elements
    )

    for el in distilled_elements:
        aid, tag, el_type = el["agent_id"], el["tag"], el["type"]
        frame_idx = el.get("frame_idx")
        clean_label = re.sub(r"[^\x00-\x7F]+", " ", el.get("label", "")).strip()
        name_attr = el.get("name", "").lower()
        href = el.get("href", "").lower()
        opts = el.get("options", [])
        own_hint = " ".join([
            clean_label, name_attr, el.get("id", ""), el.get("placeholder", ""),
            el.get("autocomplete", ""), el.get("data_qa", ""), el.get("question_text", ""),
        ]).lower()
        full_hint = f"{own_hint} {el.get('section', '')}".lower()

        if el.get("value") and tag in {"input", "textarea", "select"} and el_type not in {"file", "checkbox", "radio"}:
            continue
        if el.get("is_required") and el_type in {"checkbox", "radio"} and not el.get("checked"):
            return StepDecision(page_status="needs_human_review", actions=[], reasoning="Candidate input required for " + clean_label)

        if el_type == "file" or any(k in full_hint for k in ("resume", "cv", "upload resume", "upload cv", "curriculum")):
            actions.append(FormAction(agent_id=aid, action_type="upload_resume", value=profile.get("documents", {}).get("resume_path", ""), frame_index=frame_idx, field_label=clean_label or "Resume Upload"))
            continue

        if tag in {"button", "a"} or el_type in {"button", "submit"}:
            btn_text = clean_label.strip().lower()
            if el_type == "submit" and not re.fullmatch(r"next|continue|review|save & continue", btn_text):
                submit_button_id = aid
                continue
            if not has_form_fields and tag == "a":
                if any(k in btn_text for k in ("apply for this job", "apply now", "apply online", "start application", "apply")) or "apply" in href:
                    return StepDecision(
                        page_status="in_progress",
                        actions=[FormAction(agent_id=aid, action_type="click", value="Apply", field_label=clean_label or "Apply Button", frame_index=frame_idx)],
                        reasoning=f"Located and clicked '{clean_label}' to reveal official ATS application form.",
                    )
            elif any(k in btn_text for k in ("submit", "send application", "finish", "submit application", "complete application")):
                submit_button_id = aid
            elif any(k in btn_text for k in ("next", "continue", "review", "proceed", "save & continue")):
                next_button_id, next_frame_idx = aid, frame_idx
            continue

        if tag in {"input", "textarea"} and (el_type in {"text", "email", "tel", "url", "number"} or tag == "textarea"):
            if el_type != "number" and is_skills_field(own_hint) and skills_csv:
                act_kind = "fill_tags" if is_tag_skill_element(el) else "fill"
                actions.append(FormAction(agent_id=aid, action_type=act_kind, value=skills_csv, field_label=clean_label or "Technical Skills", frame_index=frame_idx))
                continue

            is_num = el_type == "number"
            cgpa_val = str(edu.get("cgpa", ""))
            exp_ctc_val = str(prefs.get("expected_ctc_lpa", ""))
            cur_ctc_val = str(prefs.get("current_ctc_lpa", ""))
            yoe_val = str(prefs.get("years_of_experience", ""))
            grad_val = str(edu.get("year", ""))

            text_rules: list[tuple[tuple[str, ...], str, str]] = [
                (("first name", "given name", "first_name", "firstname", "given-name"), first_name, "First Name"),
                (("last name", "family name", "surname", "last_name", "lastname", "family-name"), last_name, "Last Name"),
                (("full name", "your name", "candidate_name", "fullname", "applicant_name"), full_name, "Full Name"),
                (("email", "e-mail", "email_address"), str(p_info.get("email", "")), "Email Address"),
                (("phone", "mobile", "tel", "contact", "phone_number"), str(p_info.get("phone", "")), "Phone Number"),
                (("linkedin", "urls[linkedin]"), str(p_info.get("linkedin", "")), "LinkedIn Profile"),
                (("github", "urls[github]"), str(p_info.get("github", "")), "GitHub Profile"),
                (("portfolio", "website", "urls[portfolio]", "other website"), str(p_info.get("portfolio", "")), "Portfolio / Website"),
                (("org", "current company", "employer", "current organization"), str(custom.get("current_organization", "")), "Current Organization"),
                (("city", "current location", "address", "location"), str(p_info.get("location", "")), "Location"),
                (("notice", "notice period", "availability"), "0" if is_num else notice, "Notice Period"),
                (("years of experience", "total experience", "experience (years)"), clean_numeric_value(yoe_val) if is_num else yoe_val, "Years of Experience"),
                (("college", "university", "school", "institute", "institution"), str(edu.get("institution", "")), "College / University"),
                (("degree", "major", "field of study", "qualification"), str(edu.get("degree", "")), "Degree / Specialization"),
                (("graduation year", "year of passing", "end date", "passing year"), clean_numeric_value(grad_val) if is_num else grad_val, "Graduation Year"),
                (("cgpa", "gpa", "percentage", "marks"), clean_numeric_value(cgpa_val) if is_num else cgpa_val, "CGPA / Percentage"),
                (("expected ctc", "expected salary", "desired salary", "compensation expectation"), clean_numeric_value(exp_ctc_val) if is_num else exp_ctc_val, "Expected CTC"),
                (("current ctc", "current salary"), clean_numeric_value(cur_ctc_val) if is_num else cur_ctc_val, "Current CTC"),
                (("relocat", "willing to relocate"), "Yes", "Relocation"),
                (("cover letter", "message", "pitch", "application pitch", "why join", "why interested"), tailored_pitch or str(custom.get("why_join", "")), "Tailored Pitch"),
            ]
            matched_rule = False
            if name_attr == "name" and full_name:
                actions.append(FormAction(agent_id=aid, action_type="fill", value=full_name, field_label=clean_label or "Full Name", frame_index=frame_idx))
                matched_rule = True
            else:
                for keys, val, default_lbl in text_rules:
                    if any(k in full_hint for k in keys) or (name_attr in {"email", "phone"} and name_attr in keys):
                        actions.append(FormAction(agent_id=aid, action_type="fill", value=val, field_label=clean_label or default_lbl, frame_index=frame_idx))
                        matched_rule = True
                        break
            if not matched_rule and el.get("is_required"):
                return StepDecision(page_status="needs_human_review", actions=[], reasoning=f"Unknown mandatory answer: '{clean_label}'. Candidate input is required.")

        if tag == "select":
            matched_val = ""
            if any(k in full_hint for k in ("experience", "years", "exp")):
                matched_val = experience_option(opts, prefs.get("years_of_experience")) or ""
            elif any(k in full_hint for k in ("authorized", "legally", "right to work", "sponsorship", "visa")):
                return StepDecision(page_status="needs_human_review", actions=[], reasoning="Confirm work authorization and sponsorship for this country.")
            elif any(k in full_hint for k in ("notice", "availability", "start date", "joining")):
                matched_val = select_best_option(opts, [notice, "Immediate", "0"])
            elif any(k in full_hint for k in ("gender", "sex")):
                matched_val = select_best_option(opts, [str(p_info.get("gender") or custom.get("gender") or "")])
            elif any(k in full_hint for k in ("degree", "education", "qualification")):
                matched_val = select_best_option(opts, ["B.Tech", "Bachelor", "Undergraduate", "Graduate", "Engineering"])

            if matched_val:
                actions.append(FormAction(agent_id=aid, action_type="select", value=matched_val, field_label=clean_label or "Select Dropdown", frame_index=frame_idx))
            elif el.get("is_required"):
                return StepDecision(page_status="needs_human_review", actions=[], reasoning=f"Required dropdown '{clean_label}' has ambiguous options. Pausing for candidate selection.")

    for action in actions:
        if action.action_type in {"fill", "fill_tags", "select"} and not action.value:
            return StepDecision(page_status="needs_human_review", actions=[], reasoning="Saved profile has no answer for " + (action.field_label or "field"))

    if submit_button_id:
        return StepDecision(
            page_status="needs_human_review",
            actions=actions,
            reasoning="Application form staged and populated with candidate data. Final submission paused for mandatory human review. Review it and click the employer Submit button yourself.",
        )
    if next_button_id:
        actions.append(FormAction(agent_id=next_button_id, action_type="click", value="Next", field_label="Next Button", frame_index=next_frame_idx))
        return StepDecision(page_status="in_progress", actions=actions, reasoning="Filled current step fields and clicked Next.")
    return StepDecision(page_status="in_progress", actions=actions, reasoning="Processed all detected interactive elements.")


async def open_login_setup_browser() -> Dict[str, Any]:
    """Launch visible personal Chrome setup tabs safely without profile-lock crashes."""
    os.makedirs(CHROME_PROFILE_DIR, exist_ok=True)
    from playwright.async_api import async_playwright

    playwright = await async_playwright().start()
    context = None
    for kwargs in (
        {"user_data_dir": CHROME_PROFILE_DIR, "channel": "chrome", "headless": False, "args": ["--start-maximized"], "viewport": None},
        {"user_data_dir": CHROME_PROFILE_DIR, "headless": False, "args": ["--start-maximized"], "viewport": None},
    ):
        try:
            context = await playwright.chromium.launch_persistent_context(**kwargs)
            break
        except Exception:
            continue
    if context is None:
        await playwright.stop()
        return {"status": "profile_locked", "message": "Chrome profile is already in use by another Chrome window. Close it or start Chrome with --remote-debugging-port=9222."}

    page = await context.new_page()
    await page.goto("https://www.linkedin.com/login", wait_until="domcontentloaded")
    tab2 = await context.new_page()
    await tab2.goto("https://www.naukri.com/nlogin/login", wait_until="domcontentloaded")
    return {
        "status": "browser_opened",
        "message": "Chrome setup profile launched. Log in to LinkedIn, Naukri, and Indeed. Cookies will persist in ./chrome_profile.",
    }


async def detect_security_or_login_gate(page) -> Optional[Dict[str, str]]:
    """Detect login walls, OTP prompts, or CAPTCHA/Turnstile challenges."""
    try:
        url = page.url.lower()
        if any(kw in url for kw in ("linkedin.com/login", "accounts.google.com", "checkpoint/challenge", "/security-check", "cf-challenge")):
            return {"type": "login_redirect", "reason": f"Authentication challenge encountered at {page.url}"}
        for frame in page.frames:
            challenge = frame.locator(
                'iframe[src*="challenges.cloudflare.com"]:visible, iframe[src*="hcaptcha"]:visible, '
                'iframe[src*="recaptcha"]:visible, input[type="password"]:visible, input[autocomplete="one-time-code"]:visible'
            )
            if await challenge.count():
                return {"type": "verification", "reason": "Complete the visible verification or sign-in prompt in Chrome."}
        text_sample = await page.evaluate(
            """() => (document.body?.innerText || '').toLowerCase().replace((document.querySelector('#agy-hud-bar')?.innerText || '').toLowerCase(), '')"""
        )
        if any(phrase in text_sample for phrase in (
            "sign in to apply", "join linkedin to apply", "log in to apply",
            "enter your password", "security verification", "verify you are human",
            "please verify you are a human", "i'm not a robot", "i’m not a robot",
        )):
            return {"type": "login_or_captcha", "reason": "Detected on-page login wall or CAPTCHA verification prompt."}
    except Exception:
        return {"type": "unavailable", "reason": "The page could not be inspected for login or verification."}
    return None


def _check_session_lease(session_id: Optional[str], owner_id: str, job_id: str) -> tuple[str, bool]:
    from db.database import ApplicationSession, SessionLocal
    from modules.application_approval import approval_matches

    with SessionLocal() as guard_db:
        guard = guard_db.query(ApplicationSession).filter_by(session_id=session_id).first()
        if not guard or guard.status == "CANCELLED" or guard.worker_id != owner_id or not guard.lease_expires_at or guard.lease_expires_at < datetime.utcnow():
            return "cancelled", False
        pause_requested = (guard.control_action or "").startswith("PAUSE:")
        if not approval_matches(guard.to_dict(), get_job_by_id(job_id), require_local_resume=True):
            return "needs_reapproval", False
        return "ok", pause_requested


async def _execute_dom_action(page, locator, act: FormAction, headless: bool) -> Tuple[bool, str, str]:
    """Perform one verified action on a Playwright locator and return (ok, actual_val, note)."""
    actual_val = act.value
    try:
        if act.action_type == "fill_tags":
            await locator.click()
            await locator.fill("")
            for tok in [t.strip() for t in act.value.split(",") if t.strip()]:
                await locator.type(tok, delay=10)
                await locator.press("Enter")
            if not await verify_field(locator, "fill_tags", act.value):
                await locator.fill(act.value)
        elif act.action_type == "fill":
            await locator.fill("")
            if not headless and len(act.value) < 60:
                await locator.press_sequentially(act.value, delay=22)
            else:
                await locator.fill(act.value)
        elif act.action_type == "select":
            try:
                selected = await locator.select_option(act.value)
            except Exception:
                selected = await locator.select_option(label=act.value)
            if selected:
                actual_val = str(selected[0])
        elif act.action_type == "upload_resume":
            is_valid_r, resume_file, detail = verify_candidate_resume(act.value or None)
            if not is_valid_r:
                raise ValueError(detail)
            if await locator.get_attribute("type") != "file":
                raise ValueError("The selected resume field is not a file input.")
            await locator.set_input_files(resume_file)
            actual_val = resume_file
        elif act.action_type == "click":
            if not headless:
                await page.wait_for_timeout(300)
            if not await may_click(locator):
                raise ValueError("This control requires the candidate to click it.")
            await locator.click()

        if not await verify_field(locator, act.action_type, actual_val):
            raise ValueError("The field value or uploaded file did not match the intended value.")
        return True, actual_val, ""
    except Exception as exc:
        return False, actual_val, f"Interaction note: {exc}"


async def apply_to_job(
    job_id: str,
    headless: Optional[bool] = None,
    allow_submit: bool = False,
    cdp_url: Optional[str] = None,
    session_id: Optional[str] = None,
    connected_browser=None,
) -> Dict[str, Any]:
    """Stage an approved vacancy in a new tab in the candidate's connected Chrome."""
    if headless is None:
        headless = os.getenv("PLAYWRIGHT_HEADLESS", "false").lower() == "true"
    if allow_submit or ALLOW_AUTO_SUBMIT:
        return {"status": "error", "message": "Final submission is a manual user action."}

    job = get_job_by_id(job_id)
    if not job:
        return {"status": "error", "message": f"Job {job_id} not found."}

    from db.database import ApplicationSession, SessionLocal, update_application_session_status
    from modules.application_approval import approval_matches
    from modules.job_serialization import json_object
    from modules.vacancy_contract import readiness

    with SessionLocal() as approval_db:
        approved = approval_db.query(ApplicationSession).filter_by(session_id=session_id, job_id=job_id).first()
        if not approved or approved.status not in {"CLAIMED", "IN_PROGRESS"} or not approval_matches(approved.to_dict(), job, require_local_resume=True) or not readiness(job)["shortlist_ready"]:
            return {"status": "needs_reapproval", "message": "A current claimed approval is required."}
        owner_id = approved.worker_id

    if (connected_browser is None and not cdp_url) or headless:
        return {"status": "error", "message": "Staging requires your visible, logged-in Chrome session."}

    profile = load_candidate_profile()
    company_name = job.get("company", "Target Company")
    tailored_pitch = job.get("tailored_pitch") or profile.get("custom_answers", {}).get("why_join", "")
    target_url = json_object(job.get("evidence")).get("verification", {}).get("application_url") or job.get("job_url", "")
    if not target_url.startswith(("http://", "https://", "file://")):
        from modules.job_scout import resolve_official_apply_url
        target_url = resolve_official_apply_url(company_name, target_url)
    if not target_url.startswith(("http://", "https://", "file://")):
        return {"status": "error", "message": f"Target job {job_id} does not have a valid application URL: '{target_url}'"}

    from playwright.async_api import async_playwright

    playwright = None
    try:
        browser = connected_browser
        if browser is None:
            playwright = await async_playwright().start()
            try:
                browser = await playwright.chromium.connect_over_cdp(cdp_url)
            except Exception:
                return {"status": "needs_login", "message": "Your configured Chrome session is unavailable. Open it and resume."}
        if not browser.contexts:
            return {"status": "needs_login", "message": "Open a regular window in the configured Chrome session."}

        page = await browser.contexts[0].new_page()
        await page.bring_to_front()
        add_dom_log(job_id=job_id, step_number=1, step_name="Antigravity Navigation to Requisition", action_type="inspect", selector_or_agent_id="window.location", input_value=target_url, distilled_snapshot={}, result_status="success", notes=f"Connecting to live requisition: {target_url}")

        try:
            await page.goto(target_url, timeout=35000, wait_until="domcontentloaded")
            await page.wait_for_timeout(1500)
            await capture_live_frame(page, job_id)
        except Exception as e:
            print(f"[Antigravity Agent] Navigation note: {e}")

        baseline_receipt_text = await page.locator("body").inner_text()
        step_count = 1
        final_status = "PAUSED_FOR_HUMAN_REVIEW"

        for step in range(2, 9):
            step_count = step
            sec_gate = await detect_security_or_login_gate(page)
            if sec_gate:
                add_dom_log(job_id=job_id, step_number=step, step_name=f"Security Gate: {sec_gate['type']}", action_type="pause_human_review", selector_or_agent_id="security_checkpoint", input_value="", distilled_snapshot={}, result_status="paused", notes=sec_gate["reason"])
                break

            try:
                await page.evaluate(ANTIGRAVITY_STYLES_JS)
                await page.evaluate(f"() => {{ const el = document.getElementById('agy-hud-action-text'); if(el) el.innerText = 'Step {step}/8: Staging form for {company_name}...'; }}")
            except Exception:
                pass

            distilled: List[Dict[str, Any]] = []
            frame_handles: Dict[Optional[int], Any] = {None: page.main_frame}
            try:
                main_dist = await page.evaluate(DOM_DISTILLER_JS, "m-")
                for item in main_dist:
                    item["frame_idx"] = None
                distilled.extend(main_dist)
            except Exception:
                pass
            for f_idx, frame in enumerate(page.frames):
                if frame == page.main_frame:
                    continue
                frame_handles[f_idx] = frame
                try:
                    f_dist = await frame.evaluate(DOM_DISTILLER_JS, f"f{f_idx}-")
                    for item in f_dist:
                        item["frame_idx"] = f_idx
                    distilled.extend(f_dist)
                except Exception:
                    pass

            decision = heuristic_step_decision(distilled, profile, tailored_pitch, allow_submit=False)
            for act in decision.actions:
                clean_lbl = re.sub(r"[^\x00-\x7F]+", " ", act.field_label or "Element").strip()
                lease_state, pause_req = _check_session_lease(session_id, owner_id, job_id)
                if lease_state == "cancelled":
                    return {"status": "cancelled", "message": "Application ownership ended."}
                if lease_state == "needs_reapproval":
                    return {"status": "needs_reapproval", "message": "Approved profile, resume or posting changed."}
                if pause_req:
                    update_application_session_status(session_id, "NEEDS_INPUT", {"reason": "Paused by you; resume from Applications."})
                    while True:
                        with SessionLocal() as paused_db:
                            paused = paused_db.query(ApplicationSession).filter_by(session_id=session_id).one()
                            if paused.status == "CANCELLED":
                                return {"status": "cancelled"}
                            if (paused.control_action or "").startswith("RESUME:"):
                                paused.control_action = None
                                paused.status = "IN_PROGRESS"
                                paused_db.commit()
                                break
                        await asyncio.sleep(1)

                frame = frame_handles.get(act.frame_index)
                if frame is None or frame.is_detached():
                    return {"status": "needs_input", "message": "The original form frame changed. Please review it."}
                locator = frame.locator(f'[data-agent-id="{act.agent_id}"]')
                if await locator.count() != 1:
                    return {"status": "needs_input", "message": "The exact field could not be located."}

                action_ok, actual_val, note = await _execute_dom_action(page, locator, act, headless)
                add_dom_log(
                    job_id=job_id, step_number=step, step_name=f"Execute {act.action_type.title()} on {clean_lbl}",
                    action_type=act.action_type, selector_or_agent_id=f'[data-agent-id="{act.agent_id}"]',
                    input_value=str(actual_val)[:60] if actual_val else act.value, distilled_snapshot={"elements_count": len(distilled)},
                    result_status="success" if action_ok else "warning", notes=f"{clean_lbl}: {note or 'Field verified'}",
                )
                await capture_live_frame(page, job_id)
                if not action_ok:
                    return {"status": "needs_input", "message": note or "A field could not be verified."}

            if decision.page_status == "needs_human_review":
                add_dom_log(job_id=job_id, step_number=step, step_name="Antigravity Review Gate: Awaiting Human Greenlight", action_type="pause_human_review", selector_or_agent_id="[submit-button]", input_value="", distilled_snapshot=distilled[:5], result_status="paused", notes=decision.reasoning)
                await capture_live_frame(page, job_id)
                if session_id:
                    update_application_session_status(session_id, "STAGED" if decision.reasoning.startswith("Application form staged") else "NEEDS_INPUT", {"page_url": page.url, "manual_submit_required": True, "reason": decision.reasoning})
                resume_requested = False
                for _ in range(1800):
                    with SessionLocal() as state_db:
                        cur = state_db.query(ApplicationSession).filter_by(session_id=session_id).first()
                        if cur and cur.status == "CANCELLED":
                            return {"status": "cancelled", "message": "Application staging cancelled."}
                    try:
                        if cur and (cur.control_action or "").startswith("RESUME:"):
                            with SessionLocal() as resume_db:
                                resumed = resume_db.query(ApplicationSession).filter_by(session_id=session_id).one()
                                resumed.control_action = None
                                resumed.status = "IN_PROGRESS"
                                resume_db.commit()
                            resume_requested = True
                            break
                        receipt = await page.evaluate("() => document.body ? document.body.innerText.substring(0, 8000) : ''")
                        form_visible = await page.locator('input[type="email"]:visible, input[type="file"]:visible').count() > 0
                        confirmation = observed_receipt(receipt, baseline_receipt_text, form_visible, page.url, target_url)
                        if confirmation:
                            await capture_live_frame(page, job_id)
                            return {"status": "submitted", "job_id": job_id, "receipt_text": confirmation, "receipt_url": page.url, "confirmation_source": "employer_page"}
                    except Exception:
                        break
                    await asyncio.sleep(1)
                if resume_requested:
                    continue
                break

            if decision.page_status == "application_submitted":
                break
            await asyncio.sleep(1)

        update_job_status(job_id, final_status, application_steps=step_count)
        return {"status": "needs_input", "job_id": job_id, "final_status": final_status, "steps_completed": step_count}
    except Exception as exc:
        update_job_status(job_id, "PAUSED_FOR_HUMAN_REVIEW", application_steps=1)
        add_dom_log(job_id=job_id, step_number=1, step_name="Execution Exception Handled", action_type="pause_human_review", selector_or_agent_id="", input_value="", distilled_snapshot={}, result_status="paused", notes=f"Error encountered: {exc}")
        return {"status": "paused", "error": str(exc)}
    finally:
        if playwright is not None:
            await playwright.stop()


async def run_live_dom_auto_apply_batch(headless: bool = False) -> Dict[str, Any]:
    ready_jobs = get_all_jobs(status="READY_TO_APPLY")
    results = []
    for job in ready_jobs:
        results.append(await apply_to_job(job["job_id"], headless=headless))
        await asyncio.sleep(2)
    return {"status": "completed", "processed_count": len(results), "results": results}


async def apply_to_job_live(job_data_or_id: Any, headless: Optional[bool] = None) -> Dict[str, Any]:
    jid = job_data_or_id.get("job_id", "") if isinstance(job_data_or_id, dict) else str(job_data_or_id).strip()
    return await apply_to_job(jid, headless=headless)
