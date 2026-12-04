import urllib.request
import json
import time

base = "http://34.59.2.73"

endpoints = [
    "/api/walkins",
    "/api/dashboard/overview",
    "/api/dashboard/jobs?scope=shortlist&page=1&page_size=5",
    "/api/candidate_profile",
    "/api/stats"
]

for ep in endpoints:
    url = base + ep
    t0 = time.time()
    try:
        req = urllib.request.urlopen(url, timeout=30)
        dur = round(time.time() - t0, 3)
        body = req.read().decode("utf-8")
        data = json.loads(body)
        total = data.get("total") if isinstance(data, dict) else len(data) if isinstance(data, list) else "N/A"
        print(f"SUCCESS {ep} -> HTTP {req.getcode()} ({dur}s) | Total: {total}")
    except Exception as e:
        dur = round(time.time() - t0, 3)
        print(f"FAILED {ep} -> ({dur}s) {e}")

print("\n--- Testing Main Page ---")
try:
    html = urllib.request.urlopen(base + "/", timeout=10).read().decode("utf-8")
    print(f"Main Page 200 OK! Length: {len(html)}")
    print("Contains 'Walk-In Drives':", "Walk-In Drives" in html)
    print("Contains 'walkin-section':", "walkin-section" in html)
except Exception as e:
    print("Main Page error:", e)
