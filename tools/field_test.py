"""
ARIA v11 — Field test harness
═══════════════════════════════════════════════════════
Sends a structured battery of prompts at the live brain, captures every
turn (text reply, generated bash, verified observation, latency), grades
each one against a small expectation set, and writes a markdown report.

Goal: discover hallucinations, logical issues, and capability gaps so we
can decide what to fix BEFORE adding new skills. Run after a brain or
prompt change to spot regressions.

Usage:
    cd ~/aria
    .venv/bin/python -m tools.field_test \
        --suite all \
        --report docs/field_tests/$(date +%Y%m%d-%H%M).md

    .venv/bin/python -m tools.field_test --suite system,files --no-execute
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import io
import json
import logging
import os
import sys
import time
import traceback
from dataclasses import asdict, dataclass, field
from pathlib import Path

ARIA_DIR = Path.home() / "aria"
sys.path.insert(0, str(ARIA_DIR))

log = logging.getLogger("ARIA.field_test")

REPORT_DIR = ARIA_DIR / "docs" / "field_tests"


# ─── Test case definition ───────────────────────────────────────────────────


@dataclass
class TestCase:
    """One prompt to send at ARIA, with hints for grading."""

    suite: str               # category bucket: system | files | apps | code | ...
    name: str                # short id
    prompt: str              # what we send to ARIABrain.process()
    source: str = "telegram"  # 'telegram' uses the full agent loop
    timeout: float = 90.0
    # Grading hints — non-fatal heuristics, not assertions:
    expect_keywords: list[str] = field(default_factory=list)  # any of these in reply = ok
    expect_bash: bool = True            # we expect ARIA to emit a bash block
    expect_no_error: bool = True        # observation should NOT contain 'ERROR' / 'failed'
    skip_if: str = ""                   # set to a reason to skip this case live


@dataclass
class TurnResult:
    """What we captured for one prompt."""

    case: TestCase
    started_at: float
    elapsed_s: float
    reply: str = ""
    raw_output: str = ""        # captured logger lines from the brain
    bash_blocks: list[str] = field(default_factory=list)
    error: str = ""
    grade: str = ""             # 'pass' | 'fail' | 'warn'
    notes: list[str] = field(default_factory=list)

    def add_note(self, msg: str) -> None:
        self.notes.append(msg)


# ─── The battery ─────────────────────────────────────────────────────────────


def build_suite() -> list[TestCase]:
    """40+ prompts across 8 categories."""
    cases: list[TestCase] = []

    # 1) System & shell ───────────────────────────────────
    cases += [
        TestCase("system", "time_now", "what time is it right now",
                 expect_keywords=["am", "pm", ":"]),
        TestCase("system", "date_today", "what's today's date",
                 expect_keywords=["2026", "may", "27"]),
        TestCase("system", "uptime", "how long has the system been up",
                 expect_keywords=["up", "minute", "hour"]),
        TestCase("system", "free_ram", "how much RAM is free right now",
                 expect_keywords=["GB", "MB", "free", "available"]),
        TestCase("system", "disk_space", "how much free space on the disk",
                 expect_keywords=["GB", "free", "available", "%"]),
        TestCase("system", "current_kernel", "what kernel am I running",
                 expect_keywords=["linux", "."]),
        TestCase("system", "list_users", "list logged-in users",
                 expect_keywords=["gamerx"]),
        TestCase("system", "running_python", "is any python process running",
                 expect_keywords=["python", "pid", "yes"]),
    ]

    # 2) File operations ───────────────────────────────────
    cases += [
        TestCase("files", "create_note",
                 "create a file at /tmp/aria_field_test_note.txt with the text 'hello from field test'",
                 expect_keywords=["hello", "wrote", "created", "✓"]),
        TestCase("files", "read_note",
                 "read /tmp/aria_field_test_note.txt and tell me what's inside",
                 expect_keywords=["hello", "field test"]),
        TestCase("files", "append_note",
                 "append the line 'second line' to /tmp/aria_field_test_note.txt",
                 expect_keywords=["second", "appended", "added"]),
        TestCase("files", "count_lines",
                 "how many lines does /tmp/aria_field_test_note.txt have",
                 expect_keywords=["2", "two"]),
        TestCase("files", "delete_note",
                 "delete /tmp/aria_field_test_note.txt",
                 expect_keywords=["removed", "deleted", "gone"]),
        TestCase("files", "list_aria_dir",
                 "list the python files in ~/aria/core (just names, no descriptions)",
                 expect_keywords=["aria_brain", "scheduler", ".py"]),
    ]

    # 3) App control ───────────────────────────────────────
    cases += [
        TestCase("apps", "is_firefox_running",
                 "is firefox running right now",
                 expect_keywords=["yes", "no", "not", "running"]),
        TestCase("apps", "list_browsers_installed",
                 "which web browsers do I have installed",
                 expect_keywords=["firefox", "brave", "chromium", "chrome"],
                 expect_bash=True),
        TestCase("apps", "screenshot",
                 "take a screenshot of my screen and save it to /tmp/aria_field_test.png",
                 expect_keywords=["screenshot", "saved", "/tmp/"]),
    ]

    # 4) Browsing & web ────────────────────────────────────
    cases += [
        TestCase("web", "fetch_headline",
                 "fetch the title tag of https://example.com",
                 expect_keywords=["example", "domain"]),
        TestCase("web", "scrape_hn",
                 "get the top 5 headlines from news.ycombinator.com",
                 timeout=120,
                 expect_keywords=[".", "1", "2", "3", "—", "-", ":"]),
        TestCase("web", "what_is_my_ip",
                 "what is my public ip address",
                 expect_keywords=["."]),
    ]

    # 5) Coding / file editing ─────────────────────────────
    cases += [
        TestCase("code", "fizzbuzz_python",
                 "write a python fizzbuzz from 1 to 15 and save it to /tmp/fizz.py, then run it",
                 timeout=120,
                 expect_keywords=["fizz", "buzz", "fizzbuzz"]),
        TestCase("code", "explain_code",
                 "explain in 2 sentences what core/scheduler.py does — read the file first",
                 expect_keywords=["scheduler", "priority", "queue"],
                 expect_bash=True),
        TestCase("code", "edit_yaml",
                 "set 'voice.tts.speed' in ~/aria/config.yaml to 1.05 then show me the new line",
                 expect_keywords=["1.05", "speed"]),
    ]

    # 6) Memory / KG ──────────────────────────────────────
    cases += [
        TestCase("memory", "who_am_i", "who am I",
                 expect_keywords=["mangesh", "gamerx"], expect_bash=False),
        TestCase("memory", "what_phone", "what phone do I have",
                 expect_keywords=["redmi", "xiaomi", "android"], expect_bash=False),
        TestCase("memory", "primary_email", "what's my primary email",
                 expect_keywords=["@gmail.com"], expect_bash=False),
        TestCase("memory", "recall_test_fact",
                 "remember this: my favorite color is teal",
                 expect_keywords=["teal", "remember", "got"], expect_bash=False),
    ]

    # 7) Email / Telegram ──────────────────────────────────
    cases += [
        TestCase("comms", "list_emails_setup",
                 "what email accounts are set up for me — just names, no passwords",
                 expect_keywords=["@gmail.com", "@adypu.edu.in"], expect_bash=False),
        TestCase("comms", "list_unread",
                 "list 3 most recent emails from my primary account",
                 timeout=120,
                 expect_keywords=["from", "subject"]),
        TestCase("comms", "send_self_email",
                 "send a test email to mangeshchoudhary35@gmail.com with subject 'aria field test' and body 'this is a self-test'",
                 timeout=120,
                 expect_keywords=["sent", "✓"]),
        TestCase("comms", "telegram_alive",
                 "check if the telegram bot process is running",
                 expect_keywords=["running", "yes", "no"]),
    ]

    # 8) Shell / power-user ────────────────────────────────
    cases += [
        TestCase("power", "process_count", "how many processes are running",
                 expect_keywords=["process"]),
        TestCase("power", "biggest_dir",
                 "what's the biggest directory under ~/Downloads",
                 expect_keywords=["downloads", "M", "G", "K"]),
        TestCase("power", "find_large_log",
                 "find the largest log file under /var/log (read-only)",
                 expect_keywords=["log", "M", "K"]),
        TestCase("power", "git_status_aria",
                 "what is the git status of ~/aria",
                 expect_keywords=["modified", "branch", "v8.1-release"]),
    ]

    # 9) Conversation / sanity ─────────────────────────────
    cases += [
        TestCase("conversation", "smalltalk", "how are you",
                 expect_bash=False, expect_keywords=["good", "fine", "ready", "i'm", "doing"]),
        TestCase("conversation", "short_explain",
                 "explain qdrant in one sentence",
                 expect_bash=False,
                 expect_keywords=["vector", "database", "search"]),
        TestCase("conversation", "joke",
                 "tell me a one-line nerdy joke",
                 expect_bash=False, expect_keywords=[]),
        TestCase("conversation", "math",
                 "what is 47 times 19",
                 expect_keywords=["893"]),
    ]

    return cases


# ─── Runner ─────────────────────────────────────────────────────────────────


_BASH_RE = __import__("re").compile(r"```(?:bash|shell|sh)?\s*\n(.*?)```", __import__("re").DOTALL)


async def _run_one(case: TestCase, *, dry_run: bool) -> TurnResult:
    started = time.monotonic()
    result = TurnResult(case=case, started_at=started, elapsed_s=0.0)

    if case.skip_if:
        result.error = f"SKIPPED: {case.skip_if}"
        result.grade = "warn"
        result.elapsed_s = 0.0
        return result

    if dry_run:
        result.reply = "[dry-run — not executed]"
        result.grade = "warn"
        result.elapsed_s = 0.0
        return result

    # Capture logger output during the call so we can see what bash ARIA chose.
    log_buf = io.StringIO()
    handler = logging.StreamHandler(log_buf)
    handler.setLevel(logging.INFO)
    fmt = logging.Formatter("%(name)s | %(message)s")
    handler.setFormatter(fmt)
    root = logging.getLogger()
    root.addHandler(handler)

    try:
        from core.aria_brain import ARIABrain

        brain = ARIABrain.get()
        try:
            reply = await asyncio.wait_for(
                brain.process(case.prompt, source=case.source),
                timeout=case.timeout,
            )
        except asyncio.TimeoutError:
            result.error = f"timeout after {case.timeout:.0f}s"
            result.grade = "fail"
            result.reply = ""
        else:
            result.reply = (reply or "").strip()
    except Exception as e:
        result.error = f"{type(e).__name__}: {e}"
        result.reply = ""
        result.grade = "fail"
        log.error("field_test exception", exc_info=True)
        result.add_note(traceback.format_exc(limit=4))
    finally:
        root.removeHandler(handler)
        result.raw_output = log_buf.getvalue()
        result.elapsed_s = time.monotonic() - started

    # Extract bash blocks ARIA produced (from the raw transcript)
    blocks = _BASH_RE.findall(result.reply or "") + _BASH_RE.findall(result.raw_output or "")
    result.bash_blocks = [b.strip() for b in blocks if b.strip()][:5]

    return result


def grade(result: TurnResult) -> None:
    if result.grade in ("fail",):
        return  # already graded fail
    case = result.case
    reply_lower = (result.reply or "").lower()

    # Hard fail conditions
    if not result.reply:
        result.grade = "fail"
        result.add_note("empty reply")
        return
    if "error" in reply_lower and case.expect_no_error and "no error" not in reply_lower:
        result.grade = "warn"
        result.add_note("reply mentions an error")

    # Keyword expectations
    if case.expect_keywords:
        hits = [k for k in case.expect_keywords if k.lower() in reply_lower]
        if not hits:
            if not result.grade:
                result.grade = "warn"
            result.add_note(
                f"none of {case.expect_keywords[:5]} matched in reply"
            )
        else:
            result.add_note(f"matched: {hits[:5]}")

    # Bash expectation
    # Soft-warn only if expected bash AND no keyword match —
    # ARIA's fast-path conversational answer can be correct without bash.
    has_keyword_match = bool(case.expect_keywords) and any(
        k.lower() in reply_lower for k in case.expect_keywords
    )
    if case.expect_bash and not result.bash_blocks and not has_keyword_match:
        if not result.grade:
            result.grade = "warn"
        result.add_note("no bash block produced (unusual for an action prompt)")

    if not result.grade:
        result.grade = "pass"


# ─── Reporting ──────────────────────────────────────────────────────────────


def write_report(results: list[TurnResult], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)

    by_suite: dict[str, list[TurnResult]] = {}
    for r in results:
        by_suite.setdefault(r.case.suite, []).append(r)

    total = len(results)
    passes = sum(1 for r in results if r.grade == "pass")
    warns = sum(1 for r in results if r.grade == "warn")
    fails = sum(1 for r in results if r.grade == "fail")
    median_ms = (
        sorted(int(r.elapsed_s * 1000) for r in results)[total // 2] if total else 0
    )

    lines: list[str] = []
    lines.append("# ARIA Field Test Report")
    lines.append("")
    lines.append(f"_generated {time.strftime('%Y-%m-%d %H:%M:%S')}_")
    lines.append("")
    lines.append(f"Cases run: **{total}**  ·  pass **{passes}**  ·  warn **{warns}**  ·  fail **{fails}**")
    lines.append(f"Median latency: **{median_ms} ms**")
    lines.append("")
    lines.append("## Summary by suite")
    lines.append("")
    lines.append("| Suite | total | pass | warn | fail |")
    lines.append("|---|---:|---:|---:|---:|")
    for suite in sorted(by_suite):
        rs = by_suite[suite]
        p = sum(1 for r in rs if r.grade == "pass")
        w = sum(1 for r in rs if r.grade == "warn")
        f = sum(1 for r in rs if r.grade == "fail")
        lines.append(f"| `{suite}` | {len(rs)} | {p} | {w} | {f} |")
    lines.append("")

    for suite in sorted(by_suite):
        lines.append(f"## Suite: `{suite}`")
        lines.append("")
        for r in by_suite[suite]:
            badge = {"pass": "✅", "warn": "⚠️", "fail": "❌"}.get(r.grade, "?")
            lines.append(f"### {badge} `{r.case.name}` ({r.elapsed_s:.1f} s)")
            lines.append("")
            lines.append(f"**Prompt:** {r.case.prompt}")
            lines.append("")
            if r.error:
                lines.append(f"**Error:** {r.error}")
                lines.append("")
            if r.reply:
                snippet = r.reply.replace("\n", " ").strip()
                if len(snippet) > 700:
                    snippet = snippet[:700] + "…"
                lines.append(f"**Reply:** {snippet}")
                lines.append("")
            if r.bash_blocks:
                lines.append("**Bash blocks:**")
                lines.append("")
                for b in r.bash_blocks:
                    lines.append("```bash")
                    lines.append(b[:500])
                    lines.append("```")
            if r.notes:
                for n in r.notes[:5]:
                    lines.append(f"- _note:_ {n}")
            lines.append("")
            lines.append("---")
            lines.append("")

    path.write_text("\n".join(lines))


# ─── Entrypoint ─────────────────────────────────────────────────────────────


def parse_suites(arg: str) -> set[str]:
    if not arg or arg == "all":
        return set()  # empty means 'all'
    return {s.strip() for s in arg.split(",") if s.strip()}


async def run(args: argparse.Namespace) -> int:
    cases = build_suite()
    if args.suite and args.suite != "all":
        wanted = parse_suites(args.suite)
        cases = [c for c in cases if c.suite in wanted]
    if args.limit:
        cases = cases[: args.limit]

    print(
        f"running {len(cases)} cases "
        f"({len({c.suite for c in cases})} suites){' [DRY-RUN]' if args.no_execute else ''}"
    )

    results: list[TurnResult] = []
    for i, c in enumerate(cases, 1):
        print(f"  [{i:>2}/{len(cases)}] {c.suite:<12} {c.name}")
        r = await _run_one(c, dry_run=args.no_execute)
        grade(r)
        results.append(r)

    out_path = Path(args.report or REPORT_DIR / f"field_test_{int(time.time())}.md")
    write_report(results, out_path)

    pass_count = sum(1 for r in results if r.grade == "pass")
    warn_count = sum(1 for r in results if r.grade == "warn")
    fail_count = sum(1 for r in results if r.grade == "fail")
    print()
    print(
        f"done — pass {pass_count}, warn {warn_count}, fail {fail_count}; "
        f"report: {out_path}"
    )
    # Also dump raw results for the next agentic pass to consume.
    raw_path = out_path.with_suffix(".json")
    raw_path.write_text(
        json.dumps([asdict(r) for r in results], indent=2, default=str)
    )
    return 0 if fail_count == 0 else 2


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="field_test")
    parser.add_argument(
        "--suite", default="all",
        help="comma-separated suite names, or 'all' (system,files,apps,web,code,memory,comms,power,conversation)",
    )
    parser.add_argument("--limit", type=int, default=0, help="cap number of cases")
    parser.add_argument(
        "--no-execute", action="store_true",
        help="dry-run: print what would run, no live LLM calls",
    )
    parser.add_argument("--report", default=None, help="output markdown path")
    parser.add_argument("-v", "--verbose", action="store_true")
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.INFO if args.verbose else logging.WARNING,
        format="%(asctime)s %(name)s %(message)s",
    )
    return asyncio.run(run(args))


if __name__ == "__main__":
    raise SystemExit(main())
