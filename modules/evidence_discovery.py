"""Bounded official-source polling, reusable HTTP cache and traceable public contacts.

Configured sources are coverage targets, not assertions that an organization hires.
No messages, applications or guessed jobs/contacts are produced here.
"""
from __future__ import annotations

import asyncio
import hashlib
import io
import json
import re
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin, urlsplit

import httpx

from modules.opportunity_policy import AI_DOMAIN, plain_text
from modules.web_safety import public_job_url

ROOT = Path(__file__).resolve().parents[1]
SOURCE_PATH = ROOT / 'config/opportunity_sources.json'
STATE_PATH = ROOT / 'db/discovery_sources.json'
_cycle_lock = asyncio.Lock()
ATS_HOSTS = {'jobs.lever.co', 'boards.greenhouse.io', 'job-boards.greenhouse.io', 'jobs.ashbyhq.com'}
FETCHER_VERSION = '2026-11-22.2'


def now_iso(): return datetime.now(timezone.utc).isoformat()


def load_state(path=STATE_PATH):
    try: return json.loads(Path(path).read_text(encoding='utf-8'))
    except (OSError, ValueError): return {'sources': {}}


def save_state(state, path=STATE_PATH):
    path = Path(path); path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix('.tmp'); temp.write_text(json.dumps(state, indent=2), encoding='utf-8'); temp.replace(path)


def configured_sources():
    sources = json.loads(SOURCE_PATH.read_text(encoding='utf-8'))['sources']
    targets = json.loads((ROOT/'config/target_companies.json').read_text(encoding='utf-8-sig')).get('target_ai_companies', [])
    for target in targets:
        ats = target['ats']; token = target['board_token']
        url = {'greenhouse': f'https://boards-api.greenhouse.io/v1/boards/{token}/jobs?content=true',
               'lever': f'https://api.lever.co/v0/postings/{token}?mode=json',
               'ashby': f'https://api.ashbyhq.com/posting-api/job-board/{token}'}.get(ats)
        if url: sources.append({'id': f'{ats}-{token}', 'name': target['name'], 'url': url, 'kind': ats, 'category': 'job', 'region': 'Unspecified', 'subscribed': True})
    from modules.employer_discovery import REGISTRY
    from modules.vacancy_contract import employer_assessment
    if REGISTRY.is_file():
        sources.extend(json.loads(REGISTRY.read_text(encoding='utf-8')).values())
    sources = [row for row in sources if employer_assessment({'company':row['name']})['status'] != 'EXCLUDED']
    from modules.discovery_settings import load_discovery_settings
    settings = load_discovery_settings()
    sources.extend({'id': 'telegram-'+channel.lower(), 'name': '@'+channel, 'url': 'https://t.me/s/'+channel,
                    'kind': 'telegram', 'category': 'job'} for channel in settings.telegram_channels)
    sources.extend({'id': 'youtube-'+channel, 'name': 'YouTube '+channel,
                    'url': 'https://www.youtube.com/feeds/videos.xml?channel_id='+channel,
                    'kind': 'youtube', 'category': 'job'} for channel in settings.youtube_channels)
    sources.extend({'id': 'news-'+hashlib.sha256(url.encode()).hexdigest()[:12], 'name': urlsplit(url).hostname,
                    'url': url, 'kind': 'rss', 'category': 'job'} for url in settings.news_feeds)
    sources.extend({'id': 'announcement-'+hashlib.sha256(url.encode()).hexdigest()[:12], 'name': urlsplit(url).hostname,
                    'url': url, 'kind': 'announcement', 'category': 'job'} for url in settings.announcement_urls)
    sources.extend({'id': 'instagram-'+account, 'name': 'Instagram '+account,
                    'url': f'https://graph.instagram.com/{account}/media?fields=id,caption,permalink,timestamp&limit=25',
                    'kind': 'instagram_api', 'category': 'job'} for account in settings.instagram_accounts)
    if settings.remote_feeds:
        sources.extend([{'id':'himalayas-ml', 'name':'Himalayas', 'url':'https://himalayas.app/jobs/api/search?q=machine+learning&limit=20', 'kind':'himalayas', 'category':'job', 'subscribed':True},
                        {'id': 'remotive', 'name': 'Remotive', 'url': 'https://remotive.com/api/remote-jobs', 'kind': 'remotive', 'category': 'job'},
                        {'id': 'remoteok', 'name': 'RemoteOK', 'url': 'https://remoteok.com/api', 'kind': 'remoteok', 'category': 'job'}])
    sources.extend({'id': 'workday-'+hashlib.sha256(site['url'].encode()).hexdigest()[:12],
                    'name': site.get('name') or urlsplit(site['url']).hostname.split('.')[0],
                    'url': site['url'], 'kind': 'workday', 'category': 'job'} for site in settings.workday_sites)
    if settings.search_enabled:
        sources.append({'id': 'web-search', 'name': 'Web, job news, Instagram and YouTube search',
                        'url': 'https://duckduckgo.com/', 'kind': 'web_search', 'category': 'job'})
        from urllib.parse import urlencode
        news_query = '("generative AI" OR "machine learning" OR "data science" OR "LLM") (hiring OR recruitment OR walk-in) India when:7d'
        sources.append({'id': 'google-news-search', 'name': 'Google News hiring search',
                        'url': 'https://news.google.com/rss/search?'+urlencode({'q': news_query, 'hl': 'en-IN', 'gl': 'IN', 'ceid': 'IN:en'}),
                        'kind': 'rss', 'category': 'job'})
    return list({row['id']: row for row in sources}.values())


