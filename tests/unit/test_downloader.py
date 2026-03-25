"""Tests for host.downloader — option construction, guards, and preconditions."""

from __future__ import annotations

from importlib import util
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

_MODULE_PATH = Path(__file__).resolve().parents[2] / "host" / "downloader.py"
_SPEC = util.spec_from_file_location("host.downloader", _MODULE_PATH)
assert _SPEC is not None and _SPEC.loader is not None
_MODULE = util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_MODULE)

build_ytdlp_options = _MODULE.build_ytdlp_options
prepare_download = _MODULE.prepare_download
execute_download = _MODULE.execute_download
resolve_ffmpeg_location = _MODULE.resolve_ffmpeg_location
check_disk_space = _MODULE.check_disk_space
MODE_MP3 = _MODULE.MODE_MP3
MODE_MP4 = _MODULE.MODE_MP4
SUPPORTED_MODES = _MODULE.SUPPORTED_MODES
MIN_FREE_BYTES = _MODULE.MIN_FREE_BYTES
DiskSpaceError = _MODULE.DiskSpaceError
LiveStreamError = _MODULE.LiveStreamError
DownloadLockError = _MODULE.DownloadLockError
_download_lock = _MODULE._download_lock
_YOUTUBE_EXTRACTOR_ARGS = _MODULE._YOUTUBE_EXTRACTOR_ARGS

# Also import config helpers via importlib for constructing test states
_CONFIG_PATH = Path(__file__).resolve().parents[2] / "host" / "config.py"
_CONFIG_SPEC = util.spec_from_file_location("host.config", _CONFIG_PATH)
assert _CONFIG_SPEC is not None and _CONFIG_SPEC.loader is not None
_CONFIG_MOD = util.module_from_spec(_CONFIG_SPEC)
_CONFIG_SPEC.loader.exec_module(_CONFIG_MOD)
OutputFolderState = _CONFIG_MOD.OutputFolderState
STATUS_READY = _CONFIG_MOD.STATUS_READY
STATUS_FOLDER_SELECTION_REQUIRED = _CONFIG_MOD.STATUS_FOLDER_SELECTION_REQUIRED


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _ready_state(tmp_path: Path) -> Any:
    return OutputFolderState(status=STATUS_READY, output_folder=tmp_path)


def _not_ready_state() -> Any:
    return OutputFolderState(
        status=STATUS_FOLDER_SELECTION_REQUIRED,
        reason="config_missing",
        detail="No output folder has been configured yet.",
    )


def _patch_module(attr: str, value: Any):  # noqa: ANN401
    """Patch an attribute on the importlib-loaded module object."""
    return patch.object(_MODULE, attr, value)


# ---------------------------------------------------------------------------
# Mode constants
# ---------------------------------------------------------------------------


def test_supported_modes_are_mp3_and_mp4() -> None:
    assert SUPPORTED_MODES == frozenset({"mp3", "mp4"})


# ---------------------------------------------------------------------------
# build_ytdlp_options — MP3
# ---------------------------------------------------------------------------


def test_mp3_opts_include_ffmpeg_extract_audio() -> None:
    opts = build_ytdlp_options(
        mode=MODE_MP3,
        output_dir=Path("/tmp/out"),
        ffmpeg_location="/usr/bin",
    )

    assert "postprocessors" in opts
    pp_keys = [pp["key"] for pp in opts["postprocessors"]]
    assert "FFmpegExtractAudio" in pp_keys


def test_mp3_opts_use_bestaudio_format() -> None:
    opts = build_ytdlp_options(
        mode=MODE_MP3,
        output_dir=Path("/tmp/out"),
        ffmpeg_location="/usr/bin",
    )

    assert opts["format"] == "bestaudio/best"


def test_mp3_opts_prefer_mp3_codec_at_192() -> None:
    opts = build_ytdlp_options(
        mode=MODE_MP3,
        output_dir=Path("/tmp/out"),
        ffmpeg_location="/usr/bin",
    )

    pp = opts["postprocessors"][0]
    assert pp["preferredcodec"] == "mp3"
    assert pp["preferredquality"] == "192"


# ---------------------------------------------------------------------------
# build_ytdlp_options — MP4
# ---------------------------------------------------------------------------


def test_mp4_opts_use_bestvideo_plus_bestaudio() -> None:
    opts = build_ytdlp_options(
        mode=MODE_MP4,
        output_dir=Path("/tmp/out"),
        ffmpeg_location="/usr/bin",
    )

    assert opts["format"] == "bestvideo+bestaudio/best"


