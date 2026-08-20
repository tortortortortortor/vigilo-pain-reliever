"""launchd integration.

launchd rather than cron because `StartCalendarInterval` fires on wake: a laptop
that was closed at 12:00 runs the missed job when it opens, instead of silently
skipping it. On a tool whose failure mode is silence, that difference matters.

A LaunchAgent, not a LaunchDaemon -- notifications need the user's GUI session.
"""

from __future__ import annotations

import os
import plistlib
import subprocess
import sys
from pathlib import Path

LABEL = "no.tor.vigilo-pain-reliever"
PLIST_PATH = Path.home() / "Library" / "LaunchAgents" / f"{LABEL}.plist"


def _python_and_module() -> tuple[str, list[str]]:
    """Absolute interpreter path -- launchd provides almost no environment."""
    return sys.executable, ["-m", "vigilo.cli", "check"]


def install(hours: str = "7,12,16") -> int:
    try:
        slots = [int(h.strip()) for h in hours.split(",") if h.strip()]
    except ValueError:
        print(f"kunne ikke tolke klokkeslett: {hours!r}", file=sys.stderr)
        return 2
    if not slots:
        print("ingen klokkeslett oppgitt", file=sys.stderr)
        return 2

    python, module_args = _python_and_module()
    repo_root = Path(__file__).resolve().parent.parent

    env = {"PATH": "/usr/bin:/bin:/usr/sbin:/sbin:" + str(Path.home() / ".local/bin")}
    # Playwright's browsers live in a cache dir launchd will not infer.
    browsers = Path.home() / "Library" / "Caches" / "ms-playwright"
    if browsers.exists():
        env["PLAYWRIGHT_BROWSERS_PATH"] = str(browsers)

    plist = {
        "Label": LABEL,
        "ProgramArguments": [python, *module_args],
        "WorkingDirectory": str(repo_root),
        "EnvironmentVariables": env,
        "RunAtLoad": False,
        "StartCalendarInterval": [{"Hour": h, "Minute": 0} for h in slots],
        "StandardOutPath": str(Path.home() / ".vigilo-pain-reliever" / "launchd.out.log"),
        "StandardErrorPath": str(Path.home() / ".vigilo-pain-reliever" / "launchd.err.log"),
        "ProcessType": "Background",
    }

    PLIST_PATH.parent.mkdir(parents=True, exist_ok=True)
    with open(PLIST_PATH, "wb") as fh:
        plistlib.dump(plist, fh)
    os.chmod(PLIST_PATH, 0o644)

    uid = os.getuid()
    subprocess.run(["launchctl", "bootout", f"gui/{uid}/{LABEL}"], capture_output=True)
    result = subprocess.run(
        ["launchctl", "bootstrap", f"gui/{uid}", str(PLIST_PATH)], capture_output=True, text=True
    )
    if result.returncode != 0:
        print(f"launchctl bootstrap feilet: {result.stderr.strip()}", file=sys.stderr)
        return 30

    print(f"Installert: {PLIST_PATH}")
    print(f"Kjører kl. {', '.join(f'{h:02d}:00' for h in slots)}")
    print(f"Test nå med:  launchctl kickstart -p gui/{uid}/{LABEL}")
    return 0


def uninstall() -> int:
    uid = os.getuid()
    subprocess.run(["launchctl", "bootout", f"gui/{uid}/{LABEL}"], capture_output=True)
    if PLIST_PATH.exists():
        PLIST_PATH.unlink()
        print(f"Fjernet {PLIST_PATH}")
    else:
        print("Ingen launchd-jobb installert.")
    return 0