class Page(HTMLParser):
    def __init__(self, body):
        super().__init__(); self.links = []; self.scripts = []; self.anchor = None; self.script = None
        self.feed(body)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'a': self.anchor = {'url': attrs.get('href', ''), 'text': ''}
        if tag == 'script' and attrs.get('type') == 'application/ld+json': self.script = ''

    def handle_data(self, text):
        if self.anchor is not None: self.anchor['text'] += text
        if self.script is not None: self.script += text

    def handle_endtag(self, tag):
        if tag == 'a' and self.anchor is not None: self.links.append(self.anchor); self.anchor = None
        if tag == 'script' and self.script is not None: self.scripts.append(self.script); self.script = None


def public_link(url):
    return url if public_job_url(url) else None


async def resolve_public_host(url):
    import socket, ipaddress
    addresses = await asyncio.to_thread(socket.getaddrinfo, urlsplit(url).hostname, None)
    if not addresses or any(not ipaddress.ip_address(a[4][0]).is_global for a in addresses):
        raise ValueError('Source resolves to a non-public address')


def job_record(source, title, url, description, location='', posted=None, extra=None):
    fetched_at = now_iso()
    evidence = {
        'source_url': source['url'],
        'fetched_at': fetched_at,
        'official_listing': source['kind'] in {'lever', 'greenhouse', 'ashby', 'careers'},
        'opportunity_type': source.get('category', 'job'),
        **(extra or {}),
    }
    if source.get('category') in {'research', 'government'} and 'employer' not in evidence:
        evidence['employer'] = {
            'name': source['name'],
            'category': source['category'],
            'source_url': source['url'],
            'observed_at': fetched_at,
            'quote': f"Configured public {source['category']} source: {source['name']}.",
        }
    return {'title': str(title or '').strip(), 'job_url': url, 'company': source['name'], 'description': plain_text(description),
            'location': location or 'Location not stated', 'date_posted': posted, 'source': source['id'],
            'evidence': evidence}


def portal_date(value):
    from modules.vacancy_contract import utc_time
    if isinstance(value, (int, float)) or isinstance(value, str) and value.isdecimal():
        try:
            return datetime.fromtimestamp(float(value), timezone.utc)
        except (ValueError, OverflowError, OSError):
            return None
    return utc_time(value)


