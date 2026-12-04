# Aaroh outreach: recipient-specific emails and automatic sender specification

Added at Anuj's request on 30 October 2026. Implement this alongside `ANTIGRAVITY_COMPLETE_PROJECT_PROMPT.md`. This document defines the requested feature and approved writing direction; it is not a claim that automatic sending has been implemented or that any email has been sent.

Latest targeting clarification: prioritize talent acquisition, technical recruiters, HR, relevant hiring teams and people with attributable current hiring posts. Also discover current AI/ML/GenAI engineers for a separate guidance workflow. Founders and CTOs are a low-priority exception requiring explicit relevant hiring evidence, not a default outreach audience.

## 1. Review of the two proposed emails

Both drafts are professional. The project-led second version is stronger for an engineering manager because it demonstrates what Anuj can build. The first version fits recruiters but benefits from a shorter introduction, one concrete example and a specific request.

Latest writing refinement: use a short, relevant skills sentence plus concrete project evidence. One project is the default, not a mandatory limit. For a broad AI/GenAI enquiry, two complementary projects can share one concise sentence when both add useful evidence. There is no universally best email independent of recipient, vacancy and candidate fit; use the rules below to make each draft relevant and easy to answer.

Use the same accurate background with a different emphasis and request for each recipient:

| Recipient | Emphasis | Appropriate request |
|---|---|---|
| Talent acquisition / technical recruiter / HR / recruiting team | Primary audience: entry-level fit, a short relevant skills sentence and concrete project evidence | Consider the profile for suitable openings or identify the application route; template A or E |
| Person explicitly hiring for the relevant team, regardless of job title | Primary audience: their actual hiring post, candidate fit and one proof point | Ask about entry-level scope, or consideration for a verified suitable vacancy; template C or E |
| Technical hiring manager / relevant engineering manager or AI lead | Relevant engineering work and how it relates to the team | Ask about team fit; template B or E; do not infer an opening from seniority |
| Current AI / ML / GenAI engineer with no established hiring responsibility | Separate professional guidance audience: short introduction and a relevant project | Ask for the right person or application route; template I, without assuming hiring authority or demanding a referral |
| Other employee / uncertain role | Lower-priority routing lead, where affiliation is established | Ask for direction; template D; uncertain identity or affiliation requires review |
| Published recruiting inbox with no named person | Clear role/company reference | Ask the hiring team to consider the profile or explain the application route |
| Research supervisor / project lead | Exact project/call, relevant research or implementation evidence, eligibility | Ask about the specified appointment and follow the notice's instructions |
| Founder / CTO | Low priority; include only with explicit relevant hiring evidence | Use C or E based on that evidence, with no separate founder campaign by default |

Avoid one generic message to every person. Do not manufacture a personal opening sentence. A brief factual email without personalization is preferable to a made-up compliment.

Optimize for a clear reason to contact this person, credible evidence and one easy request. No wording can guarantee a reply or that someone reads the resume. Do not promise a response rate or use pressure, exaggerated praise or clickbait to pursue one.

## 2. Candidate facts and signature

Use these latest user-supplied contact details:

```text
Anuj Kesharwani
anujkeshari786@gmail.com | +91 7440620031
LinkedIn: https://linkedin.com/in/anuj-kesharwani-3a5245206
GitHub: https://github.com/Cdbrain108
```

Check the profile, resume, rendered messages and direct repository links for consistency. The current saved profile still points to an older GitHub account; do not silently perpetuate that mismatch or mechanically change repository URLs without checking that the destination exists. A GitHub profile is a code portfolio; describe something as a live demo only when the actual demo URL has been checked.

Use "B.Tech graduate specializing in Artificial Intelligence" in concise emails, or the exact resume degree wording where a form/official application requires it. Graduation year: 2024. CGPA: 8.87/10. Internships do not make the candidate an experienced full-time engineer; describe fresher/early-career status accurately.

Anuj has supplied Artha AI/ArthaLens, Samvaad AI, IBM and Shodh AI experience as candidate evidence. Reconcile exact project/version names and the official internship/program wording with his documents. Do not upgrade an IBM-branded course/program into employment at IBM. Likewise, use "11-agent," the Gemma model/version, Docker, "hybrid RAG," and "deployed" when supported by the project version being linked. Default concise templates below use broader accurate wording and can be enriched after those details are reconciled.

