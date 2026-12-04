"""Checks, shared DOM distiller, and skill-formatting helpers around browser actions."""
from __future__ import annotations

import re
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

SKILLS_FIELD_KEYWORDS: tuple[str, ...] = (
    "technical skills",
    "core skills",
    "key skills",
    "primary skills",
    "secondary skills",
    "relevant skills",
    "skill set",
    "skillset",
    "skills",
    "tech stack",
    "technology stack",
    "programming languages",
    "languages & frameworks",
    "tools & technologies",
    "tools and technologies",
    "tools & frameworks",
    "tools and frameworks",
    "frameworks",
    "technologies",
    "keywords",
    "tools",
)

SKILLS_EXCLUSION_HINTS: tuple[str, ...] = (
    "years of",
    "how many years",
    "total experience",
    "spoken language",
    "english",
)

AGENTIC_DOM_DISTILLER_JS = r"""
(framePrefix = '') => {
  let idx = 1;
  const out = [];
  function sectionFor(el) {
    const fs = el.closest('fieldset');
    const lg = fs && fs.querySelector('legend');
    if (lg && lg.innerText && lg.innerText.trim()) return lg.innerText.trim().slice(0, 120);
    const sec = el.closest('section, .section, .form-section, .application-question, [data-section]');
    if (sec) {
      const hd = sec.querySelector('h1, h2, h3, h4, .section-title, .application-label, legend');
      if (hd && hd.innerText && hd.innerText.trim()) return hd.innerText.trim().slice(0, 120);
    }
    let cur = el.closest('form') || document.body;
    const heads = cur ? Array.from(cur.querySelectorAll('h1,h2,h3,h4,legend')) : [];
    const top = el.getBoundingClientRect().top;
    let best = '';
    for (const h of heads) {
      const r = h.getBoundingClientRect();
      if (r.top <= top && h.innerText && h.innerText.trim()) best = h.innerText.trim().slice(0, 120);
    }
    return best;
  }
  function getLabel(el) {
    if (el.tagName === 'BUTTON' || el.tagName === 'A' || el.type === 'submit' || el.getAttribute('role') === 'button') {
      const t = (el.innerText || el.value || '').trim();
      if (t) return t;
    }
    if (el.getAttribute('aria-label')) return el.getAttribute('aria-label').trim();
    const lby = el.getAttribute('aria-labelledby');
    if (lby) {
      const lbl = document.getElementById(lby);
      if (lbl && lbl.innerText) return lbl.innerText.trim();
    }
    if (el.id) {
      const l = document.querySelector(`label[for="${CSS.escape(el.id)}"]`);
      if (l && l.innerText) return l.innerText.trim();
    }
    const ownLabel = el.closest('label');
    if (ownLabel && ownLabel.innerText) return ownLabel.innerText.trim();
    const row = el.closest('tr');
    if (row) {
      const th = row.querySelector('th');
      if (th && th.innerText && th.innerText.trim()) return th.innerText.trim();
    }
    const wrap = el.closest('.application-question, .field, .form-group');
    if (wrap) {
      const l = wrap.querySelector('label, .application-label, .field-label');
      if (l && l.innerText) return l.innerText.trim();
    }
    const prev = el.previousElementSibling;
    if (prev && prev.innerText && prev.innerText.length < 160) return prev.innerText.trim();
    return (el.getAttribute('placeholder') || el.name || el.id || '').trim();
  }
  function isVisible(el) {
    if (el.disabled) return false;
    if (el.tagName === 'INPUT' && (el.getAttribute('type') || '').toLowerCase() === 'file') {
      return el.closest('[hidden]') === null;
    }
    const st = window.getComputedStyle(el);
    if (st.display === 'none' || st.visibility === 'hidden' || st.opacity === '0') return false;
    const r = el.getBoundingClientRect();
    return r.width > 0 && r.height > 0;
  }
  const sel = 'input:not([type="hidden"]), textarea, select, button, [role="button"], [role="combobox"], [role="checkbox"], [role="radio"], a[href*="apply"], a.postings-btn';
  document.querySelectorAll(sel).forEach(el => {
    if (!isVisible(el)) return;
    let aid = el.getAttribute('data-agent-id');
    if (!aid) { aid = String(framePrefix) + String(idx++); el.setAttribute('data-agent-id', aid); }
    const tag = el.tagName.toLowerCase();
    const type = (el.getAttribute('type') || tag).toLowerCase();
    const qBox = el.closest('.application-question, .field, .form-group, fieldset, tr');
    const qHead = qBox ? qBox.querySelector('legend, .application-label, .field-label, th, h3, h4') : null;
    const qText = (qHead && qHead.innerText ? qHead.innerText : (qBox && qBox.innerText ? qBox.innerText : ''))
      .replace(/\s+/g, ' ').trim().slice(0, 240);
    const opts = tag === 'select'
      ? Array.from(el.options || []).map(o => ({ value: o.value, text: (o.text || '').trim() })).filter(o => o.text)
      : [];
    const cls = String(el.className || '');
    const ph = el.getAttribute('placeholder') || '';
    const dataRole = el.getAttribute('data-role') || '';
    const isTagInput = Boolean(
      dataRole.toLowerCase().includes('tags') ||
      el.closest('.tagify, .tags-input, .chips, .chip-input, .tokenfield, [data-tags]') ||
      /\b(tagify|tags?-input|chip-input|token-input|select2-search__field)\b/i.test(cls) ||
      /press enter|add a? ?skill|add tag/i.test(ph)
    );
    const lbl = getLabel(el);
    out.push({
      agent_id: aid, tag, type, label: lbl, option_label: lbl,
      question_text: qText || lbl, section: sectionFor(el),
      name: el.name || '', id: el.id || '', placeholder: ph,
      autocomplete: el.getAttribute('autocomplete') || '', data_qa: el.getAttribute('data-qa') || '',
      aria_label: el.getAttribute('aria-label') || '', role: el.getAttribute('role') || '',
      data_role: dataRole, class_name: cls, is_tag_input: isTagInput,
      href: el.href || '', value: el.value || '', checked: Boolean(el.checked),
      is_required: Boolean(el.required || el.getAttribute('aria-required') === 'true' || lbl.includes('*')),
      options: opts,
    });
  });
  return out;
}
"""


