"""Evidence-based eligibility for the saved candidate. No network or database writes."""
from __future__ import annotations

import html
import re
from datetime import datetime, timezone
from functools import lru_cache
from html.parser import HTMLParser
from urllib.parse import urlsplit

from modules.job_serialization import json_object, string_list

POLICY_VERSION = 'fresher-evidence-v3'
AI_DOMAIN = re.compile(r'\b(ai|ml|llms?|genai|generative ai|artificial intelligence|machine learning|deep learning|nlp|computer vision|rag|agentic|langgraph|neural|data scien\w*)\b', re.I)
ENTRY = re.compile(r'\b(freshers?|new grad\w*|fresh graduat\w*|entry[- ]level|intern(?:ship)?|trainee|apprentice|no (?:prior |professional )?experience(?: required)?|zero experience)\b', re.I)
SENIOR = re.compile(r'\b(senior|sr\.?|staff|principal|lead|manager|director|head of|chief|architect|vice[- ]president|[aes]?vp|mid[- ](?:level|senior))\b|\b(?:engineer|developer|sde|swe|mle|scientist|analyst)\s*(?:[-–—]\s*)?(?:ii|iii|iv|v|[2-9])\b', re.I)
NON_TECHNICAL = re.compile(r'\b(?:marketers?|pre[- ]?sales|sales|growth (?:engineer|associate|intern)|account (?:executive|management)|customer success|recruit(?:er|ing|ment)|finance (?:analyst|intern)|copywriter|technical writer|brand ambassador)\b', re.I)
INDIA = re.compile(r'\b(india|hyderabad|bengaluru|bangalore|pune|mumbai|delhi|noida|gurugram|gurgaon|chennai|indore|kolkata|ahmedabad|kochi|coimbatore|jaipur|lucknow|chandigarh|nagpur|bhopal|trivandrum|thiruvananthapuram|kerala|karnataka|telangana|maharashtra|tamil nadu|uttar pradesh|pan-india|anywhere in india)\b', re.I)
FOREIGN = re.compile(r'\b(usa|united states|united kingdom|uk|canada|germany|france|singapore|japan|tokyo|dubai|uae|abu dhabi|australia|london|europe|emea|us only|us-based|ireland|netherlands|sweden|switzerland|remote|worldwide)\b', re.I)
OPTIONAL = re.compile(r'\b(preferred|preferably|desirable|nice[- ]to[- ]have|optional|bonus|a plus|good to have)\b', re.I)
MANDATORY = re.compile(r'\b(required|must|minimum|at least|essential|mandatory|need to have)\b', re.I)
ALIASES = {
    'Python': ['python', 'python3'], 'PyTorch': ['pytorch', 'torch'],
    'TensorFlow': ['tensorflow'], 'LangGraph': ['langgraph'], 'LangChain': ['langchain'],
    'Model Context Protocol (MCP)': ['model context protocol', 'mcp'], 'FastMCP': ['fastmcp'],
    'CrewAI': ['crewai'], 'AutoGen': ['autogen'],
    'Retrieval-Augmented Generation (RAG)': ['rag', 'retrieval augmented generation', 'retrieval-augmented generation'],
    'LoRA / QLoRA Fine-Tuning': ['lora', 'qlora', 'peft'], 'Transformers': ['transformers', 'hugging face'],
    'Prompt Engineering': ['prompt engineering'], 'Scikit-Learn': ['scikit-learn', 'sklearn'],
    'Google Cloud Platform': ['google cloud', 'gcp'], 'Microsoft Azure AI Foundry': ['azure ai foundry', 'microsoft foundry'],
    'SQL': ['sql'], 'OpenCV': ['opencv'], 'YOLOv5': ['yolov5'], 'FastAPI': ['fastapi'],
}


class _Text(HTMLParser):
    def __init__(self):
        super().__init__(); self.parts = []; self.hidden = 0

    def handle_starttag(self, tag, attrs):
        if tag in {'script', 'style'}: self.hidden += 1
        if tag in {'p', 'div', 'br', 'li', 'h1', 'h2', 'h3', 'h4'}: self.parts.append('\n')

    def handle_endtag(self, tag):
        if tag in {'script', 'style'}: self.hidden = max(0, self.hidden - 1)
        if tag in {'p', 'div', 'li'}: self.parts.append('\n')

    def handle_data(self, data):
        if not self.hidden: self.parts.append(data)


