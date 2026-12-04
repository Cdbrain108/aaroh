"""Task-based LLM router with privacy policy gate, shared quota groups, and deterministic fallback."""
from __future__ import annotations

import asyncio
import json
import os
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

import httpx
from pydantic import BaseModel, Field, ValidationError

from aaroh.safety import redact_secrets, stable_hash
from aaroh.storage import AarohLedger

ROUTING_PLAN_PATH = Path(__file__).resolve().parents[1] / "config" / "llm-routing-plan.json"
EMAIL_OR_PHONE_RE = re.compile(r"([A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}|\+?\d[\d\s\-]{8,}\d)")
EXCLUDED_PAYLOAD_KEYS = {"raw_resume", "resume_text", "contacts", "account_credentials", "candidate_private_notes", "application_history"}


class QueryPlanOutput(BaseModel):
    queries: list[str] = Field(min_length=1, max_length=8)
    rationale: str = ""


class ExtractedJobFields(BaseModel):
    min_experience_years: float | None = None
    max_experience_years: float | None = None
    work_mode: Literal["remote", "hybrid", "onsite", "unknown"] = "unknown"
    india_eligible: Literal["yes", "no", "unknown"] = "unknown"
    skills_mentioned: list[str] = Field(default_factory=list)
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)


class ExplanationOutput(BaseModel):
    summary: str = Field(min_length=5, max_length=600)


class PolicyViolationError(ValueError):
    """Raised when a task payload violates data-class or privacy exclusions."""


def load_routing_plan(path: Path | None = None) -> dict[str, Any]:
    target = path or ROUTING_PLAN_PATH
    if target.is_file():
        return json.loads(target.read_text(encoding="utf-8"))
    return {"defaults": {}, "deployments": [], "task_routes": {}, "limits": {}}


def local_query_templates(cities: list[str], role_families: list[str]) -> QueryPlanOutput:
    """Deterministic query planning fallback without external LLM calls."""
    city_terms = cities or ["Bengaluru"]
    roles = role_families or ["AI Engineer", "Generative AI Engineer", "ML Engineer"]
    queries: list[str] = []
    for city in city_terms[:2]:
        city_label = "Bengaluru" if city.lower() in {"bengaluru", "bangalore"} else city
        queries.append(f"{city_label} startup associate {roles[0]} careers India")
        queries.append(f"{city_label} generative AI graduate engineer Greenhouse Lever Ashby")
        if city_label == "Bengaluru":
            queries.append("Bangalore machine learning agentic AI startup official careers")
    return QueryPlanOutput(queries=queries[:6], rationale="Deterministic local reviewed query templates.")


def local_extract_job_fields(title: str, description: str, location: str) -> ExtractedJobFields:
    """Deterministic fallback extraction over public posting text."""
    from aaroh.ats_adapters import extract_experience_bounds, normalize_work_mode
    from aaroh.resume import extract_skills_from_resume

    exp_min, exp_max, _ = extract_experience_bounds(f"{title}\n{description}")
    mode = normalize_work_mode("", f"{location} {description}")
    text = f"{location}\n{description}".lower()
    india = "yes" if any(t in text for t in ("india", "bengaluru", "bangalore", "hyderabad", "pune")) else "unknown"
    if re.search(r"\b(us only|united states only|uk residents only|eu only)\b", text):
        india = "no"
    return ExtractedJobFields(
        min_experience_years=exp_min,
        max_experience_years=exp_max,
        work_mode=mode,  # type: ignore[arg-type]
        india_eligible=india,  # type: ignore[arg-type]
        skills_mentioned=extract_skills_from_resume(f"{title}\n{description}")[:12],
        confidence=0.85,
    )


def local_explanation_template(job_title: str, company: str, matched_skills: list[str], unknowns: list[str]) -> ExplanationOutput:
    """Deterministic shortlist rationale without sending candidate context to cloud LLMs."""
    skills_txt = ", ".join(matched_skills[:4]) if matched_skills else "core AI/engineering signals"
    unknown_txt = f" Unresolved facts: {', '.join(unknowns[:2])}." if unknowns else ""
    return ExplanationOutput(
        summary=f"{job_title} at {company} matches on {skills_txt}.{unknown_txt}".strip()
    )