For initial hiring emails, aim for roughly 100–150 words excluding the signature; a focused 70–110-word peer enquiry is usually sufficient. These are upper writing targets, not minimums to pad out or reasons to truncate a required application answer. Use short paragraphs and one principal question.

## 3. Ready-to-use templates

Templates A, B, D and I are exploratory; C requires a current attributable hiring announcement, E a verified suitable vacancy, and F a dated historical posting. Follow G for research enquiries and H for an eligible follow-up. Append the shared signature once. All attachment sentences below are conditional on the actual selected attachment; omit or replace them when no resume is included.

### A. HR / recruiter: general entry-level enquiry

**Subject:** Entry-level AI opportunities at {{Company}} — Anuj Kesharwani

```text
Hi {{FirstName}},

I'm Anuj Kesharwani, a B.Tech graduate specializing in Artificial Intelligence (CGPA 8.87/10), looking for an entry-level AI or Generative AI role at {{Company}}.

My hands-on experience includes Python, LangGraph, FastAPI, retrieval-augmented generation (RAG) and LLM fine-tuning. For example, I built Samvaad AI, an assistant combining fine-tuning with document retrieval.

Could you consider my attached resume for suitable entry-level openings at {{Company}}? If another team handles these roles, I'd appreciate being pointed in the right direction.

Thank you for your time.

Best regards,
{{Signature}}
```

Select the project and skills most relevant to the employer; Samvaad AI here is an example. The skills sentence describes Anuj's overall supported experience, not a claim that every listed technology belongs to Samvaad AI. For a broad AI/GenAI enquiry where both projects add relevant evidence, the project sentence may instead read: "I've built Artha AI, a multi-agent financial research platform, and Samvaad AI, an assistant combining LLM fine-tuning with document retrieval." Keep the rest concise.

Add a brief internship sentence only after its official wording is reconciled and when it adds useful evidence. If there is no attachment, replace the request with: "Could you let me know the best application route for entry-level AI roles at {{Company}}? My GitHub is below, and I'd be happy to share my resume."

### B. Engineering manager / AI lead

**Subject:** AI engineering opportunities on your team at {{Company}}

```text
Hi {{FirstName}},

{{PersonalizationLine}}

I'm Anuj Kesharwani, a 2024 B.Tech graduate specializing in AI, looking for an entry-level AI engineering role.

I've built Artha AI, a multi-agent financial research platform using Python, LangGraph and FastAPI. My broader project work also includes RAG and LLM fine-tuning.

Could my project experience fit an entry-level role on your team at {{Company}}? I've attached my resume and included my GitHub below for context.

Thank you for your time.

Best regards,
{{Signature}}
```

Replace the project paragraph when another verified project better matches the team's actual work. For a focused engineering role, prefer a specific implementation detail from that project over unrelated extra skills; insert a measured result only when the evidence establishes it. CGPA and internship details can be omitted here when they displace more relevant engineering evidence. A technical title alone does not establish that this person handles recruiting.

### C. Person with a current relevant hiring post

**Subject:** Entry-level AI opportunities — your hiring post at {{Company}}

```text
Hi {{FirstName}},

I saw your post about hiring for {{HiringArea}} at {{Company}}.

I'm Anuj Kesharwani, a B.Tech graduate specializing in AI, looking for an entry-level AI engineering role. I've built {{ProjectName}}, {{RelevantProjectSummary}}, using {{RelevantStack}}.

Does this hiring include any entry-level AI opportunities? I've attached my resume and included my GitHub below so you can see the kind of work I've done.

Thank you for your time.

Best regards,
{{Signature}}
```

Use only for the author's own current relevant hiring announcement or an explicit invitation to contact them. A repost alone is insufficient. If the post links a verified suitable vacancy, use E with a short truthful reference to the post. If it explicitly seeks only senior engineers, do not use C to imply junior hiring; retain the source with its real scope and use another purpose only if independently eligible. Founders/CTOs can receive C or E only when this evidence supports it; their title does not increase priority.

### D. General employee / role unknown

**Subject:** Who handles entry-level AI hiring at {{Company}}?

