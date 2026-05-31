#!/usr/bin/env python3
"""
ARIA File Intelligence — Find, Read, Open, Share Files
=======================================================
Fast file operations powered by fd, pdfplumber, python-docx.

Usage:
    python3 ~/aria/skills/file_intelligence.py find "marksheet" --type pdf
    python3 ~/aria/skills/file_intelligence.py find "project" --dir ~/Documents
    python3 ~/aria/skills/file_intelligence.py read /path/to/doc.pdf
    python3 ~/aria/skills/file_intelligence.py read /path/to/doc.docx
    python3 ~/aria/skills/file_intelligence.py open /path/to/image.png
    python3 ~/aria/skills/file_intelligence.py open /path/to/video.mp4
    python3 ~/aria/skills/file_intelligence.py info /path/to/any_file
    python3 ~/aria/skills/file_intelligence.py list-apps
"""

import os
import subprocess
import argparse
import json
import mimetypes
from pathlib import Path

ARIA_DIR = Path.home() / "aria"

# ─── File Finding ────────────────────────────────────────────────────────────


def find_files(
    query: str, search_dir: str = None, file_type: str = None, max_results: int = 20
) -> list[dict]:
    """Find files using fd (ultra-fast find alternative).
    Falls back to standard find if fd is not installed."""

    search_path = search_dir or str(Path.home())
    results = []

    # Try fd first (much faster)
    cmd = ["fd", "--hidden", "--no-ignore", "-i", query]
    if file_type:
        cmd.extend(["-e", file_type])
    cmd.extend(["--max-results", str(max_results), search_path])

    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
        if r.returncode == 0 and r.stdout.strip():
            for line in r.stdout.strip().splitlines():
                path = line.strip()
                if path and os.path.exists(path):
                    stat = os.stat(path)
                    results.append(
                        {
                            "path": path,
                            "name": os.path.basename(path),
                            "size": _human_size(stat.st_size),
                            "modified": _format_time(stat.st_mtime),
                        }
                    )
            return results
    except FileNotFoundError:
        pass  # fd not installed, fall back to find
    except Exception:
        pass

    # Fallback: standard find
    cmd = ["find", search_path, "-iname", f"*{query}*", "-maxdepth", "5"]
    if file_type:
        cmd.extend(["-name", f"*.{file_type}"])

    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=15)
        if r.returncode == 0:
            for line in r.stdout.strip().splitlines()[:max_results]:
                path = line.strip()
                if path and os.path.exists(path):
                    stat = os.stat(path)
                    results.append(
                        {
                            "path": path,
                            "name": os.path.basename(path),
                            "size": _human_size(stat.st_size),
                            "modified": _format_time(stat.st_mtime),
                        }
                    )
    except Exception:
        pass

    return results


# ─── File Reading ────────────────────────────────────────────────────────────


def read_file(file_path: str, max_chars: int = 8000) -> str:
    """Read content from various file formats."""
    path = Path(file_path)

    if not path.exists():
        return f"ERROR: File not found: {file_path}"

    ext = path.suffix.lower()

    # PDF
    if ext == ".pdf":
        return _read_pdf(file_path, max_chars)

    # DOCX
    elif ext == ".docx":
        return _read_docx(file_path, max_chars)

    # PPTX
    elif ext == ".pptx":
        return _read_pptx(file_path, max_chars)

    # XLSX
    elif ext == ".xlsx":
        return _read_xlsx(file_path, max_chars)

    # Plain text, code, markdown, CSV, JSON, etc.
    elif ext in {
        ".txt",
        ".md",
        ".py",
        ".js",
        ".html",
        ".css",
        ".json",
        ".csv",
        ".yaml",
        ".yml",
        ".toml",
        ".ini",
        ".cfg",
        ".sh",
        ".bash",
        ".c",
        ".cpp",
        ".h",
        ".java",
        ".go",
        ".rs",
        ".rb",
        ".php",
    }:
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
            return text[:max_chars]
        except Exception as e:
            return f"ERROR: {e}"

    else:
        # Try reading as text
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
            return text[:max_chars]
        except Exception:
            return (
                f"ERROR: Unsupported file type: {ext}. Use 'open' to view binary files."
            )


