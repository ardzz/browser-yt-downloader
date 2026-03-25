"""yt-dlp download service with FFmpeg integration.

Encapsulates info extraction, option construction for MP3/MP4 modes, and
download execution using the ``yt_dlp.YoutubeDL`` Python API.  All
external-facing errors are routed through ``host.errors.normalize_error``
and progress through ``host.progress.normalize_progress_payload``.
"""

from __future__ import annotations

import logging
import shutil
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from host.config import OutputFolderState, STATUS_READY
from host.errors import normalize_error
from host.filename import sanitize_filename
from host.progress import normalize_progress_payload

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Public constants
# ---------------------------------------------------------------------------

MODE_MP3 = "mp3"
MODE_MP4 = "mp4"
SUPPORTED_MODES = frozenset({MODE_MP3, MODE_MP4})

# Minimum free disk space (in bytes) required before starting a download.
MIN_FREE_BYTES = 100 * 1024 * 1024  # 100 MiB

# ---------------------------------------------------------------------------
# Disk-space precheck
# ---------------------------------------------------------------------------


def check_disk_space(target_dir: Path | str, min_bytes: int = MIN_FREE_BYTES) -> bool:
    """Return *True* when *target_dir* has at least *min_bytes* free.

    Uses :func:`shutil.disk_usage` which works on both Windows and POSIX.
    Returns *False* on any OS-level error (missing mount, permission issue).
    """

    try:
        usage = shutil.disk_usage(str(target_dir))
    except OSError:
        return False
    return usage.free >= min_bytes


class DiskSpaceError(OSError):
    """Raised when the output directory is below the minimum free threshold."""


class LiveStreamError(ValueError):
    """Raised when yt-dlp reports the URL is a live stream."""


class DownloadLockError(RuntimeError):
    """Raised when a download is already in progress."""


# ---------------------------------------------------------------------------
# Internal lock – one download at a time in v1
# ---------------------------------------------------------------------------

_download_lock = threading.Lock()


# ---------------------------------------------------------------------------
# FFmpeg resolution
# ---------------------------------------------------------------------------


def resolve_ffmpeg_location(ffmpeg_path: Path | str | None = None) -> str | None:
    """Return the validated FFmpeg directory or *None*.

    When *ffmpeg_path* is given it is checked directly; otherwise the
    function probes ``shutil.which("ffmpeg")`` for PATH-visible installs.
    """

    if ffmpeg_path is not None:
        p = Path(ffmpeg_path)
        # Accept either the binary itself or a directory containing it.
        if p.is_file():
            return str(p.parent)
        if p.is_dir():
            # Check that ffmpeg actually lives inside the directory.
            if (p / "ffmpeg").is_file() or (p / "ffmpeg.exe").is_file():
                return str(p)
        return None

    which = shutil.which("ffmpeg")
    if which is not None:
        return str(Path(which).parent)
    return None


# ---------------------------------------------------------------------------
# yt-dlp extractor args for modern YouTube behaviour
# ---------------------------------------------------------------------------

# Current YouTube protection changes require a multi-client player
# workaround so that yt-dlp can reliably obtain stream URLs.
#
# ``player_client=default`` tells yt-dlp to use its built-in default
# client rotation (currently ``android_vr, web_safari`` for
# unauthenticated sessions with a JS runtime).  This is preferred over
# hardcoding specific clients because yt-dlp already implements the
# correct fallback strategy: when a client's PO-token (Proof-of-Origin
# Token) requirement cannot be satisfied, the next client in the list is
# tried automatically.
#
# We also exclude ``android_sdkless`` (``-android_sdkless``) because
# YouTube is actively breaking that client, causing it to return only
# low-quality format 18 (360p).  The ``-`` prefix tells yt-dlp to
# remove it from any default set that might include it.
_YOUTUBE_EXTRACTOR_ARGS: dict[str, list[str]] = {
    "youtube": ["player_client=default,-android_sdkless"],
}


# ---------------------------------------------------------------------------
# Option construction
# ---------------------------------------------------------------------------


def build_ytdlp_options(  # noqa: PLR0913 – complex, but every kwarg is needed
    *,
    mode: str,
    output_dir: Path,
    ffmpeg_location: str | None = None,
    progress_hook: Callable[[dict[str, Any]], None] | None = None,
    extra_extractor_args: dict[str, list[str]] | None = None,
) -> dict[str, Any]:
    """Return the yt-dlp option dict for *mode* (``mp3`` or ``mp4``).

    Raises :class:`ValueError` for unsupported modes and when the
    required *ffmpeg_location* is missing.
    """

    if mode not in SUPPORTED_MODES:
        raise ValueError(f"Unsupported download mode: {mode!r}")

    if ffmpeg_location is None:
        raise ValueError(
            "FFmpeg location must be provided. "
            "Set ffmpeg_path or ensure ffmpeg is on PATH."
        )

    # Merge default YouTube extractor args with any caller overrides.
    extractor_args = dict(_YOUTUBE_EXTRACTOR_ARGS)
    if extra_extractor_args:
        extractor_args.update(extra_extractor_args)

    # The output template uses sanitize_filename at download time via the
    # yt-dlp ``outtmpl`` field.  yt-dlp replaces %(title)s at runtime.
    outtmpl = str(output_dir / "%(title)s.%(ext)s")

    opts: dict[str, Any] = {
        "outtmpl": outtmpl,
        "ffmpeg_location": ffmpeg_location,
        "extractor_args": extractor_args,
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        # Reject playlists – v1 supports single videos only.
        "noplaylist": True,
    }

    if progress_hook is not None:
        opts["progress_hooks"] = [progress_hook]

    if mode == MODE_MP3:
        opts["format"] = "bestaudio/best"
        opts["postprocessors"] = [
            {
                "key": "FFmpegExtractAudio",
                "preferredcodec": "mp3",
                "preferredquality": "192",
            },
        ]
    elif mode == MODE_MP4:
        opts["format"] = "bestvideo+bestaudio/best"
        opts["merge_output_format"] = "mp4"

    return opts