def clean_numeric_value(val: Any) -> str:
    """Extract a clean leading number for HTML <input type='number'> fields."""
    m = re.search(r"\d+(?:\.\d+)?", str(val or ""))
    return m.group(0) if m else ""


def is_skills_field(hint: str) -> bool:
    """Return True when a form field/column asks for technical skills, stack, tools, or keywords."""
    low = str(hint or "").lower()
    if any(ex in low for ex in SKILLS_EXCLUSION_HINTS):
        return False
    return any(re.search(r"(?<![a-z0-9])" + re.escape(k) + r"(?![a-z0-9])", low) for k in SKILLS_FIELD_KEYWORDS)


def is_tag_skill_element(el: dict[str, Any]) -> bool:
    """Detect interactive tag/token/chip inputs used for skills entry."""
    if el.get("is_tag_input"):
        return True
    blob = " ".join(
        str(el.get(k) or "")
        for k in ("data_role", "class_name", "placeholder", "role", "id", "name")
    ).lower()
    return any(tok in blob for tok in ("tagsinput", "tagify", "tag-input", "chip-input", "tokenfield", "select2-search__field", "press enter"))


def ordered_skills_list(
    matched_skills: list[str] | None,
    candidate_skills: list[str] | None,
    resume_text: str = "",
    limit: int = 12,
) -> list[str]:
    """Build a deduplicated skill list prioritizing JD-matched skills then candidate skills."""
    ordered: list[str] = []
    seen: set[str] = set()

    def _add(items: list[str]) -> None:
        for raw in items:
            s = " ".join(str(raw or "").split()).strip(" ,;")
            if not s:
                continue
            low = s.casefold()
            if low in seen:
                continue
            paren = re.search(r"\(([^)]+)\)", s)
            if paren and paren.group(1).strip().casefold() in seen:
                continue
            seen.add(low)
            if paren:
                seen.add(paren.group(1).strip().casefold())
            ordered.append(s)
            if len(ordered) >= limit:
                return

    _add(list(matched_skills or []))
    if len(ordered) < limit:
        _add(list(candidate_skills or []))
    if not ordered and resume_text:
        from aaroh.resume import extract_skills_from_resume

        _add(extract_skills_from_resume(resume_text))
    return ordered[:limit]