def parse_json_board(source, payload):
    kind = source['kind']; jobs = []
    rows = payload if isinstance(payload, list) else payload.get('data' if kind == 'arbeitnow' else 'jobs', [])
    for row in rows:
        if not isinstance(row, dict): continue
        if kind == 'lever':
            # Requirements are often in lists, outside descriptionPlain.
            description = '\n'.join([row.get('descriptionPlain') or row.get('description', ''),
                                     *[str(x.get('text',''))+'\n'+str(x.get('content','')) for x in row.get('lists', [])],
                                     row.get('additionalPlain') or row.get('additional', '')])
            created = row.get('createdAt')
            posted = datetime.fromtimestamp(created/1000,timezone.utc).isoformat() if isinstance(created,(int,float)) else None
            record = job_record(source, row.get('text'), row.get('hostedUrl'), description, row.get('categories', {}).get('location'), posted)
        elif kind == 'greenhouse':
            record = job_record(source,row.get('title'),row.get('absolute_url'),row.get('content'),row.get('location',{}).get('name'))
            # updated_at describes a revision, not a publication date.
        elif kind == 'ashby':
            if row.get('isListed') is False: continue
            record = job_record(source,row.get('title'),row.get('jobUrl') or row.get('applyUrl'),row.get('descriptionPlain') or row.get('descriptionHtml'),row.get('location'),row.get('publishedAt'))
        elif kind in {'himalayas','arbeitnow'}:
            if kind == 'himalayas':
                link = public_link(row.get('guid')) or public_link(row.get('applicationLink'))
                place = ', '.join(str(p) for p in row.get('locationRestrictions') or []) or 'Remote (location unstated)'
                published, company = row.get('pubDate'), row.get('companyName')
                expiry = portal_date(row.get('expiryDate'))
                if expiry and expiry <= datetime.now(timezone.utc):
                    continue
            else:
                link, place = row.get('url'), row.get('location')
                published, company = row.get('created_at'), row.get('company_name')
            if not public_job_url(link) or not company:
                continue
            published = portal_date(published)
            record = job_record(source,row.get('title'),link,row.get('description'),place,
                                published.isoformat() if published else None)
            record['company'] = company
            if kind == 'himalayas' and expiry:
                record['evidence']['valid_through'] = expiry.isoformat()
        elif kind in {'remotive', 'remoteok'}:
            record = job_record(source,row.get('title') or row.get('position'),row.get('url'),row.get('description'),row.get('candidate_required_location') or row.get('location'),row.get('publication_date') or row.get('date'))
            record['company'] = row.get('company_name') or row.get('company') or 'Company not stated'
        else: continue
        if record['title'] and record['job_url'] and AI_DOMAIN.search(record['title']+' '+record['description']): jobs.append(record)
    return jobs


def jsonld_jobs(source, page):
    jobs = []
    def walk(value):
        if isinstance(value, list):
            for child in value: walk(child)
        elif isinstance(value, dict):
            if value.get('@type') == 'JobPosting':
                locs = value.get('jobLocation') or []
                if isinstance(locs, dict): locs = [locs]
                locations = []
                for loc in locs:
                    address = loc.get('address', {}) if isinstance(loc,dict) else {}
                    if isinstance(address,dict): locations.extend(str(address[k]) for k in ['addressLocality','addressRegion','addressCountry'] if address.get(k))
                allowed = value.get('applicantLocationRequirements', [])
                if isinstance(allowed, dict): allowed = [allowed]
                if value.get('jobLocationType') == 'TELECOMMUTE': locations.insert(0,'Remote')
                locations.extend(x.get('name','') for x in allowed if isinstance(x,dict))
                record = job_record(source,value.get('title'),urljoin(source['url'],value.get('url') or source['url']),value.get('description'),', '.join(locations),value.get('datePosted'),{'valid_through':value.get('validThrough')})
                record['company'] = (value.get('hiringOrganization') or {}).get('name') or source['name']
                experience = value.get('experienceRequirements')
                if isinstance(experience, dict) and experience.get('monthsOfExperience') is not None:
                    record['experience_range_raw'] = str(experience['monthsOfExperience'])+' months'
                elif isinstance(experience, str): record['experience_range_raw'] = experience
                jobs.append(record)
            for key in ['@graph','mainEntity','itemListElement']:
                if key in value: walk(value[key])
    for script in page.scripts:
        try: walk(json.loads(script))
        except (ValueError, TypeError): continue
    return jobs