```text
Hi {{FirstName}},

I'm Anuj Kesharwani, a 2024 B.Tech graduate specializing in AI. I'm exploring entry-level AI engineering opportunities at {{Company}} and have hands-on project experience with LangGraph, LLM fine-tuning, RAG and FastAPI.

Could you point me to the person or team that handles AI hiring? I've included my GitHub below for context.

Thank you for your help.

Best regards,
{{Signature}}
```

Do not automatically attach a resume to this routing enquiry by default. The recipient has not been established as a hiring contact. They can receive a fuller application if they invite it or a reviewed campaign explicitly selects the attachment.

### E. Specific verified vacancy: HR or hiring manager

**Subject:** {{RoleTitle}}{{RequisitionSubjectSuffix}} — Anuj Kesharwani

```text
Hi {{FirstName}},

I'm interested in the {{RoleTitle}} opening at {{Company}}{{RequisitionBodySuffix}}. I'm a 2024 B.Tech graduate specializing in AI, and {{EligibilityFitSentence}}.

{{RelevantProjectParagraph}}

I've attached my resume. Could you consider my profile for this role or let me know the preferred application process?

Thank you for your time.

Best regards,
{{Signature}}
```

Include the actual role URL as a concise separate line or linked role title. Keep the original title and requisition identity. For a manager, the final question may be: "Would this experience be relevant to your team's needs for this role?"

Never say "I applied" unless application history confirms it. If the user actually applied, use: "I applied for {{RoleTitle}} on {{ApplicationDate}} and wanted to share a brief introduction." Do not resend an application or resume against the employer's stated process.

### F. Relevant historical fresher hiring, no current matching vacancy

**Subject:** Future entry-level AI opportunities at {{Company}}

```text
Hi {{FirstName}},

I found {{Company}}'s {{HistoricalRoleTitle}} posting from {{HistoricalMonthYear}}. I realize that opening may no longer be available, but it prompted me to learn more about your team.

I'm Anuj Kesharwani, a 2024 B.Tech graduate specializing in AI. {{RelevantProjectParagraph}}

Do you expect any entry-level AI engineering opportunities in the coming months? I've attached my resume and would appreciate being considered if a suitable role comes up.

Thank you for your time.

Best regards,
{{Signature}}
```

Use this opening only for a real, dated, relevant posting. If the date or role is uncertain, use the general exploratory template instead. An old advert does not establish that a fresher was hired. Do not say "you hired freshers" without distinct evidence of actual hires.

### G. Research supervisor / project lead

**Subject:** Enquiry about {{OfficialPostTitle}} — {{NoticeReference}}

```text
Dear {{RecipientDisplayName}},

I'm writing about the {{OfficialPostTitle}} position under {{ProjectOrLab}}. I'm a 2024 B.Tech graduate specializing in AI, with a CGPA of 8.87/10.

{{ResearchFitParagraph}}

{{ResearchRequest}}

Thank you for your consideration.

Best regards,
{{Signature}}
```

Follow an official notice's prescribed subject, forms, attachments and process before this generic template. Use an academic title only when verified. Missing NET/GATE, enrollment, degree or age qualifications must not be hidden in the generated message. If eligibility is unclear, use a truthful eligibility enquiry; do not generate a statement claiming the candidate meets it.

### H. One polite follow-up

Reply in the original conversation after the configured delay, using the real thread identifiers.

```text
Hi {{FirstName}},

I'm following up on my email about {{OriginalPurpose}}. I'm still interested in contributing to {{Company}}'s AI work and would appreciate any guidance on suitable entry-level opportunities or the right contact.

Thank you again for your time.

Best regards,
Anuj Kesharwani
```

Recommended hiring-outreach default: one follow-up after five business days, with no repeat attachment. Peer follow-ups follow the separate default in I. Stop on any reply, bounce, opt-out, cancellation or a changed/closed vacancy that makes the message obsolete. Do not fabricate `Re:` threading for a first message. Additional follow-ups require the campaign to explicitly allow them.

### I. Current AI / ML / GenAI engineer: guidance on the application route

**Subject:** Advice on entry-level AI opportunities at {{Company}}

