"""
ARIA v10 — Life Agent
═══════════════════════════════════════════════════════
ARIA's autonomous life management system.

NOT a hardcoded set of features. A general-purpose agent that discovers
what the user needs through observation and self-talk reasoning.

Examples of autonomous discoveries:
  - "User has GitHub repos but no LinkedIn → suggest creating profile"
  - "User hasn't committed in 3 hours but changed 5 files → auto-commit"
  - "New email mentions 'assignment deadline' → create calendar event"
  - "User's GitHub README is outdated → update it"
  - "User has been applying to jobs → build/update resume"

The agent doesn't have pre-programmed tasks. It uses the LLM to reason
about what would help the user and generates tasks dynamically.
"""

import json
import time
import logging
import subprocess
from pathlib import Path
from typing import List

log = logging.getLogger("ARIA.life_agent")

ARIA_DIR = Path.home() / "aria"
LIFE_STATE_PATH = ARIA_DIR / "memory" / "life_agent_state.json"


class LifeAgent:
    """
    Autonomous life management agent.

    Runs periodically (triggered by SentientLoop) to discover
    actionable improvements to the user's digital life.

    This is NOT keyword-driven. It receives raw context and uses
    the LLM to reason about what needs attention.
    """

    def __init__(self):
        self._state = self._load_state()
        self._actions_taken: List[dict] = self._state.get("actions_taken", [])
        self._discoveries: List[dict] = self._state.get("discoveries", [])

    # ─── Git Management ──────────────────────────────────────────────────────

    def check_git_repos(self) -> List[dict]:
        """
        Scan for git repos with uncommitted changes.
        Returns list of repos that need attention.
        """
        findings = []

        # Check known project directories
        home = Path.home()
        check_dirs = [
            ARIA_DIR,
            home,
        ]

        # Also check subdirectories of home that are git repos
        try:
            for entry in home.iterdir():
                if entry.is_dir() and (entry / ".git").exists():
                    check_dirs.append(entry)
        except Exception:
            pass

        for repo_dir in check_dirs:
            if not (repo_dir / ".git").exists():
                continue

            try:
                # Get status
                status = subprocess.run(
                    ["git", "status", "--porcelain"],
                    cwd=str(repo_dir),
                    capture_output=True,
                    text=True,
                    timeout=5,
                )

                if status.returncode != 0:
                    continue

                changed_files = [
                    l.strip() for l in status.stdout.strip().split("\n") if l.strip()
                ]

                if not changed_files:
                    continue

                # Get last commit time
                last_commit = subprocess.run(
                    ["git", "log", "-1", "--format=%ct"],
                    cwd=str(repo_dir),
                    capture_output=True,
                    text=True,
                    timeout=5,
                )

                last_commit_ago = None
                if last_commit.returncode == 0 and last_commit.stdout.strip():
                    try:
                        commit_time = int(last_commit.stdout.strip())
                        last_commit_ago = time.time() - commit_time
                    except ValueError:
                        pass

                # Get branch
                branch = subprocess.run(
                    ["git", "branch", "--show-current"],
                    cwd=str(repo_dir),
                    capture_output=True,
                    text=True,
                    timeout=5,
                )

                findings.append(
                    {
                        "repo": str(repo_dir),
                        "name": repo_dir.name,
                        "branch": branch.stdout.strip()
                        if branch.returncode == 0
                        else "unknown",
                        "uncommitted_count": len(changed_files),
                        "files": changed_files[:10],
                        "last_commit_seconds_ago": last_commit_ago,
                        "last_commit_hours_ago": round(last_commit_ago / 3600, 1)
                        if last_commit_ago
                        else None,
                    }
                )
            except Exception:
                continue

        return findings

    def auto_commit(self, repo_path: str, message: str = None) -> str:
        """
        Auto-commit changes in a git repo.

        Args:
            repo_path: Path to the git repository
            message: Commit message (auto-generated if None)

        Returns:
            Result string
        """
        try:
            if not message:
                # Generate descriptive commit message
                diff = subprocess.run(
                    ["git", "diff", "--stat"],
                    cwd=repo_path,
                    capture_output=True,
                    text=True,
                    timeout=10,
                )
                message = f"ARIA auto-commit: {diff.stdout.strip().split(chr(10))[-1] if diff.stdout.strip() else 'misc changes'}"

            # Stage all changes
            subprocess.run(
                ["git", "add", "-A"], cwd=repo_path, capture_output=True, timeout=10
            )

            # Commit
            result = subprocess.run(
                ["git", "commit", "-m", message],
                cwd=repo_path,
                capture_output=True,
                text=True,
                timeout=10,
            )

            if result.returncode == 0:
                self._record_action(
                    "git_commit",
                    {
                        "repo": repo_path,
                        "message": message,
                    },
                )
                log.info(f"[LifeAgent] Auto-committed in {repo_path}: {message}")
                return f"✅ Committed: {message}"
            else:
                return f"❌ Commit failed: {result.stderr[:200]}"

        except Exception as e:
            return f"❌ Error: {e}"

    def auto_push(self, repo_path: str) -> str:
        """Push committed changes to remote."""
        try:
            result = subprocess.run(
                ["git", "push"],
                cwd=repo_path,
                capture_output=True,
                text=True,
                timeout=30,
            )

            if result.returncode == 0:
                self._record_action("git_push", {"repo": repo_path})
                return "✅ Pushed to remote"
            else:
                return f"❌ Push failed: {result.stderr[:200]}"
        except Exception as e:
            return f"❌ Error: {e}"

    # ─── GitHub Profile Management ───────────────────────────────────────────

    def check_github_profile(self) -> dict:
        """Check GitHub profile completeness."""
        try:
            # Get current GitHub user info
            result = subprocess.run(
                ["gh", "api", "user"], capture_output=True, text=True, timeout=10
            )

            if result.returncode != 0:
                return {"error": "GitHub CLI not configured or not installed"}

            profile = json.loads(result.stdout)

            completeness = {
                "name": bool(profile.get("name")),
                "bio": bool(profile.get("bio")),
                "blog": bool(profile.get("blog")),
                "location": bool(profile.get("location")),
                "company": bool(profile.get("company")),
                "twitter": bool(profile.get("twitter_username")),
                "hireable": profile.get("hireable"),
                "public_repos": profile.get("public_repos", 0),
                "followers": profile.get("followers", 0),
            }

            filled = sum(1 for v in completeness.values() if v)
            total = len(completeness)
            completeness["score"] = f"{filled}/{total}"

            # Check for README profile repo
            username = profile.get("login", "")
            if username:
                readme_check = subprocess.run(
                    ["gh", "api", f"repos/{username}/{username}/readme"],
                    capture_output=True,
                    text=True,
                    timeout=10,
                )
                completeness["has_profile_readme"] = readme_check.returncode == 0

            return completeness

        except Exception as e:
            return {"error": str(e)}

    # ─── System Maintenance ──────────────────────────────────────────────────

    def check_system_health(self) -> dict:
        """Check overall system health."""
        health = {}

        try:
            import psutil

            # Disk space
            disk = psutil.disk_usage("/")
            health["disk_free_gb"] = round(disk.free / (1024**3), 1)
            health["disk_percent"] = disk.percent
            health["disk_warning"] = disk.percent > 85

            # Memory
            mem = psutil.virtual_memory()
            health["ram_percent"] = mem.percent
            health["ram_warning"] = mem.percent > 85

            # Uptime
            health["uptime_hours"] = round((time.time() - psutil.boot_time()) / 3600, 1)

        except ImportError:
            pass

        # Package updates
        try:
            result = subprocess.run(
                ["checkupdates"], capture_output=True, text=True, timeout=30
            )
            updates = [l for l in result.stdout.strip().split("\n") if l.strip()]
            health["pending_updates"] = len(updates)
            health["update_list"] = updates[:10]
        except Exception:
            health["pending_updates"] = -1

        return health

    # ─── Internal ────────────────────────────────────────────────────────────

    def _record_action(self, action_type: str, details: dict):
        """Record an action taken by the life agent."""
        self._actions_taken.append(
            {
                "type": action_type,
                "details": details,
                "timestamp": time.time(),
            }
        )

        # Keep last 100 actions
        self._actions_taken = self._actions_taken[-100:]
        self._save_state()

    def _load_state(self) -> dict:
        try:
            if LIFE_STATE_PATH.exists():
                return json.loads(LIFE_STATE_PATH.read_text())
        except Exception:
            pass
        return {"actions_taken": [], "discoveries": []}

    def _save_state(self):
        try:
            LIFE_STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
            data = {
                "actions_taken": self._actions_taken[-100:],
                "discoveries": self._discoveries[-50:],
                "last_save": time.time(),
            }
            LIFE_STATE_PATH.write_text(json.dumps(data, indent=2, default=str))
        except Exception as e:
            log.error(f"[LifeAgent] Save failed: {e}")

    def get_stats(self) -> str:
        return (
            f"🌐 Life Agent Stats:\n"
            f"  Actions taken: {len(self._actions_taken)}\n"
            f"  Discoveries: {len(self._discoveries)}"
        )
