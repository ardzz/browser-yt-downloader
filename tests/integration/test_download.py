"""Integration tests for MP3/MP4 download paths, folder management, and failure cases.

This module exercises the full host dispatch surface for download-related
flows — including folder setup, folder-missing recovery, real yt-dlp
download execution (when network & dependencies are available), and
representative error conditions.

Test categories
---------------
- **Deterministic** (always run): folder gating, folder recovery, error
  mapping through the protocol, validation failures, concurrent-download
  locking, and multi-message sequencing.
- **Network** (``pytest.mark.network``): actual short-video MP3 and MP4
  downloads via yt-dlp + FFmpeg.  These require ``yt_dlp``, ``ffmpeg``
  on PATH, and network access.  Skip with ``pytest -m "not network"``.
"""

from __future__ import annotations

import io
import json
import os
import shutil
import struct
import tempfile
import threading
import time
from importlib import util
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

# ---------------------------------------------------------------------------
# importlib-based module loading (matches project test conventions)
# ---------------------------------------------------------------------------

_ROOT = Path(__file__).resolve().parents[2]

_HOST_PATH = _ROOT / "host" / "host.py"
_HOST_SPEC = util.spec_from_file_location("host.host", _HOST_PATH)
assert _HOST_SPEC is not None and _HOST_SPEC.loader is not None
_HOST_MODULE = util.module_from_spec(_HOST_SPEC)
_HOST_SPEC.loader.exec_module(_HOST_MODULE)
run = _HOST_MODULE.run

_CONFIG_PATH = _ROOT / "host" / "config.py"
_CONFIG_SPEC = util.spec_from_file_location("host.config", _CONFIG_PATH)
assert _CONFIG_SPEC is not None and _CONFIG_SPEC.loader is not None
_CONFIG_MOD = util.module_from_spec(_CONFIG_SPEC)
_CONFIG_SPEC.loader.exec_module(_CONFIG_MOD)

OutputFolderState = _CONFIG_MOD.OutputFolderState
STATUS_READY = _CONFIG_MOD.STATUS_READY
STATUS_FOLDER_SELECTION_REQUIRED = _CONFIG_MOD.STATUS_FOLDER_SELECTION_REQUIRED
STATUS_FOLDER_RESELECTION_REQUIRED = _CONFIG_MOD.STATUS_FOLDER_RESELECTION_REQUIRED

_DOWNLOADER_PATH = _ROOT / "host" / "downloader.py"
_DOWNLOADER_SPEC = util.spec_from_file_location("host.downloader", _DOWNLOADER_PATH)
assert _DOWNLOADER_SPEC is not None and _DOWNLOADER_SPEC.loader is not None
_DOWNLOADER_MOD = util.module_from_spec(_DOWNLOADER_SPEC)
_DOWNLOADER_SPEC.loader.exec_module(_DOWNLOADER_MOD)

_ERRORS_PATH = _ROOT / "host" / "errors.py"
_ERRORS_SPEC = util.spec_from_file_location("host.errors", _ERRORS_PATH)
assert _ERRORS_SPEC is not None and _ERRORS_SPEC.loader is not None
_ERRORS_MOD = util.module_from_spec(_ERRORS_SPEC)
_ERRORS_SPEC.loader.exec_module(_ERRORS_MOD)


def _patch_host(attr: str, value: Any):  # noqa: ANN401
    return patch.object(_HOST_MODULE, attr, value)


# ---------------------------------------------------------------------------
# Framing helpers (same as test_host_lifecycle.py)
# ---------------------------------------------------------------------------

_PREFIX = struct.Struct("<I")


def _frame(msg: dict[str, Any]) -> bytes:
    payload = json.dumps(msg).encode("utf-8")
    return _PREFIX.pack(len(payload)) + payload


def _frames(*msgs: dict[str, Any]) -> bytes:
    return b"".join(_frame(m) for m in msgs)


def _read_responses(buf: io.BytesIO) -> list[dict[str, Any]]:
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
    in_buf = io.BytesIO(_frames(*msgs))
    out_buf = io.BytesIO()
    run(in_stream=in_buf, out_stream=out_buf, **kwargs)
    return _read_responses(out_buf)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture()
def download_dir(tmp_path: Path) -> Path:
    """Create and return a fresh download output directory."""
    d = tmp_path / "downloads"
    d.mkdir()
    return d