@lru_cache(maxsize=512)
def _plain_text_str(raw: str) -> str:
    parser = _Text(); parser.feed(html.unescape(raw))
    return re.sub(r'[ \t]+', ' ', ''.join(parser.parts)).strip()


def plain_text(value):
    return _plain_text_str(str(value or ''))


def clauses(text):
    return [x.strip(' •-\t') for x in re.split(r'\n+|;|(?<=[.!?])\s+', text) if x.strip()]


def skill_match(text, skill):
    return any(re.search(r'(?<!\w)' + re.escape(alias) + r'(?!\w)', text, re.I)
               for alias in ALIASES.get(skill, [skill]))


def experience_evidence(job):
    found = []
    structured = job.get('experience_range_raw') or job.get('experience_range') or json_object(job.get('evidence')).get('experience_range')
    sections = [('structured', str(structured or '')), ('title', str(job.get('title') or '')),
                ('description', plain_text(job.get('description')))]
    words = {'zero': '0', 'one': '1', 'two': '2', 'three': '3', 'four': '4', 'five': '5', 'six': '6', 'seven': '7', 'eight': '8', 'nine': '9', 'ten': '10'}
    pattern = re.compile(r'(?P<low>\d+(?:\.\d+)?)\s*\+?\s*(?:(?:-|to)\s*(?P<high>\d+(?:\.\d+)?)\s*\+?\s*)?(?P<unit>years?|yrs?|yoe|months?|mos?)\b', re.I)
    for source, text in sections:
        optional_section = False
        experience_section = False
        for quote in clauses(text):
            if re.search(r'^(?:preferred|desirable|nice.to.have|optional)(?: qualifications?| requirements?| skills?)?:?$', quote, re.I):
                optional_section = True
                continue
            if re.search(r'^(?:minimum|required|essential|basic|responsibilities|what you|about you|qualifications)', quote, re.I):
                optional_section = False
            if re.fullmatch(r'(?:work |professional |skills (?:and|&) )?experience:?|experience requirements:?', quote, re.I):
                experience_section = True
                continue
            normalized = re.sub(r'(?<=\d)-(?=(?:years?|months?)\b)', ' ', quote.replace('–', '-').replace('—', '-').replace('‑', '-'), flags=re.I)
            normalized = re.sub(r'\b(' + '|'.join(words) + r')\b', lambda m: words[m[0].lower()], normalized, flags=re.I)
            if (optional_section or OPTIONAL.search(quote)) and not MANDATORY.search(quote): continue
            for match in pattern.finditer(normalized):
                if source == 'description':
                    # Duration/heritage of a company, degree or project is not candidate tenure.
                    tenure = re.search(r'\b(experience|exp|worked|working|expertise|building|developing|deploying|programming|engineering|development)\b', quote, re.I)
                    if not tenure and match['unit'].lower() != 'yoe' and not experience_section and not (MANDATORY.search(quote) and not re.search(r'\b(degree|course|program|diploma)\b', quote,re.I)): continue
                    if re.search(r'\b(founded|established|company has|our team has|combined experience|collective experience)\b', quote, re.I) and not MANDATORY.search(quote): continue
                low = float(match['low']); high = float(match['high']) if match['high'] else low
                if match['unit'].lower().startswith(('month', 'mo')): low /= 12; high /= 12
                if re.search(r'\b(up to|less than|under|maximum|freshers? to)\s*$', normalized[:match.start()], re.I): low = 0.0
                found.append({'minimum': low, 'maximum': high, 'quote': quote[:600], 'source': source})
    explicit_entry = [c for source, text in sections for c in clauses(text) if ENTRY.search(c)
                      and not re.search(r'\b(mentor|mentoring|manage|managing|supervise)\b', c, re.I)]
    return found, explicit_entry