def public_contacts(source, body, page):
    contacts = []; seen = set(); text = plain_text(body)
    for match in re.finditer(r'\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b',text):
        email = match[0]
        if email.lower() in seen or email.lower().endswith(('.png','.jpg','.svg')): continue
        seen.add(email.lower())
        contacts.append({'company':source['name'],'email':email,'name':'Public contact','role':'Role not stated',
                         'source_url':source['url'],'evidence':text[max(0,match.start()-100):match.end()+120],
                         'observed_at':now_iso(),'verification_status':'PUBLIC_SOURCE','hiring_status':'UNCONFIRMED'})
    for link in page.links:
        href = urljoin(source['url'],link['url'])
        if link['url'].startswith('mailto:'):
            email = link['url'][7:].split('?')[0]
            if '@' in email and email.lower() not in seen:
                seen.add(email.lower()); contacts.append({'company':source['name'],'email':email,'name':link['text'].strip() or 'Public contact','role':'Role not stated','source_url':source['url'],'evidence':link['text'],'observed_at':now_iso(),'verification_status':'PUBLIC_SOURCE','hiring_status':'UNCONFIRMED'})
        elif urlsplit(href).hostname in {'www.linkedin.com','linkedin.com'} and '/in/' in href and link['text'].strip():
            contacts.append({'company':source['name'],'name':link['text'].strip(),'role':'Role not stated','linkedin':href,
                             'source_url':source['url'],'evidence':link['text'],'observed_at':now_iso(),'verification_status':'PUBLIC_SOURCE','hiring_status':'UNCONFIRMED'})
    return contacts[:25]


async def get_response(client, url, headers=None):
    if not public_link(url): raise ValueError('Source URL is not a public HTTP URL')
    # Validate each redirect before fetching it; cap response size.
    for _ in range(5):
        await resolve_public_host(url)
        async with client.stream('GET',url,headers=headers,follow_redirects=False) as response:
            if response.status_code in {301, 302, 303, 307, 308}:
                next_url = urljoin(str(response.url),response.headers.get('location',''))
                if urlsplit(next_url).netloc != urlsplit(url).netloc and headers:
                    headers = {k:v for k,v in headers.items() if k.lower() not in {'authorization', 'cookie'}}
                url = next_url
                if not public_link(url): raise ValueError('Unsafe source redirect')
                continue
            content = bytearray()
            async for chunk in response.aiter_bytes():
                content.extend(chunk)
                if len(content) > 8_000_000: raise ValueError('Source response exceeds 8 MB limit')
            # aiter_bytes() has already decoded gzip/brotli. Reusing the wire
            # encoding headers makes HTTPX decode those plain bytes again.
            decoded_headers = {key: value for key, value in response.headers.items()
                               if key.lower() not in {'content-encoding', 'content-length', 'transfer-encoding'}}
            return httpx.Response(response.status_code,headers=decoded_headers,content=bytes(content),request=response.request)
    raise ValueError('Too many source redirects')


def ats_source(link, parent):
    parts=urlsplit(link); token=parts.path.strip('/').split('/')[0]
    if not token: return None
    kinds={'jobs.lever.co':'lever','boards.greenhouse.io':'greenhouse','job-boards.greenhouse.io':'greenhouse','jobs.ashbyhq.com':'ashby'}
    kind=kinds.get(parts.hostname)
    if not kind: return None
    urls={'lever':f'https://api.lever.co/v0/postings/{token}?mode=json','greenhouse':f'https://boards-api.greenhouse.io/v1/boards/{token}/jobs?content=true','ashby':f'https://api.ashbyhq.com/posting-api/job-board/{token}'}
    return {**parent,'kind':kind,'url':urls[kind]}