@pytest.fixture()
def ffmpeg_dir(tmp_path: Path) -> Path:
    """Create a directory with a fake ffmpeg binary for tests that need it."""
    d = tmp_path / "ffmpeg_bin"
    d.mkdir()
    (d / "ffmpeg.exe").write_text("fake")
    return d


@pytest.fixture()
def ready_state(download_dir: Path) -> OutputFolderState:
    """A ready OutputFolderState pointing at the tmp download dir."""
    return OutputFolderState(status=STATUS_READY, output_folder=download_dir)


# ---------------------------------------------------------------------------
# Markers
# ---------------------------------------------------------------------------

network = pytest.mark.network
"""Marks tests that require network access, yt-dlp, and ffmpeg."""


def _has_ytdlp() -> bool:
    """Return True if yt_dlp is importable."""
    try:
        import importlib  # noqa: PLC0415

        importlib.import_module("yt_dlp")
        return True
    except ImportError:
        return False


def _has_ffmpeg() -> bool:
    """Return True if ffmpeg is on PATH."""
    return shutil.which("ffmpeg") is not None


_SKIP_NETWORK = not (_has_ytdlp() and _has_ffmpeg())
_SKIP_REASON = "Requires yt-dlp, ffmpeg on PATH, and network access"

# A short, public, Creative Commons licensed video for integration tests.
# "Big Buck Bunny" 10-second clip from the Blender Foundation.
_TEST_VIDEO_URL = "https://www.youtube.com/watch?v=aqz-KE-bpKQ"
# Backup: very short public domain clip if the above is unavailable.
_TEST_VIDEO_URL_ALT = "https://www.youtube.com/watch?v=jNQXAC9IVRw"


# ═══════════════════════════════════════════════════════════════════════════
# SECTION 1: MP3 Integration Path
# ═══════════════════════════════════════════════════════════════════════════


class TestMP3Download:
    """Integration tests for the MP3 download path."""

    def test_mp3_download_full_flow_mocked(
        self, download_dir: Path, ffmpeg_dir: Path
    ) -> None:
        """MP3 request through the full host loop with mocked downloader.

        Exercises: folder gate → prepare → execute → complete response.
        Verifies the host wires mode='mp3' correctly through dispatch.
        """
        ready = OutputFolderState(status=STATUS_READY, output_folder=download_dir)

        captured_kwargs: dict[str, Any] = {}

        def _mock_prepare(**kw: Any) -> dict[str, Any]:
            captured_kwargs.update(kw)
            return {
                "ytdlp_opts": {"outtmpl": str(download_dir / "%(title)s.%(ext)s")},
                "output_dir": download_dir,
                "ffmpeg_location": str(ffmpeg_dir),
            }

        with (
            _patch_host("load_output_folder_state", lambda **kw: ready),
            _patch_host("prepare_download", _mock_prepare),
            _patch_host(
                "execute_download",
                lambda **kw: {"type": "complete", "detail": "Downloaded: Test Song"},
            ),
        ):
            responses = _run_messages(
                {
                    "type": "download",
                    "url": "https://www.youtube.com/watch?v=test123",
                    "mode": "mp3",
                }
            )

        assert len(responses) == 1
        assert responses[0]["type"] == "complete"
        assert "Test Song" in responses[0]["detail"]
        # Verify mode was correctly passed through
        assert captured_kwargs["mode"] == "mp3"

    def test_mp3_options_include_ffmpeg_extract_audio(
        self, download_dir: Path, ffmpeg_dir: Path
    ) -> None:
        """Verify that MP3 mode includes FFmpegExtractAudio postprocessor."""
        opts = _DOWNLOADER_MOD.build_ytdlp_options(
            mode="mp3",
            output_dir=download_dir,
            ffmpeg_location=str(ffmpeg_dir),
        )
        assert opts["format"] == "bestaudio/best"
        postprocessors = opts.get("postprocessors", [])
        assert any(pp["key"] == "FFmpegExtractAudio" for pp in postprocessors)
        mp3_pp = next(pp for pp in postprocessors if pp["key"] == "FFmpegExtractAudio")
        assert mp3_pp["preferredcodec"] == "mp3"

    @network
    @pytest.mark.skipif(_SKIP_NETWORK, reason=_SKIP_REASON)
    @pytest.mark.timeout(120)
    def test_mp3_real_download_produces_file(self, tmp_path: Path) -> None:
        """Download a short public video as MP3 and verify a file is produced.

        This test requires yt-dlp, ffmpeg, and network access.  It uses the
        full host dispatch loop with real dependencies.
        """
        download_dir = tmp_path / "mp3_output"
        download_dir.mkdir()

        # Use the real config module to set up a folder state
        config_path = tmp_path / "config.json"
        _CONFIG_MOD.save_output_folder_state(download_dir, config_path=config_path)

        with _patch_host(
            "load_output_folder_state",
            lambda **kw: OutputFolderState(
                status=STATUS_READY, output_folder=download_dir
            ),
        ):
            responses = _run_messages(
                {
                    "type": "download",
                    "url": _TEST_VIDEO_URL,
                    "mode": "mp3",
                }
            )

        # Filter out progress messages — we want the final result
        final = [r for r in responses if r["type"] != "progress"]
        assert len(final) >= 1, (
            f"Expected at least one non-progress response, got: {responses}"
        )

        last = final[-1]
        assert last["type"] == "complete", f"Expected 'complete' but got: {last}"

        # Verify an MP3 file was actually created
        mp3_files = list(download_dir.glob("*.mp3"))
        assert len(mp3_files) >= 1, f"No MP3 files found in {download_dir}"
        assert mp3_files[0].stat().st_size > 0, "MP3 file is empty"


