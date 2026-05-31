"""
ARIA v11 — Diagnostics CLI
═══════════════════════════════════════════════════════
Aggregate runtime state from every major subsystem and print as plain text.

Usage:
    python -m core.diagnostics              # full report
    python -m core.diagnostics rollback-prompt <name>   # placeholder for Task 25

Reports on:
  * Scheduler        — queue depth, in-flight requests, metrics
  * Verifier         — circuit breaker state, recent failures
  * Knowledge Graph  — entity/edge counts, top types
  * Mem0             — collection size, embedder status
  * Ollama           — daemon health, loaded model, VRAM keep-alive
  * Compressor       — call count, total chars saved
  * Exec history     — most recent rows (success/fail mix)
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

ARIA_DIR = Path.home() / "aria"
# Make core/* importable when run from any cwd.
sys.path.insert(0, str(ARIA_DIR))


def _section(title: str) -> str:
    bar = "─" * max(4, 60 - len(title) - 4)
    return f"\n── {title} {bar}"


def _safe(label: str, fn):
    """Run a probe, catching every exception so one failure doesn't kill the report."""
    try:
        return fn()
    except Exception as e:
        return f"[{label}] unavailable: {e}"


# ─── Probes ──────────────────────────────────────────────────────────────────


def probe_scheduler() -> str:
    from core.scheduler import scheduler

    m = scheduler.metrics
    lines = [
        f"running:        {scheduler.is_running}",
        f"queue depth:    {scheduler.queue_depth}",
        f"queue peak:     {m.queue_depth_peak}",
        f"requests:       {m.completed_requests}/{m.total_requests} completed",
        f"failed:         {m.failed_requests}",
        f"timed out:      {m.timed_out_requests}",
        f"avg wait:       {m.avg_wait_time:.2f}s",
        f"avg inference:  {m.avg_inference_time:.2f}s",
    ]
    return "\n".join(lines)


def probe_verifier() -> str:
    from core.verification import verifier

    breakers = getattr(verifier, "_circuit_breakers", {}) or {}
    if not breakers:
        return "circuit breakers: none tripped (clean state)"
    lines = [f"circuit breakers: {len(breakers)} tracked"]
    for action_key, state in list(breakers.items())[:10]:
        is_open = getattr(state, "is_open", False)
        failures = getattr(state, "failures", 0)
        last_err = getattr(state, "last_error", "")
        mark = "🔴 OPEN" if is_open else "🟢 closed"
        lines.append(
            f"  {mark} {action_key} — failures={failures} "
            f"last_error={(last_err or '')[:60]}"
        )
    return "\n".join(lines)


def probe_knowledge_graph() -> str:
    from core.knowledge_graph import knowledge

    stats = knowledge.get_stats()
    return (
        f"entities:       {stats.get('entities', 0)}\n"
        f"edges:          {stats.get('edges', 0)}\n"
        f"entity types:   {stats.get('entity_types', 0)}\n"
        f"db path:        {knowledge._db_path}"
    )


def probe_mem0() -> str:
    try:
        import core.mem0_memory as m0  # type: ignore
    except ImportError:
        return "mem0_memory module not present"
    except Exception as e:
        return f"mem0_memory import failed: {e}"

    # Cheap probe: just report what's exposed without instantiating the
    # vector store (Qdrant connection is heavy).
    exported = [n for n in dir(m0) if not n.startswith("_")][:12]
    return f"module loaded — exports: {', '.join(exported) or '(none)'}"


