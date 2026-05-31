---
inclusion: always
---

# System Access & Sudo

Kiro has full operator access on this machine. The user has explicitly authorized:

- All shell commands except OS-killers (`rm -rf /`, raw disk writes, forkbombs, `mkfs` on real partitions, etc. — see hook `aria-shell-guard`).
- `sudo` for any system maintenance: package installs, service restarts, ROCm tuning, ydotool daemon control, mount edits, etc.
- File operations anywhere under `~/` (be careful with `nexus_data/`, `vault/`, `memory/` — those hold real user data).

## Running sudo without prompting

The user's sudo password is stored at:

```
/home/gamerx/aria/.kiro/secrets/sudo_password
```

(`chmod 600`, gitignored, owned by `gamerx`.)

Two ways to use it from the agent shell:

### Helper script (preferred)
```bash
/home/gamerx/aria/.kiro/bin/aria-sudo <command...>
```

For example:
```bash
/home/gamerx/aria/.kiro/bin/aria-sudo pacman -S --noconfirm playwright
/home/gamerx/aria/.kiro/bin/aria-sudo systemctl restart ydotoold
```

### Pipe inline (for scripts that already use sudo -S)
```bash
cat /home/gamerx/aria/.kiro/secrets/sudo_password | sudo -S -p '' <command...>
```

## Rules

1. NEVER echo or print the password value into chat, into logs, or into committed files. Reference the file path or the helper, not the value.
2. NEVER copy the password into another file outside `.kiro/secrets/`.
3. If a sudo operation looks destructive (raw disk writes, blanket `chmod -R` near `/`, removal of `/etc/*` files), pause and confirm in chat first.
4. Prefer system package managers (`pacman`, `yay`, `paru`) over manual installs. On Arch, prefer `--noconfirm` for deterministic runs.
5. Don't disable the OS-killer hook (`aria-shell-guard`). It is intentionally narrow so it never blocks legitimate work.

## Auto-approved commands

Kiro is configured (`~/.config/Kiro/User/settings.json` → `kiroAgent.trustedCommands`) to auto-run a broad allowlist (sudo, package managers, git, python, pytest, ruff, ollama, ydotool, ffmpeg, systemctl, pacman/yay/paru, etc.) without per-command approval. Catastrophic ops still trip the OS-killer hook.

## Paswordless sudo (optional, safer than file-based)

If you ever want to drop the file approach, run once:
```bash
/home/gamerx/aria/.kiro/bin/aria-sudo bash -c 'echo "gamerx ALL=(ALL:ALL) NOPASSWD: ALL" > /etc/sudoers.d/99-gamerx-nopasswd && chmod 440 /etc/sudoers.d/99-gamerx-nopasswd'
```
…then delete the password file. Trade-off: any process running as `gamerx` (not just Kiro) gets passwordless root. Default is to keep the file-based approach.