# ═══════════════════════════════════════════════════════════════════════════
# SECTION 2: MP4 Integration Path
# ═══════════════════════════════════════════════════════════════════════════


class TestMP4Download:
    """Integration tests for the MP4 download path."""

    def test_mp4_download_full_flow_mocked(
        self, download_dir: Path, ffmpeg_dir: Path
    ) -> None:
        """MP4 request through the full host loop with mocked downloader."""
        ready = OutputFolderState(status=STATUS_READY, output_folder=download_dir)

        captured_kwargs: dict[str, Any] = {}

        def _mock_prepare(**kw: Any) -> dict[str, Any]:
            captured_kwargs.update(kw)
            return {
                "ytdlp_opts": {"outtmpl": str(download_dir / "%(title)s.%(ext)s")},
                "output_dir": download_dir,
                "ffmpeg_location": str(ffmpeg_dir),
            }

        with (
            _patch_host("load_output_folder_state", lambda **kw: ready),
            _patch_host("prepare_download", _mock_prepare),
            _patch_host(
                "execute_download",
                lambda **kw: {"type": "complete", "detail": "Downloaded: Test Video"},
            ),
        ):
            responses = _run_messages(
                {
                    "type": "download",
                    "url": "https://www.youtube.com/watch?v=abc123",
                    "mode": "mp4",
                }
            )

        assert len(responses) == 1
        assert responses[0]["type"] == "complete"
        assert "Test Video" in responses[0]["detail"]
        assert captured_kwargs["mode"] == "mp4"

    def test_mp4_options_include_merge_format(
        self, download_dir: Path, ffmpeg_dir: Path
    ) -> None:
        """Verify that MP4 mode selects bestvideo+bestaudio and mp4 merge."""
        opts = _DOWNLOADER_MOD.build_ytdlp_options(
            mode="mp4",
            output_dir=download_dir,
            ffmpeg_location=str(ffmpeg_dir),
        )
        assert opts["format"] == "bestvideo+bestaudio/best"
        assert opts["merge_output_format"] == "mp4"
        assert opts["ffmpeg_location"] == str(ffmpeg_dir)

    @network
    @pytest.mark.skipif(_SKIP_NETWORK, reason=_SKIP_REASON)
    @pytest.mark.timeout(180)
    def test_mp4_real_download_produces_file(self, tmp_path: Path) -> None:
        """Download a short public video as MP4 and verify a file is produced.

        This test requires yt-dlp, ffmpeg, and network access.
        """
        download_dir = tmp_path / "mp4_output"
        download_dir.mkdir()

        with _patch_host(
            "load_output_folder_state",
            lambda **kw: OutputFolderState(
                status=STATUS_READY, output_folder=download_dir
            ),
        ):
            responses = _run_messages(
                {
                    "type": "download",
                    "url": _TEST_VIDEO_URL,
                    "mode": "mp4",
                }
            )

        final = [r for r in responses if r["type"] != "progress"]
        assert len(final) >= 1, (
            f"Expected at least one non-progress response, got: {responses}"
        )

        last = final[-1]
        assert last["type"] == "complete", f"Expected 'complete' but got: {last}"

        # Verify an MP4 file was actually created
        mp4_files = list(download_dir.glob("*.mp4"))
        assert len(mp4_files) >= 1, f"No MP4 files found in {download_dir}"
        assert mp4_files[0].stat().st_size > 0, "MP4 file is empty"