def _read_pdf(file_path: str, max_chars: int) -> str:
    """Read PDF using pdftotext (poppler) — fast and reliable."""
    try:
        r = subprocess.run(
            ["pdftotext", file_path, "-"], capture_output=True, text=True, timeout=15
        )
        if r.returncode == 0 and r.stdout.strip():
            return r.stdout.strip()[:max_chars]
    except FileNotFoundError:
        pass

    # Fallback: try pdfplumber
    try:
        import pdfplumber

        with pdfplumber.open(file_path) as pdf:
            text = "\n".join(page.extract_text() or "" for page in pdf.pages)
            return text[:max_chars]
    except ImportError:
        return "ERROR: Install pdftotext (poppler) or pdfplumber to read PDFs."
    except Exception as e:
        return f"ERROR reading PDF: {e}"


def _read_docx(file_path: str, max_chars: int) -> str:
    """Read DOCX using python-docx."""
    try:
        import docx

        doc = docx.Document(file_path)
        text = "\n".join(p.text.strip() for p in doc.paragraphs if p.text.strip())
        return text[:max_chars]
    except ImportError:
        return "ERROR: Install python-docx to read DOCX files."
    except Exception as e:
        return f"ERROR reading DOCX: {e}"


def _read_pptx(file_path: str, max_chars: int) -> str:
    """Read PPTX presentations."""
    try:
        from pptx import Presentation

        prs = Presentation(file_path)
        slides = []
        for i, slide in enumerate(prs.slides, 1):
            texts = []
            for shape in slide.shapes:
                if hasattr(shape, "text") and shape.text.strip():
                    texts.append(shape.text.strip())
            if texts:
                slides.append(f"--- Slide {i} ---\n" + "\n".join(texts))
        return "\n\n".join(slides)[:max_chars]
    except ImportError:
        return "ERROR: Install python-pptx to read PPTX files."
    except Exception as e:
        return f"ERROR reading PPTX: {e}"


def _read_xlsx(file_path: str, max_chars: int) -> str:
    """Read XLSX spreadsheets."""
    try:
        import openpyxl

        wb = openpyxl.load_workbook(file_path, read_only=True)
        output = []
        for sheet_name in wb.sheetnames:
            ws = wb[sheet_name]
            output.append(f"=== Sheet: {sheet_name} ===")
            for row in ws.iter_rows(max_row=100, values_only=True):
                output.append("\t".join(str(c) if c is not None else "" for c in row))
        return "\n".join(output)[:max_chars]
    except ImportError:
        return "ERROR: Install openpyxl to read XLSX files."
    except Exception as e:
        return f"ERROR reading XLSX: {e}"


# ─── File Opening ────────────────────────────────────────────────────────────