def access_evidence(job):
    description = plain_text(job.get('description')); location = str(job.get('location') or '')
    text = f"{location}\n{description}"
    positive = re.search(r'\b(?:visa sponsorship (?:is )?(?:available|provided)|we (?:can |will )?(?:sponsor (?:visas?|work permits?)|provide (?:visa|relocation) (?:sponsorship|support|assistance))|sponsorship (?:is )?provided|relocation (?:assistance|package) (?:is )?(?:available|provided))\b', text, re.I)
    if re.search(r'\b(?:may be|might be|case by case|evaluated individually|cannot guarantee)\b', text, re.I) and positive:
        # If the statement is explicitly speculative/tentative, do not treat as confirmed positive
        if not re.search(r'\b(?:visa sponsorship is (?:guaranteed|available|provided))\b', text, re.I):
            positive = None
    negative = re.search(r'\b(?:no (?:visa )?sponsorship|(?:cannot|unable to|do not|will not) sponsor|without (?:visa )?sponsorship|not (?:offer|offering|provide|providing) (?:visa )?sponsorship|no relocation)\b', text, re.I)
    locked = re.search(r'\b(?:us|u\.?s\.?|united states|uk|eu|canadian|singapore) (?:citizens?|residents?) only\b|\b(?:must|only) (?:be |already )?(?:based|reside|resident|located|authorized to work) in (?:the )?(?:us|usa|united states|uk|eu|canada|singapore|europe)\b|\bremote\s*\(?\s*(?:us|uk|eu|usa|canada|europe)[ -]only\b', text, re.I)
    remote = re.search(r'\b(remote|work from home|work from anywhere|distributed team|fully remote)\b', text, re.I)
    worldwide = re.search(r'\b(remote worldwide|worldwide remote|work from anywhere|remote anywhere|anywhere in the world|globally remote|remote[- ]first worldwide)\b', text, re.I)
    india = bool(INDIA.search(location)) or bool(re.search(r'\b(?:in |based in )?india\b', text, re.I))
    india_remote = bool(remote and (india or re.search(r'\b(?:remote (?:from|in)|work from) india\b', text, re.I)))
    visa = 'NO' if negative else 'YES' if positive else 'UNKNOWN'
    if locked:
        return {'status': 'INELIGIBLE', 'remote_type': 'remote_region_locked' if remote else 'onsite', 'visa_sponsorship': visa, 'quote': locked[0], 'reason': 'The posting restricts work authorization or residence outside India.'}
    if worldwide or india_remote:
        return {'status': 'ELIGIBLE', 'remote_type': 'remote_worldwide' if worldwide else 'remote_india', 'visa_sponsorship': visa,
                'quote': worldwide[0] if worldwide else location, 'reason': 'The posting explicitly allows remote work from India or worldwide.'}
    if india:
        return {'status': 'ELIGIBLE', 'remote_type': 'hybrid' if re.search(r'\bhybrid\b', text, re.I) else 'onsite', 'visa_sponsorship': visa, 'quote': location, 'reason': 'The role is based in India.'}
    foreign = bool(FOREIGN.search(location)) or job.get('track') == 'international'
    if foreign and positive and not negative:
        return {'status': 'ELIGIBLE', 'remote_type': 'remote_worldwide' if remote else 'onsite', 'visa_sponsorship': 'YES', 'quote': positive[0], 'reason': 'Employer text explicitly offers visa sponsorship; individual visa approval is not assessed.'}
    if foreign and negative:
        return {'status': 'INELIGIBLE', 'remote_type': 'remote_region_locked' if remote else 'onsite', 'visa_sponsorship': 'NO', 'quote': negative[0], 'reason': 'The overseas role explicitly does not sponsor work authorization.'}
    return {'status': 'NEEDS_REVIEW', 'remote_type': 'remote_unspecified' if remote else 'unknown', 'visa_sponsorship': visa,
            'quote': '', 'reason': 'India work eligibility, permitted remote countries or sponsorship is not stated.'}


def opportunity_kind(job):
    evidence = json_object(job.get('evidence'))
    category = evidence.get('opportunity_type')
    if category in {'government', 'research', 'fellowship', 'project', 'internship', 'news'}: return category
    title = str(job.get('title') or '')
    company = str(job.get('company') or '')
    if re.search(r'\b(c-dac|cdac|drdo|isro|meity|indiaai|nic|niti aayog|cair|sac|ministry|psu|bel|bhel)\b', company, re.I):
        return 'government'
    if re.search(r'\b(iiit|iit |iit-|iit\b|iisc|csir|wadhwani ai|tifr)\b', company, re.I):
        return 'research'
    if re.search(r'\b(fellowship|fellow)\b', title, re.I): return 'fellowship'
    if re.search(r'\b(research|scientific|jrf|srf|project associate)\b', title, re.I): return 'research'
    if re.search(r'\b(intern|internship|apprentice|trainee)\b', title, re.I): return 'internship'
    if re.search(r'\b(contract|freelance|open.source|project engineer)\b', title, re.I): return 'project'
    return 'job'


