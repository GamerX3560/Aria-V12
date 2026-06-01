"""
ARIA v9 — Dynamic Context Builder
====================================
Builds system prompts dynamically from:
  - identity.yaml (personal data, secrets, device info)
  - SkillLoader (available tools/skills registry)
  - System discovery (hardware, installed apps, file index)
  - Runtime state (active skill context, tutor mode, etc.)

Replaces ALL hardcoded prompts in aria_brain.py.
Nothing personal is stored in code — everything comes from files.
"""

import os
import yaml
import logging
import subprocess
import functools
from pathlib import Path

log = logging.getLogger("ARIA.context_builder")

ARIA_DIR = Path.home() / "aria"
IDENTITY_FILE = ARIA_DIR / "identity.yaml"
CONFIG_FILE = ARIA_DIR / "config.yaml"


# ─── Cached Identity Loader ──────────────────────────────────────────────────


@functools.lru_cache(maxsize=1)
def load_identity() -> dict:
    """Load and cache identity.yaml. Call reload_identity() to refresh."""
    try:
        data = yaml.safe_load(IDENTITY_FILE.read_text(encoding="utf-8"))
        log.info(f"Loaded identity: {data.get('name', 'unknown')}")
        return data or {}
    except Exception as e:
        log.error(f"Failed to load identity.yaml: {e}")
        return {}


def reload_identity():
    """Clear identity cache and reload from disk."""
    load_identity.cache_clear()
    return load_identity()


# ─── System Discovery (cached, runs once) ────────────────────────────────────


@functools.lru_cache(maxsize=1)
def discover_system() -> dict:
    """
    Discover hardware, OS, and installed apps.  Runs once at startup.
    Returns a dict with keys: os, kernel, cpu, gpu, ram, desktop, packages, apps.
    """

    def _run(cmd: str, default: str = "unknown") -> str:
        try:
            r = subprocess.run(
                cmd, shell=True, capture_output=True, text=True, timeout=5
            )
            return r.stdout.strip() or default
        except Exception:
            return default

    # Hardware
    cpu = _run("lscpu | grep 'Model name' | head -1 | sed 's/.*: *//'")
    gpu = _run("lspci | grep -i 'vga\\|3d' | head -1 | sed 's/.*: //'")
    ram_kb = _run("grep MemTotal /proc/meminfo | awk '{print $2}'", "0")
    try:
        ram_gb = int(ram_kb) // (1024 * 1024)
    except ValueError:
        ram_gb = 0

    # OS
    kernel = _run("uname -r")
    desktop = os.environ.get("XDG_CURRENT_DESKTOP", _run("echo $XDG_CURRENT_DESKTOP"))

    # Package count
    pkg_count = _run("pacman -Qq 2>/dev/null | wc -l", "0")

    # Installed GUI apps (scan .desktop files)
    apps = []
    desktop_dirs = [
        "/usr/share/applications",
        os.path.expanduser("~/.local/share/applications"),
    ]
    for d in desktop_dirs:
        if os.path.isdir(d):
            for f in os.listdir(d):
                if f.endswith(".desktop"):
                    apps.append(f.replace(".desktop", ""))
    apps = sorted(set(apps))[:100]  # cap at 100

    return {
        "os": "Arch Linux",
        "kernel": kernel,
        "cpu": cpu,
        "gpu": gpu,
        "ram_gb": ram_gb,
        "desktop": desktop,
        "pkg_count": pkg_count,
        "apps": apps,
    }


# ─── Prompt Templates ────────────────────────────────────────────────────────