async def poll_source(client, source, previous=None):
    previous=previous or {}; headers={}
    if previous.get('etag'): headers['If-None-Match']=previous['etag']
    if previous.get('last_modified'): headers['If-Modified-Since']=previous['last_modified']
    result={**previous,'id':source['id'],'name':source['name'],'url':source['url'],'category':source.get('category','job'),'checked_at':now_iso(), 'fetcher_version':FETCHER_VERSION}
    try:
        if source['kind'] in {'telegram', 'youtube', 'rss', 'announcement', 'instagram_api', 'web_search', 'workday'}:
            from modules.announcement_discovery import poll_announcements
            if source['kind'] == 'workday':
                from modules.workday_discovery import poll_workday
                captured = await poll_workday(client, source, previous)
            else:
                captured = await poll_announcements(client, source, previous)
            return {**result, **captured, 'failures': previous.get('failures', 0)+1 if captured['state'] == 'ERROR' else 0,
                    'last_success_at': now_iso() if captured['state'] not in {'ERROR', 'NOT_CONFIGURED'} else previous.get('last_success_at')}
        response=await get_response(client,source['url'],headers)
        if response.status_code == 304:
            return {**result,'state':'UNCHANGED','error':None,'failures':0,'last_success_at':now_iso()}
        response.raise_for_status()
        jobs=[]; updates=[]; contacts=[]; warnings=[]; events=[]
        if source['kind'] in {'lever','greenhouse','ashby','remotive','remoteok','himalayas','arbeitnow'}:
            jobs=parse_json_board(source,response.json())
        else:
            page=Page(response.text); jobs=jsonld_jobs(source,page); contacts=public_contacts(source,response.text,page)
            from modules.walkin_scout import structured_events, event_from_announcement
            events.extend(structured_events(source, page))
            if re.search(r'walk[ -]?in|off[ -]?campus|hiring drive', plain_text(response.text), re.I):
                event = event_from_announcement(plain_text(response.text), source['url'], source['name'], company=source['name'])
                if event: events.append(event)
            # Public team/contact pages can identify a hiring contact without guessing an email.
            if source['kind'] == 'careers':
                contact_pages = list(dict.fromkeys(urljoin(source['url'],link['url']) for link in page.links
                    if re.fullmatch(r'(?:our |meet the )?(?:team|leadership|about(?: us)?|contact(?: us)?)',link['text'].strip(),re.I)
                    and urlsplit(urljoin(source['url'],link['url'])).hostname == urlsplit(source['url']).hostname))[:2]
                for contact_url in contact_pages:
                    try:
                        contact_response=await get_response(client,contact_url);contact_response.raise_for_status()
                        contacts.extend(public_contacts({**source,'url':contact_url},contact_response.text,Page(contact_response.text)))
                    except Exception as error: warnings.append(f'Contact page: {type(error).__name__}')
            followed=set()
            for link in page.links:
                url=urljoin(source['url'],link['url']); parts=urlsplit(url)
                if not public_link(url) or url in followed: continue
                ats=ats_source(url,source)
                if ats and ats['url'] not in followed and len(followed)<8:
                    followed.add(ats['url']); board=await get_response(client,ats['url']); board.raise_for_status()
                    jobs.extend(parse_json_board(ats,board.json())); continue
                label=plain_text(link['text'])
                if parts.hostname != urlsplit(source['url']).hostname: continue
                relevant=AI_DOMAIN.search(label) or (source['category'] in {'research','government','project'} and re.search(r'project associate|research assistant|project engineer|jrf|fellowship',label,re.I))
                if source['kind'] == 'careers' and not re.search(r'engineer|research|scientist|intern|developer|fellow',label,re.I): continue
                if not relevant or len(label)<10 or len(followed)>=8: continue
                followed.add(url)
                detail=await get_response(client,url); detail.raise_for_status()
                detail_source={**source,'url':url}
                if 'application/pdf' in detail.headers.get('content-type','') or urlsplit(url).path.lower().endswith('.pdf'):
                    from pypdf import PdfReader
                    reader=PdfReader(io.BytesIO(detail.content)); description='\n'.join(p.extract_text() or '' for p in reader.pages[:25])
                    detail_jobs=[]
                else:
                    detail_page=Page(detail.text); description=plain_text(detail.text); detail_jobs=jsonld_jobs(detail_source,detail_page)
                    events.extend(structured_events(detail_source, detail_page))
                    event = event_from_announcement(description, url, source['name'], company=source['name'], role=label)
                    if event: events.append(event)
                    contacts.extend(public_contacts(detail_source,detail.text,detail_page))
                jobs.extend(detail_jobs)
                if not detail_jobs:
                    from modules.vacancy_contract import specific_posting_url
                    updates.append({'id':hashlib.sha256(url.encode()).hexdigest()[:18],'title':label,'source':source['name'],'url':url,
                                    'kind':source['category'],'summary':description[:1400],'observed_at':now_iso(),'published_at':None,
                                    'eligibility_status':'NEEDS_REVIEW','note':'Official notice. Read the full eligibility, deadline and application instructions.'})
                    if (source['category'] in {'research','government','job'} and AI_DOMAIN.search(description)
                            and specific_posting_url(url)
                            and not re.search(r'trusted,\s*governed|our\s+solutions|case\s+stud|white\s+paper|hire\s+ai|employee\s+spotlight', label, re.I)):
                        jobs.append(job_record(detail_source,label,url,description,source.get('region',''),extra={'official_listing':False}))
        unique={j['job_url']:j for j in jobs if public_link(j.get('job_url',''))}
        result.update(state='PARTIAL' if warnings else 'WORKS' if unique or updates or events else 'EMPTY',jobs=list(unique.values()),updates=updates,contacts=contacts,walkins=events,
                      etag=response.headers.get('etag'),last_modified=response.headers.get('last-modified'),error='; '.join(warnings) or None,failures=0,
                      last_success_at=now_iso())
    except Exception as error:
        result.update(state='ERROR',error=f'{type(error).__name__}: {str(error)[:250]}',failures=previous.get('failures',0)+1)
    return result