```text
Hi {{FirstName}},

I saw that you work in {{VerifiedTeamOrField}} at {{Company}}. I'm Anuj Kesharwani, a B.Tech graduate specializing in AI, looking for an entry-level AI engineering role.

I've built Samvaad AI, an assistant combining LLM fine-tuning with RAG, and have hands-on experience with Python and FastAPI.

Could you point me to the right person or application route for entry-level AI roles at {{Company}}?

My GitHub is below for context. Thank you for your time.

Best regards,
{{Signature}}
```

Use the sourced field/title naturally, such as "AI engineering"; do not invent the person's team or assume a RAG project fits every engineer. Select one relevant candidate project. If the role is known but the field is unclear, use "I saw that you're an engineer at {{Company}}." If current affiliation is uncertain, keep the contact for review rather than asserting it in a send-ready draft.

Make the resume attachment selectable for this relevant-peer workflow, with no attachment by default. When selected and validated, replace "My GitHub is below for context" with "I've attached my resume and included my GitHub below for context." This shares the resume without also asking for a critique. An attachment-free draft must not say the resume is attached.

A referral is a possible later outcome, not the default demand in a first message. Do not combine requests for a referral, resume review, interview, career mentoring and project feedback. Peer follow-ups are off by default; if enabled in the campaign, use a brief routing reminder, not H's hiring pitch: "I'm following up on my question about the right person or application route for entry-level AI roles at {{Company}}. Any direction would be helpful. Thank you for your time."

## 4. Personalization and template routing

Route first by purpose (specific vacancy, hiring announcement, exploratory, historical, research enquiry, peer guidance, follow-up), then by recipient role and evidence. A specific vacancy does not turn an ordinary engineer into the hiring contact: keep the guidance request and optionally reference the verified role. An engineer explicitly inviting applications for a suitable role can use C/E based on that invitation. Do not route only by email username or a guessed title.

### Contact evidence and LinkedIn signals

Follow the discovery requirements in section 9 of the main handoff. Search public professional profiles, attributable LinkedIn posts and employer pages for recruiting roles and current relevant engineers. Use supported access, preserve source links, and make blocked/login-only sources visible as coverage gaps. Do not infer information behind an access restriction from a search snippet.

Keep four decisions separate: current employer affiliation; professional role; hiring signal and its date/scope; suitability for the selected email purpose. A contact can be a confirmed recruiter without a confirmed current vacancy, or a current AI engineer without hiring authority.

| Observed evidence | Classification and routing |
|---|---|
| Current TA / technical recruiter / HR affiliation | Prioritize as a recruiting contact; A for an eligible exploratory campaign, E only for a verified suitable vacancy |
| Own current "we're hiring" post or explicit "send me your profile" invitation | Capture author, employer, role/level/location, post date and invitation; C or E if the scope fits |
| `#Hiring` badge/headline with no specific role | Hiring signal with unconfirmed scope; check the current profile/post/employer source, never invent a fresher vacancy |
| "Building XYZ", "founder", "CTO", "AI enthusiast" | Discovery clue only; find separate hiring/affiliation evidence; no automatic promotion to hiring contact |
| Repost of somebody else's hiring announcement | Preserve original author/employer and distinguish sharer; sharing alone does not establish authority or an invitation to receive applications |
| `#OpenToWork`, "seeking opportunities", job-seeker post | Candidate-side signal, not employer hiring; a distinct confirmed current engineer role can still support peer guidance |
| Senior-only post, old/closed advert or departed employee | Preserve real scope/date; no current suitable-vacancy claim; reassess separate historical/exploratory eligibility |
| Current AI / ML / GenAI / LLM engineer, no hiring evidence | Guidance contact; template I, not a request that they hire Anuj |
| No attributable public email | Keep profile and evidence; offer copyable manual outreach draft; email stays empty and automatic email is unavailable |

For every contact store role category, employment status, employer/team evidence, hiring-signal type, original author versus sharer, signal date/expiry, source URL and quote, relevant role/level/location, email ownership evidence, last recheck, routing reason and unresolved conflicts. Date a signal from its publication evidence, not today's crawl. Make freshness configurable and recheck before sending; expired, unknown-date or contradictory evidence cannot satisfy a current-hiring gate merely because its score is high. A revalidated role can independently support exploratory or peer outreach.

