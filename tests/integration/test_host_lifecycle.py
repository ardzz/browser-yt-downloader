"""Integration tests for the native messaging host lifecycle.

Each test constructs a sequence of binary-framed JSON messages, feeds
them through the host's ``run()`` function, and reads back the framed
responses.  This exercises the full protocol → dispatch → response path
without requiring a real Chrome browser or native-messaging launcher.
"""

from __future__ import annotations

import io
import json
import struct
from importlib import util
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

# ---------------------------------------------------------------------------
# importlib-based module loading (matches project test conventions)
# ---------------------------------------------------------------------------

_HOST_PATH = Path(__file__).resolve().parents[2] / "host" / "host.py"
_HOST_SPEC = util.spec_from_file_location("host.host", _HOST_PATH)
assert _HOST_SPEC is not None and _HOST_SPEC.loader is not None
_HOST_MODULE = util.module_from_spec(_HOST_SPEC)
_HOST_SPEC.loader.exec_module(_HOST_MODULE)

run = _HOST_MODULE.run

_CONFIG_PATH = Path(__file__).resolve().parents[2] / "host" / "config.py"
_CONFIG_SPEC = util.spec_from_file_location("host.config", _CONFIG_PATH)
assert _CONFIG_SPEC is not None and _CONFIG_SPEC.loader is not None
_CONFIG_MOD = util.module_from_spec(_CONFIG_SPEC)
_CONFIG_SPEC.loader.exec_module(_CONFIG_MOD)

OutputFolderState = _CONFIG_MOD.OutputFolderState
STATUS_READY = _CONFIG_MOD.STATUS_READY
STATUS_FOLDER_SELECTION_REQUIRED = _CONFIG_MOD.STATUS_FOLDER_SELECTION_REQUIRED

_STARTUP_PATH = Path(__file__).resolve().parents[2] / "host" / "startup.py"
_STARTUP_SPEC = util.spec_from_file_location("host.startup", _STARTUP_PATH)
assert _STARTUP_SPEC is not None and _STARTUP_SPEC.loader is not None
_STARTUP_MOD = util.module_from_spec(_STARTUP_SPEC)
_STARTUP_SPEC.loader.exec_module(_STARTUP_MOD)


def _patch_host(attr: str, value: Any):  # noqa: ANN401
    return patch.object(_HOST_MODULE, attr, value)


# ---------------------------------------------------------------------------
# Framing helpers
# ---------------------------------------------------------------------------

_PREFIX = struct.Struct("<I")


def _frame(msg: dict[str, Any]) -> bytes:
    """Encode a dict as a length-prefixed native messaging frame."""
    payload = json.dumps(msg).encode("utf-8")
    return _PREFIX.pack(len(payload)) + payload


def _frames(*msgs: dict[str, Any]) -> bytes:
    """Build a concatenated byte stream of framed messages."""
    return b"".join(_frame(m) for m in msgs)


def _read_responses(buf: io.BytesIO) -> list[dict[str, Any]]:
    """Read all framed JSON responses from *buf*."""
    buf.seek(0)
    responses: list[dict[str, Any]] = []
    while True:
        header = buf.read(_PREFIX.size)
        if not header:
            break
        if len(header) < _PREFIX.size:
            break
        length = _PREFIX.unpack(header)[0]
        payload = buf.read(length)
        responses.append(json.loads(payload))
    return responses


def _run_messages(*msgs: dict[str, Any], **kwargs: Any) -> list[dict[str, Any]]:
    """Feed messages through the host loop and return decoded responses."""
    in_buf = io.BytesIO(_frames(*msgs))
    out_buf = io.BytesIO()
    run(in_stream=in_buf, out_stream=out_buf, **kwargs)
    return _read_responses(out_buf)


# ---------------------------------------------------------------------------
# Ping / Pong
# ---------------------------------------------------------------------------


def test_ping_returns_pong() -> None:
    responses = _run_messages({"type": "ping"})
    assert len(responses) == 1
    assert responses[0]["type"] == "pong"


def test_multiple_pings_return_multiple_pongs() -> None:
    responses = _run_messages(
        {"type": "ping"},
        {"type": "ping"},
        {"type": "ping"},
    )
    assert len(responses) == 3
    assert all(r["type"] == "pong" for r in responses)


# ---------------------------------------------------------------------------
# Health
# ---------------------------------------------------------------------------


