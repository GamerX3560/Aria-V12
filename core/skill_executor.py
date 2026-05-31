"""
ARIA v12 — Skill executor
══════════════════════════════════════════════════════════════════════
The single entry point for verifier-aware skill invocations.

Pipeline:

  brain emits ``[SKILL <name> arg1 arg2]``  (or persona dispatch hands off)
            │
            ▼
  ``invoke(skill, args, channel, …)``
            │
            ├─► trust ladder check  (tier ≥ 2 → dry-run + ask)
            │
            ├─► capture pre-run snapshots for any ``file_*`` rules
            │
            ├─► run the skill body (legacy CLI shim or in-proc ``run()``)
            │
            ├─► capture post-run snapshots
            │
            ├─► evaluate ``verifies:`` rules (``core/skill_verifier``)
            │
            ├─► persist invocation row to ``memory/skill_metrics.db``
            │
            ├─► persist result to ``exec_history.jsonl``
            │
            └─► return ``SkillInvocationResult`` for the brain to quote

The executor never paraphrases. The ``summary`` field it returns is a
deterministic compose of:

* ``[VERIFIED]`` / ``[UNVERIFIED]`` / ``[CONFIRM]`` / ``[BLOCKED]`` prefix
* the literal first 320 chars of stdout (or stderr if stdout empty)
* a one-line failure list when verifier rules failed

The brain then quotes this verbatim — no hallucination of line counts,
no stale git status.

Failure tags (recorded into ``skill_metrics``):

  ``ok``                — verified pass
  ``verifier_blocked``  — body succeeded but at least one rule failed
  ``runtime_error``     — body raised / non-zero exit not covered by rule
  ``timeout``           — body exceeded the timeout
  ``trust_blocked``     — operator denied confirmation
  ``tool_missing``      — body reports a missing dependency
  ``ambiguous_input``   — explicit signal from the brain (Phase W)

Async-first; the brain is async. A ``run_sync`` shim is provided for
the test suite and the CLI smoke harness.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import sys
import time
import traceback
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from core.skill_metrics import InvocationRow, get_metrics
from core.skill_registry import get_registry
from core.skill_schema import SkillManifest, TrustTier, VerifierRule
from core.skill_verifier import ExecState, FileSnapshot, RuleResult, eval_rules
from core.trust_ladder import TrustQuery, get_ladder, hash_input

log = logging.getLogger("ARIA.skill_executor")

# Hooked up to exec_history when available; gracefully degrades when not.
try:
    from core.exec_history import record as record_exec_history  # type: ignore
except Exception:  # pragma: no cover — defensive

    def record_exec_history(*_: Any, **__: Any) -> None:
        return None


# ────────────────────────────────────────────────────────────────────────
#  Result envelope (what the brain quotes)
# ────────────────────────────────────────────────────────────────────────


_SUMMARY_HEAD_CHARS = 320
_TOOL_MISSING_HINTS = (
    "command not found",
    "no such file or directory",
    "modulenotfounderror",
    "ImportError",
    "command not in path",
)


@dataclass
class SkillInvocationResult:
    skill_name: str
    started_at: datetime
    elapsed_ms: int
    exit_code: int
    raw_stdout: str
    raw_stderr: str
    verified: bool
    verifier_failures: list[str]
    failure_tag: str
    summary: str
    confirmation_required: bool = False
    confirm_payload: Optional[dict[str, Any]] = None
    extra: dict[str, Any] = field(default_factory=dict)
    persona_payload: Optional[dict[str, Any]] = None

    def quotable(self) -> str:
        """The text the brain quotes verbatim — never paraphrased."""
        return self.summary


# ────────────────────────────────────────────────────────────────────────
#  Public API
# ────────────────────────────────────────────────────────────────────────


async def invoke(
    skill_name: str,
    *,
    args: Optional[list[str]] = None,
    kwargs: Optional[dict[str, Any]] = None,
    channel: str = "cli",
    timeout: int = 120,
    dry_run_only: bool = False,
    confirmed: bool = False,
) -> SkillInvocationResult:
    """Run a skill through the verifier + trust + metrics pipeline.

    ``confirmed=True`` should be passed by the brain *after* the
    operator has acknowledged the dry-run preview from a previous
    invocation. The executor records the confirmation in the trust
    ladder before running the body for real.
    """

    args = list(args or [])
    kwargs = dict(kwargs or {})

    registry = get_registry()
    manifest = registry.get(skill_name)
    if manifest is None:
        return _make_unknown_skill_result(skill_name, channel, args, kwargs)

    if not manifest.enabled:
        return _make_disabled_skill_result(manifest, channel, args, kwargs)

    started_at = datetime.now(timezone.utc)
    input_hash = hash_input(args, kwargs)
    query = TrustQuery(
        skill_name=manifest.name,
        input_hash=input_hash,
        declared_tier=manifest.frontmatter.trust_tier,
        promotion_threshold=manifest.frontmatter.trust_promotion_after,
    )

    # Personas are pure prompt-swap: no destructive side effects, so the
    # trust ladder is bypassed entirely. They still flow through the
    # verifier + metrics recorder so the leaderboard reflects every
    # dispatch.
    is_persona_dispatch = manifest.is_persona

    # ── Self-grounding gate (Phase W) ──────────────────────────────
    # Tier-3 skills get a confidence pre-flight: brain decides whether
    # the operator's intent is unambiguous. Low-confidence + ambiguous
    # → return [CONFIRM] with a *targeted* question instead of the
    # trust ladder's generic prompt.
    if (
        not confirmed
        and not is_persona_dispatch
        and int(manifest.frontmatter.trust_tier) >= 3
    ):
        try:
            from core.self_grounding import GroundingConfig, check as _grounding_check

            grounding = await _grounding_check(
                skill_name=manifest.name,
                description=manifest.frontmatter.description,
                args=args,
                args_hash=input_hash,
                declared_tier=int(manifest.frontmatter.trust_tier),
                config=GroundingConfig(),
            )
            if grounding.asked:
                return _make_confirm_required_result(
                    manifest,
                    query,
                    args,
                    kwargs,
                    channel,
                    started_at,
                    reason=f"self_grounding: {grounding.question} (confidence={grounding.confidence:.2f})",
                    dry_run=False,
                )
        except Exception as exc:  # pragma: no cover — failure-closed
            log.debug("self_grounding bypassed: %s", exc)

    # ── Trust ladder gate ───────────────────────────────────────────
    if not confirmed and not is_persona_dispatch:
        verdict = get_ladder().check(query)
        if verdict.decision == "ask":
            return _make_confirm_required_result(
                manifest,
                query,
                args,
                kwargs,
                channel,
                started_at,
                reason=verdict.reason,
                dry_run=False,
            )
        if verdict.decision == "dry_run":
            return _make_confirm_required_result(
                manifest,
                query,
                args,
                kwargs,
                channel,
                started_at,
                reason=verdict.reason,
                dry_run=True,
            )
        # decision == "allow" → fall through and execute
    elif not is_persona_dispatch:
        # Operator just acknowledged; record the confirmation now so
        # the trust ladder can promote the shape after N successes.
        # Personas skip this entirely (no trust state to update).
        get_ladder().record_confirmation(
            manifest.name,
            input_hash,
            channel=channel,
            decision=True,
            note="post-dry-run confirmation",
        )

    if dry_run_only:
        return _make_confirm_required_result(
            manifest,
            query,
            args,
            kwargs,
            channel,
            started_at,
            reason="dry_run_only flag set",
            dry_run=True,
        )

    # ── Pre-run filesystem snapshots ────────────────────────────────
    pre_files = _snapshot_paths_for_rules(manifest.frontmatter.verifies)

    # ── Run the body ───────────────────────────────────────────────
    body_path = manifest.body_path
    started_perf = time.perf_counter()
    try:
        result = await asyncio.wait_for(
            _run_body(manifest, body_path, args, kwargs),
            timeout=timeout,
        )
        stdout, stderr, exit_code = result
        timed_out = False
    except asyncio.TimeoutError:
        log.warning("skill %s timed out after %ds", manifest.name, timeout)
        stdout, stderr, exit_code = "", f"timeout after {timeout}s", 124
        timed_out = True
    except Exception as exc:
        log.exception("skill %s body raised", manifest.name)
        stdout = ""
        stderr = f"{type(exc).__name__}: {exc}\n{traceback.format_exc()}"
        exit_code = 1
        timed_out = False
    elapsed_ms = int((time.perf_counter() - started_perf) * 1000)

    # ── Post-run snapshots + verifier evaluation ───────────────────
    post_files = _snapshot_paths_for_rules(manifest.frontmatter.verifies)
    state = ExecState(
        stdout=stdout,
        stderr=stderr,
        exit_code=exit_code,
        elapsed_ms=elapsed_ms,
        pre_files=pre_files,
        post_files=post_files,
    )

    rule_results = eval_rules(manifest.frontmatter.verifies, state)
    verifier_failures = [r.reason for r in rule_results if not r.passed]
    verifier_passed = bool(rule_results) and all(r.passed for r in rule_results)

    # If no rules declared, "verified" ≡ exit_code == 0.
    if not rule_results:
        verifier_passed = exit_code == 0

    failure_tag = _classify_failure(
        timed_out=timed_out,
        exit_code=exit_code,
        rule_results=rule_results,
        stderr=stderr,
    )

    summary = _compose_summary(
        manifest=manifest,
        verifier_passed=verifier_passed,
        verifier_failures=verifier_failures,
        stdout=stdout,
        stderr=stderr,
        timed_out=timed_out,
    )

    invocation = SkillInvocationResult(
        skill_name=manifest.name,
        started_at=started_at,
        elapsed_ms=elapsed_ms,
        exit_code=exit_code,
        raw_stdout=stdout,
        raw_stderr=stderr,
        verified=verifier_passed,
        verifier_failures=verifier_failures,
        failure_tag=failure_tag,
        summary=summary,
        extra={
            "input_hash": input_hash,
            "args": args,
            "kwargs": kwargs,
            "rule_results": [
                {
                    "kind": r.rule.kind,
                    "spec": r.rule.spec,
                    "passed": r.passed,
                    "reason": r.reason,
                }
                for r in rule_results
            ],
        },
    )

    _persist(invocation, channel=channel, manifest=manifest)

    # Auto-promote trust ladder if applicable (only on success).
    # Personas have no trust state to promote.
    if (
        verifier_passed
        and not is_persona_dispatch
        and manifest.frontmatter.trust_tier >= TrustTier.OUTBOUND
    ):
        try:
            get_ladder().maybe_promote(query)
        except Exception as exc:  # pragma: no cover — defensive
            log.debug("trust auto-promote failed: %s", exc)

    # ── Persona payload → queue for next-turn prompt swap ──────────
    if is_persona_dispatch and verifier_passed:
        try:
            from core.persona_state import PersonaPayload, set_pending

            system_prompt = manifest.resolve_system_prompt()
            if system_prompt:
                payload = PersonaPayload(
                    name=manifest.name,
                    system_prompt=system_prompt,
                    retrieval_slice=list(manifest.frontmatter.retrieval_slice),
                    toolset=list(manifest.frontmatter.toolset),
                    ttl_turns=1,
                )
                set_pending(payload)
                invocation.persona_payload = {
                    "name": payload.name,
                    "system_prompt": payload.system_prompt,
                    "retrieval_slice": payload.retrieval_slice,
                    "toolset": payload.toolset,
                    "ttl_turns": payload.ttl_turns,
                }
            else:
                log.info(
                    "persona %s has no resolvable system prompt — skipping queue",
                    manifest.name,
                )
        except Exception as exc:  # pragma: no cover — failure-closed
            log.warning("persona dispatch queue failed: %s", exc)

    return invocation


def invoke_sync(skill_name: str, **kwargs: Any) -> SkillInvocationResult:
    """Sync shim for tests / CLI smoke runs.

    Don't call this from within an async context (the brain) — use
    ``await invoke(...)`` directly.
    """

    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(invoke(skill_name, **kwargs))
    # Already inside an event loop — caller should use the async path.
    raise RuntimeError(
        "invoke_sync called from within a running event loop; use `await invoke(...)`"
    )


# ────────────────────────────────────────────────────────────────────────
#  Body runner — supports legacy argv and in-proc ``run()`` callables
# ────────────────────────────────────────────────────────────────────────


async def _run_body(
    manifest: SkillManifest,
    body_path: Path,
    args: list[str],
    kwargs: dict[str, Any],
) -> tuple[str, str, int]:
    """Execute the skill body and return ``(stdout, stderr, exit_code)``.

    Strategy: we shell out via ``python <body_path> <args>`` — this
    matches the legacy invocation pattern the field test exercises and
    avoids polluting the brain's process with arbitrary skill imports.
    For cases where the brain wants in-proc dispatch, an
    ``aria_skill_run`` callable in the body wins (future Phase B.6).
    """

    if not body_path.exists():
        return "", f"skill body missing at {body_path}", 1

    # Choose the python the venv prefers. The body is independent of
    # the brain's process; subprocess keeps it isolated.
    python_bin = (
        os.environ.get("ARIA_PYTHON")
        or str(Path.home() / "aria" / ".venv" / "bin" / "python")
        if (Path.home() / "aria" / ".venv" / "bin" / "python").exists()
        else sys.executable
    )

    cmd = [python_bin, str(body_path), *args]
    if kwargs:
        # Pass kwargs as ``--key value`` args. Skills that don't support
        # them ignore the extras; argparse-based skills will reject
        # unknown flags loudly so the verifier picks it up.
        for k, v in kwargs.items():
            cmd.extend([f"--{k}", str(v)])

    log.debug("executing skill %s: %s", manifest.name, cmd)
    proc = await asyncio.create_subprocess_exec(
        *cmd,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        cwd=str(manifest.folder),
    )
    stdout_bytes, stderr_bytes = await proc.communicate()

    return (
        stdout_bytes.decode(errors="replace"),
        stderr_bytes.decode(errors="replace"),
        int(proc.returncode or 0),
    )


# ────────────────────────────────────────────────────────────────────────
#  Snapshots, classification, summary composition
# ────────────────────────────────────────────────────────────────────────


_FILE_RULE_KINDS = {"file_exists", "file_changed"}


def _snapshot_paths_for_rules(rules: list[VerifierRule]) -> dict[str, FileSnapshot]:
    snaps: dict[str, FileSnapshot] = {}
    for rule in rules:
        if rule.kind not in _FILE_RULE_KINDS:
            continue
        path = Path(rule.spec).expanduser()
        snaps[str(path)] = FileSnapshot.capture(path)
    return snaps


def _classify_failure(
    *,
    timed_out: bool,
    exit_code: int,
    rule_results: list[RuleResult],
    stderr: str,
) -> str:
    if timed_out:
        return "timeout"
    if rule_results and not all(r.passed for r in rule_results):
        return "verifier_blocked"
    if exit_code == 0 and (not rule_results or all(r.passed for r in rule_results)):
        return "ok"
    lower = stderr.lower()
    if any(hint in lower for hint in (h.lower() for h in _TOOL_MISSING_HINTS)):
        return "tool_missing"
    return "runtime_error"


def _compose_summary(
    *,
    manifest: SkillManifest,
    verifier_passed: bool,
    verifier_failures: list[str],
    stdout: str,
    stderr: str,
    timed_out: bool,
) -> str:
    head = stdout.strip() or stderr.strip() or "(no output)"
    head = re.sub(r"\s+\n", "\n", head)
    if len(head) > _SUMMARY_HEAD_CHARS:
        head = head[: _SUMMARY_HEAD_CHARS - 1].rstrip() + "…"

    if timed_out:
        prefix = "[TIMED OUT]"
    elif verifier_passed:
        prefix = "[VERIFIED]"
    else:
        prefix = "[UNVERIFIED]"

    lines = [f"{prefix} {manifest.name}", head]
    if verifier_failures:
        lines.append("verifier failures:")
        for fail in verifier_failures[:6]:
            lines.append(f"  - {fail}")
    return "\n".join(lines)


def _persist(
    result: SkillInvocationResult, *, channel: str, manifest: SkillManifest
) -> None:
    metrics = get_metrics()
    metrics.record(
        InvocationRow(
            skill_name=result.skill_name,
            started_at=result.started_at,
            elapsed_ms=result.elapsed_ms,
            exit_code=result.exit_code,
            verified=result.verified,
            input_hash=result.extra.get("input_hash", ""),
            channel=channel,
            failure_tag=result.failure_tag,
            summary=result.summary,
            extra=result.extra,
        )
    )

    try:
        record_exec_history(
            kind="skill.invoke",
            ok=result.verified,
            context=f"skill={result.skill_name}",
            payload={
                "skill": result.skill_name,
                "elapsed_ms": result.elapsed_ms,
                "exit_code": result.exit_code,
                "failure_tag": result.failure_tag,
                "verifier_failures": result.verifier_failures,
                "args": result.extra.get("args", []),
                "channel": channel,
            },
        )
    except Exception as exc:  # pragma: no cover — defensive
        log.debug("exec_history.record raised: %s", exc)


# ────────────────────────────────────────────────────────────────────────
#  Special-case result builders
# ────────────────────────────────────────────────────────────────────────


def _make_unknown_skill_result(
    name: str, channel: str, args: list[str], kwargs: dict[str, Any]
) -> SkillInvocationResult:
    now = datetime.now(timezone.utc)
    return SkillInvocationResult(
        skill_name=name,
        started_at=now,
        elapsed_ms=0,
        exit_code=127,
        raw_stdout="",
        raw_stderr=f"unknown skill: {name}",
        verified=False,
        verifier_failures=[f"skill {name} not in registry"],
        failure_tag="tool_missing",
        summary=f"[UNKNOWN] {name}\nNo skill named {name!r} in the registry. Run `aria skills list` to see what's available.",
        extra={"args": args, "kwargs": kwargs, "input_hash": hash_input(args, kwargs)},
    )


def _make_disabled_skill_result(
    manifest: SkillManifest, channel: str, args: list[str], kwargs: dict[str, Any]
) -> SkillInvocationResult:
    now = datetime.now(timezone.utc)
    status = manifest.frontmatter.status
    return SkillInvocationResult(
        skill_name=manifest.name,
        started_at=now,
        elapsed_ms=0,
        exit_code=126,
        raw_stdout="",
        raw_stderr=f"skill {manifest.name} is {status}",
        verified=False,
        verifier_failures=[f"skill is {status}"],
        failure_tag="trust_blocked",
        summary=(
            f"[BLOCKED] {manifest.name}\n"
            f"Skill is currently {status}; routing skipped. "
            f"See `aria skills show {manifest.name}` for the reactivation path."
        ),
        extra={"args": args, "kwargs": kwargs, "input_hash": hash_input(args, kwargs)},
    )


def _make_confirm_required_result(
    manifest: SkillManifest,
    query: TrustQuery,
    args: list[str],
    kwargs: dict[str, Any],
    channel: str,
    started_at: datetime,
    *,
    reason: str,
    dry_run: bool,
) -> SkillInvocationResult:
    payload = {
        "skill": manifest.name,
        "args": args,
        "kwargs": kwargs,
        "input_hash": query.input_hash,
        "tier": int(query.declared_tier),
        "tier_name": query.declared_tier.name,
        "tos_risk": manifest.frontmatter.tos_risk,
        "reason": reason,
        "would_run": " ".join([sys.executable, str(manifest.body_path), *args]),
    }
    summary = (
        f"[CONFIRM] {manifest.name}\n"
        f"Trust tier: {query.declared_tier.name.lower()}; "
        f"ToS risk: {manifest.frontmatter.tos_risk}.\n"
        f"reason: {reason}\n"
        f"would run: python {manifest.body_path.name} {' '.join(args)}"
    )

    return SkillInvocationResult(
        skill_name=manifest.name,
        started_at=started_at,
        elapsed_ms=0,
        exit_code=0,
        raw_stdout="",
        raw_stderr="",
        verified=False,
        verifier_failures=[],
        failure_tag="trust_blocked",
        summary=summary,
        confirmation_required=True,
        confirm_payload=payload,
        extra={
            "args": args,
            "kwargs": kwargs,
            "input_hash": query.input_hash,
            "dry_run": dry_run,
        },
    )


__all__ = [
    "SkillInvocationResult",
    "invoke",
    "invoke_sync",
]
