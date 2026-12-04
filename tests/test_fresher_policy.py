import pytest
from modules.opportunity_policy import assess_opportunity, access_evidence

PROFILE={'core_skills':['Python','PyTorch','LangGraph','SQL'], 'career_preferences':{'years_of_experience':0.5},
         'education':{'degree':'B.Tech Artificial Intelligence','year':'2024'}}
BASE={'job_id':'role-one','title':'AI Engineer','company':'Example','job_url':'https://example.com/jobs/123',
      'location':'Hyderabad, India','description_source':'ats_api','availability_status':'OPEN'}
DESCRIPTION='Build and evaluate machine learning applications with Python and PyTorch. Develop practical model experiments and work with our engineers to deploy tested AI features. Document your results and collaborate with the product team. '


def assess(requirement='', **patch):
    return assess_opportunity({**BASE,'description':DESCRIPTION+requirement,**patch},PROFILE)


@pytest.mark.parametrize('requirement',[
    'Minimum 2 years of Python experience required.',
    'At least three years of industry experience required. You will mentor interns.',
    '18 months of professional AI experience required.',
    '2–4 years of experience building machine learning systems.',
    '1.5 years of Python development experience is mandatory.',
    'Minimum two years developing machine learning software.',
    'Experience: 5+ years. Freshers work in your team.',
])
def test_senior_requirements_always_defeat_title_and_structured_range(requirement):
    result=assess(requirement,title='Junior AI Engineer',experience_range_raw='0-1 Years')
    assert result['status']=='INELIGIBLE'
    assert result['minimum_experience']>1


def test_unknown_experience_is_not_zero():
    result=assess()
    assert result['status']=='NEEDS_REVIEW'
    assert result['minimum_experience'] is None


@pytest.mark.parametrize('requirement',['Fresh graduates welcome.','No prior experience required.','0-1 years of experience.','0–2 years of experience.','Up to 1 year of experience.'])
def test_explicit_entry_criteria_with_skills_and_india_access(requirement):
    assert assess(requirement)['status']=='ELIGIBLE'


def test_one_year_requirement_exceeds_saved_half_year():
    assert assess('Minimum 1 year of professional experience required.')['status']=='NEEDS_REVIEW'


def test_preferred_experience_does_not_become_mandatory():
    result=assess('Fresh graduates welcome.\nPreferred qualifications:\n3 years of Python experience.\nResponsibilities:\nBuild AI models.')
    assert result['status']=='ELIGIBLE'


def test_company_history_is_not_candidate_tenure():
    assert assess('Fresh graduates welcome. Our team has 10 years of combined experience.')['status']=='ELIGIBLE'


@pytest.mark.parametrize('requirement',[
    'Fresh graduates welcome. A PhD in computer science is required.',
    'Fresh graduates welcome. Must be currently enrolled in a degree program.',
    'Only 2026 graduates are eligible. Fresh graduates welcome.',
])
def test_academic_requirements_are_checked(requirement):
    assert assess(requirement)['status']=='INELIGIBLE'


def test_bachelors_alternative_is_allowed():
    assert assess("Fresh graduates welcome. Bachelor's or Master's degree required.")['status']=='ELIGIBLE'


def test_preferred_degree_section_is_optional():
    assert assess('Fresh graduates welcome.\nPreferred qualifications:\nPhD in machine learning.\nResponsibilities:\nBuild AI tools.')['status']=='ELIGIBLE'


def test_bare_years_under_experience_heading_are_not_dropped():
    assert assess('Fresh graduates welcome.\nExperience:\n2+ years.')['status']=='INELIGIBLE'


def test_required_skill_gap_is_reviewed_not_invented():
    result=assess('Fresh graduates welcome. Kubernetes is required.')
    assert result['status']=='NEEDS_REVIEW'
    assert result['required_skill_gaps']==['Kubernetes']
    assert 'Kubernetes' not in result['matched_skills']


def test_generic_support_role_is_not_an_ai_engineer():
    assert assess('Fresh graduates welcome.',title='Product Support Engineering Intern')['status']=='INELIGIBLE'


@pytest.mark.parametrize('title', [
    'IN_Senior Associate_Gen AI', 'Vice President, Full-Stack Engineer (AI Hub)',
    'Technical Marketer Intern', 'PreSales Solutions Consultant - Enterprise AI',
    'Growth Engineer Intern',
])
def test_unrelated_and_senior_titles_cannot_pass_on_ai_company_copy(title):
    assert assess('Fresh graduates welcome.', title=title)['status'] == 'INELIGIBLE'


def test_yoe_and_experience_range_qualifiers():
    assert assess('Required: 2+ YOE.')['status'] == 'INELIGIBLE'
    assert assess('1 -3+ years of Python experience.')['minimum_experience'] == 1


def test_legacy_curated_claims_are_not_verified():
    assert assess('Fresh graduates welcome.',job_id='intl_fake')['status']=='NEEDS_REVIEW'


def test_expired_official_deadline_is_excluded():
    assert assess('Fresh graduates welcome.',evidence={'valid_through':'2020-01-01'})['status']=='INELIGIBLE'


@pytest.mark.parametrize(('location','text','status','remote','visa'),[
    ('Remote, India','Work remotely from India.','ELIGIBLE','remote_india','UNKNOWN'),
    ('Remote worldwide','Work from anywhere.','ELIGIBLE','remote_worldwide','UNKNOWN'),
    ('Remote, US only','Remote US only.','INELIGIBLE','remote_region_locked','UNKNOWN'),
    ('Berlin, Germany','Visa sponsorship is available.','ELIGIBLE','onsite','YES'),
    ('Berlin, Germany','Visa sponsorship may be available.','NEEDS_REVIEW','unknown','UNKNOWN'),
    ('London, UK','No visa sponsorship.','INELIGIBLE','onsite','NO'),
    ('Remote, APAC','Remote role.','NEEDS_REVIEW','remote_unspecified','UNKNOWN'),
    ('Remote worldwide','Work from anywhere. US citizens only.','INELIGIBLE','remote_region_locked','UNKNOWN'),
])
def test_access_requires_explicit_candidate_geography(location,text,status,remote,visa):
    result=access_evidence({'location':location,'description':text})
    assert (result['status'],result['remote_type'],result['visa_sponsorship'])==(status,remote,visa)
