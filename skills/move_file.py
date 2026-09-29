# Evolved by JARVIS on 2026-09-26 14:05 for: move /Users/shivam/Desktop/horror_story.txt to /Users/shivam/Stuff
import re
import shutil
from pathlib import Path

SKILL = {'name': 'move_file', 'description': 'Move a file from one location to another on the macOS filesystem.', 'triggers': ['\\bdesktop\\b'], 'version': 1, 'origin': 'evolved'}


def _extract_paths(request: str) -> tuple[str, str]:
    """
    Try to find two filesystem paths in the request.
    Supports patterns like:
        move <src> to <dst>
        move <src> into <dst>
        move <src> -> <dst>
    Returns (src, dst) or ("", "") if not found.
    """
    # Look for quoted paths first
    quoted = re.findall(r"[\"']([^\"']+)[\"']", request)
    if len(quoted) >= 2:
        return quoted[0].strip(), quoted[1].strip()

    # Generic pattern with keywords
    pattern = re.compile(
        r"""move\s+(?P<src>\S+)\s+(?:to|into|->)\s+(?P<dst>\S+)""",
        re.IGNORECASE,
    )
    m = pattern.search(request)
    if m:
        return m.group("src").strip(), m.group("dst").strip()

    # Fallback: any two absolute paths in the text
    paths = re.findall(r"/[\w\-/\.]+", request)
    if len(paths) >= 2:
        return paths[0], paths[1]

    return "", ""


def run(request: str, context: dict) -> str:
    src_str, dst_str = _extract_paths(request)
    if not src_str or not dst_str:
        return "I couldn't understand the source and destination paths. Please specify them like: move /path/to/file to /new/location"

    src = Path(src_str).expanduser()
    dst = Path(dst_str).expanduser()

    if not src.exists():
        return f"The source file does not exist: {src}"
    if src.is_dir():
        return f"The source path is a directory; this skill only moves files: {src}"

    # Ensure destination directory exists
    if not dst.exists():
        try:
            dst.mkdir(parents=True, exist_ok=True)
        except Exception as e:
            return f"Failed to create destination directory '{dst}': {e}"
    if dst.is_dir():
        dst = dst / src.name

    try:
        shutil.move(str(src), str(dst))
        return f"Moved '{src}' to '{dst}'."
    except Exception as e:
        return f"Failed to move file: {e}"
