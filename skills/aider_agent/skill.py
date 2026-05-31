#!/usr/bin/env python3
"""
ARIA Aider Skill — Git-aware AI pair programmer driven by your local LLM.

Wraps `aider` (https://aider.chat) so ARIA can edit files in any repo using
the same scheduler-routed Ollama instance the rest of the brain uses. Aider
gives much sharper file-edit primitives than dropping a bash heredoc through
agent_loop:

  * Real diff-based edits (no whole-file rewrites).
  * Git-aware — commits each successful change with a sensible message.
  * Stays inside one repo at a time and respects .gitignore.
  * Works with any local model exposed via OpenAI-compatible API
    (Ollama at /v1).

Usage from ARIA / SKILLS_REGISTRY.md:

    python3 ~/aria/skills/aider_agent.py "Fix the off-by-one in core/agent_loop.py"
    python3 ~/aria/skills/aider_agent.py --repo ~/projects/foo "Add a __repr__ to User"
    python3 ~/aria/skills/aider_agent.py --files core/scheduler.py "Add a stop_now() helper"

The skill is self-bootstrapping: if `aider-chat` is not in the venv it offers
to install it. Set ARIA_AIDER_AUTOINSTALL=1 to skip the prompt and install
silently.

Routing:
    All LLM traffic goes through Ollama at the configured base URL. Aider
    sees an OpenAI-compatible endpoint, so we set OPENAI_API_BASE and
    OPENAI_API_KEY environment variables before invoking it.

Safety:
    Aider is git-aware. We refuse to run inside a non-git directory unless
    --no-git is explicitly passed. For paid-cloud safety, --no-stream and
    --no-auto-commits are off by default but can be flipped.
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

ARIA_DIR = Path.home() / "aria"
VENV_PYTHON = ARIA_DIR / ".venv" / "bin" / "python"
AIDER_BIN_VENV = ARIA_DIR / ".venv" / "bin" / "aider"


def _find_aider() -> str | None:
    """Return the aider executable path, preferring the project venv."""
    if AIDER_BIN_VENV.is_file() and os.access(AIDER_BIN_VENV, os.X_OK):
        return str(AIDER_BIN_VENV)
    found = shutil.which("aider")
    return found


def _install_aider(silent: bool) -> str | None:
    if not silent:
        print(
            "❓ aider-chat is not installed in ~/aria/.venv. Install it now? [y/N]: ",
            end="",
            flush=True,
        )
        if input().strip().lower() not in ("y", "yes"):
            return None

    pip = ARIA_DIR / ".venv" / "bin" / "pip"
    if not pip.is_file():
        print("❌ ~/aria/.venv/bin/pip not found — fix the venv before continuing.")
        return None

    print("📦 pip install aider-chat (~150 MB) …")
    proc = subprocess.run(
        [str(pip), "install", "--upgrade", "aider-chat"],
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        print(proc.stdout)
        print(proc.stderr, file=sys.stderr)
        return None
    print("✅ aider-chat installed")
    return _find_aider()


def _ollama_env() -> dict[str, str]:
    """Build env vars that point aider at the local Ollama OpenAI endpoint."""
    try:
        from core.config import get_model, get_ollama_url

        base = get_ollama_url()
        model = get_model()
    except Exception:
        base = "http://localhost:11434"
        model = "qwen3.5:4b"
    return {
        "OPENAI_API_BASE": f"{base}/v1",
        "OPENAI_API_KEY": "ollama",
        "ARIA_AIDER_MODEL": f"ollama_chat/{model}",
    }


def _is_git_repo(path: Path) -> bool:
    return (path / ".git").exists() or (path / ".git").is_file()


def _build_argv(args: argparse.Namespace, env: dict[str, str]) -> list[str]:
    argv = [
        # By default aider needs a model spec. We use Ollama via the openai
        # provider — aider supports `ollama_chat/<model>` directly.
        "--model",
        env["ARIA_AIDER_MODEL"],
        # No streaming: simpler for ARIA's stdout capture.
        "--no-stream",
        # Quiet header banner & UI fluff.
        "--no-pretty",
        # Don't open a chat REPL — single-shot prompt.
        "--message",
        args.prompt,
        # Don't try to use git for repos that aren't git-tracked.
    ]
    if args.no_git:
        argv.append("--no-git")
    if args.no_auto_commits:
        argv.append("--no-auto-commits")
    if args.yes:
        argv.append("--yes")
    if args.files:
        # Aider takes positional file args at the end.
        argv.extend(args.files)
    return argv


def _run_aider(args: argparse.Namespace) -> int:
    silent = bool(int(os.environ.get("ARIA_AIDER_AUTOINSTALL", "0")))
    aider = _find_aider()
    if not aider:
        aider = _install_aider(silent=silent)
        if not aider:
            print("❌ aider-chat unavailable — cannot run skill.")
            return 1

    repo = Path(args.repo or os.getcwd()).resolve()
    if not repo.is_dir():
        print(f"❌ repo not found: {repo}")
        return 1
    if not args.no_git and not _is_git_repo(repo):
        print(
            f"❌ {repo} is not a git repo. Re-run with --no-git "
            "(no auto-commits, edits are written in place) if that's what you want."
        )
        return 1

    env = {**os.environ, **_ollama_env()}
    argv = [aider, *_build_argv(args, env)]
    print(f"🛠️  aider in {repo} → {args.prompt[:80]}")
    proc = subprocess.run(argv, cwd=str(repo), env=env)
    return proc.returncode


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="aider_agent",
        description="ARIA skill: drive aider against your local Ollama LLM.",
    )
    parser.add_argument("prompt", help="Natural-language instruction for aider")
    parser.add_argument(
        "--repo",
        default=None,
        help="Repository root (default: current working directory)",
    )
    parser.add_argument(
        "--files",
        nargs="*",
        default=[],
        help="Files to expose to aider's context (relative to --repo)",
    )
    parser.add_argument(
        "--no-git",
        action="store_true",
        help="Run aider without git integration (no auto-commits)",
    )
    parser.add_argument(
        "--no-auto-commits",
        action="store_true",
        help="Disable aider's automatic per-edit git commits",
    )
    parser.add_argument(
        "--yes",
        action="store_true",
        help="Pass --yes to aider (skip interactive confirmations)",
    )
    args = parser.parse_args(argv)
    return _run_aider(args)


if __name__ == "__main__":
    raise SystemExit(main())
