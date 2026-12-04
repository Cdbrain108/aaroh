"""Bind approval to the candidate, resume, source content and posting URL."""
from modules.candidate import load_candidate_profile, profile_hash, resume_metadata
from modules.vacancy_contract import content_digest
import copy
import re


def approval_snapshot(job, require_local_resume=False):
    profile = load_candidate_profile()
    try:
        resume_hash = resume_metadata(profile=profile)['sha256']
    except (ValueError, OSError):
        resume_hash = profile.get('documents', {}).get('resume_sha256', '')
        if require_local_resume or not re.fullmatch(r'[a-f0-9]{64}',resume_hash):
            raise ValueError('Record the selected resume checksum on the PC before cloud approval.')
    portable = copy.deepcopy(profile)
    portable.setdefault('documents', {}).pop('resume_path', None)
    portable['documents']['resume_sha256'] = resume_hash
    return {'approved_profile_hash': profile_hash(portable),
            'approved_content_hash': content_digest(job.get('description')),
            'approved_resume_sha256': resume_hash,
            'approved_url': job.get('job_url'), 'approved_by': 'candidate'}


def approval_matches(session, job, require_local_resume=False):
    try:
        current = approval_snapshot(job, require_local_resume=require_local_resume)
        if session.get('approved_by') == 'candidate_prefill':
            from modules.vacancy_contract import requested_form_url
            current['approved_url'] = requested_form_url(job)
    except (ValueError, OSError):
        return False
    return all(session.get(key) and session.get(key) == current[key] for key in current if key != 'approved_by')
