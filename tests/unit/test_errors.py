from __future__ import annotations

from importlib import util
from pathlib import Path


_MODULE_PATH = Path(__file__).resolve().parents[2] / "host" / "errors.py"
_SPEC = util.spec_from_file_location("host.errors", _MODULE_PATH)
assert _SPEC is not None and _SPEC.loader is not None
_MODULE = util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_MODULE)
normalize_error = _MODULE.normalize_error


def test_disk_space_errors_map_to_stable_reason_code() -> None:
    result = normalize_error(OSError(28, "No space left on device"))

    assert result == {
        "type": "error",
        "reason": "disk_full",
        "detail": "Not enough disk space is available to save the download.",
    }


def test_live_stream_rejection_maps_to_stable_reason_code() -> None:
    result = normalize_error(
        RuntimeError("This video is a live stream and cannot be downloaded")
    )

    assert result == {
        "type": "error",
        "reason": "live_stream_unsupported",
        "detail": "This video is a live stream and cannot be downloaded.",
    }


def test_unknown_failures_fall_back_to_generic_reason_code() -> None:
    result = normalize_error(RuntimeError("unexpected downloader boom"))

    assert result == {
        "type": "error",
        "reason": "unknown_failure",
        "detail": "An unexpected error occurred while downloading.",
    }


def test_traceback_text_does_not_leak_into_user_safe_detail() -> None:
    error = RuntimeError(
        "Traceback (most recent call last):\n"
        + '  File "C:/tmp/host.py", line 1, in <module>\n'
        + "RuntimeError: FFmpeg executable was not found"
    )

    result = normalize_error(error)

    assert result["reason"] == "ffmpeg_missing"
    assert "Traceback" not in result["detail"]
    assert "C:/tmp/host.py" not in result["detail"]