def test_health_returns_structured_result() -> None:
    """Health should return a startup validation dict with ok and checks."""
    fake_mod = MagicMock()
    fake_mod.version.__version__ = "2025.01.01"

    with patch("importlib.import_module", return_value=fake_mod):
        responses = _run_messages(
            {"type": "health"},
            ffmpeg_path=_make_ffmpeg_dir(),
        )

    assert len(responses) == 1
    resp = responses[0]
    assert resp["type"] == "health"
    assert "ok" in resp
    assert "checks" in resp


def test_health_reports_missing_ffmpeg() -> None:
    fake_mod = MagicMock()
    fake_mod.version.__version__ = "2025.01.01"

    with (
        patch("importlib.import_module", return_value=fake_mod),
        patch.object(_STARTUP_MOD, "resolve_ffmpeg_location", lambda *_a, **_kw: None),
        _patch_host(
            "validate_startup",
            lambda **kw: _STARTUP_MOD.validate_startup(**kw),
        ),
    ):
        # Patch the host module's validate_startup to use the patched startup module
        # Actually, since host.py imports validate_startup at module level,
        # we need to patch the host module's reference directly
        def _patched_validate(**kwargs: Any) -> dict[str, Any]:
            return {
                "ok": False,
                "checks": [
                    {"name": "python", "ok": True, "version": "3.11"},
                    {"name": "yt_dlp", "ok": True, "version": "2025.01.01"},
                    {
                        "name": "ffmpeg",
                        "ok": False,
                        "reason": "ffmpeg_not_found",
                        "detail": "FFmpeg could not be found.",
                    },
                ],
                "errors": [
                    {
                        "name": "ffmpeg",
                        "ok": False,
                        "reason": "ffmpeg_not_found",
                        "detail": "FFmpeg could not be found.",
                    }
                ],
                "reason": "ffmpeg_not_found",
                "detail": "FFmpeg could not be found.",
            }

        with _patch_host("validate_startup", _patched_validate):
            responses = _run_messages({"type": "health"})

    assert len(responses) == 1
    resp = responses[0]
    assert resp["type"] == "health"
    assert resp["ok"] is False
    assert resp["reason"] == "ffmpeg_not_found"


# ---------------------------------------------------------------------------
# Unknown / Invalid messages
# ---------------------------------------------------------------------------


def test_unknown_message_type_returns_error() -> None:
    responses = _run_messages({"type": "nonexistent_action"})
    assert len(responses) == 1
    assert responses[0]["type"] == "error"
    assert responses[0]["reason"] == "unknown_message_type"


def test_invalid_json_returns_error() -> None:
    """Feed raw bytes that aren't valid JSON."""
    garbage = b"not json at all"
    framed = _PREFIX.pack(len(garbage)) + garbage
    in_buf = io.BytesIO(framed)
    out_buf = io.BytesIO()
    run(in_stream=in_buf, out_stream=out_buf)
    responses = _read_responses(out_buf)
    assert len(responses) == 1
    assert responses[0]["type"] == "error"
    assert responses[0]["reason"] == "invalid_json"


def test_non_object_json_returns_error() -> None:
    """A valid JSON array should be rejected."""
    payload = json.dumps([1, 2, 3]).encode("utf-8")
    framed = _PREFIX.pack(len(payload)) + payload
    in_buf = io.BytesIO(framed)
    out_buf = io.BytesIO()
    run(in_stream=in_buf, out_stream=out_buf)
    responses = _read_responses(out_buf)
    assert len(responses) == 1
    assert responses[0]["type"] == "error"
    assert responses[0]["reason"] == "invalid_message"


# ---------------------------------------------------------------------------
# Clean exit on EOF
# ---------------------------------------------------------------------------


def test_clean_exit_on_empty_stdin() -> None:
    """Empty stdin should cause the loop to exit gracefully (no crash)."""
    in_buf = io.BytesIO(b"")
    out_buf = io.BytesIO()
    run(in_stream=in_buf, out_stream=out_buf)
    responses = _read_responses(out_buf)
    assert responses == []


def test_clean_exit_after_messages() -> None:
    """After processing messages, EOF should stop the loop cleanly."""
    responses = _run_messages({"type": "ping"})
    assert len(responses) == 1
    assert responses[0]["type"] == "pong"