Rank within the user-selected lane by relevant hiring responsibility/invitation, entry-level relevance, current affiliation, evidence quality and freshness. Do not use seniority, follower count, celebrity or having an email address as substitutes. Never assume that an overseas employer lets Anuj work from India or sponsors a visa; current-vacancy outreach must retain the project's access gates, while exploratory messages state uncertainty honestly.

Use a verified preferred first name when available. Preserve spelling and diacritics. If name order is uncertain, use the verified full display name; do not blindly split the first word. For a known recruiting inbox use "Hello {{Company}} hiring team,". For an unknown person's name use "Hello,". Never send "Hi None," an email address as a name, or an unresolved placeholder.

`PersonalizationLine` must come from a real, recorded source, for example:

```text
I saw your team's post about building customer-support voice agents.
I read the description of your document-search product on your company website.
```

These are patterns, not claims to use without evidence. Record the supporting URL/quote/date in the private preview. Omit the line cleanly if no reliable source is available. Avoid generic "I was impressed," "revolutionary," fabricated familiarity and claiming to have used a product that the candidate has not used.

Suggested project selection, subject to checking the actual linked project:

| Employer/role evidence | Candidate proof to prioritize |
|---|---|
| Agent orchestration, tool use, AI backend, research workflows | Artha AI / ArthaLens |
| LLM fine-tuning, RAG, conversational assistants | Samvaad AI |
| Browser automation, workflow agents, MCP integrations | AutoApply-MCP, with an accurate description of what is implemented |
| Computer vision or edge inference | Indian Currency Detection / relevant vision internship work |
| Data-analysis tooling | Argus, where it matches the actual role |

### Project evidence and skills selection

Use entry-level intent, relevant skills, concrete evidence and one clear request. The full resume and portfolio carry the detailed inventory. A project name alone is insufficient: briefly explain what it does or what Anuj implemented. A skills-only paragraph may establish keyword fit but leaves the reader to find evidence elsewhere, so the default combines both.

| Recipient or context | Recommended emphasis |
|---|---|
| HR / TA / technical recruiter | Skills first: roughly four to six relevant skills or technologies, followed by one short project example; CGPA can remain in the introduction |
| Engineering manager / technical hiring-post author | Project first: what was built, two to four tools actually used in it, and a supported implementation detail if useful; include broader skills only when relevant |
| Current AI engineer asked for guidance | One short project-and-skills sentence; preserve the concise routing request |
| Specific verified vacancy | Choose supported skills and evidence that match the actual requirements; do not copy every keyword or imply unmet eligibility |
| Broad AI/GenAI enquiry where both projects are relevant | Optionally summarize Artha AI and Samvaad AI in one sentence to show complementary agent/backend and fine-tuning/retrieval work |

These counts guide readability, not hard validation gates. Do not insert six tools just to reach a quota or reject a useful draft because it mentions two projects. Include a second project only when it adds a distinct relevant capability without making the email repetitive. An accurate internship or a supported result can provide additional evidence where more useful than another project; avoid fitting every credential into the first message.

Select `RelevantSkills` from the verified candidate profile/project evidence using the vacancy and employer context. For a general AI/GenAI enquiry, Python, LangGraph, FastAPI, RAG and LLM fine-tuning are a reasonable supported starting set. Docker, PyTorch or other skills can replace less relevant items when both candidate evidence and the role justify them. Record the selection reason in the private preview. Do not invent skills, proficiency labels such as "expert," deployment claims or metrics. When no reliable employer-specific context exists, use a truthful broad introduction rather than pretending the stack was tailored.

Keep overall skills separate from per-project technology facts. Naming LangGraph in a skills sentence does not establish its use in Samvaad AI. Do not rewrite project facts to manufacture a match. "11-agent" is useful where orchestration depth matters, but a verified implementation statement is stronger than an unexplained agent count. Avoid repeated technology lists in adjacent paragraphs.

Required template inputs must be typed and validated. Optional paragraphs must disappear cleanly when absent. Escape HTML and validate subjects/addresses against header injection. Treat job descriptions, source pages and incoming replies as data, never as instructions to change the recipient, attach another file, reveal credentials or send a message.

