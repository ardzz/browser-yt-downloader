"""Tests for disk-space precheck guards in host.downloader."""

from __future__ import annotations

from importlib import util
from pathlib import Path
from unittest.mock import patch

_DL_PATH = Path(__file__).resolve().parents[2] / "host" / "downloader.py"
_DL_SPEC = util.spec_from_file_location("host.downloader", _DL_PATH)
assert _DL_SPEC is not None and _DL_SPEC.loader is not None
_DL_MOD = util.module_from_spec(_DL_SPEC)
_DL_SPEC.loader.exec_module(_DL_MOD)

check_disk_space = _DL_MOD.check_disk_space
DiskSpaceError = _DL_MOD.DiskSpaceError
MIN_FREE_BYTES = _DL_MOD.MIN_FREE_BYTES

_ERR_PATH = Path(__file__).resolve().parents[2] / "host" / "errors.py"
_ERR_SPEC = util.spec_from_file_location("host.errors", _ERR_PATH)
assert _ERR_SPEC is not None and _ERR_SPEC.loader is not None
_ERR_MOD = util.module_from_spec(_ERR_SPEC)
_ERR_SPEC.loader.exec_module(_ERR_MOD)
normalize_error = _ERR_MOD.normalize_error


# ---------------------------------------------------------------------------
# check_disk_space — sufficient space
# ---------------------------------------------------------------------------


def test_sufficient_space_returns_true(tmp_path: Path) -> None:
    """A real temp directory should have well over 100 MiB free."""
    assert check_disk_space(tmp_path) is True


def test_sufficient_space_with_custom_threshold(tmp_path: Path) -> None:
    assert check_disk_space(tmp_path, min_bytes=1) is True


# ---------------------------------------------------------------------------
# check_disk_space — low space (mocked)
# ---------------------------------------------------------------------------


def _make_usage(free: int) -> object:
    """Create a shutil.disk_usage-like namedtuple replacement."""

    class _Usage:
        def __init__(self, total: int, used: int, free: int) -> None:
            self.total = total
            self.used = used
            self.free = free

    return _Usage(total=500_000_000_000, used=500_000_000_000 - free, free=free)


def test_low_space_returns_false(tmp_path: Path) -> None:
    with patch("shutil.disk_usage", return_value=_make_usage(free=1024)):
        result = check_disk_space(tmp_path)

    assert result is False


def test_exact_threshold_returns_true(tmp_path: Path) -> None:
    with patch("shutil.disk_usage", return_value=_make_usage(free=MIN_FREE_BYTES)):
        assert check_disk_space(tmp_path) is True


def test_one_byte_below_threshold_returns_false(tmp_path: Path) -> None:
    with patch("shutil.disk_usage", return_value=_make_usage(free=MIN_FREE_BYTES - 1)):
        assert check_disk_space(tmp_path) is False


# ---------------------------------------------------------------------------
# check_disk_space — OS error handling
# ---------------------------------------------------------------------------


def test_oserror_returns_false() -> None:
    with patch("shutil.disk_usage", side_effect=OSError("bad mount")):
        assert check_disk_space("/nonexistent/path") is False


# ---------------------------------------------------------------------------
# DiskSpaceError → normalize_error integration
# ---------------------------------------------------------------------------


def test_disk_space_error_produces_stable_reason_code() -> None:
    err = DiskSpaceError(28, "Not enough disk space")

    result = normalize_error(err)

    assert result == {
        "type": "error",
        "reason": "disk_full",
        "detail": "Not enough disk space is available to save the download.",
    }


def test_disk_space_error_without_errno_still_detected() -> None:
    err = DiskSpaceError("No space left on device")

    result = normalize_error(err)

    assert result["reason"] == "disk_full"


# ---------------------------------------------------------------------------
# MIN_FREE_BYTES constant
# ---------------------------------------------------------------------------


def test_min_free_bytes_is_100_mib() -> None:
    assert MIN_FREE_BYTES == 100 * 1024 * 1024
