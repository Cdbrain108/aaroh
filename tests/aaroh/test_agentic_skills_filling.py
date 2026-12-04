"""Tests for comma-separated skills filling, tag inputs, radios, iframes, LLM prompts, and CDP safety."""
from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest

from aaroh.agentic_applier import (
    ALLOW_AUTO_SUBMIT,
    QuestionAnswerItem,
    build_agentic_candidate_context,
    plan_agentic_step,
    run_agentic_application,
    setup_chrome_with_cdp,
    solve_unseen_questions_agentic,
)
from aaroh.models import EligibilityBucket, ProfileInput
from aaroh.storage import AarohLedger
from modules.live_dom_applier import ALLOW_AUTO_SUBMIT as LIVE_ALLOW_AUTO_SUBMIT
from modules.live_dom_applier import heuristic_step_decision, load_candidate_profile
from modules.staging_checks import _FormHtmlParser, experience_option, format_skills_csv


def _sample_ledger_and_ctx() -> tuple[AarohLedger, dict[str, Any]]:
    ledger = AarohLedger(":memory:")
    profile = ProfileInput(
        resume_text="Built Multi-Agent RAG with LangGraph, FAISS, Qdrant, FastAPI, Python, Docker, and MCP.",
        roles=["Associate GenAI Engineer"],
        skills=["Python", "PyTorch", "LangGraph", "RAG", "FastAPI", "FAISS", "Docker", "MCP"],
        locations=["Bengaluru"],
        max_experience_years=1.0,
        portfolio_projects=[
            {
                "name": "Artha Lens",
                "tech_stack": "LangGraph, FAISS, FastAPI, Python",
                "impact_summary": "11-agent financial research workflow with FAISS retrieval.",
            }
        ],
    )
    ledger.save_profile(profile)
    job = {
        "job_id": "lever:aster:skills-1",
        "title": "Associate GenAI Engineer",
        "company": "Aster AI",
        "description": "Build LangGraph RAG pipelines, FastAPI services, Docker containers, and MCP servers.",
        "breakdown": {
            "eligibility": EligibilityBucket.ELIGIBLE.value,
            "matched_skills": ["Python", "LangGraph", "RAG", "FastAPI", "MCP"],
            "matching_projects": ["Artha Lens"],
            "tailored_pitch": "Built Artha Lens multi-agent LangGraph retrieval workflow.",
        },
    }
    ctx = build_agentic_candidate_context(ledger, job)
    return ledger, ctx


def test_comma_separated_skills_filling_all_variants_and_exclusions():
    ledger, ctx = _sample_ledger_and_ctx()
    assert "candidate" in ctx and "skills" in ctx["candidate"]
    expected_csv = format_skills_csv(
        ctx["job"]["matched_skills"],
        ctx["skills"],
        resume_text=ctx["resume_text"],
        limit=12,
    )
    assert expected_csv == "Python, LangGraph, RAG, FastAPI, MCP, PyTorch, FAISS, Docker"

    skill_labels = [
        ("m-1", "Skills", "skills"),
        ("m-2", "Technical Skills", "tech_skills"),
        ("m-3", "Core Skills", "core_skills"),
        ("m-4", "Key Skills", "key_skills"),
        ("m-5", "Programming Languages", "languages"),
        ("m-6", "Tech Stack", "tech_stack"),
        ("m-7", "Tools & Frameworks", "tools_frameworks"),
        ("m-8", "Keywords", "keywords"),
    ]
    distilled = [
        {
            "agent_id": aid,
            "tag": "input",
            "type": "text",
            "label": lbl,
            "question_text": lbl,
            "section": "Technical Profile",
            "name": name,
            "id": name,
            "value": "",
            "is_required": True,
            "options": [],
        }
        for aid, lbl, name in skill_labels
    ]
    distilled.append({
        "agent_id": "m-9",
        "tag": "input",
        "type": "number",
        "label": "Years of experience with Python",
        "question_text": "How many years of experience do you have with Python?",
        "section": "Screening",
        "name": "python_years",
        "id": "python_years",
        "value": "",
        "is_required": True,
        "options": [],
    })
    distilled.append({
        "agent_id": "m-10",
        "tag": "input",
        "type": "text",
        "label": "Add Skills",
        "question_text": "Key Skills",
        "section": "Technical Profile",
        "name": "skill_tags",
        "id": "skill_tags",
        "placeholder": "Type skill and press Enter",
        "class_name": "tagify-input",
        "is_tag_input": True,
        "value": "",
        "is_required": True,
        "options": [],
    })

    plan = asyncio.run(plan_agentic_step(distilled, ctx, ledger))
    by_id = {act["agent_id"]: act for act in plan["actions"]}
    for aid, _, _ in skill_labels:
        assert by_id[aid]["action_type"] == "fill"
        assert by_id[aid]["value"] == expected_csv

    assert by_id["m-10"]["action_type"] == "fill_tags"
    assert by_id["m-10"]["value"] == expected_csv
    # Numeric experience question must NOT receive skills CSV
    assert by_id["m-9"]["value"] != expected_csv
    assert by_id["m-9"]["value"].replace(".", "").isdigit()
    ledger.close()


