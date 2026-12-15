"""On-demand native session picker. Names and modification times only.

A candidate is not proof of a resumable session. Only default local stores
are recognized. Other profiles, archived chats, cloud-only threads and
unrecognized layouts require manual IDs. Never parse a transcript or run
"agy conversations list" here: its TITLE can contain a first-prompt preview.

Layout references:
https://github.com/openai/codex/blob/main/codex-rs/rollout/src/list.rs
https://code.claude.com/docs/en/how-claude-code-works
https://antigravity.google/docs/cli/conversations/
https://github.com/google-antigravity/antigravity-cli/issues/1602
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path
import os
import re
import stat

_LIMIT = 40
_ID = r"([0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12})"
_STORES = {
    "codex": (
        (".codex", "sessions", r"[0-9]{4}", r"[0-9]{2}", r"[0-9]{2}"),
        re.compile(r"rollout-[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}-[0-9]{2}-[0-9]{2}-" + _ID + r"\.jsonl"),
        "Codex",
    ),
    "claude": (
        (".claude", "projects", r"[^.].*"),
        re.compile(_ID + r"\.jsonl"),
        "Claude Code",
    ),
    "gemini": (
        (".gemini", "antigravity-cli", "conversations"),
        re.compile(_ID + r"\.(?:db|pb)"),
        "Gemini · agy",
    ),
}


def _directories(root: Path, parts: tuple[str, ...]):
    """Only visit the expected levels, skipping symlinks and unreadable entries."""
    if not parts:
        yield root
        return
    part = parts[0]
    if part.startswith("["):
        try:
            with os.scandir(root) as entries:
                for entry in entries:
                    try:
                        if re.fullmatch(part, entry.name) and entry.is_dir(follow_symlinks=False):
                            yield from _directories(Path(entry.path), parts[1:])
                    except OSError:
                        continue
        except OSError:
            return
    else:
        child = root / part
        try:
            if stat.S_ISDIR(child.lstat().st_mode):
                yield from _directories(child, parts[1:])
        except OSError:
            return


def _project_name(folder: Path, home: Path) -> str:
    # Claude encodes workspace paths with dashes. Never expose the home prefix.
    prefix = re.sub(r"[^a-zA-Z0-9]", "-", str(home))
    name = folder.name.removeprefix(prefix).strip("-")
    if not folder.name.startswith(prefix + "-"):
        name = name.rsplit("-", 1)[-1]
    name = re.sub(r"[^\w .-]", "", name).strip()[-36:]
    return name or "Claude Code"


def list_sources(agent: str, executable: str | None = None) -> list[dict[str, str]]:
    """Return up to 40 recently modified local candidate IDs, on demand only."""
    del executable  # Interface compatibility only. Never invoke a model or shell.
    if agent not in _STORES:
        return []
    levels, pattern, title = _STORES[agent]
    home = Path.home()
    # Never offer a session from the default profile when the CLI will run
    # under another one. A manual ID is still supported for custom profiles.
    var = {"codex": "CODEX_HOME", "claude": "CLAUDE_CONFIG_DIR"}.get(agent)
    if var and os.environ.get(var) and Path(os.environ[var]) != home / levels[0]:
        return []
    records: dict[str, tuple[int, str]] = {}
    for directory in _directories(home, levels):
        name = _project_name(directory, home) if agent == "claude" else title
        try:
            with os.scandir(directory) as entries:
                for entry in entries:
                    match = pattern.fullmatch(entry.name)
                    if not match:
                        continue
                    uid = match[1].lower()
                    if uid == "00000000-0000-0000-0000-000000000000":
                        continue
                    try:
                        info = entry.stat(follow_symlinks=False)
                        if not stat.S_ISREG(info.st_mode):
                            continue
                        stamp = datetime.fromtimestamp(info.st_mtime).strftime("%Y-%m-%d %H:%M")
                    except (OSError, OverflowError, ValueError):
                        continue
                    # Agy can leave both .db and .pb files with the same ID.
                    label = f"{name} · {stamp} · {uid[:8]}…{uid[-6:]}"
                    if uid not in records or info.st_mtime_ns > records[uid][0]:
                        records[uid] = info.st_mtime_ns, label
        except OSError:
            continue
    recent = sorted(records, key=lambda uid: (records[uid][0], uid), reverse=True)
    return [{"id": uid, "label": records[uid][1]} for uid in recent[:_LIMIT]]