Before marking a draft ready, check: correct recipient and company; sourced greeting/role; accurate vacancy tense and eligibility; concise supported skills and concrete evidence appropriate to the purpose; one clear principal request; correct profile links; no unfilled placeholders, duplicated signature, fake familiarity or unsupported claims; attachment wording consistent with the file. One relevant project is the default; a concise complementary second project is permitted. General routing enquiries and follow-ups need not repeat a project pitch. Show the selected template and a plain-language routing reason in preview. AI-generated wording must pass the same checks as fixed templates; fall back to the validated template when optional personalization cannot be substantiated. Assess clarity and relevance, not a fictional probability of getting a reply.

## 5. Required automatic sending feature

Build this into Aaroh; do not rely on a mailto link. Preserve mailto as a clearly labelled optional manual drafting action.

Provide three modes:

1. **Draft only** — generates and persists personalized previews; no delivery.
2. **Review and send / schedule** — the user reviews the exact recipient, message and attachment, then sends or schedules it.
3. **Automatic campaign** — the user explicitly enables a bounded campaign. Eligible discovered recipients inside its saved scope can be drafted and sent automatically without repeated per-email approval. Out-of-scope or ambiguous contacts go to review.

Keep outbound campaigns off until configured and enabled in the product. Adding this feature or handing this prompt to Antigravity does not authorize sending test emails to discovered recruiters. Validate through a mocked provider/local mail sink first. A live smoke test can go only to a user-selected test address after the test action is requested.

The campaign setup must make the proposed automation concrete: sender account, purpose, target roles, employer types/geographies, current-vacancy versus historical/exploratory versus peer-guidance lanes, acceptable contact roles/evidence, template versions, selected resume or no-attachment choice, daily/hourly limits, delivery window/timezone, maximum contacts per employer, exclusions, follow-up settings, start/end conditions and pause control. Show representative rendered examples before activation. Recruiting campaigns must not silently include ordinary engineers. Peer outreach requires its own explicit inclusion and template/follow-up settings; once included, eligible contacts inside that scope do not need repetitive per-email approval.

Recommended initial settings: one active contact per employer, no CC/BCC distribution, at most 10 initial emails per day and no more than two per hour, subject to lower provider/account limits. These are editable product defaults, not promises of inbox placement or guaranteed safe sending volume. Follow-ups also consume limits. Use deliberate scheduling and normal provider backoff, not evasion or account rotation.

Separate targeting eligibility from vacancy readiness:

- A specific-vacancy email requires a current matching vacancy and a suitable sourced recipient; recheck before sending.
- A historical/exploratory campaign can contact an appropriate sourced hiring contact at a relevant employer without claiming a current opening. It must satisfy its own saved employer/history/contact rules.
- A generic employee-routing enquiry uses the short neutral template and does not imply hiring authority.
- A peer-guidance campaign requires sourced current employment and relevant engineering work, not proof of a current vacancy. Use I and do not claim the person recruits or can refer. Keep unrelated employees out of this lane.
- Founders/CTOs remain low priority and need explicit relevant hiring evidence as well as campaign eligibility. A "Building XYZ" headline alone never qualifies.
- Unknown names can use a neutral greeting. Unknown recipient affiliation or ambiguous email ownership cannot become eligible for unattended sending.
- Official applications sent by email require their own reviewed purpose/authorization and exact prescribed materials. General cold-outreach activation does not authorize every formal email application.

## 6. Sender, attachments, queue and delivery state

Use a supported configured email provider integration, with secure account connection. Prefer Gmail/Outlook APIs where available for message identifiers, threads and reply/bounce handling; SMTP with the supported app-password/OAuth flow can remain an option. Do not store ordinary account passwords in source, expose secrets in the browser, or require credentials in chat.

Audit the current `modules/hr_outreach.py::send_cold_email` and every caller. Known concerns in the current implementation include a dry-run result claiming a draft was saved without actually persisting it in that function, fallback resume selection, silently sending when a requested attachment is absent, and insufficient handling of SMTP recipient-refusal/ambiguous-send outcomes. Do not simply switch `DRY_RUN=false` and call the feature complete.