def test_llm_router_prompt_enforces_csv_skills_and_normalizes_bullets(monkeypatch):
    ledger, ctx = _sample_ledger_and_ctx()
    captured_payload: dict[str, Any] = {}

    async def _fake_route_task(self, *, task, data_class, payload, schema_cls, fallback_fn, **kwargs):
        captured_payload["task"] = task
        captured_payload["payload"] = payload
        captured_payload["schema"] = schema_cls.model_json_schema()
        return {
            "route_alias": "groq_primary",
            "output": schema_cls(
                answers=[
                    QuestionAnswerItem(
                        agent_id="u-1",
                        section="Skills",
                        question="List your primary tools and technologies",
                        answer="- Python\n- PyTorch\n- LangGraph\n- FastAPI",
                        source="llm_router",
                    ),
                    QuestionAnswerItem(
                        agent_id="u-2",
                        section="Screening",
                        question="What motivates you to apply?",
                        answer="Excited to build LangGraph and RAG systems with Aster AI.",
                        source="llm_router",
                    ),
                ]
            ),
        }

    monkeypatch.setattr("aaroh.agentic_applier.TaskModelRouter.route_task", _fake_route_task)
    unseen = [
        {"agent_id": "u-1", "tag": "textarea", "type": "textarea", "label": "Primary tools and technologies", "question_text": "List your primary tools and technologies", "section": "Skills", "name": "tools", "id": "tools", "is_required": True, "options": []},
        {"agent_id": "u-2", "tag": "textarea", "type": "textarea", "label": "What motivates you to apply?", "question_text": "What motivates you to apply?", "section": "Screening", "name": "motivation", "id": "motivation", "is_required": True, "options": []},
    ]
    solved = asyncio.run(solve_unseen_questions_agentic(unseen, ctx, ledger))

    assert "comma-separated" in captured_payload["payload"]["instructions"].lower()
    assert captured_payload["payload"]["preferred_skills_csv"].startswith("Python, LangGraph")
    assert "comma-separated" in str(captured_payload["schema"]).lower()
    assert solved["u-1"].answer == "Python, PyTorch, LangGraph, FastAPI"
    assert solved["u-1"].source == "llm_router"
    assert "LangGraph" in solved["u-2"].answer
    ledger.close()


def test_form_html_parser_tables_wrapped_labels_radios_and_sections():
    ledger, ctx = _sample_ledger_and_ctx()
    html = """
    <form>
      <section>
        <h2>Candidate Details &amp; Skills</h2>
        <table>
          <tr><th>Key Skills</th><td><input type="text" name="skills" required /></td></tr>
          <tr><th>CGPA</th><td><input type="number" name="cgpa" /></td></tr>
        </table>
        <label>LinkedIn URL <input type="url" name="linkedin" /></label>
        <label>Notice Period</label><input type="text" name="notice" />
        <label for="exp">Years of Experience</label>
        <select id="exp" name="exp" required>
          <option value="">Select</option>
          <option value="0-1">0-1 years</option>
          <option value="2-5">2-5 years</option>
        </select>
      </section>
      <fieldset>
        <legend>Are you legally authorized to work in India?</legend>
        <label><input type="radio" name="work_auth" value="yes" /> Yes</label>
        <label><input type="radio" name="work_auth" value="no" /> No</label>
      </fieldset>
      <fieldset>
        <legend>Do you require visa sponsorship?</legend>
        <label><input type="radio" name="visa" value="yes" /> Yes</label>
        <label><input type="radio" name="visa" value="no" /> No</label>
      </fieldset>
      <button type="submit">Submit Application</button>
    </form>
    """
    parser = _FormHtmlParser()
    parser.feed(html)
    plan = asyncio.run(plan_agentic_step(parser.elements, ctx, ledger))
    assert ALLOW_AUTO_SUBMIT is False
    assert plan["submit_present"] is True
    assert plan["page_status"] == "needs_human_review"

    qa_by_q = {item["question"]: item["answer"] for item in plan["answered"]}
    assert qa_by_q["Key Skills"] == ctx["skills_csv"]
    assert qa_by_q["CGPA"] == "8.87"
    assert "linkedin.com" in qa_by_q["LinkedIn URL"]
    assert "Immediate" in qa_by_q["Notice Period"]
    assert qa_by_q["Years of Experience"] == "0-1"
    assert qa_by_q["Are you legally authorized to work in India?"] == "Yes"
    assert qa_by_q["Do you require visa sponsorship?"] == "No"
    ledger.close()