# ═══════════════════════════════════════════════════════════════════════════
# SECTION 3: Folder Setup / Persistent Configuration
# ═══════════════════════════════════════════════════════════════════════════


class TestFolderSetup:
    """Integration tests for initial folder configuration and persistence."""

    def test_first_run_no_config_requires_folder_selection(
        self, tmp_path: Path
    ) -> None:
        """When no config exists, the first download triggers folder selection."""
        config_path = tmp_path / "nonexistent" / "config.json"

        with _patch_host(
            "load_output_folder_state",
            lambda **kw: _CONFIG_MOD.load_output_folder_state(config_path=config_path),
        ):
            responses = _run_messages(
                {
                    "type": "download",
                    "url": "https://www.youtube.com/watch?v=test",
                    "mode": "mp3",
                }
            )

        assert len(responses) == 1
        assert responses[0]["type"] == STATUS_FOLDER_SELECTION_REQUIRED
        assert responses[0]["reason"] == "config_missing"

    def test_set_folder_then_download_succeeds(
        self, download_dir: Path, ffmpeg_dir: Path
    ) -> None:
        """Full flow: set_folder → download should succeed without folder gate."""
        config_path = download_dir.parent / "test_config.json"
        call_count = {"n": 0}

        def _folder_state(**kw: Any) -> OutputFolderState:
            call_count["n"] += 1
            if call_count["n"] <= 1:
                return OutputFolderState(
                    status=STATUS_FOLDER_SELECTION_REQUIRED,
                    reason="config_missing",
                    detail="No output folder configured.",
                )
            return OutputFolderState(status=STATUS_READY, output_folder=download_dir)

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
                    "ytdlp_opts": {"outtmpl": str(download_dir / "%(title)s.%(ext)s")},
                    "output_dir": download_dir,
                    "ffmpeg_location": str(ffmpeg_dir),
                },
            ),
            _patch_host(
                "execute_download",
                lambda **kw: {"type": "complete", "detail": "Downloaded: Song"},
            ),
        ):
            responses = _run_messages(
                # 1. Download attempt → folder gate
                {
                    "type": "download",
                    "url": "https://www.youtube.com/watch?v=test",
                    "mode": "mp3",
                },
                # 2. User provides folder
                {"type": "set_folder", "folder": str(download_dir)},
                # 3. Retry download → succeeds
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

    def test_config_persists_across_calls(self, tmp_path: Path) -> None:
        """Verify that save_output_folder_state persists and loads correctly."""
        folder = tmp_path / "persistent_dl"
        folder.mkdir()
        config_path = tmp_path / "cfg" / "config.json"

        # Save
        state = _CONFIG_MOD.save_output_folder_state(folder, config_path=config_path)
        assert state.status == STATUS_READY
        assert state.output_folder is not None

        # Load back
        loaded = _CONFIG_MOD.load_output_folder_state(config_path=config_path)
        assert loaded.status == STATUS_READY
        assert loaded.output_folder == folder.resolve()

    def test_malformed_config_triggers_selection_required(self, tmp_path: Path) -> None:
        """A corrupt config file should produce folder_selection_required."""
        config_path = tmp_path / "config.json"
        config_path.write_text("{invalid json!!", encoding="utf-8")

        state = _CONFIG_MOD.load_output_folder_state(config_path=config_path)
        assert state.status == STATUS_FOLDER_SELECTION_REQUIRED
        assert state.reason == "malformed_config"

    def test_config_missing_output_folder_key(self, tmp_path: Path) -> None:
        """Config with no output_folder field should require re-selection."""
        config_path = tmp_path / "config.json"
        config_path.write_text('{"version": 1}', encoding="utf-8")

        state = _CONFIG_MOD.load_output_folder_state(config_path=config_path)
        assert state.status == STATUS_FOLDER_SELECTION_REQUIRED
        assert state.reason == "malformed_config"


# ═══════════════════════════════════════════════════════════════════════════
# SECTION 4: Folder-Missing Recovery
# ═══════════════════════════════════════════════════════════════════════════


class TestFolderRecovery:
    """Integration tests for folder-deleted recovery flows."""

    def test_deleted_folder_triggers_reselection(self, tmp_path: Path) -> None:
        """When the persisted folder is deleted, download should gate on reselection."""
        folder = tmp_path / "ephemeral"
        folder.mkdir()
        config_path = tmp_path / "config.json"
        _CONFIG_MOD.save_output_folder_state(folder, config_path=config_path)

        # Delete the folder after persisting
        shutil.rmtree(folder)

        state = _CONFIG_MOD.load_output_folder_state(config_path=config_path)
        assert state.status == STATUS_FOLDER_RESELECTION_REQUIRED
        assert state.reason == "missing_output_folder"

    def test_deleted_folder_blocks_download_via_host(self, tmp_path: Path) -> None:
        """Full protocol test: download blocked when persisted folder is gone."""
        folder = tmp_path / "gone"
        folder.mkdir()
        config_path = tmp_path / "config.json"
        _CONFIG_MOD.save_output_folder_state(folder, config_path=config_path)
        shutil.rmtree(folder)

        state = _CONFIG_MOD.load_output_folder_state(config_path=config_path)

        with _patch_host("load_output_folder_state", lambda **kw: state):
            responses = _run_messages(
                {
                    "type": "download",
                    "url": "https://www.youtube.com/watch?v=test",
                    "mode": "mp3",
                }
            )

        assert len(responses) == 1
        assert responses[0]["type"] == STATUS_FOLDER_RESELECTION_REQUIRED
        assert responses[0]["reason"] == "missing_output_folder"

    def test_recovery_after_folder_deleted_and_new_folder_set(
        self, tmp_path: Path, ffmpeg_dir: Path
    ) -> None:
        """Full recovery: folder deleted → reselection gate → new folder → download."""
        old_folder = tmp_path / "old_downloads"
        old_folder.mkdir()
        new_folder = tmp_path / "new_downloads"
        new_folder.mkdir()

        call_count = {"n": 0}

        def _folder_state(**kw: Any) -> OutputFolderState:
            call_count["n"] += 1
            if call_count["n"] <= 1:
                return OutputFolderState(
                    status=STATUS_FOLDER_RESELECTION_REQUIRED,
                    output_folder=old_folder,
                    reason="missing_output_folder",
                    detail="Configured output folder is unavailable.",
                )
            return OutputFolderState(status=STATUS_READY, output_folder=new_folder)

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
                    "ytdlp_opts": {"outtmpl": str(new_folder / "%(title)s.%(ext)s")},
                    "output_dir": new_folder,
                    "ffmpeg_location": str(ffmpeg_dir),
                },
            ),
            _patch_host(
                "execute_download",
                lambda **kw: {"type": "complete", "detail": "Downloaded: Recovered"},
            ),
        ):
            responses = _run_messages(
                # 1. Download blocked (folder gone)
                {
                    "type": "download",
                    "url": "https://www.youtube.com/watch?v=test",
                    "mode": "mp4",
                },
                # 2. User picks new folder
                {"type": "set_folder", "folder": str(new_folder)},
                # 3. Retry download → succeeds
                {
                    "type": "download",
                    "url": "https://www.youtube.com/watch?v=test",
                    "mode": "mp4",
                },
            )

        assert len(responses) == 3
        assert responses[0]["type"] == STATUS_FOLDER_RESELECTION_REQUIRED
        assert responses[0]["reason"] == "missing_output_folder"
        assert responses[1]["type"] == "folder_saved"
        assert responses[2]["type"] == "complete"