def test_mp4_opts_specify_merge_output_format() -> None:
    opts = build_ytdlp_options(
        mode=MODE_MP4,
        output_dir=Path("/tmp/out"),
        ffmpeg_location="/usr/bin",
    )

    assert opts["merge_output_format"] == "mp4"


def test_mp4_opts_include_ffmpeg_location() -> None:
    opts = build_ytdlp_options(
        mode=MODE_MP4,
        output_dir=Path("/tmp/out"),
        ffmpeg_location="/custom/ffmpeg/dir",
    )

    assert opts["ffmpeg_location"] == "/custom/ffmpeg/dir"


# ---------------------------------------------------------------------------
# build_ytdlp_options — common options
# ---------------------------------------------------------------------------


def test_opts_include_youtube_extractor_args() -> None:
    opts = build_ytdlp_options(
        mode=MODE_MP3,
        output_dir=Path("/tmp/out"),
        ffmpeg_location="/usr/bin",
    )

    assert "extractor_args" in opts
    assert "youtube" in opts["extractor_args"]
    assert "player_client=default,-android_sdkless" in opts["extractor_args"]["youtube"]


def test_opts_set_noplaylist() -> None:
    opts = build_ytdlp_options(
        mode=MODE_MP4,
        output_dir=Path("/tmp/out"),
        ffmpeg_location="/usr/bin",
    )

    assert opts["noplaylist"] is True


def test_opts_include_output_template_with_dir() -> None:
    out = Path("/my/downloads")
    opts = build_ytdlp_options(
        mode=MODE_MP3,
        output_dir=out,
        ffmpeg_location="/usr/bin",
    )

    assert str(out) in opts["outtmpl"]
    assert "%(title)s" in opts["outtmpl"]
    assert "%(ext)s" in opts["outtmpl"]


def test_opts_pass_progress_hook() -> None:
    hook = MagicMock()
    opts = build_ytdlp_options(
        mode=MODE_MP3,
        output_dir=Path("/tmp/out"),
        ffmpeg_location="/usr/bin",
        progress_hook=hook,
    )

    assert "progress_hooks" in opts
    assert hook in opts["progress_hooks"]


def test_opts_accept_extra_extractor_args() -> None:
    extra = {"youtube": ["player_client=mweb"]}
    opts = build_ytdlp_options(
        mode=MODE_MP3,
        output_dir=Path("/tmp/out"),
        ffmpeg_location="/usr/bin",
        extra_extractor_args=extra,
    )

    # Extra args override defaults for the same key
    assert opts["extractor_args"]["youtube"] == ["player_client=mweb"]


# ---------------------------------------------------------------------------
# build_ytdlp_options — validation
# ---------------------------------------------------------------------------


def test_unsupported_mode_raises_value_error() -> None:
    try:
        build_ytdlp_options(
            mode="flac",
            output_dir=Path("/tmp/out"),
            ffmpeg_location="/usr/bin",
        )
        assert False, "Expected ValueError"
    except ValueError as exc:
        assert "flac" in str(exc)


def test_missing_ffmpeg_location_raises_value_error() -> None:
    try:
        build_ytdlp_options(
            mode=MODE_MP3,
            output_dir=Path("/tmp/out"),
            ffmpeg_location=None,
        )
        assert False, "Expected ValueError"
    except ValueError as exc:
        assert "FFmpeg" in str(exc)


# ---------------------------------------------------------------------------
# resolve_ffmpeg_location
# ---------------------------------------------------------------------------


def test_resolve_ffmpeg_from_path_binary(tmp_path: Path) -> None:
    ffmpeg_bin = tmp_path / "ffmpeg.exe"
    ffmpeg_bin.write_text("fake")

    result = resolve_ffmpeg_location(ffmpeg_bin)
    assert result == str(tmp_path)


def test_resolve_ffmpeg_from_directory(tmp_path: Path) -> None:
    (tmp_path / "ffmpeg.exe").write_text("fake")

    result = resolve_ffmpeg_location(tmp_path)
    assert result == str(tmp_path)


def test_resolve_ffmpeg_returns_none_for_empty_dir(tmp_path: Path) -> None:
    result = resolve_ffmpeg_location(tmp_path)
    assert result is None