def test_live_dom_heuristic_and_experience_option_fresher_handling():
    assert LIVE_ALLOW_AUTO_SUBMIT is False
    assert experience_option([{"text": "1-3 years", "value": "1-3"}, {"text": "0-1 years", "value": "0-1"}], 1.0) == "0-1"
    assert experience_option([{"text": "Fresher", "value": "fresher"}, {"text": "2+ years", "value": "2+"}], 1.0) == "fresher"

    profile = load_candidate_profile()
    profile["matched_skills"] = ["Python", "LangGraph", "RAG", "FastAPI"]
    elements = [
        {"agent_id": "d-1", "tag": "input", "type": "text", "label": "Technical Skills", "name": "skills", "frame_idx": None},
        {"agent_id": "d-2", "tag": "input", "type": "text", "label": "Tech Stack", "name": "stack", "placeholder": "Type and press Enter", "is_tag_input": True, "frame_idx": 1},
        {"agent_id": "d-3", "tag": "input", "type": "number", "label": "CGPA", "name": "cgpa", "frame_idx": None},
        {"agent_id": "d-4", "tag": "select", "type": "select", "label": "Experience", "name": "exp", "frame_idx": None, "options": [{"text": "0-1 years", "value": "0-1"}, {"text": "3-5 years", "value": "3-5"}]},
        {"agent_id": "d-5", "tag": "button", "type": "submit", "label": "Submit Application", "name": "submit", "frame_idx": None},
    ]
    dec = heuristic_step_decision(elements, profile, tailored_pitch="Built RAG systems", allow_submit=False)
    assert dec.page_status == "needs_human_review"
    acts = {a.agent_id: a for a in dec.actions}
    assert acts["d-1"].action_type == "fill" and acts["d-1"].value.startswith("Python, LangGraph, RAG, FastAPI")
    assert acts["d-2"].action_type == "fill_tags" and acts["d-2"].frame_index == 1
    assert acts["d-3"].value == "8.87"
    assert acts["d-4"].value == "0-1"
    assert "d-5" not in acts


def test_setup_chrome_cdp_handles_active_endpoint_cleanly(monkeypatch):
    monkeypatch.setattr("aaroh.agentic_applier.cdp_is_alive", lambda url: True)
    res = asyncio.run(setup_chrome_with_cdp())
    assert res["status"] == "already_running"
    assert "9222" in res["cdp_url"]