class TaskModelRouter:
    """Policy-gated model router with shared quota groups, retries, cache, and local fallbacks."""

    def __init__(
        self,
        ledger: AarohLedger,
        *,
        plan_path: Path | None = None,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self.ledger = ledger
        self.plan = load_routing_plan(plan_path)
        self.http_client = http_client
        defaults = self.plan.get("defaults", {})
        self.max_attempts = int(defaults.get("max_provider_attempts_per_task", 3))
        self.deadline_seconds = float(defaults.get("model_task_deadline_seconds", 25))
        self.max_transient_retries = int(defaults.get("max_transient_retries_before_failover", 1))
        self._semaphore = asyncio.Semaphore(int(defaults.get("max_model_tasks_in_flight", 2)))
        self._deployments = {d["alias"]: d for d in self.plan.get("deployments", [])}

    def _validate_payload_policy(self, data_class: str, payload: dict[str, Any], opt_in: bool) -> None:
        for forbidden in EXCLUDED_PAYLOAD_KEYS:
            if forbidden in payload and payload[forbidden]:
                raise PolicyViolationError(f"Payload key '{forbidden}' is excluded from model routing.")
        serialized = json.dumps(payload, ensure_ascii=False)
        if EMAIL_OR_PHONE_RE.search(serialized):
            raise PolicyViolationError("Refusing to send email/phone contacts to external model provider.")
        if data_class == "redacted_candidate_evidence_with_opt_in" and not opt_in:
            raise PolicyViolationError("Cloud résumé explanation requires explicit candidate opt-in.")

    def _resolve_deployment(self, alias: str) -> dict[str, Any] | None:
        dep = self._deployments.get(alias)
        if not dep or dep.get("enabled") is False:
            return None
        key_envs = [dep.get("api_key_env", ""), *dep.get("fallback_key_envs", [])]
        api_key = ""
        for env_name in key_envs:
            if env_name and os.getenv(env_name, "").strip():
                api_key = os.getenv(env_name, "").strip()
                break
        if not api_key:
            return None
        model_id = os.getenv(dep.get("model_id_env", ""), "").strip() or dep.get("default_model", "")
        quota_group = os.getenv(dep.get("quota_group_env", ""), "").strip() or dep.get("default_quota_group", alias)
        return {**dep, "api_key": api_key, "model_id": model_id, "quota_group": quota_group}

    async def route_task(
        self,
        *,
        task: str,
        data_class: str,
        payload: dict[str, Any],
        schema_cls: type[BaseModel],
        fallback_fn: Any,
        run_id: str = "",
        cloud_resume_explanation_opt_in: bool = False,
        disable_live_providers: bool = False,
    ) -> dict[str, Any]:
        """Execute a structured model task with policy check, cache, quota gate, and deterministic fallback."""
        self._validate_payload_policy(data_class, payload, cloud_resume_explanation_opt_in)
        cache_key = stable_hash(json.dumps({"task": task, "payload": payload}, sort_keys=True), 24)
        cached = self.ledger.get_llm_cache(cache_key)
        if cached:
            self.ledger.record_telemetry(
                run_id=run_id,
                category="llm",
                provider="cache",
                tool_or_route=cached["route_alias"],
                status_class="cache_hit",
            )
            return {"output": schema_cls(**cached["response"]), "route_alias": cached["route_alias"], "cached": True}

        route_list = list(self.plan.get("task_routes", {}).get(task, []))
        local_aliases = {"local_reviewed_templates", "local_ats_jsonld_and_rules", "local_evidence_templates", "local_deterministic"}
        month_key = datetime.now(timezone.utc).strftime("%Y-%m")
        monthly_budget = float(os.getenv("AAROH_MODEL_MONTHLY_BUDGET_USD", self.plan.get("limits", {}).get("default_monthly_budget_usd", 5.0)))
        run_budget = float(os.getenv("AAROH_MODEL_RUN_BUDGET_USD", self.plan.get("limits", {}).get("default_run_budget_usd", 0.25)))

        attempts = 0
        last_fallback_reason = "no_configured_lane"

        if not disable_live_providers:
            for alias in route_list:
                if alias in local_aliases:
                    break
                if attempts >= self.max_attempts:
                    last_fallback_reason = "max_attempts_reached"
                    break
                dep = self._resolve_deployment(alias)
                if not dep:
                    last_fallback_reason = f"{alias}_unconfigured"
                    continue
                if data_class not in dep.get("allowed_data", []):
                    last_fallback_reason = f"{alias}_data_policy_disallowed"
                    continue

                quota_key = f"llm_qg:{dep['quota_group']}"
                est_usd = 0.002
                ok_m, reason_m = self.ledger.reserve_quota(
                    quota_key=quota_key, period_key=month_key, units=1, budget_units=0, usd=est_usd, budget_usd=monthly_budget
                )
                if not ok_m:
                    last_fallback_reason = f"{alias}:{reason_m}"
                    self.ledger.record_telemetry(
                        run_id=run_id, category="llm", provider=dep["provider"], tool_or_route=alias,
                        quota_group=dep["quota_group"], status_class="quota_blocked", fallback_reason=reason_m,
                    )
                    continue

                if run_id:
                    ok_r, reason_r = self.ledger.reserve_quota(
                        quota_key=f"llm_run:{run_id}", period_key=run_id, units=1, budget_units=0, usd=est_usd, budget_usd=run_budget
                    )
                    if not ok_r:
                        self.ledger.reconcile_quota(quota_key=quota_key, period_key=month_key, delta_units=-1, delta_usd=-est_usd)
                        last_fallback_reason = f"run_budget:{reason_r}"
                        break

                transient_left = self.max_transient_retries
                while attempts < self.max_attempts:
                    attempts += 1
                    t0 = time.monotonic()
                    try:
                        async with self._semaphore:
                            raw_json, usage, req_id = await asyncio.wait_for(
                                self._call_provider(dep, task, payload, schema_cls),
                                timeout=self.deadline_seconds,
                            )
                        validated = schema_cls(**raw_json)
                        actual_spend = self._compute_spend(dep, usage)
                        self.ledger.reconcile_quota(
                            quota_key=quota_key, period_key=month_key, delta_units=0, delta_usd=actual_spend - est_usd
                        )
                        self.ledger.set_llm_cache(cache_key, task, alias, validated.model_dump())
                        self.ledger.record_telemetry(
                            run_id=run_id,
                            category="llm",
                            provider=dep["provider"],
                            tool_or_route=alias,
                            quota_group=dep["quota_group"],
                            duration_ms=int((time.monotonic() - t0) * 1000),
                            status_class="ok",
                            usage=usage,
                            estimated_spend=actual_spend,
                            trace_id=req_id,
                        )
                        return {"output": validated, "route_alias": alias, "cached": False}
                    except _ProviderHttpError as exc:
                        ms = int((time.monotonic() - t0) * 1000)
                        if exc.status_code == 429:
                            cooldown_s = exc.retry_after or 60
                            self.ledger.set_quota_cooldown(quota_key, month_key, cooldown_s)
                            last_fallback_reason = f"429_cooldown_{cooldown_s}s"
                            self.ledger.record_telemetry(
                                run_id=run_id, category="llm", provider=dep["provider"], tool_or_route=alias,
                                quota_group=dep["quota_group"], duration_ms=ms, status_class="rate_limited",
                                fallback_reason=last_fallback_reason,
                            )
                            break
                        if exc.status_code in {401, 403}:
                            self.ledger.disable_quota_lane(quota_key, month_key, f"http_{exc.status_code}")
                            last_fallback_reason = f"unauthorized_{exc.status_code}"
                            self.ledger.record_telemetry(
                                run_id=run_id, category="llm", provider=dep["provider"], tool_or_route=alias,
                                quota_group=dep["quota_group"], duration_ms=ms, status_class="unauthorized",
                                fallback_reason=last_fallback_reason,
                            )
                            break
                        last_fallback_reason = f"http_{exc.status_code}"
                        self.ledger.record_telemetry(
                            run_id=run_id, category="llm", provider=dep["provider"], tool_or_route=alias,
                            quota_group=dep["quota_group"], duration_ms=ms, status_class="transient_error",
                            fallback_reason=last_fallback_reason,
                        )
                        if exc.status_code in {408, 500, 502, 503, 504} and transient_left > 0 and attempts < self.max_attempts:
                            transient_left -= 1
                            await asyncio.sleep(0.1)
                            continue
                        break
                    except (ValidationError, ValueError, json.JSONDecodeError) as exc:
                        last_fallback_reason = f"invalid_output:{type(exc).__name__}"
                        self.ledger.record_telemetry(
                            run_id=run_id, category="llm", provider=dep["provider"], tool_or_route=alias,
                            quota_group=dep["quota_group"], duration_ms=int((time.monotonic() - t0) * 1000),
                            status_class="invalid_output", fallback_reason=last_fallback_reason,
                        )
                        break
                    except Exception as exc:
                        last_fallback_reason = redact_secrets(type(exc).__name__)
                        self.ledger.record_telemetry(
                            run_id=run_id, category="llm", provider=dep["provider"], tool_or_route=alias,
                            quota_group=dep["quota_group"], duration_ms=int((time.monotonic() - t0) * 1000),
                            status_class="network_or_timeout", fallback_reason=last_fallback_reason,
                        )
                        if transient_left > 0 and attempts < self.max_attempts:
                            transient_left -= 1
                            continue
                        break

        fallback_output = fallback_fn()
        local_alias = next((a for a in route_list if a in local_aliases), "local_deterministic")
        self.ledger.record_telemetry(
            run_id=run_id,
            category="llm",
            provider="local",
            tool_or_route=local_alias,
            status_class="fallback",
            fallback_reason="fixture_mode" if disable_live_providers else last_fallback_reason,
        )
        return {"output": fallback_output, "route_alias": local_alias, "cached": False, "fallback_reason": last_fallback_reason}

    async def _call_provider(
        self,
        dep: dict[str, Any],
        task: str,
        payload: dict[str, Any],
        schema_cls: type[BaseModel],
    ) -> tuple[dict[str, Any], dict[str, Any], str]:
        schema_hint = json.dumps(schema_cls.model_json_schema())
        system_prompt = (
            f"You are executing Aaroh task '{task}'. Return strictly valid JSON matching this JSON schema: {schema_hint}"
        )
        user_prompt = json.dumps(payload, ensure_ascii=False)
        owns_client = self.http_client is None
        client = self.http_client or httpx.AsyncClient()
        try:
            url = dep["endpoint"].rstrip("/") + "/chat/completions"
            resp = await client.post(
                url,
                headers={
                    "Authorization": f"Bearer {dep['api_key']}",
                    "Content-Type": "application/json",
                },
                json={
                    "model": dep["model_id"],
                    "messages": [
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": user_prompt},
                    ],
                    "response_format": {"type": "json_object"},
                    "temperature": 0.0,
                    "max_tokens": 900 if task == "agentic_form_question_answering" else 500,
                },
                timeout=self.deadline_seconds,
            )
            if resp.status_code != 200:
                ra = resp.headers.get("retry-after")
                retry_secs = int(ra) if ra and ra.isdigit() else None
                raise _ProviderHttpError(resp.status_code, retry_secs)
            data = resp.json()
            content = (((data.get("choices") or [{}])[0]).get("message") or {}).get("content", "")
            parsed = json.loads(content)
            usage = data.get("usage") or {}
            req_id = resp.headers.get("x-request-id") or data.get("id") or ""
            return parsed, usage, str(req_id)
        finally:
            if owns_client:
                await client.aclose()

    @staticmethod
    def _compute_spend(dep: dict[str, Any], usage: dict[str, Any]) -> float:
        in_tok = float(usage.get("prompt_tokens") or 0)
        out_tok = float(usage.get("completion_tokens") or 0)
        in_rate = float(dep.get("cost_per_1k_input_usd", 0.0005))
        out_rate = float(dep.get("cost_per_1k_output_usd", 0.0010))
        return round((in_tok / 1000.0) * in_rate + (out_tok / 1000.0) * out_rate, 6)


class _ProviderHttpError(Exception):
    def __init__(self, status_code: int, retry_after: int | None = None) -> None:
        super().__init__(f"HTTP {status_code}")
        self.status_code = status_code
        self.retry_after = retry_after
