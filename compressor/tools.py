"""Small helpers for external command line tools."""

from __future__ import annotations

import os
import shutil
import subprocess
from functools import lru_cache
from pathlib import Path
from typing import Iterable


def _executable_in(directory: str | None, name: str) -> str | None:
    if not directory:
        return None
    path = os.path.join(directory, name)
    if os.path.isfile(path) and os.access(path, os.X_OK):
        return path
    return None


def find_tool(name: str, env_var: str | None = None) -> str | None:
    """Find a tool, optionally looking in a directory named by ``env_var``."""

    if env_var:
        found = _executable_in(os.environ.get(env_var), name)
        if found:
            return found
    return shutil.which(name)


def run_command(
    command: Iterable[str],
    *,
    timeout: float = 600,
    cwd: str | None = None,
    input_bytes: bytes | None = None,
) -> subprocess.CompletedProcess[bytes]:
    """Run a command without a shell and return its captured output."""

    return subprocess.run(
        list(command),
        cwd=cwd,
        input=input_bytes,
        check=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=timeout,
    )


def ffmpeg_path() -> str | None:
    return find_tool("ffmpeg")


@lru_cache(maxsize=1)
def ffmpeg_encoders() -> frozenset[str]:
    """Return the encoder names advertised by ffmpeg."""

    executable = ffmpeg_path()
    if executable is None:
        return frozenset()
    try:
        result = subprocess.run(
            [executable, "-hide_banner", "-encoders"],
            check=False,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=30,
        )
    except (OSError, subprocess.TimeoutExpired):
        return frozenset()
    encoders = set()
    for line in result.stdout.decode("utf-8", "replace").splitlines():
        parts = line.split()
        if len(parts) >= 2 and len(parts[0]) == 6 and parts[0][0] in "VAS":
            encoders.add(parts[1])
    return frozenset(encoders)


def ffprobe_path() -> str | None:
    return find_tool("ffprobe")


def seven_zip_path() -> str | None:
    return find_tool("7zz") or find_tool("7z")


def cjxl_path() -> str | None:
    return find_tool("cjxl")


def djxl_path() -> str | None:
    return find_tool("djxl")


def djvu_tools() -> dict[str, str | None]:
    local_dir = str(
        Path(__file__).resolve().parent.parent
        / ".local"
        / "djvulibre"
        / "usr"
        / "bin"
    )
    return {
        name: find_tool(name, "DJVU_BIN_DIR") or _executable_in(local_dir, name)
        for name in ("cjb2", "c44", "ddjvu")
    }


def _tool_version(executable: str, args: tuple[str, ...]) -> str | None:
    try:
        result = subprocess.run(
            [executable, *args],
            check=False,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=10,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    text = result.stdout.decode("utf-8", "replace").strip()
    return text.splitlines()[0] if text else None


@lru_cache(maxsize=1)
def tool_versions() -> dict[str, str]:
    """Return short version strings for the optional external tools."""

    versions: dict[str, str] = {}
    checks = (
        ("ffmpeg", ffmpeg_path(), ("-version",)),
        ("ffprobe", ffprobe_path(), ("-version",)),
        ("7z", seven_zip_path(), ("i",)),
        ("cjxl", cjxl_path(), ("--version",)),
        ("djxl", djxl_path(), ("--version",)),
        ("cjb2", djvu_tools()["cjb2"], ("-help",)),
        ("c44", djvu_tools()["c44"], ("-help",)),
        ("ddjvu", djvu_tools()["ddjvu"], ("-help",)),
    )
    for name, executable, args in checks:
        if executable:
            version = _tool_version(executable, args)
            if version:
                versions[name] = version
    return versions
