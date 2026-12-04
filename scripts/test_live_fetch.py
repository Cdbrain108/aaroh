import urllib.request
import re

urls = [
    'https://job-boards.greenhouse.io/slice/jobs/7966180',
    'https://jobs.ashbyhq.com/sarvam.ai',
    'https://www.observe.ai/position?gh_jid=5432596008',
    'https://bhashini.gov.in/en/careers/ai-intern-apply'
]

for u in urls:
    try:
        req = urllib.request.Request(u, headers={'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36'})
        with urllib.request.urlopen(req, timeout=8) as res:
            body = res.read().decode('utf-8', errors='ignore')
            ashby_links = re.findall(r'/sarvam\.ai/[a-f0-9\-]+', body)
            closed_kw = [k for k in ['no longer available', 'closed', 'expired', 'not accepting', 'error'] if k in body.lower()]
            print(f"URL: {u}")
            print(f"  Status: {res.status} | Closed flags: {closed_kw}")
            if ashby_links:
                print(f"  Found real Ashby job URLs: {set(ashby_links)}")
    except Exception as e:
        print(f"URL: {u} -> Error: {e}")