def discovery_leads(rows):
    from modules.ingest import RawLead
    from modules.job_policy import posting_time
    return [RawLead(
        source='discovery:' + j['source'], source_url=j['job_url'], title=j['title'], company=j['company'],
        location=j.get('location'), description=j.get('description'), evidence=j.get('evidence'),
        posted_at=posting_time(j.get('date_posted')), posted_at_precision='date' if j.get('date_posted') else 'unknown',
        experience_range_raw=j.get('experience_range_raw'), lead_only=len(j.get('description') or '') < 200,
        description_source=j.get('description_source') or ('ats_api' if j.get('evidence', {}).get('official_listing') else 'page_fetch'),
    ) for j in rows]


async def enrich_discovered(client, jobs, settings):
    from modules.candidate import load_candidate_profile
    from modules.opportunity_policy import assess_opportunity
    from modules.ingest import ingest_leads
    from modules.url_validator import batch_validate_jobs
    profile = load_candidate_profile()
    # Each source contributes its newest candidates to the first pass. The ledger
    # recheck worker can resume the rest after a deadline or restart.
    for source_jobs in jobs:
        eligible = [j for j in source_jobs if not j.get('description') or assess_opportunity(j, profile)['status'] != 'INELIGIBLE']
        eligible.sort(key=lambda j: str(j.get('date_posted') or ''), reverse=True)
        batch = eligible[:settings.results_per_query]
        for job in batch:
            if job.get('description'):
                continue
            try:
                posting = await get_response(client, job['job_url'])
                posting.raise_for_status()
                source = {'id': job['source'], 'name': job['company'], 'url': job['job_url'], 'kind': 'careers'}
                extracted = jsonld_jobs(source, Page(posting.text))
                if len(extracted) == 1:
                    detail = extracted[0]
                    job.update(title=detail['title'], company=detail['company'], description=detail['description'],
                               location=detail['location'], date_posted=detail.get('date_posted'), description_source='page_fetch')
            except (httpx.HTTPError, ValueError, OSError):
                continue
        if batch:
            verified = await batch_validate_jobs(batch, concurrency=settings.concurrency)
            await asyncio.to_thread(ingest_leads, discovery_leads(verified))


