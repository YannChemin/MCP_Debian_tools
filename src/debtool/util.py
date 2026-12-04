"""Small, dependency-free helpers used across debtool."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path

ANSI_RE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
BACKSPACE_RE = re.compile(r".\x08")
PACKAGE_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9+.-]*(?::[a-z0-9]+)?")
COMMAND_RE = re.compile(r"[A-Za-z0-9_+][A-Za-z0-9._+@-]*")


def _base_env() -> dict[str, str]:
    env = os.environ.copy()
    env.update(
        {
            "LC_ALL": "C",
            "LANG": "C",
            "LANGUAGE": "C",
            "MANPAGER": "cat",
            "PAGER": "cat",
            "GIT_PAGER": "cat",
            "SYSTEMD_PAGER": "cat",
            "TERM": "dumb",
            "NO_COLOR": "1",
            "CLICOLOR": "0",
        }
    )
    return env


def run(
    args: Sequence[str],
    timeout: float = 10,
    env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    """Run a command without a shell, with a timeout and a stable locale."""

    merged = _base_env()
    if env:
        merged.update(env)
    try:
        return subprocess.run(
            list(args),
            capture_output=True,
            text=True,
            errors="replace",
            timeout=timeout,
            env=merged,
            check=False,
        )
    except FileNotFoundError:
        return subprocess.CompletedProcess(list(args), 127, "", f"{args[0]}: not found")
    except subprocess.TimeoutExpired as exc:
        out = exc.stdout or ""
        err = exc.stderr or ""
        if isinstance(out, bytes):
            out = out.decode("utf-8", "replace")
        if isinstance(err, bytes):
            err = err.decode("utf-8", "replace")
        return subprocess.CompletedProcess(list(args), 124, out, f"{err}\n[timeout]")
    except OSError as exc:
        return subprocess.CompletedProcess(list(args), 126, "", str(exc))


def clean_text(text: str) -> str:
    """Strip terminal escapes and typographic noise from man/tool output."""

    if not text:
        return ""
    text = BACKSPACE_RE.sub("", text)
    text = ANSI_RE.sub("", text)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = text.replace("\u00ad", "")
    text = (
        text.replace("\u2010", "-")
        .replace("\u2011", "-")
        .replace("\u2012", "-")
        .replace("\u2013", "-")
        .replace("\u2014", "-")
    )
    return text.replace("\u00a0", " ")


def collapse_ws(text: str) -> str:
    return re.sub(r"[ \t]+", " ", text).strip()


def clip(text: str, max_chars: int, marker: str = "…") -> str:
    text = text.strip()
    if len(text) <= max_chars:
        return text
    if max_chars <= len(marker):
        return text[:max_chars]
    return text[: max_chars - len(marker)].rstrip() + marker


def clip_words(text: str, max_chars: int, marker: str = "…") -> str:
    """Clip on a word boundary so summaries do not end mid-word."""

    text = collapse_ws(text)
    if len(text) <= max_chars:
        return text
    head = text[: max(0, max_chars - len(marker))]
    cut = head.rfind(" ")
    if cut > max_chars // 2:
        head = head[:cut]
    return head.rstrip(" ,;:-") + marker


def truncate(text: str, max_chars: int, marker: str = "\n[truncated]") -> str:
    if len(text) <= max_chars:
        return text
    return text[: max(0, max_chars - len(marker))].rstrip() + marker


def human_size(num_bytes: float) -> str:
    value = float(num_bytes or 0)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(value) < 1024 or unit == "TB":
            if unit == "B":
                return f"{value:.0f} B"
            return f"{value:.1f} {unit}"
        value /= 1024
    return f"{value:.1f} TB"


def human_kb(kb: float) -> str:
    return human_size(float(kb or 0) * 1024)


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def valid_package_name(name: str) -> bool:
    return bool(PACKAGE_RE.fullmatch(name.strip()))


def valid_command_name(name: str) -> bool:
    return bool(COMMAND_RE.fullmatch(name.strip()))


def which(cmd: str) -> str | None:
    return shutil.which(cmd)


def have(cmd: str) -> bool:
    return shutil.which(cmd) is not None


def file_mtime(path: str | Path) -> float:
    try:
        return Path(path).stat().st_mtime
    except OSError:
        return 0.0


def dir_max_mtime(path: str | Path) -> float:
    latest = 0.0
    try:
        for entry in Path(path).iterdir():
            try:
                if entry.is_file():
                    latest = max(latest, entry.stat().st_mtime)
            except OSError:
                continue
    except OSError:
        pass
    return latest


def basename_if_path(target: str) -> str:
    target = target.strip()
    if "/" in target:
        return Path(target).name
    return target
