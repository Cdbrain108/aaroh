"""Public announcement adapters. Posts are leads until employer evidence is checked."""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit
from xml.etree import ElementTree

from modules.opportunity_policy import AI_DOMAIN, plain_text
from modules.web_safety import public_job_url

HIRING = re.compile(r'\b(hir\w*|jobs?|vacanc\w*|recruit\w*|walk[ -]?in|off[ -]?campus|intern\w*|fellowship|openings?|applications?)\b', re.I)


def publication_time(value):
    if not value: return None
    try:
        try: parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        except ValueError: parsed = parsedate_to_datetime(value)
        # An unzoned announcement time cannot be assumed to be UTC.
        if parsed.tzinfo is None: return None
        return parsed.astimezone(timezone.utc).isoformat()
    except (ValueError, TypeError, AttributeError): return None


class TelegramPosts(HTMLParser):
    def __init__(self, body):
        super().__init__(); self.posts = []; self.current = None; self.depth = 0
        self.page_hints = []
        self._in_hint = False
        self.feed(body)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        cls = attrs.get('class', '').split()
        if any(k in cls for k in ('tgme_page_extra', 'tgme_page_description', 'tgme_page_title')):
            self._in_hint = True
        if attrs.get('data-post'):
            raw_post = attrs['data-post']
            msg_id = None
            if '/' in raw_post:
                try:
                    msg_id = int(raw_post.rsplit('/', 1)[-1])
                except ValueError:
                    msg_id = None
            self.current = {'url': 'https://t.me/'+raw_post, 'message_id': msg_id, 'text': '', 'published_at': None, 'links': []}
            self.posts.append(self.current)
        if tag == 'a' and attrs.get('href'):
            before_match = re.search(r'[?&]before=(\d+)', attrs['href'])
            if before_match:
                self.page_hints.append(int(before_match.group(1)))
        if self.current is None: return
        if tag == 'time': self.current['published_at'] = publication_time(attrs.get('datetime'))
        if 'tgme_widget_message_text' in cls: self.depth = 1
        elif self.depth and tag not in {'br', 'img', 'hr', 'input', 'meta', 'link'}: self.depth += 1
        if self.depth and tag == 'br': self.current['text'] += '\n'
        if tag == 'a' and attrs.get('href'):
            href = attrs['href']
            if self.depth or 'tgme_widget_message_document' in cls or href.lower().endswith('.pdf'):
                self.current['links'].append(href)

    def handle_endtag(self, tag):
        if self._in_hint and tag in {'div', 'span', 'p'}:
            self._in_hint = False
        if self.depth and tag not in {'br', 'img', 'hr'}:
            self.depth -= 1

    def handle_data(self, data):
        if self._in_hint:
            self.page_hints.append(data.strip())
        if self.depth and self.current is not None: self.current['text'] += data


def parse_feed(body):
    root = ElementTree.fromstring(body)
    posts = []
    for entry in root.iter():
        if entry.tag.rsplit('}', 1)[-1] not in {'item', 'entry'}: continue
        fields = {}; links = []
        for child in entry.iter():
            name = child.tag.rsplit('}', 1)[-1]
            if name == 'link':
                link = child.get('href') or child.text or ''
                if child.get('rel', 'alternate') == 'alternate': links.append(link.strip())
            if name in {'title', 'description', 'summary', 'content', 'published', 'updated', 'pubDate'}:
                fields.setdefault(name, ''.join(child.itertext()).strip())
        url = next((u for u in links if public_job_url(u)), None)
        if not url: continue
        posts.append({'url': url, 'text': fields.get('title', '')+'\n'+plain_text(
            fields.get('description') or fields.get('content') or fields.get('summary') or ''),
            'published_at': publication_time(fields.get('published') or fields.get('pubDate')), 'links': []})
    return posts


class AnnouncementPage(HTMLParser):
    def __init__(self, body):
        super().__init__(); self.metadata = {}; self.links = []; self.text = []
        self.feed(body)
    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'meta': self.metadata[attrs.get('property') or attrs.get('name')] = attrs.get('content', '')
        if tag == 'a' and attrs.get('href'): self.links.append(attrs['href'])
    def handle_data(self, data): self.text.append(data)


