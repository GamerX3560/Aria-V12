"""
Nexus Checkpointer — Power-cut proof state management (ENHANCED)

Features:
  - fsync on every save → data survives instant power loss
  - Atomic writes (write to tmp, rename) → no corrupted state files
  - Auto-resume systemd service generation
  - Detailed run metadata for post-analysis
  - No dynamic ETA (unreliable for complex analysis) — just upfront estimate
"""

import json
import os
import logging
from pathlib import Path
from datetime import datetime

log = logging.getLogger("Nexus.Checkpoint")

DATA_DIR = Path.home() / "aria" / "nexus_data"


class Checkpointer:
    """Crash-proof checkpoint/resume system. Survives power cuts."""

    def __init__(self, run_id: str):
        self.run_id = run_id
        self.dir = DATA_DIR / "checkpoints" / run_id
        self.dir.mkdir(parents=True, exist_ok=True)
        self.state_file = self.dir / "state.json"
        self._state = self._load()
        self._save_count = 0

    def _load(self) -> dict:
        if self.state_file.exists():
            try:
                data = json.loads(self.state_file.read_text())
                log.info(
                    f"[Checkpoint] Resumed: {len(data.get('completed_items', []))} items done, "
                    f"phases: {data.get('completed_phases', [])}"
                )
                return data
            except Exception as e:
                log.warning(f"[Checkpoint] Corrupt state, starting fresh: {e}")
                # Try backup
                bak = self.state_file.with_suffix(".json.bak")
                if bak.exists():
                    try:
                        return json.loads(bak.read_text())
                    except Exception:
                        pass
        return {
            "run_id": self.run_id,
            "started": datetime.now().isoformat(),
            "completed_phases": [],
            "completed_items": [],
            "data": {},
            "stats": {},
        }

    def save(self):
        """Atomic write with fsync — survives instant power cut."""
        self._state["last_save"] = datetime.now().isoformat()
        self._save_count += 1

        tmp_path = self.state_file.with_suffix(".json.tmp")
        content = json.dumps(self._state, indent=2, default=str)

        # Write to temp file
        with open(tmp_path, "w") as f:
            f.write(content)
            f.flush()
            os.fsync(f.fileno())  # Force to disk

        # Backup current state before replacing
        if self.state_file.exists():
            bak = self.state_file.with_suffix(".json.bak")
            try:
                os.replace(str(self.state_file), str(bak))
            except Exception:
                pass

        # Atomic rename
        os.replace(str(tmp_path), str(self.state_file))

        if self._save_count % 10 == 0:
            log.debug(
                f"[Checkpoint] Saved ({self._save_count} saves, "
                f"{len(self._state['completed_items'])} items)"
            )

    def is_done(self, item_id: str) -> bool:
        return item_id in self._state["completed_items"]

    def mark_done(self, item_id: str, data: dict = None):
        """Mark an item as completed. Auto-saves every 10 items."""
        if item_id not in self._state["completed_items"]:
            self._state["completed_items"].append(item_id)
        if data:
            self._state["data"][item_id] = data
        # Auto-save frequently for power-cut safety
        if len(self._state["completed_items"]) % 10 == 0:
            self.save()

    def mark_phase(self, phase: str):
        if phase not in self._state["completed_phases"]:
            self._state["completed_phases"].append(phase)
        self.save()  # Always save on phase completion

    def phase_done(self, phase: str) -> bool:
        return phase in self._state["completed_phases"]

    def get_data(self, key: str, default=None):
        return self._state["data"].get(key, default)

    def set_data(self, key: str, value):
        self._state["data"][key] = value

    def set_stat(self, key: str, value):
        self._state["stats"][key] = value

    @property
    def stats(self) -> dict:
        return self._state.get("stats", {})

    @property
    def items_done(self) -> int:
        return len(self._state["completed_items"])

    @property
    def resume_info(self) -> str:
        done = len(self._state["completed_items"])
        phases = self._state["completed_phases"]
        return f"{done} items done, phases completed: {phases}"

    def generate_autostart_service(self):
        """Create a systemd user service to auto-resume after reboot/power-cut."""
        service_content = f"""[Unit]
Description=ARIA Nexus Research Auto-Resume
After=network-online.target ollama.service
Wants=network-online.target

[Service]
Type=simple
ExecStartPre=/bin/bash {Path.home()}/aria/start-ollama.sh
ExecStart=/usr/bin/python3 {Path.home()}/aria/skills/nexus/engine.py --resume
WorkingDirectory={Path.home()}/aria
Environment=HSA_OVERRIDE_GFX_VERSION=10.3.0
Restart=on-failure
RestartSec=30

[Install]
WantedBy=default.target
"""
        service_dir = Path.home() / ".config" / "systemd" / "user"
        service_dir.mkdir(parents=True, exist_ok=True)
        service_path = service_dir / "nexus-research.service"
        service_path.write_text(service_content)
        log.info(f"[Checkpoint] Auto-resume service: {service_path}")
        log.info("  Enable with: systemctl --user enable nexus-research.service")
        return service_path
