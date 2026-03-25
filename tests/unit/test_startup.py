"""Tests for host.startup — dependency validation at host startup."""

from __future__ import annotations

import sys
from importlib import util
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

_MODULE_PATH = Path(__file__).resolve().parents[2] / "host" / "startup.py"
_SPEC = util.spec_from_file_location("host.startup", _MODULE_PATH)
assert _SPEC is not None and _SPEC.loader is not None
_MODULE = util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_MODULE)

check_python_version = _MODULE.check_python_version
check_ytdlp = _MODULE.check_ytdlp
check_ffmpeg = _MODULE.check_ffmpeg
validate_startup = _MODULE.validate_startup
MIN_PYTHON = _MODULE.MIN_PYTHON


def _patch_module(attr: str, value: Any):  # noqa: ANN401
    """Patch an attribute on the importlib-loaded startup module."""
    return patch.object(_MODULE, attr, value)


# ---------------------------------------------------------------------------
# check_python_version
# ---------------------------------------------------------------------------


def test_python_version_ok_on_current_runtime() -> None:
    """The test runner itself should satisfy MIN_PYTHON."""
    result = check_python_version()
    assert result["ok"] is True
    assert result["name"] == "python"
    assert "version" in result


def test_python_version_fails_when_too_old() -> None:
    old_version = (3, 9, 0, "final", 0)
    with patch.object(sys, "version_info", old_version):
        result = check_python_version()

    assert result["ok"] is False
    assert result["reason"] == "python_version_unsupported"
    assert "3.11" in result["detail"]


# ---------------------------------------------------------------------------
# check_ytdlp
# ---------------------------------------------------------------------------


def test_ytdlp_ok_when_importable() -> None:
    fake_mod = MagicMock()
    fake_mod.version.__version__ = "2025.01.01"

    with patch("importlib.import_module", return_value=fake_mod):
        result = check_ytdlp()

    assert result["ok"] is True
    assert result["name"] == "yt_dlp"
    assert result["version"] == "2025.01.01"


def test_ytdlp_fails_when_not_installed() -> None:
    with patch("importlib.import_module", side_effect=ImportError("No module")):
        result = check_ytdlp()

    assert result["ok"] is False
    assert result["reason"] == "ytdlp_not_found"
    assert "pip install yt-dlp" in result["detail"]


def test_ytdlp_fails_on_unexpected_error() -> None:
    with patch("importlib.import_module", side_effect=RuntimeError("oops")):
        result = check_ytdlp()

    assert result["ok"] is False
    assert result["reason"] == "ytdlp_import_error"


# ---------------------------------------------------------------------------
# check_ffmpeg
# ---------------------------------------------------------------------------


def test_ffmpeg_ok_when_found(tmp_path: Path) -> None:
    ffmpeg_bin = tmp_path / "ffmpeg.exe"
    ffmpeg_bin.write_text("fake")

    result = check_ffmpeg(str(ffmpeg_bin))
    assert result["ok"] is True
    assert result["name"] == "ffmpeg"
    assert "location" in result


def test_ffmpeg_fails_when_not_found() -> None:
    with _patch_module("resolve_ffmpeg_location", lambda *_a, **_kw: None):
        result = check_ffmpeg()

    assert result["ok"] is False
    assert result["reason"] == "ffmpeg_not_found"
    assert "FFmpeg" in result["detail"]


# ---------------------------------------------------------------------------
# validate_startup — aggregate
# ---------------------------------------------------------------------------


def test_validate_startup_all_ok(tmp_path: Path) -> None:
    ffmpeg_bin = tmp_path / "ffmpeg.exe"
    ffmpeg_bin.write_text("fake")

    fake_mod = MagicMock()
    fake_mod.version.__version__ = "2025.01.01"

    with patch("importlib.import_module", return_value=fake_mod):
        result = validate_startup(ffmpeg_path=str(ffmpeg_bin))

    assert result["ok"] is True
    assert len(result["checks"]) == 3
    assert "errors" not in result


def test_validate_startup_reports_first_failure() -> None:
    """When ffmpeg is missing, the first failure surfaces as top-level reason."""
    with (
        _patch_module("resolve_ffmpeg_location", lambda *_a, **_kw: None),
        patch("importlib.import_module", side_effect=ImportError("No module")),
    ):
        result = validate_startup()

    assert result["ok"] is False
    assert "errors" in result
    assert len(result["errors"]) >= 1
    # First failure drives top-level reason
    assert result["reason"] == result["errors"][0]["reason"]
    assert result["detail"] == result["errors"][0]["detail"]


def test_validate_startup_ffmpeg_missing_returns_structured_error() -> None:
    """Confirm ffmpeg_not_found produces a stable reason code without tracebacks."""
    fake_mod = MagicMock()
    fake_mod.version.__version__ = "2025.01.01"

    with (
        patch("importlib.import_module", return_value=fake_mod),
        _patch_module("resolve_ffmpeg_location", lambda *_a, **_kw: None),
    ):
        result = validate_startup()

    assert result["ok"] is False
    # Find the ffmpeg check
    ffmpeg_checks = [c for c in result["checks"] if c["name"] == "ffmpeg"]
    assert len(ffmpeg_checks) == 1
    assert ffmpeg_checks[0]["reason"] == "ffmpeg_not_found"
    # No traceback in detail
    assert "Traceback" not in ffmpeg_checks[0]["detail"]


def test_validate_startup_no_traceback_leak_in_any_failure() -> None:
    """None of the failure details should contain traceback text."""
    with (
        _patch_module("resolve_ffmpeg_location", lambda *_a, **_kw: None),
        patch("importlib.import_module", side_effect=ImportError("No module")),
    ):
        result = validate_startup()

    for check in result.get("errors", []):
        assert "Traceback" not in check.get("detail", "")
        assert "File " not in check.get("detail", "")
