#!/usr/bin/env python3
"""
ARIA IDE Skill — Control ARIA IDE via CLI
==========================================
Lets ARIA assistant autonomously control ARIA IDE:
- Open files, folders, projects
- Run tasks and terminal commands
- Read/write code files
- Launch/close the IDE
- Check IDE status

This is the bridge between ARIA assistant and ARIA IDE.

Usage (from ARIA assistant):
    python3 ~/aria/skills/aria_ide.py open /path/to/project
    python3 ~/aria/skills/aria_ide.py file /path/to/file.py
    python3 ~/aria/skills/aria_ide.py run-task "npm run dev"
    python3 ~/aria/skills/aria_ide.py status
    python3 ~/aria/skills/aria_ide.py new-file /path/to/file.py "<content>"
    python3 ~/aria/skills/aria_ide.py read /path/to/file.py
    python3 ~/aria/skills/aria_ide.py diff /path/to/file.py
"""

import os
import subprocess
import argparse
import json
from pathlib import Path

# ARIA IDE binary locations (in priority order)
ARIA_IDE_PATHS = [
    "/usr/local/bin/aria-ide",
    "/opt/ARIA-IDE/bin/aria-ide",
    Path.home() / ".local/bin/aria-ide",
    # During development, use the compiled output
    Path.home() / "aria-ide-source/.build/linux-x64/aria-ide",
    "/opt/Antigravity/bin/antigravity",  # fallback to Antigravity during build
]

ENV = {
    **os.environ,
    "DISPLAY": ":0",
    "WAYLAND_DISPLAY": "wayland-1",
    "XDG_RUNTIME_DIR": f"/run/user/{os.getuid()}",
}


def find_ide_binary() -> str | None:
    for p in ARIA_IDE_PATHS:
        if os.path.exists(str(p)) and os.access(str(p), os.X_OK):
            return str(p)
    return None


def open_project(path: str) -> str:
    binary = find_ide_binary()
    if not binary:
        return "ERROR: ARIA IDE binary not found. Is it built and installed?"
    path = os.path.expanduser(path)
    subprocess.Popen(
        [binary, path], env=ENV, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
    )
    return f"✅ Opened project: {path}"


def open_file(path: str, line: int = None) -> str:
    binary = find_ide_binary()
    if not binary:
        return "ERROR: ARIA IDE binary not found."
    path = os.path.expanduser(path)
    args = [binary, path]
    if line:
        args = [binary, "--goto", f"{path}:{line}"]
    subprocess.Popen(
        args, env=ENV, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
    )
    return f"✅ Opened file: {path}" + (f" at line {line}" if line else "")


def run_task(task_cmd: str, project_path: str = None) -> str:
    """Run a task in the project (e.g., npm run dev, python3 main.py)."""
    cwd = project_path or os.getcwd()
    try:
        result = subprocess.run(
            task_cmd,
            shell=True,
            capture_output=True,
            text=True,
            timeout=30,
            cwd=cwd,
            env=ENV,
        )
        out = (result.stdout + result.stderr).strip()
        return out[:2000] if out else "(no output)"
    except subprocess.TimeoutExpired:
        return "Task started (running in background)"
    except Exception as e:
        return f"ERROR: {e}"


def read_file(path: str, max_chars: int = 8000) -> str:
    path = os.path.expanduser(path)
    if not os.path.exists(path):
        return f"ERROR: File not found: {path}"
    try:
        content = Path(path).read_text(encoding="utf-8", errors="replace")
        lines = content.splitlines()
        return f"// {path} ({len(lines)} lines)\n{content[:max_chars]}"
    except Exception as e:
        return f"ERROR: {e}"


def write_file(path: str, content: str, backup: bool = True) -> str:
    path = os.path.expanduser(path)
    path_obj = Path(path)

    # Create parent directories
    path_obj.parent.mkdir(parents=True, exist_ok=True)

    # Backup existing file
    if backup and path_obj.exists():
        backup_path = path + ".aria-backup"
        path_obj.rename(backup_path)

    try:
        path_obj.write_text(content, encoding="utf-8")
        lines = content.count("\n") + 1
        return f"✅ Written {path} ({lines} lines)"
    except Exception as e:
        return f"ERROR writing {path}: {e}"


def new_file(path: str, content: str = "") -> str:
    return write_file(path, content, backup=False)