def probe_ollama() -> str:
    import urllib.request

    from core.config import get_model, get_ollama_url

    base = get_ollama_url()
    model = get_model()
    out = [f"url:            {base}", f"configured model: {model}"]
    try:
        with urllib.request.urlopen(f"{base}/api/tags", timeout=3) as resp:
            data = json.loads(resp.read().decode())
        models = [m.get("name") for m in data.get("models", [])]
        out.append(f"available:      {', '.join(models) or '(none)'}")
    except Exception as e:
        out.append(f"tags probe failed: {e}")
    try:
        with urllib.request.urlopen(f"{base}/api/ps", timeout=3) as resp:
            data = json.loads(resp.read().decode())
        loaded = data.get("models", [])
        if loaded:
            for m in loaded:
                size_gb = m.get("size", 0) / (1024**3)
                out.append(
                    f"loaded:         {m.get('name')} "
                    f"({size_gb:.1f}GB, expires={m.get('expires_at', 'unknown')})"
                )
        else:
            out.append("loaded:         (no model resident in VRAM)")
    except Exception as e:
        out.append(f"ps probe failed: {e}")
    return "\n".join(out)


def probe_compressor() -> str:
    from core.context_compressor import compressor

    # Don't trigger lazy init in diagnostics — that loads a BERT model.
    initialized = compressor._initialized
    has_backend = compressor._compressor is not None
    if not initialized:
        return "compressor not yet initialized (lazy — loads BERT on first use)"
    if not has_backend:
        return (
            "compressor initialized but backend unavailable (llmlingua not installed?)"
        )
    s = compressor.stats
    return (
        f"calls:          {s['calls']}\n"
        f"original:       {s['total_original_chars']} chars\n"
        f"compressed:     {s['total_compressed_chars']} chars\n"
        f"ratio:          {s['overall_ratio']}\n"
        f"chars saved:    {s['chars_saved']}"
    )


def probe_prompts() -> str:
    """Show currently-promoted prompt versions from the prompt store."""
    try:
        from core.prompt_versions import get_store
    except ImportError:
        return "prompt_versions module not present"

    store = get_store()
    try:
        with store._conn() as conn:  # noqa: SLF001  (probe-only access)
            rows = conn.execute(
                "SELECT name, version, score, promoted_at FROM prompts "
                "WHERE promoted = 1 ORDER BY name"
            ).fetchall()
            promo_count = conn.execute("SELECT COUNT(*) FROM promotions").fetchone()[0]
    except Exception as e:
        return f"prompt_versions probe failed: {e}"

    if not rows:
        return "no prompts promoted yet"

    out = [f"promotions tracked: {promo_count}", "active prompts:"]
    for name, version, score, ts in rows:
        out.append(
            f"  • {name} → v{version}"
            f"{f' (score {score:.3f})' if score is not None else ''}"
        )
    return "\n".join(out)


def probe_exec_history() -> str:
    from core.exec_history import HISTORY_FILE

    if not HISTORY_FILE.exists():
        return "no exec history file"

    try:
        lines = HISTORY_FILE.read_text().strip().splitlines()
    except Exception as e:
        return f"read failed: {e}"
    total = len(lines)
    tail = lines[-50:] if total > 50 else lines
    ok = 0
    fail = 0
    for ln in tail:
        try:
            entry = json.loads(ln)
            (ok := ok + 1) if entry.get("ok") else (fail := fail + 1)
        except Exception:
            continue
    out = [
        f"total entries:  {total}",
        f"last 50:        {ok} ok / {fail} fail",
        "recent rows:",
    ]
    for ln in lines[-5:]:
        try:
            e = json.loads(ln)
            mark = "✅" if e.get("ok") else "❌"
            out.append(f"  {mark} {e.get('cmd', '')[:80]}")
        except Exception:
            continue
    return "\n".join(out)


def probe_goals() -> str:
    """v12 Phase B-EXEC: goal stack snapshot."""
    try:
        from core.goal_stack import GoalKind, get_stack
    except Exception as exc:  # pragma: no cover — defensive
        return f"goal stack unavailable: {exc}"
    stack = get_stack()
    counts = stack.counts_by_kind()
    out = [
        f"open by kind   : standing={counts.get('standing', 0)}, "
        f"short_term={counts.get('short_term', 0)}, "
        f"atomic={counts.get('atomic', 0)}",
    ]
    standing = stack.list(kind=GoalKind.STANDING, limit=3)
    if standing:
        out.append("top standing:")
        for goal in standing:
            out.append(f"  • #{goal.id} (p={goal.priority}) {goal.title}")
    short = stack.list(kind=GoalKind.SHORT_TERM, limit=3)
    if short:
        out.append("recent short-term:")
        for goal in short:
            out.append(f"  • #{goal.id} (p={goal.priority}) {goal.title}")
    return "\n".join(out)