def test_resolve_ffmpeg_via_which(tmp_path: Path) -> None:
    # Use a real path to avoid platform separator mismatches
    fake_bin = tmp_path / "ffmpeg.exe"
    fake_bin.write_text("fake")

    with patch("shutil.which", return_value=str(fake_bin)):
        result = resolve_ffmpeg_location()
        assert result == str(tmp_path)


def test_resolve_ffmpeg_returns_none_when_not_on_path() -> None:
    with patch("shutil.which", return_value=None):
        result = resolve_ffmpeg_location()
        assert result is None


# ---------------------------------------------------------------------------
# YouTube extractor args workaround
# ---------------------------------------------------------------------------


def test_youtube_extractor_args_use_web_client() -> None:
    assert "youtube" in _YOUTUBE_EXTRACTOR_ARGS
    assert (
        "player_client=default,-android_sdkless" in _YOUTUBE_EXTRACTOR_ARGS["youtube"]
    )


# ---------------------------------------------------------------------------
# prepare_download — folder validation
# ---------------------------------------------------------------------------


def test_prepare_raises_when_folder_not_ready() -> None:
    state = _not_ready_state()

    try:
        prepare_download(
            url="https://www.youtube.com/watch?v=test",
            mode=MODE_MP3,
            folder_state=state,
        )
        assert False, "Expected FileNotFoundError"
    except FileNotFoundError as exc:
        assert "validated output folder" in str(exc).lower()


def test_prepare_raises_when_folder_state_has_none_output(tmp_path: Path) -> None:
    # STATUS_READY but output_folder is None — should still fail
    state = OutputFolderState(status=STATUS_READY, output_folder=None)

    try:
        prepare_download(
            url="https://www.youtube.com/watch?v=test",
            mode=MODE_MP3,
            folder_state=state,
        )
        assert False, "Expected FileNotFoundError"
    except FileNotFoundError:
        pass


# ---------------------------------------------------------------------------
# prepare_download — disk space guard
# ---------------------------------------------------------------------------


def test_prepare_raises_disk_space_error_when_low(tmp_path: Path) -> None:
    state = _ready_state(tmp_path)

    with _patch_module("check_disk_space", lambda *_a, **_kw: False):
        try:
            prepare_download(
                url="https://www.youtube.com/watch?v=test",
                mode=MODE_MP3,
                folder_state=state,
            )
            assert False, "Expected DiskSpaceError"
        except DiskSpaceError:
            pass


# ---------------------------------------------------------------------------
# prepare_download — ffmpeg validation
# ---------------------------------------------------------------------------


def test_prepare_raises_when_ffmpeg_not_found(tmp_path: Path) -> None:
    state = _ready_state(tmp_path)

    with (
        _patch_module("check_disk_space", lambda *_a, **_kw: True),
        _patch_module("resolve_ffmpeg_location", lambda *_a, **_kw: None),
    ):
        try:
            prepare_download(
                url="https://www.youtube.com/watch?v=test",
                mode=MODE_MP3,
                folder_state=state,
            )
            assert False, "Expected FileNotFoundError"
        except FileNotFoundError as exc:
            assert "ffmpeg" in str(exc).lower()


# ---------------------------------------------------------------------------
# prepare_download — success path
# ---------------------------------------------------------------------------


def test_prepare_returns_opts_on_success(tmp_path: Path) -> None:
    state = _ready_state(tmp_path)
    fake_ffmpeg = str(tmp_path / "ffmpeg_dir")

    with (
        _patch_module("check_disk_space", lambda *_a, **_kw: True),
        _patch_module("resolve_ffmpeg_location", lambda *_a, **_kw: fake_ffmpeg),
    ):
        result = prepare_download(
            url="https://www.youtube.com/watch?v=test",
            mode=MODE_MP4,
            folder_state=state,
        )

    assert "ytdlp_opts" in result
    assert result["output_dir"] == tmp_path
    assert result["ffmpeg_location"] == fake_ffmpeg
    assert result["ytdlp_opts"]["format"] == "bestvideo+bestaudio/best"


# ---------------------------------------------------------------------------
# execute_download — lock
# ---------------------------------------------------------------------------


def test_execute_returns_error_when_locked() -> None:
    # Acquire the lock externally to simulate an in-progress download
    _download_lock.acquire()  # noqa: FBT003
    try:
        result = execute_download(
            url="https://www.youtube.com/watch?v=test",
            ytdlp_opts={},
        )
        assert result["type"] == "error"
        assert result["reason"] == "download_in_progress"
    finally:
        _download_lock.release()