async def run_discovery_cycle(*, force=False, sources=None, state_path=STATE_PATH, persist_jobs=True, client=None):
    if _cycle_lock.locked(): return {'status':'already_running','total_scraped':0}
    async with _cycle_lock:
        from modules.discovery_settings import load_discovery_settings
        settings=load_discovery_settings(); state=load_state(state_path); sources=configured_sources() if sources is None else sources
        if not settings.enabled and not force: return {'status':'paused','total_scraped':0}
        current=datetime.now(timezone.utc); semaphore=asyncio.Semaphore(settings.concurrency)
        owns_client=client is None
        client=client or httpx.AsyncClient(timeout=httpx.Timeout(15),headers={'User-Agent':'AarohOpportunityDiscovery/1.0 (public career feeds)'})
        def due(source):
            prior=state['sources'].get(source['id'],{})
            if prior.get('fetcher_version') != FETCHER_VERSION: return True
            interval = (settings.telegram_interval_seconds if source['kind'] == 'telegram' else
                        settings.social_interval_seconds if source['kind'] in {'youtube', 'rss', 'announcement', 'instagram_api'} else
                        settings.ats_interval_seconds if source['kind'] in {'lever','greenhouse','ashby','workday'} else settings.search_interval_seconds)
            interval=min(86400,interval*2**min(prior.get('failures',0),5))
            if not force and prior.get('checked_at'):
                from modules.vacancy_contract import utc_time
                last=utc_time(prior['checked_at'])
                if last and (current-last).total_seconds()<interval: return False
            return True
        eligible = [s for s in sources if due(s)]
        # Always include due announcement feeds; rotate official sites oldest first.
        priority = {'telegram', 'youtube', 'rss', 'announcement', 'instagram_api', 'web_search'}
        selected = [s for s in eligible if s['kind'] in priority]
        ordinary = sorted((s for s in eligible if s['kind'] not in priority),
                          key=lambda s: state['sources'].get(s['id'], {}).get('checked_at') or '')
        reserved = [s for s in ordinary if s.get('subscribed')][:settings.source_batch_size // 2]
        reserved_ids = {s['id'] for s in reserved}
        selected += (reserved + [s for s in ordinary if s['id'] not in reserved_ids])[:settings.source_batch_size]
        async def poll(source):
            async with semaphore:
                prior = state['sources'].get(source['id'], {})
                try: result = await asyncio.wait_for(poll_source(client, source, prior), timeout=180 if source['kind'] == 'web_search' else 60)
                except (asyncio.TimeoutError, TimeoutError): result = {**prior, 'state': 'ERROR', 'checked_at': now_iso(), 'fetcher_version':FETCHER_VERSION, 'error': 'Source check timed out.', 'failures': prior.get('failures', 0)+1}
                return source['id'], result
        from modules.ingest import ingest_leads
        from modules.walkin_scout import upsert_walkin_events
        tasks = [asyncio.create_task(poll(s)) for s in selected]
        seen = set()
        errors = checked = event_count = 0
        pending = []
        try:
            for task in asyncio.as_completed(tasks):
                source_id, result = await task
                checked += 1
                errors += int(result['state'] in {'ERROR', 'PARTIAL', 'NOT_CONFIGURED'})
                if result['state'] not in {'ERROR', 'NOT_CONFIGURED'}:
                    unique = {j['job_url']: j for j in result.get('jobs', []) if j['job_url'] not in seen}
                    if persist_jobs and unique:
                        await asyncio.to_thread(ingest_leads, discovery_leads(unique.values()))
                        pending.append(list(unique.values()))
                    seen.update(unique)
                    if persist_jobs and result.get('walkins'):
                        event_count += await asyncio.to_thread(upsert_walkin_events, result['walkins'])
                # Advance cursors and conditional request headers only after ingestion.
                state['sources'][source_id] = result
                state['updated_at'] = now_iso()
                save_state(state, state_path)
            if pending:
                await enrich_discovered(client, pending, settings)
        finally:
            for task in tasks:
                if not task.done(): task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            if owns_client: await client.aclose()
        return {'status':'partial' if errors else 'success','total_scraped':len(seen),'sources_checked':checked,
                'source_errors':errors, 'walkin_records':event_count, 'sources_remaining':max(0, len(eligible)-len(selected))}


def discovery_projection(state_path=STATE_PATH):
    state=load_state(state_path); records=state.get('sources',{}); contacts=[]; updates=[]; sources=[]
    for source in configured_sources():
        row=records.get(source['id'],{})
        sources.append({**source,**{k:row.get(k) for k in ['checked_at','last_success_at','error','queries','query_offset','query_total','last_message_id','posts_scanned','posts_matched','access_status','extract_errors']},'state':row.get('state','NOT_CHECKED'),
                        'jobs_found':len(row.get('jobs',[])),'updates_found':len(row.get('updates',[])), 'walkins_found':len(row.get('walkins',[]))})
        for item in row.get('contacts',[]): contacts.append({**item,'source_state':row.get('state'),'source_checked_at':row.get('checked_at')})
        updates.extend({**item, 'source_state':row.get('state'), 'source_checked_at':row.get('checked_at')} for item in row.get('updates',[]))
    contacts=list({(c['company'].casefold(),(c.get('email') or c.get('linkedin') or c.get('name')).casefold()):c for c in contacts}.values())
    from modules.scout_service import load_runtime
    runtime = load_runtime()
    from modules.worker_health import health_projection
    from modules.vacancy_contract import utc_time
    unique_updates = {item.get('url') or item.get('id'): item for item in updates}
    updates = sorted(unique_updates.values(), key=lambda u: (utc_time(u.get('published_at') or u.get('observed_at')) or datetime.min.replace(tzinfo=timezone.utc)), reverse=True)[:250]
    from modules.discovery_settings import load_discovery_settings
    settings = load_discovery_settings()
    from db.database import DB_PATH
    from modules.dashboard_api import DashboardStore
    try: reports = DashboardStore(Path(DB_PATH)).sources()['items']
    except Exception: reports = []
    board_urls = {'linkedin': 'https://www.linkedin.com/jobs/', 'indeed': 'https://in.indeed.com/',
                  'naukri': 'https://www.naukri.com/', 'glassdoor': 'https://www.glassdoor.co.in/Job/',
                  'google': 'https://www.google.com/search?udm=8'}
    for portal in settings.job_boards:
        records = [r for r in reports if r.get('source') == 'jobspy:'+portal]
        report = max(records, key=lambda r: r.get('created_at') or '', default={})
        sources.append({'id': 'board-'+portal, 'name': portal.title(), 'url': board_urls[portal],
                        'kind': 'job_board', 'category': 'job', 'state': report.get('state', 'NOT_CHECKED'),
                        'checked_at': report.get('created_at'), 'error': report.get('error_text'),
                        'jobs_found': report.get('rows_returned', 0), 'updates_found': 0})
    return {'sources':sources,'contacts':contacts,'updates':updates,'runtime':runtime,'worker':health_projection(),
            'coverage': {'job_boards': settings.job_boards, 'telegram_channels': settings.telegram_channels,
                         'instagram': 'connected account' if settings.instagram_accounts else 'public web search; no account connected',
                         'youtube': 'channel feeds and web search' if settings.youtube_channels else 'public web search; no channel feeds configured'},
            'updated_at':state.get('updated_at')}