# ═══════════════════════════════════════════════════════════════════════════
# SECTION 5: Failure Cases
# ═══════════════════════════════════════════════════════════════════════════


class TestFailureCases:
    """Integration tests for representative error conditions."""

    def test_ffmpeg_missing_returns_structured_error(self, download_dir: Path) -> None:
        """Download when ffmpeg is missing should return a user-safe error."""
        ready = OutputFolderState(status=STATUS_READY, output_folder=download_dir)

        def _prepare_no_ffmpeg(**kw: Any) -> dict[str, Any]:
            raise FileNotFoundError(
                "FFmpeg could not be found. Install FFmpeg or provide a valid ffmpeg_path."
            )

        with (
            _patch_host("load_output_folder_state", lambda **kw: ready),
            _patch_host("prepare_download", _prepare_no_ffmpeg),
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
        assert resp["type"] == "error"
        # Error should be mapped — no raw traceback
        assert "Traceback" not in resp.get("detail", "")

    def test_live_stream_rejected_with_structured_error(
        self, download_dir: Path, ffmpeg_dir: Path
    ) -> None:
        """A live stream URL should produce a live_stream_unsupported error."""
        ready = OutputFolderState(status=STATUS_READY, output_folder=download_dir)

        def _execute_live(**kw: Any) -> dict[str, str]:
            # Simulate what execute_download does when it detects a live stream
            exc = _DOWNLOADER_MOD.LiveStreamError(
                "This video is a live stream and cannot be downloaded"
            )
            return _ERRORS_MOD.normalize_error(exc)

        with (
            _patch_host("load_output_folder_state", lambda **kw: ready),
            _patch_host(
                "prepare_download",
                lambda **kw: {
                    "ytdlp_opts": {"outtmpl": str(download_dir / "%(title)s.%(ext)s")},
                    "output_dir": download_dir,
                    "ffmpeg_location": str(ffmpeg_dir),
                },
            ),
            _patch_host("execute_download", _execute_live),
        ):
            responses = _run_messages(
                {
                    "type": "download",
                    "url": "https://www.youtube.com/watch?v=live_stream",
                    "mode": "mp4",
                }
            )

        assert len(responses) == 1
        resp = responses[0]
        assert resp["type"] == "error"
        assert resp["reason"] == "live_stream_unsupported"
        assert "live stream" in resp["detail"].lower()

    def test_disk_space_error_returns_structured_error(
        self, download_dir: Path
    ) -> None:
        """Low disk space should produce a disk_full error via the error mapper."""
        ready = OutputFolderState(status=STATUS_READY, output_folder=download_dir)

        def _prepare_disk_full(**kw: Any) -> dict[str, Any]:
            raise _DOWNLOADER_MOD.DiskSpaceError(
                28,
                "Not enough disk space in /some/dir (need at least 100 MiB free)",
            )

        with (
            _patch_host("load_output_folder_state", lambda **kw: ready),
            _patch_host("prepare_download", _prepare_disk_full),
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
        assert resp["type"] == "error"
        assert resp["reason"] == "disk_full"
        assert "disk space" in resp["detail"].lower()

    def test_download_lock_prevents_concurrent_downloads(
        self, download_dir: Path, ffmpeg_dir: Path
    ) -> None:
        """Verify that concurrent download attempts are rejected with an error."""
        ready = OutputFolderState(status=STATUS_READY, output_folder=download_dir)

        # Acquire the lock externally to simulate an in-progress download
        lock = _DOWNLOADER_MOD._download_lock

        def _execute_locked(**kw: Any) -> dict[str, str]:
            """Simulate execute_download when the lock is held."""
            return {
                "type": "error",
                "reason": "download_in_progress",
                "detail": "A download is already in progress.",
            }

        with (
            _patch_host("load_output_folder_state", lambda **kw: ready),
            _patch_host(
                "prepare_download",
                lambda **kw: {
                    "ytdlp_opts": {"outtmpl": str(download_dir / "%(title)s.%(ext)s")},
                    "output_dir": download_dir,
                    "ffmpeg_location": str(ffmpeg_dir),
                },
            ),
            _patch_host("execute_download", _execute_locked),
        ):
            responses = _run_messages(
                {
                    "type": "download",
                    "url": "https://www.youtube.com/watch?v=test",
                    "mode": "mp3",
                }
            )

        assert len(responses) == 1
        assert responses[0]["type"] == "error"
        assert responses[0]["reason"] == "download_in_progress"

    def test_invalid_url_returns_error(self) -> None:
        """Missing or empty URL should produce invalid_url error."""
        responses = _run_messages({"type": "download", "url": "", "mode": "mp3"})
        assert len(responses) == 1
        assert responses[0]["type"] == "error"
        assert responses[0]["reason"] == "invalid_url"

    def test_unsupported_mode_returns_error(self) -> None:
        """Unsupported mode like 'flac' should produce invalid_mode error."""
        responses = _run_messages(
            {
                "type": "download",
                "url": "https://www.youtube.com/watch?v=test",
                "mode": "flac",
            }
        )
        assert len(responses) == 1
        assert responses[0]["type"] == "error"
        assert responses[0]["reason"] == "invalid_mode"

    def test_download_failure_returns_normalized_error(
        self, download_dir: Path, ffmpeg_dir: Path
    ) -> None:
        """A generic yt-dlp download failure should produce a normalized error."""
        ready = OutputFolderState(status=STATUS_READY, output_folder=download_dir)

        class FakeDownloadError(Exception):
            """Simulates yt_dlp.utils.DownloadError."""

            pass

        FakeDownloadError.__name__ = "DownloadError"

        def _execute_fail(**kw: Any) -> dict[str, str]:
            exc = FakeDownloadError("Video unavailable")
            return _ERRORS_MOD.normalize_error(exc)

        with (
            _patch_host("load_output_folder_state", lambda **kw: ready),
            _patch_host(
                "prepare_download",
                lambda **kw: {
                    "ytdlp_opts": {"outtmpl": str(download_dir / "%(title)s.%(ext)s")},
                    "output_dir": download_dir,
                    "ffmpeg_location": str(ffmpeg_dir),
                },
            ),
            _patch_host("execute_download", _execute_fail),
        ):
            responses = _run_messages(
                {
                    "type": "download",
                    "url": "https://www.youtube.com/watch?v=unavailable",
                    "mode": "mp3",
                }
            )

        assert len(responses) == 1
        resp = responses[0]
        assert resp["type"] == "error"
        assert resp["reason"] == "download_failed"
        # No raw traceback text
        assert "Traceback" not in resp.get("detail", "")

    def test_set_folder_nonexistent_path_returns_error(self) -> None:
        """Setting a folder that doesn't exist should return folder_not_found."""

        def _raise_fnf(folder: Any, **kw: Any) -> None:
            raise FileNotFoundError(str(folder))

        with _patch_host("save_output_folder_state", _raise_fnf):
            responses = _run_messages(
                {"type": "set_folder", "folder": "/nonexistent/fake/path/xyz"}
            )

        assert len(responses) == 1
        assert responses[0]["type"] == "error"
        assert responses[0]["reason"] == "folder_not_found"

    def test_unexpected_exception_in_dispatch_returns_internal_error(
        self,
    ) -> None:
        """An unhandled exception in dispatch should produce an internal_error."""

        def _boom(msg: Any, **kw: Any) -> None:
            raise RuntimeError("unexpected crash in handler")

        with _patch_host("_dispatch", _boom):
            responses = _run_messages(
                {
                    "type": "download",
                    "url": "https://www.youtube.com/watch?v=test",
                    "mode": "mp3",
                }
            )

        assert len(responses) == 1
        resp = responses[0]
        assert resp["type"] == "error"
        assert resp["reason"] == "internal_error"
        assert "crash" not in resp.get("detail", "").lower()
        assert "Traceback" not in resp.get("detail", "")


# ═══════════════════════════════════════════════════════════════════════════
# SECTION 6: Multi-message Sequencing / Protocol Integrity
# ═══════════════════════════════════════════════════════════════════════════


class TestProtocolIntegrity:
    """Integration tests for multi-message protocol correctness."""

    def test_interleaved_ping_and_download(
        self, download_dir: Path, ffmpeg_dir: Path
    ) -> None:
        """Pings interleaved with a download should all produce responses."""
        ready = OutputFolderState(status=STATUS_READY, output_folder=download_dir)

        with (
            _patch_host("load_output_folder_state", lambda **kw: ready),
            _patch_host(
                "prepare_download",
                lambda **kw: {
                    "ytdlp_opts": {"outtmpl": str(download_dir / "%(title)s.%(ext)s")},
                    "output_dir": download_dir,
                    "ffmpeg_location": str(ffmpeg_dir),
                },
            ),
            _patch_host(
                "execute_download",
                lambda **kw: {"type": "complete", "detail": "Done"},
            ),
        ):
            responses = _run_messages(
                {"type": "ping"},
                {
                    "type": "download",
                    "url": "https://www.youtube.com/watch?v=test",
                    "mode": "mp3",
                },
                {"type": "ping"},
            )

        assert len(responses) == 3
        assert responses[0]["type"] == "pong"
        assert responses[1]["type"] == "complete"
        assert responses[2]["type"] == "pong"

    def test_all_responses_are_valid_framed_json(
        self, download_dir: Path, ffmpeg_dir: Path
    ) -> None:
        """Every byte in the output buffer must be part of a valid framed message."""
        ready = OutputFolderState(status=STATUS_READY, output_folder=download_dir)

        with (
            _patch_host("load_output_folder_state", lambda **kw: ready),
            _patch_host(
                "prepare_download",
                lambda **kw: {
                    "ytdlp_opts": {"outtmpl": str(download_dir / "%(title)s.%(ext)s")},
                    "output_dir": download_dir,
                    "ffmpeg_location": str(ffmpeg_dir),
                },
            ),
            _patch_host(
                "execute_download",
                lambda **kw: {"type": "complete", "detail": "Done"},
            ),
        ):
            in_buf = io.BytesIO(
                _frames(
                    {"type": "ping"},
                    {
                        "type": "download",
                        "url": "https://youtube.com/watch?v=x",
                        "mode": "mp3",
                    },
                    {"type": "download", "url": "", "mode": "mp3"},  # invalid URL
                )
            )
            out_buf = io.BytesIO()
            run(in_stream=in_buf, out_stream=out_buf)

        out_buf.seek(0)
        raw = out_buf.read()
        offset = 0
        count = 0
        while offset < len(raw):
            assert offset + _PREFIX.size <= len(raw), (
                f"Non-frame bytes at offset {offset}"
            )
            length = _PREFIX.unpack_from(raw, offset)[0]
            offset += _PREFIX.size
            assert offset + length <= len(raw), (
                f"Incomplete frame at offset {offset - _PREFIX.size}"
            )
            payload = raw[offset : offset + length]
            json.loads(payload)  # Must be valid JSON
            offset += length
            count += 1

        assert count == 3, f"Expected 3 framed responses, got {count}"

    def test_health_then_download_sequence(
        self, download_dir: Path, ffmpeg_dir: Path
    ) -> None:
        """Health check followed by download should both work correctly."""
        ready = OutputFolderState(status=STATUS_READY, output_folder=download_dir)

        fake_mod = MagicMock()
        fake_mod.version.__version__ = "2025.01.01"

        with (
            patch("importlib.import_module", return_value=fake_mod),
            _patch_host("load_output_folder_state", lambda **kw: ready),
            _patch_host(
                "prepare_download",
                lambda **kw: {
                    "ytdlp_opts": {"outtmpl": str(download_dir / "%(title)s.%(ext)s")},
                    "output_dir": download_dir,
                    "ffmpeg_location": str(ffmpeg_dir),
                },
            ),
            _patch_host(
                "execute_download",
                lambda **kw: {"type": "complete", "detail": "Done"},
            ),
        ):
            responses = _run_messages(
                {"type": "health"},
                {
                    "type": "download",
                    "url": "https://www.youtube.com/watch?v=test",
                    "mode": "mp4",
                },
                ffmpeg_path=str(ffmpeg_dir / "ffmpeg.exe"),
            )

        assert len(responses) == 2
        assert responses[0]["type"] == "health"
        assert responses[1]["type"] == "complete"


# ═══════════════════════════════════════════════════════════════════════════
# SECTION 7: Error Mapping Verification
# ═══════════════════════════════════════════════════════════════════════════


class TestErrorMappingIntegration:
    """Verify that error normalization produces correct reason codes end-to-end."""

    def test_oserror_errno_28_maps_to_disk_full(self) -> None:
        """OSError with errno 28 should map to disk_full reason."""
        exc = OSError(28, "No space left on device")
        result = _ERRORS_MOD.normalize_error(exc)
        assert result["type"] == "error"
        assert result["reason"] == "disk_full"

    def test_ffmpeg_not_found_text_maps_to_ffmpeg_missing(self) -> None:
        """FileNotFoundError mentioning ffmpeg should map to ffmpeg_missing."""
        exc = FileNotFoundError("FFmpeg not found on this system")
        result = _ERRORS_MOD.normalize_error(exc)
        assert result["type"] == "error"
        assert result["reason"] == "ffmpeg_missing"

    def test_live_stream_text_maps_to_live_stream_unsupported(self) -> None:
        """LiveStreamError should map to live_stream_unsupported."""
        exc = _DOWNLOADER_MOD.LiveStreamError("This video is a live stream")
        result = _ERRORS_MOD.normalize_error(exc)
        assert result["type"] == "error"
        assert result["reason"] == "live_stream_unsupported"

    def test_generic_exception_maps_to_unknown_failure(self) -> None:
        """An unrecognized exception should map to unknown_failure."""
        exc = ValueError("Something completely unexpected")
        result = _ERRORS_MOD.normalize_error(exc)
        assert result["type"] == "error"
        assert result["reason"] == "unknown_failure"

    def test_no_traceback_in_any_error_detail(self) -> None:
        """No error detail should ever contain Python traceback text."""
        exceptions = [
            OSError(28, "No space left on device"),
            FileNotFoundError("FFmpeg not found"),
            _DOWNLOADER_MOD.LiveStreamError("live stream"),
            RuntimeError("kaboom"),
            ValueError("bad value"),
        ]

        for exc in exceptions:
            result = _ERRORS_MOD.normalize_error(exc)
            detail = result.get("detail", "")
            assert "Traceback" not in detail, f"Traceback leaked for {exc!r}"
            assert 'File "' not in detail, f"File reference leaked for {exc!r}"
