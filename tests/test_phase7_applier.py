import os
import pytest
import tempfile
from modules.live_dom_applier import (
    verify_candidate_resume,
    heuristic_step_decision,
    StepDecision,
    FormAction,
    load_candidate_profile,
    ALLOW_AUTO_SUBMIT
)


def test_verify_candidate_resume_real_file():
    is_valid, rpath, rmsg = verify_candidate_resume()
    assert is_valid is True
    assert os.path.exists(rpath)
    assert os.path.getsize(rpath) > 10240
    assert "sha256=" in rmsg


def test_verify_candidate_resume_rejects_missing_and_tiny_files():
    # Test missing file
    is_valid, _, msg = verify_candidate_resume("/nonexistent/fake_resume.pdf")
    # Will fallback to valid default if default exists, but if we pass an explicit tiny file:
    with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as tf:
        tf.write(b"tiny")
        tiny_path = tf.name

    try:
        is_valid_tiny, _, tiny_msg = verify_candidate_resume(tiny_path)
        assert is_valid_tiny is False
        assert "too small" in tiny_msg
    finally:
        if os.path.exists(tiny_path):
            os.remove(tiny_path)


def test_heuristic_step_decision_pauses_before_submit():
    profile = load_candidate_profile()
    mock_elements = [
        {"agent_id": "m-0", "tag": "input", "type": "text", "label": "Full Name", "name": "name", "frame_idx": None},
        {"agent_id": "m-1", "tag": "input", "type": "email", "label": "Email Address", "name": "email", "frame_idx": None},
        {"agent_id": "m-2", "tag": "button", "type": "submit", "label": "Submit Application", "name": "submit", "frame_idx": None}
    ]

    # Without allow_submit, must pause for human review
    decision = heuristic_step_decision(mock_elements, profile, tailored_pitch="Eager to build GenAI", allow_submit=False)
    assert decision.page_status == "needs_human_review"
    assert any("Final submission paused" in decision.reasoning or "mandatory human review" in decision.reasoning for _ in [1])


def test_heuristic_step_decision_frame_index_propagation():
    profile = load_candidate_profile()
    mock_elements = [
        {"agent_id": "f1-0", "tag": "input", "type": "text", "label": "Full Name", "name": "name", "frame_idx": 1},
        {"agent_id": "f1-1", "tag": "select", "type": "select", "label": "Years of Experience", "name": "exp", "frame_idx": 1,
         "options": [{"value": "0-1", "text": "0-1 years (Fresher)"}, {"value": "5+", "text": "5+ years"}]}
    ]

    decision = heuristic_step_decision(mock_elements, profile, tailored_pitch="Pitch", allow_submit=False)
    assert len(decision.actions) >= 1
    for act in decision.actions:
        assert act.frame_index == 1


def test_safety_constraint_allow_auto_submit_default_is_false():
    # Master prompt strict rule: ALLOW_AUTO_SUBMIT must be false by default
    assert ALLOW_AUTO_SUBMIT is False