def parse_announcement(body, url):
    page = AnnouncementPage(body)
    title = page.metadata.get('og:title', '')
    description = page.metadata.get('og:description') or page.metadata.get('description') or ''
    # Social pages without a caption usually contain only a login shell.
    social = (urlsplit(url).hostname or '').endswith(('instagram.com', 'youtube.com'))
    text = title+'\n'+description if social else title+'\n'+plain_text(body)
    if social and (not description or re.search(r'log in|sign in|create an account', description, re.I)):
        raise ValueError('Post caption is unavailable without a connected account or accessible public page.')
    return [{'url': url, 'text': text, 'published_at': publication_time(page.metadata.get('article:published_time')),
             'links': [urljoin(url, link) for link in page.links]}]


def labelled(text, labels):
    match = re.search(r'(?im)^\s*(?:'+labels+r')\s*[:\-]\s*([^\n\r]+)', text)
    return match[1].strip() if match else None


def records_from_posts(source, posts):
    from modules.vacancy_contract import specific_posting_url
    now = datetime.now(timezone.utc).isoformat()
    jobs, updates, events = [], [], []
    for post in posts:
        text = post['text'].strip()
        if not (AI_DOMAIN.search(text) and HIRING.search(text)): continue
        url = post['url']
        if not public_job_url(url): continue
        company = labelled(text, 'company|employer|organization')
        role = labelled(text, 'role|position|job title')
        hiring = re.search(r'(?im)^(.{2,100}?)\s+(?:is |are )?hiring\s+(.{3,120})', text)
        if hiring:
            company = company or hiring[1].strip(); role = role or hiring[2].strip()
        headline = role or text.splitlines()[0][:160]
        evidence = {'source_url': url, 'fetched_at': now, 'announcement_text': text[:12000],
                    'announcement_published_at': post.get('published_at'), 'official_listing': False,
                    'opportunity_type': 'job', 'announcement_platform': source['kind']}
        updates.append({'id': hashlib.sha256(url.encode()).hexdigest()[:18], 'title': headline,
            'url': url, 'source': source['name'], 'kind': 'hiring', 'summary': text[:1600],
            'published_at': post.get('published_at'), 'observed_at': now,
            'eligibility_status': 'NEEDS_REVIEW', 'note': 'Hiring announcement; verify the employer requirements and deadline.'})
        links = post.get('links', []) + re.findall(r'https?://[^\s<>"\]]+', text)
        for link in dict.fromkeys(links):
            link = link.rstrip('.,);')
            if not specific_posting_url(link): continue
            jobs.append({'title': role or headline, 'company': company or 'Company not stated',
                'job_url': link, 'location': labelled(text, 'location|city') or 'Location not stated',
                'description': '', 'date_posted': None, 'source': source['id'],
                'description_source': 'snippet', 'evidence': evidence})
        if re.search(r'walk[ -]?in|off[ -]?campus|hiring drive', text, re.I):
            from modules.walkin_scout import event_from_announcement
            event = event_from_announcement(text, url, source['name'], company=company, role=role,
                                            published_at=post.get('published_at'))
            if event: events.append(event)
    return jobs, updates, events