def probe_executive() -> str:
    """v12 Phase B-EXEC: Executive layer status."""
    try:
        from core.executive import get_executive
    except Exception as exc:  # pragma: no cover — defensive
        return f"executive unavailable: {exc}"
    e = get_executive()
    metrics = e.metrics()
    out = [
        f"enabled        : {metrics['enabled']}",
        f"running        : {metrics['running']}",
        f"tick_count     : {metrics['tick_count']}",
        f"tick_seconds   : {metrics['tick_seconds']}",
    ]
    last = metrics.get("last_tick")
    if last:
        action = (last.get("decision") or {}).get("action", "(no decision)")
        skip = last.get("skipped_reason") or ""
        suffix = f" — {skip}" if skip else ""
        out.append(f"last_tick      : {last['started_at']}  {action}{suffix}")
    else:
        out.append("last_tick      : (none yet)")
    return "\n".join(out)


def probe_memory_tree() -> str:
    """v12 Phase C: Memory Tree status."""
    try:
        from core.memory_tree import get_tree
    except Exception as exc:  # pragma: no cover — defensive
        return f"memory tree unavailable: {exc}"
    tree = get_tree()
    if not tree.config.enabled:
        return "memory tree disabled in config"
    s = tree.stats()
    out = [
        f"total leaves   : {s['total_leaves']}",
        f"latest leaf    : {s['latest_leaf_at'] or '(none)'}",
        f"root.md        : {'present' if s['root_exists'] else '(empty)'}",
    ]
    if s["by_domain"]:
        out.append("by domain (top 5):")
        for domain, n in list(s["by_domain"].items())[:5]:
            out.append(f"  {domain:<48s}  {n}")
    return "\n".join(out)


def probe_auto_fetch() -> str:
    """v12 Phase C: Auto-fetch daemon status."""
    try:
        from services.auto_fetch import get_fetcher
    except Exception as exc:  # pragma: no cover — defensive
        return f"auto-fetch unavailable: {exc}"
    f = get_fetcher()
    s = f.status()
    out = [
        f"enabled        : {s['enabled']}",
        f"running        : {s['running']}",
        f"sources        : {len(s['registered_sources'])}",
    ]
    for src in s["registered_sources"][:5]:
        wm = src.get("watermark") or "(none)"
        out.append(f"  - {src['name']:<24s} domain={src['domain']:<28s} wm={wm[:32]}")
    last = s.get("last_report")
    if last:
        out.append(
            f"last_run       : {last['started_at']}  "
            f"added={last['leaves_added']}  failures={len(last['failures'])}"
        )
    return "\n".join(out)


def probe_self_improvement() -> str:
    """v12 Phase E: failure-tag clustering + auto-rollback."""
    try:
        from core.self_improvement_cli import _queue_summary, QUEUE_PATH
        from services.self_improvement_daemon import get_daemon
    except Exception as exc:  # pragma: no cover — defensive
        return f"self-improvement unavailable: {exc}"

    daemon = get_daemon()
    status = daemon.status()
    summary = _queue_summary(QUEUE_PATH, hours=24)

    out = [
        f"enabled        : {status['enabled']}",
        f"auto_rollback  : {status['auto_rollback']}",
        f"queue_path     : {status['queue_path']}",
    ]

    if summary.get("exists"):
        by_lane = summary.get("by_lane") or {}
        if by_lane:
            lanes = ", ".join(f"{k}={v}" for k, v in sorted(by_lane.items()))
            out.append(f"queue (24h)    : {lanes}")
        else:
            out.append("queue (24h)    : (empty)")
        rollbacks = summary.get("rollbacks", 0)
        if rollbacks:
            out.append(f"rollbacks (24h): {rollbacks}")
        top_skills = summary.get("by_skill") or {}
        if top_skills:
            top = ", ".join(f"{k}({v})" for k, v in list(top_skills.items())[:3])
            out.append(f"top_skills     : {top}")
    else:
        out.append("queue          : (no improvement_queue.jsonl yet)")

    last = status.get("last_report")
    if last:
        out.append(
            f"last_run       : clusters={last['clusters_emitted']}  "
            f"rollbacks={last['rollbacks_applied']}  "
            f"elapsed={last['elapsed_s']}s"
        )
    return "\n".join(out)