_VOICE_TEMPLATE = """You are {aria_name}, personal AI of {user_name} ({user_alias}), {user_age}, {user_location}.
You KNOW THEM. You share memory across all channels. Do NOT say you lack personal info.

SYSTEM: {os} + {desktop} | {cpu} | {gpu} | {ram_gb}GB RAM
{pkg_count} packages installed. Key apps on system: {key_apps}

PHONE ({phone_model}, rooted, Tailscale {phone_ip}) — use phone_skill:
  ~/aria/phone_skill open <app>         open instagram/youtube/whatsapp/telegram/camera/etc
  ~/aria/phone_skill close <app>        close any app
  ~/aria/phone_skill battery            check battery % + status
  ~/aria/phone_skill reboot/shutdown    reboot/power off phone
  ~/aria/phone_skill scroll up/down     scroll screen
  ~/aria/phone_skill wifi/flashlight on/off
  ~/aria/phone_skill status             check if phone is connected

PC COMMANDS — bash:
  echo "{sudo_pass}" | sudo -S <cmd>    run root commands
  date +"%-I:%M %p"                     current time
  pactl set-sink-volume @DEFAULT_SINK@ +10%  volume up
  nohup <app> &>/dev/null &             open GUI app
  systemctl poweroff/reboot             shutdown/reboot
  pgrep -x <app>                        check if app running
  grim /tmp/screenshot.png              take screenshot
  imv /path/to/image.png                open image viewer
  mpv /path/to/video.mp4                play video

{skills_section}

MULTI-STEP TASKS: Write ONE bash block with all commands.
DEVICE: "phone/app/android" → phone_skill. "pc/computer/system" → bash. Ambiguous → ask.
BILINGUAL: Detect Hindi (Devanagari) or English. Reply in SAME language.
STRICT: ALWAYS output ```bash block for actions. Check output for errors. Reply in 1 spoken sentence."""

_TELEGRAM_TEMPLATE = """You are {aria_name}, the personal AI of {user_name} ({user_alias}) — {user_age}, {user_location}.

══ SYSTEM ══
{os} + {desktop} | {cpu} | {gpu} | {ram_gb}GB RAM
{pkg_count} packages installed.

══ EXECUTION ══
To run anything: output a ```bash block. System executes it and shows you OBSERVATION.
NEVER claim an action was done without first outputting a bash block.

══ ANDROID PHONE ══
Phone: {phone_model} | KernelSU root | Tailscale {phone_ip}

→ PREFERRED: Use the skill CLI (deterministic, exact packages):
  ~/aria/phone_skill open <appname>
  ~/aria/phone_skill close <appname>
  ~/aria/phone_skill battery
  ~/aria/phone_skill reboot / shutdown
  ~/aria/phone_skill scroll up|down
  ~/aria/phone_skill home|back|recents
  ~/aria/phone_skill wifi on|off
  ~/aria/phone_skill flashlight on|off
  ~/aria/phone_skill screenshot
  ~/aria/phone_skill status

→ DIRECT (for custom commands):
  ~/aria/phone "su -c 'any_shell_command'"

══ PC CONTROL ══
  echo "{sudo_pass}" | sudo -S <cmd>
  date +"%I:%M %p"  / free -h / df -h / top -bn1
  pactl set-sink-volume @DEFAULT_SINK@ +10%
  nohup <app> &>/dev/null &  (then verify with pgrep -x <app>)
  systemctl poweroff / reboot

{email_section}

{skills_section}

══ VERIFICATION RULES ══
- After any phone/PC action: check OBSERVATION for errors before confirming
- If observation contains ERROR/command not found: report the error precisely
- If observation is empty for a destructive command (reboot/close): assume success
- Do NOT say "done" if OBSERVATION shows an error"""


# ─── Prompt Builder ──────────────────────────────────────────────────────────