def format_skills_csv(
    matched_skills: list[str] | None,
    candidate_skills: list[str] | None,
    resume_text: str = "",
    limit: int = 12,
) -> str:
    """Format matched & candidate skills as clean comma-separated text."""
    return ", ".join(ordered_skills_list(matched_skills, candidate_skills, resume_text=resume_text, limit=limit))


def select_best_option(options: list[dict[str, Any]], candidates: list[str]) -> str:
    """Select the best matching <option> value or text for a list of preferred candidates."""
    valid_opts = [
        opt for opt in options
        if str(opt.get("text") or "").strip()
        and not re.fullmatch(r"[-–—\s]*select.*|choose.*", str(opt.get("text") or "").strip(), re.I)
    ]
    for cand in candidates:
        c_low = str(cand or "").strip().casefold()
        if not c_low:
            continue
        for opt in valid_opts:
            txt = str(opt.get("text") or "").strip()
            val = str(opt.get("value") or "").strip()
            if txt.casefold() == c_low or val.casefold() == c_low:
                return val or txt
        for opt in valid_opts:
            txt = str(opt.get("text") or "").strip()
            if c_low in txt.casefold():
                return str(opt.get("value") or txt)
    return ""


def experience_option(options, years):
    """Match an experience dropdown option, preferring 0-1/fresher bands for early-career candidates."""
    if not isinstance(years, (int, float)) or isinstance(years, bool):
        return None
    best_score = None
    best_value = None
    for option in options:
        text = option.get("text", "").casefold()
        interval = re.search(r"(\d+(?:\.\d+)?)\s*(?:-|to|–)\s*(\d+(?:\.\d+)?)", text)
        exact = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*(?:years?|yrs?)?\s*", text)
        lt_one = bool(re.search(r"(?:<|less than|under)\s*1\b", text))
        fresher = bool(re.search(r"\b(fresher|no experience|entry[- ]level)\b", text))
        score = None
        if interval:
            lo, hi = float(interval[1]), float(interval[2])
            if lo <= years <= hi:
                score = (0 if (years <= 1 and lo == 0) else 1, hi - lo, hi)
        elif exact and float(exact[1]) == years:
            score = (0 if years == 0 else 1, 0.0, years)
        elif (fresher or lt_one) and years <= 1:
            score = (0 if years < 1 else 1, 0.5, 0.5)
        if score is not None and (best_score is None or score < best_score):
            best_score = score
            best_value = option.get("value") or option["text"]
    return best_value


async def verify_field(locator, action, value):
    """Verify the target DOM field reflects the intended filled/selected/uploaded/checked state."""
    if action in {"fill", "select"}:
        return str(await locator.input_value()) == str(value)
    if action == "fill_tags":
        cur = str(await locator.input_value())
        if cur == str(value):
            return True
        container_text = await locator.evaluate(
            '(el) => (el.closest(".tagify, .tags-input, .chips, .chip-input, .tokenfield, .application-question, .field, .form-group") || el.parentElement)?.innerText || ""'
        )
        tokens = [t.strip().casefold() for t in str(value).split(",") if t.strip()]
        c_low = str(container_text or "").casefold()
        return bool(tokens) and any(tok in c_low for tok in tokens[:3])
    if action in {"radio", "check", "checkbox"}:
        return bool(await locator.is_checked())
    if action == "upload_resume":
        files = await locator.evaluate("(el) => Array.from(el.files || []).map(f => ({name:f.name,size:f.size}))")
        path = Path(value)
        return len(files) == 1 and files[0]["name"] == path.name and files[0]["size"] == path.stat().st_size
    return True


async def may_click(locator):
    control = await locator.evaluate(
        '(el) => ({tag:el.tagName.toLowerCase(),type:el.type || "",text:(el.innerText || el.value || "").trim(),href:el.href || ""})'
    )
    text = control["text"].casefold()
    if control["tag"] == "a":
        return bool(
            control["href"].startswith(("https://", "http://"))
            and re.fullmatch(r"apply(?: now| online| for this (?:job|role|position))?|start application", text)
        )
    # Submit-type controls are always left for the candidate, even if labelled Next.
    return control["type"] != "submit" and bool(re.fullmatch(r"next|continue|review|save & continue", text))