def open_file(file_path: str) -> str:
    """Open a file with the appropriate application."""
    path = Path(file_path)

    if not path.exists():
        return f"ERROR: File not found: {file_path}"

    mime, _ = mimetypes.guess_type(file_path)
    ext = path.suffix.lower()

    # Set up environment for Wayland
    env = {
        **os.environ,
        "DISPLAY": ":0",
        "WAYLAND_DISPLAY": "wayland-1",
        "XDG_RUNTIME_DIR": f"/run/user/{os.getuid()}",
    }

    # Images → imv (fast Wayland image viewer)
    if mime and mime.startswith("image/"):
        viewer = (
            "imv" if _cmd_exists("imv") else "feh" if _cmd_exists("feh") else "xdg-open"
        )
        subprocess.Popen(
            [viewer, file_path],
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        return f"Opened {path.name} with {viewer}"

    # Videos → mpv
    if (
        mime
        and mime.startswith("video/")
        or ext in {".mkv", ".avi", ".mp4", ".webm", ".mov"}
    ):
        subprocess.Popen(
            ["mpv", file_path],
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        return f"Playing {path.name} with mpv"

    # Audio → mpv
    if (
        mime
        and mime.startswith("audio/")
        or ext in {".mp3", ".flac", ".wav", ".ogg", ".m4a"}
    ):
        subprocess.Popen(
            ["mpv", "--no-video", file_path],
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        return f"Playing {path.name} with mpv"

    # PDF → zathura or xdg-open
    if ext == ".pdf":
        viewer = "zathura" if _cmd_exists("zathura") else "xdg-open"
        subprocess.Popen(
            [viewer, file_path],
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        return f"Opened {path.name} with {viewer}"

    # Fallback → xdg-open
    subprocess.Popen(
        ["xdg-open", file_path],
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    return f"Opened {path.name} with xdg-open"


# ─── File Info ───────────────────────────────────────────────────────────────


def file_info(file_path: str) -> str:
    """Get detailed info about a file."""
    path = Path(file_path)

    if not path.exists():
        return f"ERROR: File not found: {file_path}"

    stat = path.stat()
    mime, _ = mimetypes.guess_type(file_path)

    info = {
        "name": path.name,
        "path": str(path.resolve()),
        "size": _human_size(stat.st_size),
        "type": mime or "unknown",
        "modified": _format_time(stat.st_mtime),
        "permissions": oct(stat.st_mode)[-3:],
    }

    return json.dumps(info, indent=2)


# ─── List Installed Apps ─────────────────────────────────────────────────────


def list_apps() -> str:
    """List all installed GUI applications."""
    apps = []
    desktop_dirs = [
        "/usr/share/applications",
        os.path.expanduser("~/.local/share/applications"),
    ]

    for d in desktop_dirs:
        if os.path.isdir(d):
            for f in sorted(os.listdir(d)):
                if f.endswith(".desktop"):
                    name = f.replace(".desktop", "")
                    # Try to get the human-readable name
                    try:
                        with open(os.path.join(d, f), "r") as fh:
                            for line in fh:
                                if line.startswith("Name="):
                                    name = line.split("=", 1)[1].strip()
                                    break
                    except Exception:
                        pass
                    apps.append(name)

    apps = sorted(set(apps))
    return f"{len(apps)} installed apps:\n" + "\n".join(f"  - {a}" for a in apps)


# ─── Helpers ─────────────────────────────────────────────────────────────────


def _human_size(size_bytes: int) -> str:
    for unit in ["B", "KB", "MB", "GB"]:
        if size_bytes < 1024:
            return f"{size_bytes:.1f} {unit}"
        size_bytes /= 1024
    return f"{size_bytes:.1f} TB"


def _format_time(timestamp: float) -> str:
    from datetime import datetime

    return datetime.fromtimestamp(timestamp).strftime("%Y-%m-%d %H:%M")


def _cmd_exists(cmd: str) -> bool:
    return subprocess.run(["which", cmd], capture_output=True).returncode == 0


# ─── CLI Entry Point ─────────────────────────────────────────────────────────

# ────────────────────────────────────────────────────────────────────────
#  v12 verifier-aware ops
# ────────────────────────────────────────────────────────────────────────


def count_lines(file_path: str) -> str:
    """Return ``lines: N`` for ``file_path``.

    The prefix is deterministic so ``output_matches: ^lines: \\d+$`` in
    the SKILL.md verifier block can bind the brain's narration to the
    actual number — closes the field-test ``count_lines`` hallucination.
    """

    p = Path(file_path).expanduser()
    if not p.exists():
        return f"ERROR: not found: {p}"
    try:
        with p.open("rb") as fh:
            count = sum(1 for _ in fh)
        return f"lines: {count}"
    except Exception as exc:  # pragma: no cover — defensive
        return f"ERROR: {exc}"


def append_line(file_path: str, line: str) -> str:
    """Append ``line`` to ``file_path`` and report the absolute path.

    Always emits a single trailing newline. Returns
    ``appended: <abs path>`` on success so the verifier rule
    ``output_matches: ^appended: `` plus a ``file_changed`` rule pins
    the brain's narration to the truth.
    """

    p = Path(file_path).expanduser()
    p.parent.mkdir(parents=True, exist_ok=True)
    needs_leading_nl = p.exists() and not p.read_bytes().endswith(b"\n")
    with p.open("a", encoding="utf-8") as fh:
        if needs_leading_nl:
            fh.write("\n")
        fh.write(line.rstrip("\n") + "\n")
    return f"appended: {p.resolve()}"


def set_yaml_key(file_path: str, dotted_key: str, value: str) -> str:
    """Set a dotted YAML key to ``value`` in ``file_path`` atomically.

    Round-trips the file through PyYAML when available; otherwise
    falls back to a regex-replace pass that preserves surrounding
    formatting for top-level scalar updates. Returns ``set: <key> =
    <value> in <file>`` so the verifier locks the report to the
    actual key/value/file.
    """

    p = Path(file_path).expanduser()
    if not p.exists():
        return f"ERROR: not found: {p}"

    parts = dotted_key.split(".")
    coerced = _coerce_yaml_value(value)

    try:
        import yaml  # type: ignore

        data = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
        if not isinstance(data, dict):
            return f"ERROR: top-level YAML in {p} is not a mapping"
        cursor = data
        for key in parts[:-1]:
            if not isinstance(cursor.get(key), dict):
                cursor[key] = {}
            cursor = cursor[key]
        cursor[parts[-1]] = coerced
        # Atomic write via temp file in the same directory.
        tmp = p.with_suffix(p.suffix + ".tmp")
        tmp.write_text(
            yaml.safe_dump(data, sort_keys=False, default_flow_style=False),
            encoding="utf-8",
        )
        tmp.replace(p)
        return f"set: {dotted_key} = {coerced} in {p}"
    except ImportError:
        return _set_yaml_regex_fallback(p, dotted_key, value, coerced)
    except Exception as exc:  # pragma: no cover — defensive
        return f"ERROR: {exc}"


def _coerce_yaml_value(raw: str):
    text = raw.strip()
    lowered = text.lower()
    if lowered in {"true", "yes"}:
        return True
    if lowered in {"false", "no"}:
        return False
    if lowered in {"null", "none", "~"}:
        return None
    try:
        if "." in text:
            return float(text)
        return int(text)
    except ValueError:
        return text


def _set_yaml_regex_fallback(
    path: Path, dotted_key: str, raw_value: str, coerced
) -> str:
    """Last-resort: rewrite a single top-level scalar key in place."""

    if "." in dotted_key:
        return "ERROR: PyYAML missing; nested keys not supported in fallback"
    text = path.read_text(encoding="utf-8")
    pattern = re.compile(rf"^({re.escape(dotted_key)}):\s*.*$", re.MULTILINE)
    new_text, n = pattern.subn(rf"\1: {raw_value}", text, count=1)
    if n == 0:
        new_text = text.rstrip("\n") + f"\n{dotted_key}: {raw_value}\n"
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(new_text, encoding="utf-8")
    tmp.replace(path)
    return f"set: {dotted_key} = {coerced} in {path}"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="ARIA File Intelligence")
    sub = parser.add_subparsers(dest="command")

    # find
    p_find = sub.add_parser("find", help="Find files by name")
    p_find.add_argument("query", help="Search query")
    p_find.add_argument(
        "--type", "-t", dest="file_type", help="File extension filter (pdf, docx, etc)"
    )
    p_find.add_argument("--dir", "-d", dest="search_dir", help="Directory to search in")
    p_find.add_argument("--max", "-m", type=int, default=20, help="Max results")

    # read
    p_read = sub.add_parser("read", help="Read file contents")
    p_read.add_argument("file", help="File path")
    p_read.add_argument("--max", "-m", type=int, default=8000, help="Max characters")

    # open
    p_open = sub.add_parser("open", help="Open file with appropriate app")
    p_open.add_argument("file", help="File path")

    # info
    p_info = sub.add_parser("info", help="Get file info")
    p_info.add_argument("file", help="File path")

    # list-apps
    sub.add_parser("list-apps", help="List installed GUI applications")

    # v12 verifier-aware subcommands ───────────────────────────────────
    p_count = sub.add_parser(
        "count-lines",
        help="Print 'lines: N' for the given file (deterministic for the brain).",
    )
    p_count.add_argument("file")

    p_append = sub.add_parser(
        "append-line",
        help="Append a single line to a file. Prints 'appended: <path>'.",
    )
    p_append.add_argument("file")
    p_append.add_argument("line", help="Line to append (a trailing newline is added).")

    p_yaml = sub.add_parser(
        "set-yaml-key",
        help="Atomic YAML key set. Prints 'set: <dotted.key> = <value> in <file>'.",
    )
    p_yaml.add_argument("file")
    p_yaml.add_argument("key", help="Dotted key path, e.g. voice.tts.speed")
    p_yaml.add_argument("value")

    args = parser.parse_args()

    if args.command == "find":
        results = find_files(args.query, args.search_dir, args.file_type, args.max)
        if results:
            for r in results:
                print(f"  📄 {r['name']} ({r['size']}, {r['modified']})")
                print(f"     {r['path']}")
        else:
            print(f"No files found matching '{args.query}'")

    elif args.command == "read":
        print(read_file(args.file, args.max))

    elif args.command == "open":
        print(open_file(args.file))

    elif args.command == "info":
        print(file_info(args.file))

    elif args.command == "list-apps":
        print(list_apps())

    elif args.command == "count-lines":
        print(count_lines(args.file))

    elif args.command == "append-line":
        print(append_line(args.file, args.line))

    elif args.command == "set-yaml-key":
        print(set_yaml_key(args.file, args.key, args.value))

    else:
        parser.print_help()
