"""Simulate apt installs and return an exact command for the user to run."""

from __future__ import annotations

import re
import sqlite3
from typing import Any

from .provides import find_providers
from .util import clip, run, valid_package_name


def _policy(package: str) -> tuple[str, str]:
    result = run(["apt-cache", "policy", package], timeout=10)
    installed = ""
    candidate = ""
    if result.returncode == 0:
        for line in result.stdout.splitlines():
            stripped = line.strip()
            if stripped.startswith("Installed:"):
                installed = stripped.split(":", 1)[1].strip()
            elif stripped.startswith("Candidate:"):
                candidate = stripped.split(":", 1)[1].strip()
    return installed, candidate


def _installed_version(package: str) -> str:
    result = run(
        ["dpkg-query", "-W", "-f=${Status}\t${Version}\n", package], timeout=5
    )
    if result.returncode != 0:
        return ""
    for line in result.stdout.splitlines():
        parts = line.split("\t")
        if len(parts) >= 2 and parts[0].strip().endswith("installed"):
            return parts[1].strip()
    return ""


def _apt_search(term: str, limit: int = 5) -> list[str]:
    result = run(["apt-cache", "search", term], timeout=12)
    if result.returncode != 0:
        return []
    out: list[str] = []
    for line in result.stdout.splitlines():
        if " - " not in line:
            continue
        name, summary = line.split(" - ", 1)
        if not name.strip():
            continue
        out.append(f"{name.strip()} — {summary.strip()}")
        if len(out) >= limit:
            break
    return out


def _parse_simulation(text: str) -> dict[str, Any]:
    data: dict[str, Any] = {
        "new": [],
        "upgraded": [],
        "removed": [],
        "summary": "",
        "download": "",
        "disk": "",
        "error": "",
    }
    current: str | None = None
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("The following NEW packages will be installed:"):
            current = "new"
            continue
        if stripped.startswith("The following packages will be upgraded:"):
            current = "upgraded"
            continue
        if stripped.startswith("The following packages will be REMOVED:"):
            current = "removed"
            continue
        if re.match(r"^\d+ upgraded, \d+ newly installed, \d+ to remove", stripped):
            data["summary"] = stripped
            current = None
            continue
        if stripped.startswith("Need to get ") and "archives" in stripped:
            data["download"] = stripped
            current = None
            continue
        if stripped.startswith("After this operation, ") and "disk space" in stripped:
            data["disk"] = stripped
            current = None
            continue
        if stripped.startswith("E: "):
            data["error"] = stripped
            current = None
            continue
        if current and line.startswith("  ") and stripped:
            data[current].extend(part.strip() for part in stripped.split())
    return data


def install_plan(
    connection: sqlite3.Connection,
    package: str,
    *,
    recommends: bool = True,
) -> dict[str, object]:
    """Return a structured install plan.  Never runs apt for real."""

    original = package.strip()
    if not original:
        return {"error": "empty package name"}
    if "/" in original:
        return {"error": "pass a package or command name, not a path"}

    package = original
    installed_version = _installed_version(package)
    installed_policy, candidate = _policy(package)

    if not candidate or candidate == "(none)":
        providers = find_providers(connection, package)
        if providers:
            installed_providers = [
                item for item in providers if int(item.get("installed", 0))
            ]
            available = [item for item in providers if not int(item.get("installed", 0))]
            chosen = None
            if len(available) == 1:
                chosen = available[0]
            elif not available and len(installed_providers) == 1:
                chosen = installed_providers[0]
            if chosen is not None:
                package = str(chosen["name"])
                installed_version = _installed_version(package)
                installed_policy, candidate = _policy(package)
            else:
                return {
                    "error": f'"{original}" is a command, not a package.',
                    "providers": providers,
                }
        else:
            return {
                "error": f'package "{original}" not found in apt metadata.',
                "suggestions": _apt_search(original),
            }

    if not validator(package):
        return {"error": f"invalid package name: {package}"}

    if not candidate or candidate == "(none)":
        return {
            "error": f'no install candidate for "{package}".',
            "suggestions": _apt_search(original),
        }

    if installed_version and installed_version == candidate:
        return {
            "package": package,
            "installed": installed_version,
            "candidate": candidate,
            "state": "installed",
            "message": f"{package} is already installed ({installed_version}); no action needed.",
        }

    args = ["apt-get", "-s", "install"]
    if not recommends:
        args.append("--no-install-recommends")
    args.append(package)
    simulation = run(args, timeout=30)
    parsed = _parse_simulation(simulation.stdout)

    state = "upgrade" if installed_version else "install"
    command = "sudo apt install " + ("--no-install-recommends " if not recommends else "") + package
    installed_shown = installed_version or (
        installed_policy if installed_policy not in ("", "(none)") else ""
    )
    return {
        "package": package,
        "requested": original,
        "installed": installed_shown,
        "candidate": candidate,
        "state": state,
        "command": command,
        "simulation": parsed,
        "returncode": simulation.returncode,
        "stderr": clip(simulation.stderr, 500),
    }


def validator(name: str) -> bool:
    return valid_package_name(name)


def format_install_plan(plan: dict[str, object]) -> str:
    if plan.get("error"):
        lines = [f"error: {plan['error']}"]
        providers = plan.get("providers")
        if isinstance(providers, list):
            for item in providers:
                status = "installed" if int(item.get("installed", 0)) else "available"
                lines.append(f"- {item['name']} ({status})")
        suggestions = plan.get("suggestions")
        if isinstance(suggestions, list) and suggestions:
            lines.append("suggestions:")
            lines.extend(f"- {item}" for item in suggestions[:5])
        return "\n".join(lines)

    if plan.get("state") == "installed":
        return str(plan.get("message", "already installed"))

    package = str(plan.get("package", ""))
    installed = str(plan.get("installed", "") or "")
    candidate = str(plan.get("candidate", ""))
    state = str(plan.get("state", "install"))
    lines = [f"install plan: {package}"]
    if installed:
        lines.append(f"status: installed {installed}; candidate {candidate}")
    else:
        lines.append(f"status: not installed; candidate {candidate}")
    lines.append(f"command: {plan.get('command', '')}")

    simulation = plan.get("simulation")
    if isinstance(simulation, dict):
        if simulation.get("summary"):
            lines.append(f"simulation: {simulation['summary']}")
        if simulation.get("download"):
            lines.append(str(simulation["download"]))
        if simulation.get("disk"):
            lines.append(str(simulation["disk"]))
        new = simulation.get("new") or []
        if new:
            lines.append("new: " + ", ".join(str(item) for item in new[:20]))
        if simulation.get("error"):
            lines.append(f"apt: {simulation['error']}")
    if plan.get("returncode") not in (0, None):
        lines.append("note: apt simulation did not complete cleanly; check the command above.")
    lines.append(
        "note: simulation only; debtool never runs sudo or installs packages. "
        "Ask the user to run the command."
    )
    if state == "upgrade":
        lines.append("note: this is an upgrade, not a fresh install.")
    return "\n".join(lines)