def probe_self_grounding() -> str:
    """v12 Phase W: self-grounding clarifying questions audit summary."""
    from datetime import datetime, timedelta, timezone
    from pathlib import Path

    audit = Path.home() / "aria" / "memory" / "self_grounding.jsonl"
    out = [f"audit_path     : {audit}"]
    if not audit.exists():
        out.append("audit          : (no checks recorded yet)")
        return "\n".join(out)

    cutoff = datetime.now(timezone.utc) - timedelta(hours=24)
    asked = 0
    skipped = 0
    last_ts: str | None = None
    try:
        with audit.open("r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    record = json.loads(line)
                except Exception:
                    continue
                ts = record.get("ts") or ""
                try:
                    if datetime.fromisoformat(ts) < cutoff:
                        continue
                except Exception:
                    continue
                last_ts = ts
                if record.get("asked"):
                    asked += 1
                else:
                    skipped += 1
    except Exception as exc:
        return f"self_grounding read failed: {exc}"

    out.append(f"24h            : asked={asked} skipped={skipped}")
    if last_ts:
        out.append(f"last_check     : {last_ts}")
    return "\n".join(out)


def probe_webhooks() -> str:
    """v12 Phase T: webhook listener + audit summary."""
    try:
        from core.webhook_cli import _audit_summary, DEFAULT_AUDIT
        from services.webhook_listener import (
            DEFAULT_BIND,
            DEFAULT_PORT,
            SUPPORTED_CHANNELS,
            _load_secrets,
        )
    except Exception as exc:  # pragma: no cover
        return f"webhook unavailable: {exc}"

    secrets = _load_secrets()
    summary = _audit_summary(DEFAULT_AUDIT, hours=24)
    out = [
        f"bind           : {DEFAULT_BIND}:{DEFAULT_PORT}",
        f"channels       : configured={list(secrets.keys())} "
        f"supported={list(SUPPORTED_CHANNELS)}",
    ]
    if summary.get("exists"):
        by_channel = summary.get("by_channel") or {}
        out.append(
            f"24h            : "
            f"by_channel={dict(by_channel)} "
            f"accepted={summary.get('accepted', 0)} "
            f"rejected={summary.get('rejected', {})}"
        )
        if summary.get("last_ts"):
            out.append(f"last_event     : {summary['last_ts']}")
    else:
        out.append("audit          : (no events recorded yet)")
    return "\n".join(out)


def probe_personality() -> str:
    """v12 Phase D-MONOLOGUE: OCEAN trait vector + drift."""
    try:
        from core.personality_ocean import get_personality
    except Exception as exc:  # pragma: no cover — defensive
        return f"personality unavailable: {exc}"
    p = get_personality()
    v = p.ocean
    out = [
        f"OCEAN          : O={v.O:.2f} C={v.C:.2f} E={v.E:.2f} A={v.A:.2f} N={v.N:.2f}"
    ]
    drift = p.last_drift()
    if drift is not None:
        out.append(
            f"last_drift     : score={drift.drift_score:.2f} "
            f"on={drift.nearest_dimension} "
            f"at={drift.checked_at.isoformat(timespec='seconds')}"
        )
    else:
        out.append("last_drift     : (no checks yet)")
    return "\n".join(out)


def probe_skills() -> str:
    """v12 Phase B: registry status + per-skill metric leaderboard."""
    from datetime import timedelta

    try:
        from core.skill_registry import get_registry
    except Exception as exc:  # pragma: no cover — defensive
        return f"skill registry unavailable: {exc}"

    registry = get_registry()
    all_skills = registry.list(enabled_only=False)
    enabled = [m for m in all_skills if m.enabled]
    deferred = [m for m in all_skills if not m.enabled]
    personas = [m for m in all_skills if m.is_persona]
    parse_errors = registry.parse_errors()

    out = [
        f"registered:     {len(all_skills)} skills (enabled={len(enabled)}, "
        f"deferred={len(deferred)}, personas={len(personas)})",
    ]
    if parse_errors:
        out.append(f"parse errors:   {len(parse_errors)}")
        for path, msg in list(parse_errors.items())[:3]:
            out.append(f"  ⚠ {path}: {msg[:80]}")

    # Metrics leaderboard (last 7 days), if any rows exist.
    try:
        from core.skill_metrics import get_metrics

        summaries = get_metrics().summary(since=timedelta(days=7))
    except Exception as exc:
        return "\n".join(out + [f"metrics db unavailable: {exc}"])

    if not summaries:
        out.append("metrics:        no invocations recorded yet")
        return "\n".join(out)

    out.append("metrics (last 7d, top 5 by invocations):")
    for row in summaries[:5]:
        last = (
            row.last_failure_at.strftime("%m-%d %H:%M")
            if row.last_failure_at is not None
            else "(none)"
        )
        out.append(
            f"  • {row.skill_name:<24} "
            f"runs={row.invocations:<4} "
            f"success={row.success_rate:.0%}  "
            f"p50={int(row.p50_ms):4d}ms  p90={int(row.p90_ms):5d}ms  "
            f"last_fail={last}"
        )
    return "\n".join(out)


# ─── Entrypoint ──────────────────────────────────────────────────────────────


def _full_report() -> str:
    started = time.time()
    parts = [
        "ARIA v11 — Diagnostics Report",
        f"generated: {time.strftime('%Y-%m-%d %H:%M:%S')}",
        f"workdir:   {ARIA_DIR}",
    ]
    sections = [
        ("Scheduler", probe_scheduler),
        ("Verifier", probe_verifier),
        ("Knowledge Graph", probe_knowledge_graph),
        ("Mem0", probe_mem0),
        ("Ollama", probe_ollama),
        ("Compressor", probe_compressor),
        ("Prompts", probe_prompts),
        ("Skills", probe_skills),
        ("Goals", probe_goals),
        ("Executive", probe_executive),
        ("Personality", probe_personality),
        ("Memory Tree", probe_memory_tree),
        ("Auto-fetch", probe_auto_fetch),
        ("Self-improvement", probe_self_improvement),
        ("Self-grounding", probe_self_grounding),
        ("Webhooks", probe_webhooks),
        ("Exec History", probe_exec_history),
    ]
    for title, fn in sections:
        parts.append(_section(title))
        parts.append(_safe(title, fn))
    parts.append(_section("Done"))
    parts.append(f"completed in {time.time() - started:.2f}s")
    return "\n".join(parts)


def _rollback_prompt(name: str) -> str:
    """Placeholder for Task 25 (rollback). Stub returns explicit not-implemented."""
    try:
        from core.prompt_versions import revert_last_promotion  # type: ignore

        return revert_last_promotion(name)
    except ImportError:
        return (
            f"rollback-prompt <{name}>: prompt_versions module not yet implemented "
            "(Phase 1.5, Task 20)."
        )


def main(argv: list[str] | None = None) -> int:
    argv = argv if argv is not None else sys.argv[1:]
    if not argv:
        print(_full_report())
        return 0
    cmd = argv[0]
    if cmd == "rollback-prompt" and len(argv) >= 2:
        print(_rollback_prompt(argv[1]))
        return 0
    if cmd in ("-h", "--help", "help"):
        print(__doc__)
        return 0
    print(f"unknown command: {cmd}\n\n{__doc__}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