def test_playwright_end_to_end_main_frame_iframe_tags_radios_resume_never_submits(tmp_path: Path):
    pytest.importorskip("playwright.async_api")
    ledger, ctx = _sample_ledger_and_ctx()
    assert ctx["resume_path"] and Path(ctx["resume_path"]).is_file()

    iframe_html = tmp_path / "iframe_questions.html"
    iframe_html.write_text(
        """<!doctype html><html><body>
        <section>
          <h2>Additional Screening</h2>
          <label for="if_skills">Frameworks &amp; Tools</label>
          <input id="if_skills" name="frameworks" type="text" />
          <label for="if_why">Why do you want to join?</label>
          <textarea id="if_why" name="why_join"></textarea>
          <label for="if_proj">Describe your relevant AI project</label>
          <textarea id="if_proj" name="ai_project"></textarea>
        </section>
        </body></html>""",
        encoding="utf-8",
    )
    main_html = tmp_path / "application.html"
    main_html.write_text(
        f"""<!doctype html><html><body>
        <form onsubmit="window.__submitted = true; return false;">
          <section>
            <h2>Personal Info &amp; Links</h2>
            <label for="fn">Full Name</label><input id="fn" name="full_name" type="text" required />
            <label for="em">Email</label><input id="em" name="email" type="email" required />
            <label for="li">LinkedIn</label><input id="li" name="linkedin" type="url" />
            <label for="gh">GitHub</label><input id="gh" name="github" type="url" />
            <label for="pf">Portfolio</label><input id="pf" name="portfolio" type="url" />
            <label for="cg">CGPA</label><input id="cg" name="cgpa" type="number" step="0.01" />
            <label for="np">Notice Period</label><input id="np" name="notice" type="text" />
            <label for="ctc">Expected CTC</label><input id="ctc" name="expected_ctc" type="text" />
            <label for="res">Resume PDF</label><input id="res" name="resume" type="file" style="opacity:0;width:1px;height:1px;" />
          </section>
          <section>
            <h2>Technical Skills</h2>
            <label for="sk">Core Skills</label><input id="sk" name="skills" type="text" />
            <div class="tagify">
              <label for="tag_sk">Key Skills Tags</label>
              <div id="chips"></div>
              <input id="tag_sk" name="skill_tags" class="tagify-input" placeholder="Type skill and press Enter" type="text" />
            </div>
          </section>
          <section>
            <h2>Eligibility</h2>
            <label for="exp">Years of Experience</label>
            <select id="exp" name="experience">
              <option value="">Choose</option>
              <option value="0-1">0-1 years</option>
              <option value="2-5">2-5 years</option>
            </select>
            <label for="rel">Willing to relocate?</label>
            <select id="rel" name="relocation">
              <option value="">Choose</option>
              <option value="yes">Yes</option>
              <option value="no">No</option>
            </select>
            <fieldset>
              <legend>Work Authorization in India</legend>
              <label><input type="radio" name="work_auth" value="yes" /> Yes</label>
              <label><input type="radio" name="work_auth" value="no" /> No</label>
            </fieldset>
            <fieldset>
              <legend>Require Visa Sponsorship?</legend>
              <label><input type="radio" name="visa" value="yes" /> Yes</label>
              <label><input type="radio" name="visa" value="no" /> No</label>
            </fieldset>
          </section>
          <iframe src="{iframe_html.as_uri()}" width="600" height="300"></iframe>
          <button id="submit_btn" type="submit" onclick="window.__submitted = true;">Submit Application</button>
        </form>
        <script>
          const tagInput = document.getElementById('tag_sk');
          const chips = document.getElementById('chips');
          tagInput.addEventListener('keydown', (e) => {{
            if (e.key === 'Enter' && tagInput.value.trim()) {{
              e.preventDefault();
              const span = document.createElement('span');
              span.className = 'chip';
              span.textContent = tagInput.value.trim();
              chips.appendChild(span);
              tagInput.value = '';
            }}
          }});
        </script>
        </body></html>""",
        encoding="utf-8",
    )

    res = asyncio.run(
        run_agentic_application(
            ledger,
            job_id="test-pw-skills-1",
            url=main_html.as_uri(),
            title="Associate GenAI Engineer",
            company="Aster AI",
            headless=True,
            allow_test_file=True,
            override_ctx=ctx,
        )
    )

    assert res["status"] == "staged_for_review"
    assert res["allow_auto_submit"] is False
    assert res["filled_count"] >= 15
    assert Path(tmp_path / "application.html").exists()

    qa = res["answered_questions"]
    assert all({"section", "question", "answer", "source"} <= set(item.keys()) for item in qa)
    by_q = {item["question"]: item["answer"] for item in qa}
    assert by_q["Core Skills"] == ctx["skills_csv"]
    assert by_q["Key Skills Tags"] == ctx["skills_csv"]
    assert by_q["Frameworks & Tools"] == ctx["skills_csv"]
    assert by_q["Years of Experience"] == "0-1"
    assert by_q["Willing to relocate?"] == "yes"
    assert by_q["Work Authorization in India"] == "Yes"
    assert by_q["Require Visa Sponsorship?"] == "No"
    assert by_q["CGPA"] == "8.87"
    assert Path(ctx["resume_path"]).name in by_q["Resume PDF"]
    assert "Aster AI" in by_q["Why do you want to join?"]
    assert "Artha Lens" in by_q["Describe your relevant AI project"]

    telemetry = ledger.list_telemetry(run_id="agentic-apply", limit=5)
    assert telemetry and telemetry[0]["status_class"] == "staged_for_review"
    ledger.close()
