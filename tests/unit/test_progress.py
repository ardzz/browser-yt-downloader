from __future__ import annotations

from importlib import util
from pathlib import Path


_MODULE_PATH = Path(__file__).resolve().parents[2] / "host" / "progress.py"
_SPEC = util.spec_from_file_location("host.progress", _MODULE_PATH)
assert _SPEC is not None and _SPEC.loader is not None
_MODULE = util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_MODULE)
normalize_progress_payload = _MODULE.normalize_progress_payload


def test_full_progress_payload_is_normalized_into_a_stable_shape() -> None:
    payload = {
        "status": "downloading",
        "filename": "C:/downloads/video.mp4",
        "downloaded_bytes": 50,
        "total_bytes": 100,
        "_percent_str": "50.0%",
        "speed": 2048,
        "eta": 12,
        "info_dict": {"title": "Sample video"},
    }

    result = normalize_progress_payload(payload)

    assert result == {
        "type": "progress",
        "status": "downloading",
        "detail": "Downloading Sample video (50.0%)",
        "title": "Sample video",
        "filename": "C:/downloads/video.mp4",
        "downloaded_bytes": 50,
        "total_bytes": 100,
        "percent": 50.0,
        "speed": 2048.0,
        "eta": 12,
    }


def test_sparse_progress_payload_keeps_the_same_schema() -> None:
    result = normalize_progress_payload({"status": "downloading"})

    assert result == {
        "type": "progress",
        "status": "downloading",
        "detail": "Downloading",
        "title": None,
        "filename": None,
        "downloaded_bytes": None,
        "total_bytes": None,
        "percent": None,
        "speed": None,
        "eta": None,
    }


def test_missing_hook_payload_is_treated_as_malformed() -> None:
    result = normalize_progress_payload(None)

    assert result == {
        "type": "progress",
        "status": "unknown",
        "detail": "Malformed progress payload",
        "title": None,
        "filename": None,
        "downloaded_bytes": None,
        "total_bytes": None,
        "percent": None,
        "speed": None,
        "eta": None,
    }