def observed_receipt(text, baseline, has_form, page_url, application_url):
    if has_form or urlsplit(page_url).hostname != urlsplit(application_url).hostname:
        return None
    for line in text.splitlines():
        line = line.strip()
        if re.match(
            r"^(?:your application (?:has been (?:successfully )?)?(?:submitted|received)|thank you for applying|thanks for applying|we have received your application|submission confirmed)[.!\s]*",
            line,
            re.I,
        ):
            if line.casefold() not in baseline.casefold():
                return line[:500]
    return None


def normalize_skills_answer(raw: str, fallback_csv: str) -> str:
    """Normalize any LLM/raw skills answer into clean comma-separated values."""
    cleaned = re.sub(r"^[\s\u2022\-*]+", "", str(raw or ""), flags=re.M)
    parts = [re.sub(r"\s+", " ", tok).strip(" .;") for tok in re.split(r"[,;\n|]+", cleaned)]
    tokens = [p for p in parts if p and len(p) <= 48]
    if not tokens:
        return fallback_csv
    seen: set[str] = set()
    uniq: list[str] = []
    for tok in tokens:
        low = tok.casefold()
        if low not in seen:
            seen.add(low)
            uniq.append(tok)
    return ", ".join(uniq[:15])


def cdp_is_alive(cdp_url: str) -> bool:
    import urllib.request

    try:
        with urllib.request.urlopen(f"{cdp_url.rstrip('/')}/json/version", timeout=1.5) as r:
            return r.status == 200
    except Exception:
        return False


def norm_key(val: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", str(val or "").casefold().replace("résumé", "resume")))


def desired_choice_for_question(hint: str, ctx: dict[str, Any]) -> str:
    """Return expected answer string for boolean/enum screening questions (select or radio)."""
    p = ctx.get("personal_info") or {}
    custom = ctx.get("custom_answers") or {}
    saved_ans = {norm_key(k): str(v) for k, v in (ctx.get("application_answers") or {}).items() if str(v or "").strip()}
    norm_h = norm_key(hint)
    for k, v in saved_ans.items():
        if k and k in norm_h:
            return v
    if any(k in hint for k in ("authorized", "legally", "right to work", "work in india", "eligible to work")):
        return str(custom.get("authorized_to_work_in_india") or "Yes")
    if any(k in hint for k in ("sponsor", "visa")):
        return str(custom.get("require_sponsorship") or "No")
    if any(k in hint for k in ("relocat", "on-site", "onsite", "hybrid", "willing to travel", "commute")):
        return "Yes"
    if any(k in hint for k in ("immediate", "join immediately")):
        return "Yes"
    if any(k in hint for k in ("gender", "sex")):
        return str(custom.get("gender") or p.get("gender") or "")
    return ""


def resolve_radio_groups(
    radios: list[dict[str, Any]],
    ctx: dict[str, Any],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], dict[str, dict[str, dict[str, Any]]]]:
    """Group radio buttons by (frame_idx, name/question); match deterministically or queue one unseen group."""
    groups: dict[tuple[Any, str], list[dict[str, Any]]] = {}
    for el in radios:
        key = (el.get("frame_idx"), str(el.get("name") or el.get("question_text") or el["agent_id"]))
        groups.setdefault(key, []).append(el)

    actions: list[dict[str, Any]] = []
    answered: list[dict[str, Any]] = []
    unseen_groups: list[dict[str, Any]] = []
    group_lookup: dict[str, dict[str, dict[str, Any]]] = {}
    for idx, ((f_idx, _), grp) in enumerate(groups.items(), 1):
        if any(g.get("checked") for g in grp):
            continue
        first = grp[0]
        q_text = str(first.get("question_text") or first.get("section") or first.get("name") or f"Question {idx}").strip()
        section = str(first.get("section") or "Screening")
        hint = f"{section} {q_text} {first.get('name', '')}".lower()
        opts = [
            {"value": str(g.get("value") or g.get("option_label") or g.get("label") or ""), "text": str(g.get("option_label") or g.get("label") or g.get("value") or "")}
            for g in grp
        ]
        desired = desired_choice_for_question(hint, ctx)
        picked_el = None
        if desired:
            chosen_val = select_best_option(opts, [desired])
            if chosen_val:
                picked_el = next((g for g, o in zip(grp, opts) if chosen_val in {o["value"], o["text"]}), None)
        if picked_el is not None:
            ans_txt = str(picked_el.get("option_label") or picked_el.get("label") or picked_el.get("value") or desired)
            actions.append({"agent_id": picked_el["agent_id"], "action_type": "radio", "value": ans_txt, "label": q_text, "section": section, "frame_idx": f_idx})
            answered.append({"section": section, "question": q_text, "answer": ans_txt, "source": "profile"})
        else:
            gid = f"rg-{idx}-{first['agent_id']}"
            opt_map: dict[str, dict[str, Any]] = {}
            for g in grp:
                for cand in (g.get("option_label"), g.get("label"), g.get("value")):
                    if str(cand or "").strip():
                        opt_map[str(cand).strip().casefold()] = g
            group_lookup[gid] = opt_map
            unseen_groups.append({
                "agent_id": gid, "tag": "radio_group", "type": "radio", "label": q_text,
                "question_text": q_text, "section": section, "name": first.get("name") or "",
                "id": first.get("id") or "", "is_required": any(g.get("is_required") for g in grp),
                "options": opts, "frame_idx": f_idx,
            })
    return actions, answered, unseen_groups, group_lookup