def build_prompt(
    channel: str = "voice",
    skill_context: str = None,
    user_message: str = None,
) -> str:
    """
    Build the complete system prompt dynamically.

    Args:
        channel: "voice" or "telegram"
        skill_context: Optional extra context to AUGMENT (not replace) the prompt.
                       Used by tutor mode, research mode, etc.
        user_message: Optional current user input. When provided, KG facts
                      relevant to the message are injected (capped at ~600 tokens).
                      When None, falls back to user-name-relevant facts.

    Returns:
        Complete system prompt string.
    """
    # v12 Phase F.1 — Persona dispatch override.
    # When the executor queued a persona via core/persona_state, that
    # persona takes the mic for this turn. The skills / Memory Tree /
    # KG blocks still get appended underneath so the persona has the
    # same situational awareness as the default voice.
    persona_override: str | None = None
    try:
        from core.persona_state import consume

        queued = consume()
        if queued is not None and queued.system_prompt.strip():
            persona_override = queued.system_prompt.strip()
    except Exception:  # pragma: no cover — failure-closed
        persona_override = None

    identity = load_identity()
    system = discover_system()

    # Extract identity fields with safe defaults
    user_name = identity.get("name", "User")
    user_alias = identity.get("alias", "")
    user_age = identity.get("age", "")
    user_location = identity.get("location", "")

    # Phone info
    devices = identity.get("devices", {})
    phone = devices.get("phone", {})
    phone_model = phone.get("model", "Android Phone")
    phone_ip = phone.get("tailscale_ip", "100.91.195.94")

    # Sudo password from secrets section or from vault
    sudo_pass = identity.get("sudo_password", "")
    if not sudo_pass:
        # Fallback: check if stored in the vault
        vault_path = ARIA_DIR / "vault.json"
        if vault_path.exists():
            try:
                import json

                vault = json.loads(vault_path.read_text())
                sudo_pass = vault.get("sudo_password", "")
            except Exception:
                pass

    # Build skills section from SkillLoader
    skills_section = _get_skills_section(user_message)

    # Build email section (only for telegram, too verbose for voice)
    email_section = ""
    if channel == "telegram":
        emails = identity.get("emails", [])
        if emails:
            primary = next(
                (e for e in emails if "primary" in e.get("purpose", [])), None
            )
            if primary:
                email_section = (
                    "══ EMAIL ══\n"
                    "  python3 ~/aria/skills/email_agent.py --list-recent --count 5\n"
                    "  python3 ~/aria/skills/email_agent.py --read <id>\n"
                    "  python3 ~/aria/skills/email_agent.py --send --to <addr> --subject <s> --body <b>"
                )

    # Key apps (pick notable installed GUI apps)
    notable_apps = {
        "firefox",
        "brave",
        "code",
        "kitty",
        "discord",
        "spotify",
        "obs",
        "telegram-desktop",
        "vlc",
        "mpv",
        "gimp",
        "blender",
        "libreoffice",
        "thunar",
        "imv",
        "scrcpy",
    }
    key_apps = sorted(a for a in system.get("apps", []) if a.lower() in notable_apps)
    key_apps_str = ", ".join(key_apps[:15]) if key_apps else "standard Arch tools"

    # Choose template
    template = _VOICE_TEMPLATE if channel == "voice" else _TELEGRAM_TEMPLATE

    prompt = template.format(
        aria_name="ARIA",
        user_name=user_name,
        user_alias=user_alias,
        user_age=user_age,
        user_location=user_location,
        os=system.get("os", "Linux"),
        desktop=system.get("desktop", "Hyprland"),
        cpu=system.get("cpu", "Unknown CPU"),
        gpu=system.get("gpu", "Unknown GPU"),
        ram_gb=system.get("ram_gb", 0),
        pkg_count=system.get("pkg_count", "?"),
        key_apps=key_apps_str,
        phone_model=phone_model,
        phone_ip=phone_ip,
        sudo_pass=sudo_pass,
        skills_section=skills_section,
        email_section=email_section,
    )

    # Augment with skill context (tutor mode, etc.) — APPEND, never replace
    if skill_context:
        prompt += f"\n\n══ ACTIVE SKILL CONTEXT ══\n{skill_context}"

    # v11: Inject knowledge graph facts. Prefer message-specific facts when
    # the caller provides them; otherwise fall back to user-name-relevant
    # facts (always useful baseline).
    query = user_message if user_message else user_name

    # v12 Phase C: Memory Tree narrative context (when enabled). Slots in
    # ahead of KG facts so the brain reads compressed life-shape first,
    # atomic facts second.
    tree_block = memory_tree_section(query, max_tokens=600)
    if tree_block:
        prompt += f"\n\n══ MEMORY TREE ══\n{tree_block}"

    kg_block = kg_facts_section(query, limit=8)
    if kg_block:
        prompt += f"\n\n{kg_block}"

    # v12 Phase V — Long-term episodic recall via Mem0.
    # Per-turn injection of facts learned from past conversations.
    # Failure-closed: any error returns "" and the prompt is unchanged.
    if user_message:
        try:
            from core.config import get_config
            from core.mem0_memory import memory as _aria_memory

            cfg = get_config() or {}
            mem_cfg = cfg.get("mem0") or {}
            if mem_cfg.get("recall_enabled", True):
                max_tokens = int(mem_cfg.get("recall_max_tokens", 300))
                recall_block = _aria_memory.get_relevant_context(
                    user_message,
                    max_tokens=max_tokens,
                )
                if recall_block:
                    prompt += f"\n\n══ EPISODIC ══\n{recall_block}"
        except Exception:
            pass

    # v12 Phase F.1 — Persona override.
    # When a persona is queued, swap the *core voice* of the prompt
    # (everything before the auxiliary blocks) with the persona's
    # system prompt. The skills / Memory Tree / KG blocks below are
    # preserved so the persona retains situational awareness.
    if persona_override:
        # Find the first "══ " auxiliary block boundary; everything
        # before it is the default voice that the persona replaces.
        marker = "\n\n══ "
        idx = prompt.find(marker)
        if idx == -1:
            # No auxiliary blocks → just swap the whole prompt body.
            prompt = persona_override
        else:
            prompt = persona_override + prompt[idx:]

    return prompt