def list_project(path: str, max_files: int = 50) -> str:
    """List project structure."""
    path = os.path.expanduser(path)
    if not os.path.isdir(path):
        return f"ERROR: Not a directory: {path}"

    result = []
    IGNORE = {
        ".git",
        "node_modules",
        "__pycache__",
        ".venv",
        "venv",
        ".next",
        "dist",
        "build",
        ".aria-ide",
        "target",
        ".pytest_cache",
    }

    for root, dirs, files in os.walk(path):
        dirs[:] = [d for d in sorted(dirs) if d not in IGNORE]
        level = root.replace(path, "").count(os.sep)
        if level > 3:
            continue
        indent = "  " * level
        rel_root = os.path.relpath(root, path)
        if rel_root != ".":
            result.append(f"{indent}📁 {os.path.basename(root)}/")
        for f in sorted(files)[:15]:
            result.append(f"{indent}  📄 {f}")
        if len(result) > max_files:
            result.append("  ... (truncated)")
            break

    return "\n".join(result)


def get_status() -> str:
    binary = find_ide_binary()
    running = False
    pid = None

    try:
        r = subprocess.run(["pgrep", "-f", "aria-ide"], capture_output=True, text=True)
        if r.returncode == 0:
            running = True
            pid = r.stdout.strip().split("\n")[0]
    except Exception:
        pass

    return json.dumps(
        {
            "binary": binary or "NOT FOUND",
            "running": running,
            "pid": pid,
            "build_source": str(Path.home() / "aria-ide-source"),
        },
        indent=2,
    )


def run_in_terminal(cmd: str) -> str:
    """Run a command via xterm/kitty as if in ARIA IDE's terminal."""
    terminal = None
    for t in ["kitty", "alacritty", "xterm"]:
        r = subprocess.run(["which", t], capture_output=True)
        if r.returncode == 0:
            terminal = t
            break

    if not terminal:
        # Just run it headless
        return run_task(cmd)

    if terminal == "kitty":
        subprocess.Popen(
            ["kitty", "--", "bash", "-c", f"{cmd}; echo '--- DONE ---'; read"],
            env=ENV,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    else:
        subprocess.Popen(
            [terminal, "-e", "bash", "-c", f"{cmd}; echo '--- DONE ---'; read"],
            env=ENV,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

    return f"✅ Running in terminal: {cmd}"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="ARIA IDE Control Skill")
    sub = parser.add_subparsers(dest="command")

    sub.add_parser("status", help="Show IDE status")

    p = sub.add_parser("open", help="Open project/folder in IDE")
    p.add_argument("path", help="Path to open")

    p = sub.add_parser("file", help="Open a specific file")
    p.add_argument("path", help="File path")
    p.add_argument("--line", "-l", type=int, help="Jump to line number")

    p = sub.add_parser("read", help="Read file contents")
    p.add_argument("path", help="File path")
    p.add_argument("--max", type=int, default=8000)

    p = sub.add_parser("write", help="Write content to file")
    p.add_argument("path", help="File path")
    p.add_argument("content", help="Content to write (use @filename to read from file)")

    p = sub.add_parser("new-file", help="Create a new file")
    p.add_argument("path", help="File path")
    p.add_argument("content", nargs="?", default="", help="Initial content")

    p = sub.add_parser("run-task", help="Run a shell task in project")
    p.add_argument("cmd", help="Command to run")
    p.add_argument("--dir", help="Working directory")

    p = sub.add_parser("terminal", help="Open command in a terminal window")
    p.add_argument("cmd", help="Command to run")

    p = sub.add_parser("ls", help="List project structure")
    p.add_argument("path", nargs="?", default=".", help="Project path")

    args = parser.parse_args()

    if args.command == "status":
        print(get_status())
    elif args.command == "open":
        print(open_project(args.path))
    elif args.command == "file":
        print(open_file(args.path, args.line))
    elif args.command == "read":
        print(read_file(args.path, args.max))
    elif args.command == "write":
        content = args.content
        if content.startswith("@"):
            content = Path(content[1:]).read_text()
        print(write_file(args.path, content))
    elif args.command == "new-file":
        print(new_file(args.path, args.content))
    elif args.command == "run-task":
        print(run_task(args.cmd, args.dir))
    elif args.command == "terminal":
        print(run_in_terminal(args.cmd))
    elif args.command == "ls":
        print(list_project(args.path))
    else:
        parser.print_help()