async def fill_tag_tokens(loc: Any, csv_value: str) -> None:
    """Enter comma-separated skill tokens cleanly into tag/chip inputs (Enter-delimited)."""
    tokens = [t.strip() for t in str(csv_value or "").split(",") if t.strip()]
    if not tokens:
        return
    await loc.click()
    await loc.fill("")
    for tok in tokens:
        await loc.type(tok, delay=10)
        await loc.press("Enter")
    if not await verify_field(loc, "fill_tags", csv_value):
        await loc.fill(str(csv_value))


async def execute_planned_action(loc: Any, act: dict[str, Any], *, allow_test_file: bool) -> bool:
    """Execute one planned Playwright action and verify DOM state via verify_field."""
    kind = act["action_type"]
    val = str(act.get("value") or "")
    expected_val = val
    if kind == "fill_tags":
        await fill_tag_tokens(loc, val)
    elif kind == "fill":
        await loc.fill(val)
        if not await verify_field(loc, "fill", val):
            await loc.fill(val)
    elif kind == "select":
        try:
            selected = await loc.select_option(val)
        except Exception:
            selected = await loc.select_option(label=val)
        if selected:
            expected_val = str(selected[0])
    elif kind in {"radio", "check", "checkbox"}:
        await loc.check()
    elif kind == "upload_resume":
        await loc.set_input_files(val)
    elif kind == "click":
        if allow_test_file or await may_click(loc):
            await loc.click()
        else:
            return False
    return await verify_field(loc, kind, expected_val)