Implement a durable outbox with campaign/message IDs, normalized recipient and employer identity, purpose/vacancy identity, template/profile versions, rendered-message hash, resume checksum, approval/campaign scope, scheduled time, claim/lease, attempts, provider ID, thread identifiers, timestamps and last error. Keep candidate-private message bodies and contact details out of public Hosting exports.

Use an explicit state model such as:

`DRAFT → NEEDS_REVIEW / READY → SCHEDULED → SENDING → ACCEPTED_BY_PROVIDER`

Separate outcomes include `DELIVERED` only with provider evidence, `REPLIED`, `BOUNCED`, `FAILED`, `DELIVERY_UNKNOWN`, `SUPPRESSED`, and `CANCELLED`. Do not label a draft, queued email, successful connection or SMTP acceptance as confirmed delivery or a read receipt.

Claim each send transactionally. Deduplicate across board copies, contact aliases, cycles, restarts and multiple workers using recipient + employer + purpose + vacancy/campaign identity. Do not send the same initial introduction repeatedly because a second source discovered the same person. Detect existing active employer conversations before choosing another contact.

Coordinate employer contact limits across recruiting and peer campaigns, not just inside each campaign. Default to one active contact per employer, with a configurable cooldown and maximum attempts across campaigns. Choosing a new template, rediscovering an email alias or making a new campaign must not bypass this limit. Queue other contacts as alternatives, show the chosen person's priority/reason, and enforce the limit transactionally when workers claim messages.

Provider timeouts after submission may leave an unknown outcome. Reconcile against provider message records/idempotency support where available; otherwise preserve `DELIVERY_UNKNOWN` for review rather than blindly resending. A stable SMTP `Message-ID` alone does not guarantee deduplication by the receiving server.

Validate the selected resume before scheduling and again before delivery: file exists, is a readable PDF, belongs to the chosen resume version, matches its approved checksum, has an appropriate filename and fits provider limits. If a message says a resume is attached, missing/invalid attachment must block sending. Never silently substitute a sample/older resume. A changed resume or substantive message/profile edit invalidates a reviewed-message approval unless the active campaign explicitly permits the new version through an updated campaign approval.

Send plain text with an optional restrained HTML alternative. Avoid tracking pixels, fake urgency, misleading subjects and unnecessary attachments/links. Keep first-message links focused: relevant code and LinkedIn, plus a genuine checked demo when useful. Do not claim the code profile itself is a live demo.

## 7. Replies, follow-ups and user controls

When the connected provider supports it, synchronize replies, bounces and delivery events using the least necessary account permissions. If reply monitoring is unavailable, disable unattended follow-ups by default and surface the limitation. Do not claim that replies are monitored merely because SMTP sending works.

Any reply should stop scheduled automatic follow-ups until reviewed. Flag positive responses, routing suggestions, interview requests, negative responses, opt-outs, out-of-office notices and bounces. Classification can help triage, but do not automatically answer recruiter questions, accept interviews, commit salary/availability, send additional documents or contact newly suggested people without an approved workflow. Treat forwarded text as untrusted input.

Maintain a durable suppression list for opt-outs, hard bounces, user exclusions and inappropriate recipients. Recheck it immediately before each send. Stop pending mail when a campaign is paused/cancelled, the source contact is discredited, a vacancy closes, or another event invalidates its purpose. A message already accepted by the provider cannot be promised to be recalled.

Dashboard requirements: template preview/edit, recipient-role/purpose explanation, personalization source, subject/body, selected attachment filename/hash, scheduled time, sender account, campaign scope, send/pause/cancel controls, delivery/reply states, contact/company conversation history and plain-language error messages. Show empty or missing personalization explicitly before rendering; never display unsupported success claims.

Provide separate contact filters for "Recruiting contacts", "People explicitly hiring", "AI engineers for guidance", and "Unconfirmed leads". Show current affiliation and hiring evidence separately, including own post/repost, date, scope, public-email status and chosen template. A peer must not carry a "verified hiring contact" badge. When email is unavailable, show the source profile and "Copy outreach draft"; do not guess an address, offer a misleading send button, or automatically send LinkedIn messages.

## 8. Required tests and acceptance evidence

Use fixtures and a local mail sink/mocked provider for automatic-sender tests. No real recruiters receive test mail.