# ---------------------------------------------------------------------------
# set_folder
# ---------------------------------------------------------------------------


def test_set_folder_persists_valid_directory(tmp_path: Path) -> None:
    target = tmp_path / "downloads"
    target.mkdir()

    with _patch_host(
        "save_output_folder_state",
        lambda folder, **kw: OutputFolderState(
            status=STATUS_READY, output_folder=Path(folder)
        ),
    ):
        responses = _run_messages({"type": "set_folder", "folder": str(target)})

    assert len(responses) == 1
    resp = responses[0]
    assert resp["type"] == "folder_saved"
    assert resp["status"] == STATUS_READY


def test_set_folder_rejects_missing_directory() -> None:
    with _patch_host(
        "save_output_folder_state",
        _raise_fnf,
    ):
        responses = _run_messages(
            {"type": "set_folder", "folder": "/nonexistent/path/xyz"}
        )

    assert len(responses) == 1
    assert responses[0]["type"] == "error"
    assert responses[0]["reason"] == "folder_not_found"


def test_set_folder_rejects_empty_folder() -> None:
    responses = _run_messages({"type": "set_folder", "folder": ""})
    assert len(responses) == 1
    assert responses[0]["type"] == "error"
    assert responses[0]["reason"] == "invalid_folder"


def test_set_folder_rejects_missing_key() -> None:
    responses = _run_messages({"type": "set_folder"})
    assert len(responses) == 1
    assert responses[0]["type"] == "error"
    assert responses[0]["reason"] == "invalid_folder"


# ---------------------------------------------------------------------------
# Download — folder gate
# ---------------------------------------------------------------------------


def test_download_gates_on_missing_folder() -> None:
    """When no folder is configured, download returns folder_selection_required."""
    with _patch_host(
        "load_output_folder_state",
        lambda **kw: OutputFolderState(
            status=STATUS_FOLDER_SELECTION_REQUIRED,
            reason="config_missing",
            detail="No output folder has been configured yet.",
        ),
    ):
        responses = _run_messages(
            {
                "type": "download",
                "url": "https://www.youtube.com/watch?v=test",
                "mode": "mp3",
            }
        )

    assert len(responses) == 1
    resp = responses[0]
    assert resp["type"] == STATUS_FOLDER_SELECTION_REQUIRED
    assert resp["reason"] == "config_missing"


# ---------------------------------------------------------------------------
# Download — validation errors
# ---------------------------------------------------------------------------


def test_download_rejects_missing_url() -> None:
    responses = _run_messages({"type": "download", "mode": "mp3"})
    assert len(responses) == 1
    assert responses[0]["type"] == "error"
    assert responses[0]["reason"] == "invalid_url"


def test_download_rejects_invalid_mode() -> None:
    responses = _run_messages(
        {"type": "download", "url": "https://youtube.com/watch?v=x", "mode": "flac"}
    )
    assert len(responses) == 1
    assert responses[0]["type"] == "error"
    assert responses[0]["reason"] == "invalid_mode"


# ---------------------------------------------------------------------------
# Download — success path (mocked)
# ---------------------------------------------------------------------------


def test_download_success_with_mocked_downloader(tmp_path: Path) -> None:
    """Full message flow: download with all dependencies mocked."""
    ready_state = OutputFolderState(status=STATUS_READY, output_folder=tmp_path)

    with (
        _patch_host("load_output_folder_state", lambda **kw: ready_state),
        _patch_host(
            "prepare_download",
            lambda **kw: {
                "ytdlp_opts": {"outtmpl": str(tmp_path / "%(title)s.%(ext)s")},
                "output_dir": tmp_path,
                "ffmpeg_location": "/usr/bin",
            },
        ),
        _patch_host(
            "execute_download",
            lambda **kw: {"type": "complete", "detail": "Downloaded: Test Video"},
        ),
    ):
        responses = _run_messages(
            {
                "type": "download",
                "url": "https://www.youtube.com/watch?v=test",
                "mode": "mp3",
            }
        )

    assert len(responses) == 1
    assert responses[0]["type"] == "complete"
    assert "Test Video" in responses[0]["detail"]


# ---------------------------------------------------------------------------
# Folder reselection then download flow
# ---------------------------------------------------------------------------