# ---------------------------------------------------------------------------
# execute_download — live stream rejection
# ---------------------------------------------------------------------------


def test_execute_rejects_live_stream() -> None:
    mock_ydl = MagicMock()
    mock_ydl.__enter__ = MagicMock(return_value=mock_ydl)
    mock_ydl.__exit__ = MagicMock(return_value=False)
    mock_ydl.extract_info.return_value = {"is_live": True, "title": "Live Now"}

    mock_ytdlp = MagicMock()
    mock_ytdlp.YoutubeDL.return_value = mock_ydl

    with _patch_module("_import_ytdlp", lambda: mock_ytdlp):
        result = execute_download(
            url="https://www.youtube.com/watch?v=live",
            ytdlp_opts={"outtmpl": str(Path("/tmp/out") / "%(title)s.%(ext)s")},
        )

    assert result["type"] == "error"
    assert result["reason"] == "live_stream_unsupported"


# ---------------------------------------------------------------------------
# execute_download — successful download
# ---------------------------------------------------------------------------


def test_execute_returns_complete_on_success() -> None:
    mock_ydl = MagicMock()
    mock_ydl.__enter__ = MagicMock(return_value=mock_ydl)
    mock_ydl.__exit__ = MagicMock(return_value=False)
    mock_ydl.extract_info.return_value = {
        "is_live": False,
        "title": "Test Video",
    }
    mock_ydl.download.return_value = 0

    mock_ytdlp = MagicMock()
    mock_ytdlp.YoutubeDL.return_value = mock_ydl

    with _patch_module("_import_ytdlp", lambda: mock_ytdlp):
        result = execute_download(
            url="https://www.youtube.com/watch?v=test",
            ytdlp_opts={"outtmpl": str(Path("/tmp/out") / "%(title)s.%(ext)s")},
        )

    assert result["type"] == "complete"
    assert "Test Video" in result["detail"]


def test_execute_uses_original_outtmpl_when_yt_dlp_mutates_opts() -> None:
    mock_ydl = MagicMock()
    mock_ydl.__enter__ = MagicMock(return_value=mock_ydl)
    mock_ydl.__exit__ = MagicMock(return_value=False)
    mock_ydl.extract_info.return_value = {
        "is_live": False,
        "title": "Mutated Title",
    }
    mock_ydl.download.return_value = 0
    constructor_calls = 0

    def _fake_youtube_dl(opts: dict[str, Any]) -> MagicMock:
        nonlocal constructor_calls
        constructor_calls += 1
        # Simulate yt-dlp mutating outtmpl during construction.
        if constructor_calls == 1:
            opts["outtmpl"] = {"default": opts["outtmpl"]}
        return mock_ydl

    mock_ytdlp = MagicMock()
    mock_ytdlp.YoutubeDL.side_effect = _fake_youtube_dl

    ytdlp_opts = {"outtmpl": str(Path("/tmp/out") / "%(title)s.%(ext)s")}

    with _patch_module("_import_ytdlp", lambda: mock_ytdlp):
        result = execute_download(
            url="https://www.youtube.com/watch?v=test",
            ytdlp_opts=ytdlp_opts,
        )

    assert result["type"] == "complete"
    assert "Mutated Title" in result["detail"]
    assert constructor_calls == 2
    assert mock_ytdlp.YoutubeDL.call_args_list[1].args[0]["outtmpl"] == str(
        Path("/tmp/out") / "Mutated Title.%(ext)s"
    )


# ---------------------------------------------------------------------------
# execute_download — generic failure
# ---------------------------------------------------------------------------


def test_execute_returns_normalized_error_on_failure() -> None:
    mock_ydl = MagicMock()
    mock_ydl.__enter__ = MagicMock(return_value=mock_ydl)
    mock_ydl.__exit__ = MagicMock(return_value=False)
    mock_ydl.extract_info.side_effect = RuntimeError("network timeout")

    mock_ytdlp = MagicMock()
    mock_ytdlp.YoutubeDL.return_value = mock_ydl

    with _patch_module("_import_ytdlp", lambda: mock_ytdlp):
        result = execute_download(
            url="https://www.youtube.com/watch?v=test",
            ytdlp_opts={"outtmpl": str(Path("/tmp/out") / "%(title)s.%(ext)s")},
        )

    assert result["type"] == "error"
    # Should not leak raw exception text
    assert "network timeout" not in result.get("detail", "")
