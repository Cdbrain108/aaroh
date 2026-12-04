import pytest
from modules.visa_remote_detector import analyze_visa_and_remote

def test_positive_visa_sponsorship_detection():
    text = "We are hiring a Generative AI Engineer. Visa sponsorship is available for qualified international candidates."
    res = analyze_visa_and_remote(title="AI Engineer", text=text, location="London, UK")
    assert res.visa_sponsorship == "YES"
    assert "visa sponsorship is available" in res.visa_evidence.lower()
    assert res.is_accessible_to_candidate is True

def test_negative_visa_sponsorship_defeats_positive():
    text = "Relocation assistance provided, but no visa sponsorship is available. US citizens only."
    res = analyze_visa_and_remote(title="Junior ML Engineer", text=text, location="New York, USA")
    assert res.visa_sponsorship == "NO"
    assert "no visa sponsorship" in res.visa_evidence.lower()
    # Negative visa beats positive relocation in access determination unless worldwide remote
    assert res.remote_type == "remote_region_locked" or res.remote_type == "onsite"

def test_worldwide_remote_accessible_to_india():
    text = "We are an asynchronous team building LLM tools. 100% remote worldwide. Work from anywhere."
    res = analyze_visa_and_remote(title="LLM Engineer", text=text, location="Remote")
    assert res.remote_type == "remote_worldwide"
    assert res.is_accessible_to_candidate is True

def test_region_locked_remote_inaccessible_to_india():
    text = "Senior Agent Developer. Remote (US only). Must reside in the United States."
    res = analyze_visa_and_remote(title="Agent Developer", text=text, location="Remote - US")
    assert res.remote_type == "remote_region_locked"
    assert res.is_accessible_to_candidate is False

def test_unknown_visa_stays_unknown():
    text = "Looking for a Python AI engineer with PyTorch and FastAPI experience. Great benefits and 401k."
    res = analyze_visa_and_remote(title="Python AI Engineer", text=text, location="Austin, TX")
    assert res.visa_sponsorship == "UNKNOWN"
    assert res.visa_evidence is None
    # UNKNOWN is never treated as YES
    assert res.visa_sponsorship != "YES"