async def search_posts(source, previous):
    from modules.candidate import load_candidate_profile
    from modules.discovery_settings import load_discovery_settings
    settings = load_discovery_settings(); profile = load_candidate_profile()
    roles = profile.get('career_preferences', {}).get('target_roles', [])
    places = profile.get('career_preferences', {}).get('preferred_locations', []) or ['India']
    expanded_places = []
    for p in places:
        expanded_places.append(p)
        if p.strip().lower() == 'hyderabad':
            expanded_places.extend(['Ameerpet Hyderabad', 'HITEC City Hyderabad', 'Madhapur Hyderabad', 'Gachibowli Hyderabad'])
    contexts = ['hiring jobs', 'walk-in recruitment drive', 'latest hiring recruitment news',
                'site:instagram.com (hiring OR walkin)', 'site:youtube.com/watch hiring jobs',
                'site:wellfound.com/jobs', '(site:ycombinator.com/companies OR site:workatastartup.com/jobs)',
                'site:cutshort.io/job', 'site:instahyre.com/job', 'site:internshala.com/internship']
    queries = [(role, expanded_places[(index + city) % len(expanded_places)],
                contexts[(index + city + turn) % len(contexts)])
               for turn in range(len(contexts)) for city in range(len(expanded_places))
               for index, role in enumerate(roles)]
    offset = int(previous.get('query_offset', 0)) % max(1, len(queries))
    chosen = (queries+queries)[offset:offset+min(settings.search_queries_per_cycle, len(queries))]
    posts, errors, checked = [], [], []
    def search(query):
        try:
            from ddgs import DDGS
        except ImportError:
            from duckduckgo_search import DDGS
        with DDGS(timeout=10) as engine:
            return list(engine.text(query, max_results=settings.results_per_query,
                                    timelimit=settings.search_recency))
    for role, place, context in chosen:
        query = f'"{role}" "{place}" {context}'
        try:
            results = await asyncio.wait_for(asyncio.to_thread(search, query), timeout=20)
            checked.append({'query': query, 'rows': len(results), 'state': 'WORKS' if results else 'EMPTY'})
            for result in results:
                link = result.get('href') or result.get('url')
                if public_job_url(link): posts.append({'url': link, 'text': str(result.get('title') or '')+'\n'+str(result.get('body') or ''),
                                                      'published_at': None, 'links': [link]})
        except Exception as error:
            errors.append(type(error).__name__); checked.append({'query': query, 'state': 'ERROR', 'error': type(error).__name__})
    return posts, {'query_offset': (offset+len(chosen)) % max(1, len(queries)),
                   'queries': checked, 'query_total': len(queries), 'query_errors': len(errors)}


async def _fetch_telegram_channel(client, source, previous):
    from modules.evidence_discovery import get_response
    prev_id = int(previous.get('last_message_id') or 0)
    posts = []
    extract_errors = []
    seen_urls = set()
    base_url = source['url']
    pages_checked = 0
    access_status = 'PUBLIC_PREVIEW'

    # Catch-up loop: start at latest public preview, step backwards via ?before=<min_id> if behind cursor
    next_url = base_url
    for _ in range(3):
        response = await get_response(client, next_url)
        response.raise_for_status()
        pages_checked += 1
        parsed = TelegramPosts(response.text)
        page_posts = parsed.posts
        if not page_posts:
            hint_text = ' '.join(str(h) for h in parsed.page_hints)
            if pages_checked == 1:
                if re.search(r'preview unavailable|only available in telegram|private|if you have telegram|view in telegram', hint_text + ' ' + response.text, re.I) and 'tgme_widget_message' not in response.text:
                    access_status = 'AUTH_REQUIRED'
                elif 'tgme_widget_message' not in response.text:
                    access_status = 'PARSER_NO_MESSAGES'
                else:
                    access_status = 'EMPTY'
            break
        min_id = None
        for p in page_posts:
            if p['url'] not in seen_urls:
                seen_urls.add(p['url'])
                posts.append(p)
            mid = p.get('message_id')
            if isinstance(mid, int):
                min_id = mid if min_id is None else min(min_id, mid)
        if not prev_id or not min_id or min_id <= prev_id + 1:
            break
        next_url = f"{base_url}?before={min_id}"

    # Extract supported PDF attachments linked inside posts when present
    for p in posts:
        for link in list(p.get('links') or []):
            if link.lower().endswith('.pdf') and public_job_url(link):
                try:
                    pdf_resp = await get_response(client, link)
                    if pdf_resp.status_code == 200 and 'pdf' in (pdf_resp.headers.get('content-type', '') + link).lower():
                        import io
                        from pypdf import PdfReader
                        reader = PdfReader(io.BytesIO(pdf_resp.content))
                        pdf_text = '\n'.join((pg.extract_text() or '') for pg in reader.pages[:8]).strip()
                        if pdf_text:
                            p['text'] = (p['text'] + '\n' + pdf_text[:4000]).strip()
                except Exception as exc:
                    extract_errors.append(f"PDF {link}: {type(exc).__name__}")

    # Optional authenticated Telethon client session if public preview is unavailable and session env is provided
    if access_status == 'AUTH_REQUIRED' and os.getenv('TG_SESSION_STRING') and os.getenv('TG_API_ID') and os.getenv('TG_API_HASH'):
        try:
            from telethon import TelegramClient
            from telethon.sessions import StringSession
            channel = source.get('name', '').lstrip('@') or base_url.rstrip('/').rsplit('/', 1)[-1]
            async with TelegramClient(StringSession(os.environ['TG_SESSION_STRING']), int(os.environ['TG_API_ID']), os.environ['TG_API_HASH']) as tg:
                msgs = await tg.get_messages(channel, limit=40, min_id=prev_id)
                for m in msgs:
                    if not m.message:
                        continue
                    posts.append({
                        'url': f"https://t.me/{channel}/{m.id}",
                        'message_id': m.id,
                        'text': m.message,
                        'published_at': m.date.astimezone(timezone.utc).isoformat() if m.date else None,
                        'links': re.findall(r'https?://[^\s<>"\]]+', m.message),
                    })
                access_status = 'AUTHENTICATED_CLIENT'
        except Exception as exc:
            extract_errors.append(f"TelegramClient: {type(exc).__name__}")

    max_id = max([p['message_id'] for p in posts if isinstance(p.get('message_id'), int)] or [prev_id])
    extra = {
        'last_message_id': max_id,
        'posts_scanned': len(posts),
        'access_status': access_status,
        'extract_errors': extract_errors[:10],
    }
    return posts, extra


