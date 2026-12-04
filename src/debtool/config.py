"""Configuration and host paths.

Everything is local.  The only writable location is the cache directory that
holds the SQLite index and the man-page cache.
"""

from __future__ import annotations

import functools
import os
import platform
from pathlib import Path

APP_NAME = "debtool"
DEFAULT_MAX_OUTPUT = 12_000

_ARCH_MAP = {
    "x86_64": "amd64",
    "amd64": "amd64",
    "aarch64": "arm64",
    "arm64": "arm64",
    "armv7l": "armhf",
    "armv6l": "armhf",
    "i386": "i386",
    "i686": "i386",
    "ppc64le": "ppc64el",
    "s390x": "s390x",
    "riscv64": "riscv64",
}


def _env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() not in {"0", "false", "no", "off", ""}


def cache_dir() -> Path:
    """Return the cache directory (XDG aware)."""

    raw = os.environ.get("DEBTOOL_CACHE_DIR")
    if raw:
        return Path(raw).expanduser()
    xdg = os.environ.get("XDG_CACHE_HOME")
    base = Path(xdg).expanduser() if xdg else Path.home() / ".cache"
    return base / APP_NAME


def db_path() -> Path:
    raw = os.environ.get("DEBTOOL_DB")
    return Path(raw).expanduser() if raw else cache_dir() / "index.sqlite"


def auto_refresh() -> bool:
    """Rebuild when dpkg/apt metadata changed."""

    return _env_bool("DEBTOOL_AUTO_REFRESH", True)


def max_output() -> int:
    try:
        return max(1_000, int(os.environ.get("DEBTOOL_MAX_OUTPUT", DEFAULT_MAX_OUTPUT)))
    except ValueError:
        return DEFAULT_MAX_OUTPUT


def index_ttl() -> int:
    """Optional maximum index age in seconds.  0 disables the age check."""

    try:
        return max(0, int(os.environ.get("DEBTOOL_INDEX_TTL", "0")))
    except ValueError:
        return 0


@functools.lru_cache(maxsize=1)
def system_arch() -> str:
    """Return the dpkg architecture of this host."""

    from .util import run

    result = run(["dpkg", "--print-architecture"], timeout=3)
    if result.returncode == 0 and result.stdout.strip():
        return result.stdout.strip().splitlines()[0]
    machine = platform.machine().lower()
    return _ARCH_MAP.get(machine, machine)