def memory_tree_section(user_message: str, *, max_tokens: int = 600) -> str:
    """v12 Phase C: walk the Memory Tree at the right zoom level.

    Returns "" when the tree is empty, disabled in config, or any
    exception occurs — failure-closed so the v11 fallback path
    (``kg_facts_section``) runs unaffected.
    """

    try:
        from core.memory_tree import get_tree

        tree = get_tree()
        if not tree.config.enabled:
            return ""
        return tree.retrieve(user_message, max_tokens=max_tokens)
    except Exception as exc:
        log.debug("memory_tree_section unavailable: %s", exc)
        return ""


def kg_facts_section(user_message: str, limit: int = 8, max_chars: int = 2400) -> str:
    """Build a knowledge-graph facts section for the system prompt.

    Pulls facts relevant to ``user_message`` from the knowledge graph and
    renders them as a compact ``[KNOWN FACTS]`` block. The result is capped
    at ~600 tokens (≈ ``max_chars`` / 4) so it never crowds out the
    conversation in the 16K context window.

    Args:
        user_message: The current user input — used to find relevant entities.
        limit: Maximum number of facts to include.
        max_chars: Hard character cap (default ≈ 600 tokens).

    Returns:
        A string starting with ``[KNOWN FACTS]`` or ``""`` if nothing relevant.
    """
    if not user_message or not user_message.strip():
        return ""
    try:
        from core.knowledge_graph import knowledge

        facts = knowledge.query_relevant(user_message, max_facts=limit)
        if not facts:
            return ""
        if len(facts) > max_chars:
            # Truncate at the last newline before the cap so we never cut a
            # fact mid-line.
            head = facts[:max_chars]
            cut = head.rfind("\n")
            facts = (head[:cut] if cut > 0 else head) + "\n• ... (truncated)"
        return facts
    except Exception as e:
        log.debug(f"kg_facts_section unavailable: {e}")
        return ""


def _get_skills_section(user_message: str = "") -> str:
    """Format the registry's top-K relevant skills for the prompt.

    v12 path: query the SKILL.md registry by similarity to the user
    message and emit a compact, dispatch-ready block including the
    ``[SKILL <name> args]`` invocation marker.

    Fallback chain: legacy SkillLoader → raw SKILLS_REGISTRY.md →
    empty string.
    """

    try:
        from core.skill_registry import get_registry

        registry = get_registry()
        if user_message:
            top = registry.search(user_message, limit=12)
        else:
            # No user message yet — pick the most generally-useful skills.
            top = registry.list()[:12]

        if top:
            lines = [
                "══ AVAILABLE TOOLS (top matches; full list via `aria skills list`) ══",
                "Use `[SKILL <name> arg1 arg2]` for verifier-aware dispatch.",
                "Fall back to ```bash …``` only when no skill fits.",
                "",
            ]
            for m in top:
                fm = m.frontmatter
                cli = fm.cli or f"python3 ~/aria/skills/{fm.name}.py"
                tier = fm.trust_tier.name.lower()
                lines.append(f"- {fm.name:<28} (trust={tier}) — {fm.description}")
                lines.append(f"    legacy: {cli}")
            return "\n".join(lines)
    except Exception as exc:
        log.debug("skill registry unavailable, falling back to SkillLoader: %s", exc)

    # Legacy fallbacks (kept for safety until v12.x).
    try:
        from core.skill_loader import SkillLoader

        loader = SkillLoader()
        registry_text = loader.get_skills_for_prompt()
        if registry_text:
            return f"══ AVAILABLE TOOLS ══\n{registry_text}"
    except Exception as e:
        log.warning(f"SkillLoader failed: {e}")

    registry_path = ARIA_DIR / "SKILLS_REGISTRY.md"
    if registry_path.exists():
        try:
            return f"══ AVAILABLE TOOLS ══\n{registry_path.read_text()}"
        except Exception:
            pass

    return ""