async def poll_announcements(client, source, previous=None):
    from modules.evidence_discovery import get_response
    previous = previous or {}; extra = {}; kind = source['kind']
    if kind == 'web_search':
        posts, extra = await search_posts(source, previous)
    elif kind == 'instagram_api':
        token = os.getenv('INSTAGRAM_ACCESS_TOKEN', '')
        if not token: return {'state': 'NOT_CONFIGURED', 'error': 'Connect an Instagram professional account to read its captions.', 'jobs': [], 'updates': [], 'walkins': []}
        # Tokens stay in headers, not URLs, persisted errors or source projections.
        response = await get_response(client, source['url'], {'Authorization': 'Bearer '+token})
        response.raise_for_status()
        posts = [{'url': row['permalink'], 'text': row.get('caption') or '',
                  'published_at': publication_time(row.get('timestamp')), 'links': []}
                 for row in response.json().get('data', []) if row.get('permalink')]
    elif kind == 'telegram':
        posts, extra = await _fetch_telegram_channel(client, source, previous)
    else:
        response = await get_response(client, source['url']); response.raise_for_status()
        if kind in {'rss', 'youtube'}: posts = parse_feed(response.text)
        else: posts = parse_announcement(response.text, source['url'])
    jobs, updates, events = records_from_posts(source, posts)
    if kind == 'telegram':
        extra['posts_matched'] = len(updates) + len(jobs) + len(events)
        if extra.get('access_status') == 'AUTH_REQUIRED':
            return {'state': 'NOT_CONFIGURED', 'error': 'Channel has no public web preview; connect a Telegram user session (TG_SESSION_STRING) to read group history.',
                    'jobs': [], 'updates': [], 'walkins': [], 'contacts': [], **extra}
        if extra.get('access_status') == 'PARSER_NO_MESSAGES':
            return {'state': 'ERROR', 'error': 'Telegram preview returned no recognizable message blocks.',
                    'jobs': [], 'updates': [], 'walkins': [], 'contacts': [], **extra}
    errors = extra.get('query_errors', 0)
    state = 'ERROR' if errors and errors == len(extra.get('queries', [])) else 'PARTIAL' if errors else 'WORKS' if updates or jobs or events else 'EMPTY'
    return {'state': state, 'error': f'{errors} search queries failed.' if errors else None,
            'jobs': jobs, 'updates': updates, 'walkins': events, 'contacts': [], **extra}
