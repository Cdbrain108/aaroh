"""Clearly fictional, isolated fixtures with explicit verification provenance."""
from datetime import datetime, timezone
from modules.posting_verifier import make_verification


def verified_job(**patch):
    now = datetime.now(timezone.utc).isoformat()
    job = {'job_id':'fixture-role', 'company':'Fixture Small Company', 'title':'AI Engineer',
           'job_url':'https://example.com/jobs/fixture-role', 'location':'India',
           'description':'Fresh graduates welcome. Build AI applications with Python and SQL. ' * 5,
           'description_source':'page_fetch', 'lead_only':False, 'availability_status':'OPEN',
           'status':'DISCOVERED', **patch}
    if 'job_id' in patch and 'job_url' not in patch:
        job['job_url'] = 'https://example.com/jobs/' + job['job_id']
    result = {'state':job['availability_status'],'identity_verified':True, 'single_posting':True, 'application_route_verified':True,
              'title':job['title'],'company':job['company'],'application_url':job['job_url']+'/apply',
              'reason':'Isolated fixture captured an application route.'}
    job['evidence'] = {'employer':{'name':job['company'],'source_url':'https://example.com/about',
                        'observed_at':now,'quote':'Private employer with 11–50 employees.',
                        'category':'private','employee_count_max':50},
                       'verification':make_verification(job,result)}
    return job