def test_folder_reselect_then_download_flow(tmp_path: Path) -> None:
    """Simulate: download blocked → set_folder → download succeeds."""
    target = tmp_path / "downloads"
    target.mkdir()

    call_count = {"n": 0}

    def _folder_state(**kw: Any) -> Any:
        call_count["n"] += 1
        if call_count["n"] <= 1:
            return OutputFolderState(
                status=STATUS_FOLDER_SELECTION_REQUIRED,
                reason="config_missing",
                detail="No output folder configured.",
            )
        return OutputFolderState(status=STATUS_READY, output_folder=target)

    with (
        _patch_host("load_output_folder_state", _folder_state),
        _patch_host(
            "save_output_folder_state",
            lambda folder, **kw: OutputFolderState(
                status=STATUS_READY, output_folder=Path(folder)
            ),
        ),
        _patch_host(
            "prepare_download",
            lambda **kw: {
                "ytdlp_opts": {"outtmpl": str(target / "%(title)s.%(ext)s")},
                "output_dir": target,
                "ffmpeg_location": "/usr/bin",
            },
        ),
        _patch_host(
            "execute_download",
            lambda **kw: {"type": "complete", "detail": "Downloaded: My Song"},
        ),
    ):
        responses = _run_messages(
            # 1. First download attempt — blocked
            {
                "type": "download",
                "url": "https://www.youtube.com/watch?v=test",
                "mode": "mp3",
            },
            # 2. User selects folder
            {"type": "set_folder", "folder": str(target)},
            # 3. Retry download — succeeds
            {
                "type": "download",
                "url": "https://www.youtube.com/watch?v=test",
                "mode": "mp3",
            },
        )

    assert len(responses) == 3
    assert responses[0]["type"] == STATUS_FOLDER_SELECTION_REQUIRED
    assert responses[1]["type"] == "folder_saved"
    assert responses[2]["type"] == "complete"


# ---------------------------------------------------------------------------
# Stdout is protocol-only
# ---------------------------------------------------------------------------


def test_stdout_contains_only_framed_protocol(tmp_path: Path) -> None:
    """Verify that the output buffer contains only length-prefixed frames.

    If any logging leaked to stdout, the buffer would contain non-framed
    bytes that would fail to decode as protocol messages.
    """
    in_buf = io.BytesIO(_frames({"type": "ping"}, {"type": "ping"}))
    out_buf = io.BytesIO()
    run(in_stream=in_buf, out_stream=out_buf)

    # Read back and ensure every byte is accounted for by framed messages.
    out_buf.seek(0)
    raw = out_buf.read()
    offset = 0
    count = 0
    while offset < len(raw):
        if offset + _PREFIX.size > len(raw):
            raise AssertionError(f"Leftover non-frame bytes at offset {offset}")
        length = _PREFIX.unpack_from(raw, offset)[0]
        offset += _PREFIX.size
        if offset + length > len(raw):
            raise AssertionError(
                f"Incomplete frame payload at offset {offset - _PREFIX.size}"
            )
        payload = raw[offset : offset + length]
        # Must be valid JSON
        json.loads(payload)
        offset += length
        count += 1

    assert count == 2, f"Expected 2 frames, got {count}"


# ---------------------------------------------------------------------------
# Internal error guard — no traceback leak
# ---------------------------------------------------------------------------


def test_dispatch_exception_returns_internal_error() -> None:
    """If a handler raises unexpectedly, the loop returns a safe error."""

    def _boom(msg: Any, **kw: Any) -> None:
        raise RuntimeError("kaboom")

    with _patch_host("_dispatch", _boom):
        responses = _run_messages({"type": "ping"})

    assert len(responses) == 1
    assert responses[0]["type"] == "error"
    assert responses[0]["reason"] == "internal_error"
    # No traceback text
    assert "kaboom" not in responses[0].get("detail", "")
    assert "Traceback" not in responses[0].get("detail", "")


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _raise_fnf(folder: Any, **kw: Any) -> None:
    raise FileNotFoundError(str(folder))


def _make_ffmpeg_dir() -> str:
    """Return a path string usable for ffmpeg_path in tests.

    This creates a temporary-ish path; for real ffmpeg resolution tests
    see test_startup.py.  Here we just need a non-None value.
    """
    import tempfile  # noqa: PLC0415

    d = Path(tempfile.mkdtemp())
    (d / "ffmpeg.exe").write_text("fake")
    return str(d / "ffmpeg.exe")
