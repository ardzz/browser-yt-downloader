"""Startup dependency validation for the native messaging host.

Checks Python version, yt-dlp availability, and FFmpeg accessibility
before the host enters the message loop.  Every check returns a
structured dict so callers can surface user-safe diagnostics without
leaking tracebacks.
"""

from __future__ import annotations

import sys
from typing import Any

from host.downloader import resolve_ffmpeg_location

# ---------------------------------------------------------------------------
# Minimum Python version required by the host
# ---------------------------------------------------------------------------

MIN_PYTHON = (3, 11)

# ---------------------------------------------------------------------------
# Individual dependency checks
# ---------------------------------------------------------------------------


def check_python_version() -> dict[str, Any]:
    """Return a structured status for the running Python version."""

    current = sys.version_info[:2]
    if current >= MIN_PYTHON:
        return {
            "name": "python",
            "ok": True,
            "version": f"{current[0]}.{current[1]}",
        }

    return {
        "name": "python",
        "ok": False,
        "version": f"{current[0]}.{current[1]}",
        "reason": "python_version_unsupported",
        "detail": (
            f"Python {MIN_PYTHON[0]}.{MIN_PYTHON[1]}+ is required, "
            f"but {current[0]}.{current[1]} is running."
        ),
    }


def check_ytdlp() -> dict[str, Any]:
    """Return a structured status for yt-dlp availability."""

    try:
        import importlib  # noqa: PLC0415

        mod = importlib.import_module("yt_dlp")
        version = getattr(mod, "version", None)
        ver_str: str | None = None
        if version is not None:
            ver_str = getattr(version, "__version__", None)
        if ver_str is None:
            ver_str = getattr(mod, "__version__", "unknown")
        return {
            "name": "yt_dlp",
            "ok": True,
            "version": ver_str,
        }
    except ImportError:
        return {
            "name": "yt_dlp",
            "ok": False,
            "reason": "ytdlp_not_found",
            "detail": "yt-dlp is not installed. Install it with: pip install yt-dlp",
        }
    except Exception:  # noqa: BLE001
        return {
            "name": "yt_dlp",
            "ok": False,
            "reason": "ytdlp_import_error",
            "detail": "yt-dlp could not be loaded.",
        }


def check_ffmpeg(
    ffmpeg_path: str | None = None,
) -> dict[str, Any]:
    """Return a structured status for FFmpeg availability."""

    location = resolve_ffmpeg_location(ffmpeg_path)
    if location is not None:
        return {
            "name": "ffmpeg",
            "ok": True,
            "location": location,
        }

    return {
        "name": "ffmpeg",
        "ok": False,
        "reason": "ffmpeg_not_found",
        "detail": (
            "FFmpeg could not be found. "
            "Install FFmpeg and ensure it is on PATH, "
            "or place it alongside the host."
        ),
    }


# ---------------------------------------------------------------------------
# Aggregate validation
# ---------------------------------------------------------------------------


def validate_startup(
    *,
    ffmpeg_path: str | None = None,
) -> dict[str, Any]:
    """Run all startup checks and return a combined status dict.

    Returns ``{"ok": True, "checks": [...]}`` when all dependencies are
    satisfied, or ``{"ok": False, "checks": [...], "errors": [...]}``
    with the first failing check details surfaced as the top-level
    ``reason`` and ``detail``.
    """

    checks = [
        check_python_version(),
        check_ytdlp(),
        check_ffmpeg(ffmpeg_path),
    ]

    failures = [c for c in checks if not c["ok"]]

    if not failures:
        return {"ok": True, "checks": checks}

    first = failures[0]
    return {
        "ok": False,
        "checks": checks,
        "errors": failures,
        "reason": first["reason"],
        "detail": first["detail"],
    }