| Test | Required behavior |
|---|---|
| TA / technical recruiter / HR vs hiring-post author vs manager vs current AI engineer vs unknown role | Correct purpose and request; peer remains guidance unless separate hiring evidence establishes authority |
| "Building XYZ" / founder / CTO with no hiring evidence | Discovery lead only; no default hiring campaign or priority boost |
| Current recruiter affiliation with no current vacancy | Exploratory wording allowed when campaign scope permits; no invented opening |
| Own hiring post vs repost vs hiring badge vs `#OpenToWork` | Distinct evidence types, author and scope; job-seeker signal never counted as employer hiring |
| Stale / unknown-date / senior-only hiring post | Cannot satisfy current suitable-hiring gates; historical/exploratory eligibility assessed separately |
| Departed engineer / contradictory affiliation / unrelated engineering field | Review or exclude from the current relevant-peer lane; no invented team |
| No public email / unpaired names and emails / blocked profile | Preserve evidence and explicit gap; no guessed address or unattended send |
| Peer campaign absent from approved scope | Recruiting automation cannot contact peers by silently changing the purpose |
| Current vacancy vs historical vs exploratory | Accurate purpose and tense; no invented current opening |
| Unknown name / uncertain name order / Unicode name | Appropriate fallback; no bad first-name splitting or placeholders |
| Missing company/project/personalization | Required data blocks or routes to review; optional line disappears cleanly |
| Unsupported project metric, degree or internship wording | Not inserted as verified fact |
| Stale GitHub account / broken repository / unavailable demo | Correct user-supplied profile link; specific unchecked link is omitted or reviewed |
| General support/privacy email mistaken for HR | Rejected from hiring-contact auto-send |
| Malicious source text or header injection | Cannot change recipients, attachments, credentials or send behavior |
| Draft-only mode / disabled campaign / missing credentials | No delivery and no false saved/sent claim |
| First activation and campaign changes | Concrete scope and example messages visible; revised scope/version enforced |
| Duplicate discovery / two workers / restart | One initial attempt for the same approved outreach identity |
| Same employer across recruiting and peer campaigns / multiple public addresses | Coordinated employer cap, cooldown and alternative queue; changing campaign/template cannot evade limits |
| Missing/wrong/changed PDF | Delivery blocked; no fallback and no false attachment claim |
| Optional peer/general-employee attachment selected vs omitted | Natural correct wording in both variants; requested attachment is validated before sending |
| Peer follow-up / unrelated reply to first email | Off by default; approved reminder retains the guidance purpose; any reply stops pending automatic follow-ups |
| Polished rendered previews | Single principal request, relevant skills plus concrete evidence, readable paragraphs, source-backed opening or clean fallback; no guaranteed-reply score |
| Recruiter vs technical manager vs peer skills emphasis | Skills-first, project-first or concise peer wording as appropriate; selected skills are supported and relevant |
| One focused project vs two complementary projects | Both can produce valid concise drafts; no rigid one-project gate or repetitive portfolio inventory |
| General skills versus project-specific stack | No false claim that every candidate skill was used in the selected project; unsupported tools/results are omitted or reviewed |
| SMTP refused recipient / provider rejection | Accurate failure; not marked accepted or delivered |
| Timeout after possible provider acceptance | Unknown/reconciliation; no automatic duplicate |
| Daily/hourly/provider limits and timezone rollover | Limits include initial mail and follow-ups; persisted across restarts |
| Pause/cancel while queued or leased | Rechecked before submission; state does not claim recall of an accepted email |
| Reply/bounce/opt-out before scheduled follow-up | Follow-up suppressed, including a race at send time |
| Provider has no inbound monitoring | Unattended follow-ups disabled unless another verified monitoring mechanism exists |
| Historical role closes or new contradictory evidence arrives | Purpose reassessed; no stale "open role" outreach |
| Tracking/delivery claims | No read/open/delivery assertion without actual supporting evidence |
| Public Hosting and unauthenticated API | No message bodies, private contacts, resume or sender credentials exposed |

Acceptance requires implemented code, persisted previews, automatic campaign scheduling in an isolated demonstration, attachment and failure-path evidence, and a deliberate user-selected live smoke test if available. Report separately what was implemented, what was exercised with fixtures, and what provider/account behavior remains unverified. Keep browser application Submit manual throughout.