class _FormHtmlParser(HTMLParser):
    """Lightweight HTML form & section extractor for headless/remote crawling without Chromium."""

    def __init__(self) -> None:
        super().__init__()
        self.elements: list[dict[str, Any]] = []
        self._labels: dict[str, str] = {}
        self._in_label_for: str | None = None
        self._label_buf: list[str] = []
        self._label_wrapped_idx: int | None = None
        self._pending_label: str = ""
        self._in_heading = False
        self._head_buf: list[str] = []
        self._in_th = False
        self._th_buf: list[str] = []
        self._row_header: str = ""
        self._section = "Application Form"
        self._idx = 1
        self._in_select: dict[str, Any] | None = None
        self._opt_val = ""
        self._in_option = False
        self._opt_buf: list[str] = []
        self._fieldset_legend = ""
        self._in_button: dict[str, str] | None = None
        self._btn_buf: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        amap = {k.lower(): (v or "") for k, v in attrs}
        if tag in {"h1", "h2", "h3", "h4", "legend"}:
            self._in_heading = True
            self._head_buf = []
            if tag == "legend":
                self._fieldset_legend = ""
        elif tag == "button":
            if "disabled" not in amap:
                self._in_button = amap
                self._btn_buf = []
        elif tag == "tr":
            self._row_header = ""
        elif tag == "th":
            self._in_th = True
            self._th_buf = []
        elif tag == "label":
            self._in_label_for = amap.get("for", "")
            self._label_buf = []
            self._label_wrapped_idx = None
        elif tag in {"input", "textarea", "select"}:
            itype = amap.get("type", tag).lower()
            if itype == "hidden" or "disabled" in amap:
                return
            eid = amap.get("id", "")
            explicit_lbl = amap.get("aria-label") or self._labels.get(eid, "") or self._pending_label or self._row_header
            self._pending_label = ""
            lbl = explicit_lbl or amap.get("placeholder", "") or amap.get("name", "")
            cls, data_role, ph = amap.get("class", ""), amap.get("data-role", ""), amap.get("placeholder", "")
            is_tag = bool(
                "tags" in data_role.lower()
                or any(k in cls.lower() for k in ("tagify", "tags-input", "tag-input", "chip-input", "tokenfield", "select2-search__field"))
                or re.search(r"press enter|add a? ?skill|add tag", ph, re.I)
            )
            item = {
                "agent_id": f"h-{self._idx}", "tag": tag, "type": itype, "label": lbl.strip(),
                "option_label": lbl.strip(), "question_text": self._fieldset_legend or lbl.strip(),
                "section": self._section, "name": amap.get("name", ""), "id": eid, "placeholder": ph,
                "autocomplete": amap.get("autocomplete", ""), "data_qa": amap.get("data-qa", ""),
                "data_role": data_role, "class_name": cls, "is_tag_input": is_tag, "href": "",
                "value": amap.get("value", "") if itype in {"radio", "checkbox"} else "",
                "checked": "checked" in amap,
                "is_required": ("required" in amap) or (amap.get("aria-required") == "true"), "options": [],
            }
            if self._in_label_for is not None:
                self._label_wrapped_idx = len(self.elements)
            self._idx += 1
            self.elements.append(item)
            if tag == "select":
                self._in_select = item
        elif tag == "option" and self._in_select is not None:
            self._in_option, self._opt_val, self._opt_buf = True, amap.get("value", ""), []

    def handle_data(self, data: str) -> None:
        if self._in_heading:
            self._head_buf.append(data)
        if self._in_th:
            self._th_buf.append(data)
        if self._in_label_for is not None:
            self._label_buf.append(data)
        if self._in_option:
            self._opt_buf.append(data)
        if self._in_button is not None:
            self._btn_buf.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag in {"h1", "h2", "h3", "h4", "legend"} and self._in_heading:
            txt = " ".join("".join(self._head_buf).split())[:120]
            if txt:
                self._section = txt
                if tag == "legend":
                    self._fieldset_legend = txt
            self._in_heading = False
        elif tag == "button" and self._in_button is not None:
            txt = " ".join("".join(self._btn_buf).split())
            self.elements.append({
                "agent_id": f"h-{self._idx}", "tag": "button", "type": self._in_button.get("type", "button").lower(),
                "label": txt, "option_label": txt, "question_text": txt, "section": self._section,
                "name": self._in_button.get("name", ""), "id": self._in_button.get("id", ""), "placeholder": "",
                "autocomplete": "", "data_qa": self._in_button.get("data-qa", ""), "data_role": "",
                "class_name": self._in_button.get("class", ""), "is_tag_input": False, "href": "",
                "value": self._in_button.get("value", ""), "checked": False, "is_required": False, "options": [],
            })
            self._idx += 1
            self._in_button = None
        elif tag == "fieldset":
            self._fieldset_legend = ""
        elif tag == "th" and self._in_th:
            self._row_header = " ".join("".join(self._th_buf).split())[:160]
            self._in_th = False
        elif tag == "label" and self._in_label_for is not None:
            txt = " ".join("".join(self._label_buf).split())
            if self._in_label_for and txt:
                self._labels[self._in_label_for] = txt
            if txt and self._label_wrapped_idx is not None:
                elem = self.elements[self._label_wrapped_idx]
                elem["label"] = txt
                elem["option_label"] = txt
                if not self._fieldset_legend:
                    elem["question_text"] = txt
            elif txt and not self._in_label_for:
                self._pending_label = txt
            self._in_label_for = None
            self._label_wrapped_idx = None
        elif tag == "option" and self._in_option and self._in_select is not None:
            txt = " ".join("".join(self._opt_buf).split())
            if txt:
                self._in_select["options"].append({"value": self._opt_val or txt, "text": txt})
            self._in_option = False
        elif tag == "select":
            self._in_select = None