def assess_opportunity(job, profile):
    title = str(job.get('title') or '').replace('_', ' '); description = plain_text(job.get('description'))
    text = f'{title}\n{description}'; evidence = json_object(job.get('evidence'))
    matched = [s for s in string_list(profile.get('core_skills')) if skill_match(text, s)]
    hard, review = [], []; requirements, entry_quotes = experience_evidence(job)
    from modules.vacancy_contract import employer_assessment
    employer = employer_assessment(job)
    if employer['status'] == 'EXCLUDED':
        hard.append(employer['reason'])
    minimum = max((item['minimum'] for item in requirements), default=None)
    if minimum is None and entry_quotes: minimum = 0.0
    if SENIOR.search(title): hard.append('The title indicates a senior or leadership role.')
    if minimum is not None and minimum > 1:
        quote = next((r['quote'] for r in requirements if r['minimum'] == minimum), '')
        hard.append(f'Mandatory experience is {minimum:g}+ years; your target is 0–1 year. Source: {quote}')
    elif minimum is None:
        review.append('No explicit fresher or 0–1 year requirement was found; missing experience is not zero.')
    else:
        actual = float(profile.get('career_preferences', {}).get('years_of_experience', 1.0))
        if minimum > actual:
            review.append(f'The role requires at least {minimum:g} years; your profile records {actual:g}.')
    if NON_TECHNICAL.search(title):
        hard.append('The primary role is outside your AI engineering and research targets.')
    if not AI_DOMAIN.search(text): hard.append('No substantive AI, ML or related research focus was found.')
    company_raw = str(job.get('company') or '').strip()
    if (re.search(r'(?:days? ago\s*[·|•]|updated daily by|live .{1,40} openings|open positions|\d+\+?\s*(?:openings?|vacancies)|trusted,\s*governed data)', title + ' ' + company_raw, re.I)
            or company_raw.lower() in {'lever', 'greenhouse', 'ashby', 'indeed', 'linkedin', 'naukri', 'glassdoor', 'imdb', 'chatgpt', 'openai'}):
        hard.append('This record appears to be a scraper snippet or directory page rather than a single role.')
    if re.search(r'\b(marketing|sales|product support|customer support|project management|business development|recruiter|web developer|quality assurance|testing engineer|vtol|aerospace|aviation|mechanical|civil|electrical|structural|automobile|automotive|hardware|pcb|vlsi|dynamics ax|dynamics 365|sap|salesforce|erp|crm|oracle financial|helpdesk|desktop support|system admin|network engineer|telecom|graphic design\w*|(?:product|visual|brand|motion|ui|ux)\s+design\w*|ui\s*/\s*ux|ux\s*/\s*ui|ui ux trainer|trainer\s*/\s*mentor|video editor|content writ\w*|copywrit\w*|social media|seo|human resources|talent acquisition|accountant|data entry|telecaller|bpo|customer care|co[- ]?founders?|(?:performance|growth|digital)\s+marketer)\b', title, re.I):
        hard.append('The primary role is outside your AI engineering and research targets.')
    elif not AI_DOMAIN.search(title):
        substantive = any(AI_DOMAIN.search(c) and re.search(r'\b(build(?:ing)?|develop(?:ing)?|implement(?:ing)?|train(?:ing)?|fine.tun\w*|research|evaluat(?:e|ing)|deploy(?:ing)?|design(?:ing)?)\b', c, re.I)
                          and not re.search(r'\b(?:we (?:are|build|develop)|our (?:company|platform|customers)|about (?:us|the company))\b', c, re.I)
                          for c in clauses(description))
        if not substantive: hard.append('The generic title does not establish hands-on AI work in the responsibilities.')
    if not matched: hard.append('No skills in the posting match your saved skills.')
    required_gaps = []
    optional_section = False
    required_section = False
    for clause in clauses(description):
        if re.search(r'^(?:preferred|desirable|nice.to.have|optional)(?: qualifications?| requirements?| skills?)?:?$', clause, re.I):
            optional_section = True
            continue
        if re.search(r'^(?:minimum|required|essential|basic|responsibilities|what you|about you|qualifications)', clause, re.I):
            optional_section = False
            required_section = bool(re.search(r'^(?:minimum|required|essential|basic|qualifications)', clause, re.I))
        if (optional_section or OPTIONAL.search(clause)) and not MANDATORY.search(clause): continue
        if re.search(r'\b(ph\.?d|doctorate|doctoral degree|master.?s|m\.?tech|m\.?sc)\b', clause, re.I):
            degree = str(profile.get('education', {}).get('degree', ''))
            alternative = re.search(r'\b(bachelor|b\.?tech|b\.?e\.?|undergraduate|equivalent experience)\b', clause, re.I)
            if not alternative and not re.search(r'\b(ph\.?d|doctorate|master|m\.?tech|m\.?sc)\b', degree, re.I):
                if required_section or MANDATORY.search(clause) or re.search(r'^(?:qualifications?:?\s*)?(?:ph\.?d|master|m\.?tech)', clause, re.I):
                    hard.append('A required postgraduate qualification is not in your profile: ' + clause[:180])
                else: review.append('Check the postgraduate qualification requirement: ' + clause[:180])
        if re.search(r'\b(?:must be|currently|actively) (?:be )?enrolled\b|\bcurrent(?:ly)? (?:university |college )?students? only\b', clause, re.I):
            if not profile.get('education', {}).get('currently_enrolled', False): hard.append('The opportunity requires current student enrollment; your profile records graduation.')
        if re.search(r'\b(?:graduat\w*|batch|class of|pass.?out)\b', clause, re.I) and re.search(r'\b(only|must|eligible|batch|class of)\b', clause, re.I):
            years = re.findall(r'\b20[12]\d\b', clause)
            if years and str(profile.get('education', {}).get('year', '')) not in years:
                hard.append('Your graduation year does not match the stated eligible batch: ' + clause[:180])
        if required_section or MANDATORY.search(clause):
            for skill in ['Kubernetes', 'Docker', 'Java', 'C++', 'Rust', 'AWS', 'TypeScript']:
                if skill_match(clause, skill) and not any(skill_match(s, skill) for s in string_list(profile.get('core_skills'))): required_gaps.append(skill)
            if re.search(r'\b(gate|csir[- ]net|ugc[- ]net|net qualification|security clearance)\b', clause, re.I):
                review.append('An exam, certification or clearance requirement needs confirmation: ' + clause[:180])
    if required_gaps: review.append('Required skills not recorded in your profile: ' + ', '.join(dict.fromkeys(required_gaps)) + '.')
    if len(description) < 200 or job.get('lead_only'): review.append('The full employer requirements have not been captured.')
    if evidence.get('legacy_curated') or str(job.get('job_id', '')).startswith(('intl_', 'fde_')):
        review.append('Legacy curated lead: re-fetch the official employer posting before treating its claims as verified.')
    if not job.get('job_url'): hard.append('No source link is available.')
    access = access_evidence(job)
    if access['status'] == 'INELIGIBLE': hard.append(access['reason'])
    elif access['status'] == 'NEEDS_REVIEW': review.append(access['reason'])
    expires = job.get('availability_expires_at')
    if expires:
        from modules.vacancy_contract import utc_time
        expiry = utc_time(expires)
        if expiry is None:
            review.append('The availability expiry date could not be read.')
        elif expiry <= datetime.now(timezone.utc):
            review.append('The availability verification has expired.')
    if str(job.get('availability_status', '')).upper() == 'CLOSED': hard.append('The opportunity is closed.')
    if evidence.get('valid_through'):
        try:
            deadline = datetime.fromisoformat(str(evidence['valid_through']).replace('Z','+00:00'))
            if deadline.tzinfo is None: deadline = deadline.replace(tzinfo=timezone.utc)
            if deadline < datetime.now(timezone.utc): hard.append('The employer publication deadline has passed.')
        except ValueError: review.append('The employer deadline could not be parsed.')
    status = 'INELIGIBLE' if hard else 'NEEDS_REVIEW' if review else 'ELIGIBLE'
    return {'version': POLICY_VERSION, 'status': status, 'reasons': list(dict.fromkeys(hard + review)),
            'minimum_experience': minimum, 'experience_evidence': requirements,
            'entry_evidence': entry_quotes[:3], 'matched_skills': matched, 'required_skill_gaps': list(dict.fromkeys(required_gaps)),
            'skill_match_count': len(matched), 'access': access, 'opportunity_type': opportunity_kind(job),
            'summary': 'Matches the documented entry-level requirements and your saved profile.' if status == 'ELIGIBLE' else (hard + review)[0]}