# ---------------------------------------------------------------------------
# Info extraction helpers
# ---------------------------------------------------------------------------


def _is_live_stream(info: dict[str, Any]) -> bool:
    """Detect whether extracted info describes a live stream."""

    return bool(info.get("is_live"))


# ---------------------------------------------------------------------------
# High-level download surface
# ---------------------------------------------------------------------------


def prepare_download(
    *,
    url: str,
    mode: str,
    folder_state: OutputFolderState,
    ffmpeg_path: Path | str | None = None,
    progress_callback: Callable[[dict[str, object | None]], None] | None = None,
) -> dict[str, Any]:
    """Validate preconditions and return download-ready context.

    Returns a dict with ``ytdlp_opts``, ``output_dir``, and
    ``ffmpeg_location`` that :func:`execute_download` can consume.

    Raises structured errors on validation failure so the caller can
    route them through :func:`host.errors.normalize_error`.
    """

    # 1. Require a validated output folder -----------------------------------
    if folder_state.status != STATUS_READY or folder_state.output_folder is None:
        raise FileNotFoundError(
            "A validated output folder is required before downloading. "
            f"Current status: {folder_state.status}"
        )

    output_dir = folder_state.output_folder

    # 2. Disk-space guard ---------------------------------------------------
    if not check_disk_space(output_dir):
        raise DiskSpaceError(
            28,
            f"Not enough disk space in {output_dir} "
            f"(need at least {MIN_FREE_BYTES // (1024 * 1024)} MiB free)",
        )

    # 3. FFmpeg resolution ---------------------------------------------------
    ffmpeg_location = resolve_ffmpeg_location(ffmpeg_path)
    if ffmpeg_location is None:
        raise FileNotFoundError(
            "FFmpeg could not be found. Install FFmpeg or provide a valid ffmpeg_path."
        )

    # 4. Build normalised progress hook --------------------------------------
    def _progress_hook(raw: dict[str, Any]) -> None:
        normalized = normalize_progress_payload(raw)
        if progress_callback is not None:
            progress_callback(normalized)

    # 5. Construct option dict -----------------------------------------------
    opts = build_ytdlp_options(
        mode=mode,
        output_dir=output_dir,
        ffmpeg_location=ffmpeg_location,
        progress_hook=_progress_hook,
    )

    return {
        "ytdlp_opts": opts,
        "output_dir": output_dir,
        "ffmpeg_location": ffmpeg_location,
    }


def execute_download(
    *,
    url: str,
    ytdlp_opts: dict[str, Any],
) -> dict[str, str]:
    """Run a yt-dlp download to completion.

    Returns a ``{type: "complete", …}`` dict on success, or a normalized
    error dict on failure.  Uses the module-level lock to prevent
    concurrent downloads (v1 limitation).
    """

    acquired = _download_lock.acquire(blocking=False)  # noqa: FBT003
    if not acquired:
        return {
            "type": "error",
            "reason": "download_in_progress",
            "detail": "A download is already in progress.",
        }

    try:
        yt_dlp = _import_ytdlp()
        original_outtmpl = ytdlp_opts.get("outtmpl")

        with yt_dlp.YoutubeDL(ytdlp_opts) as ydl:
            info = ydl.extract_info(url, download=False)
            if info and _is_live_stream(dict(info)):
                raise LiveStreamError(
                    "This video is a live stream and cannot be downloaded"
                )

            # Sanitize the title for the output filename
            title = (info or {}).get("title", "download")
            safe_title = sanitize_filename(str(title))
            ytdlp_opts["outtmpl"] = str(
                Path(str(original_outtmpl)).parent / f"{safe_title}.%(ext)s"
            )

            # Re-create the downloader with the sanitized template
            with yt_dlp.YoutubeDL(ytdlp_opts) as ydl_final:
                ydl_final.download([url])

        return {"type": "complete", "detail": f"Downloaded: {safe_title}"}

    except Exception as exc:  # noqa: BLE001 – catch-all is intentional
        return normalize_error(exc)
    finally:
        _download_lock.release()


def _import_ytdlp() -> Any:
    """Import yt_dlp lazily — isolated for testability.

    Uses :func:`importlib.import_module` to avoid a static import that
    basedpyright would flag as ``reportMissingModuleSource`` (the
    package is a runtime dependency, not a project source).
    """
    import importlib  # noqa: PLC0415

    return importlib.import_module("yt_dlp")
