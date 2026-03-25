"""Stable error mapping for the native host protocol."""

from __future__ import annotations

from collections.abc import Mapping


_REASON_DISK_FULL = "disk_full"
_REASON_LIVE_STREAM = "live_stream_unsupported"
_REASON_FFMPEG_MISSING = "ffmpeg_missing"
_REASON_DOWNLOAD_FAILED = "download_failed"
_REASON_UNKNOWN = "unknown_failure"


def normalize_error(error: object) -> dict[str, str]:
    """Return a traceback-free error payload for extension notifications."""

    reason = _reason_for_error(error)
    detail = _detail_for_reason(reason, error)
    return {"type": "error", "reason": reason, "detail": detail}


def _reason_for_error(error: object) -> str:
    if isinstance(error, BaseException):
        lowered = _error_text(error).lower()

        if _looks_like_disk_full(error, lowered):
            return _REASON_DISK_FULL
        if _looks_like_live_stream(lowered):
            return _REASON_LIVE_STREAM
        if _looks_like_ffmpeg_missing(lowered):
            return _REASON_FFMPEG_MISSING
        if _looks_like_download_failure(error, lowered):
            return _REASON_DOWNLOAD_FAILED

    if isinstance(error, Mapping):
        data = dict(error)
        raw_reason = data.get("reason")
        if isinstance(raw_reason, str) and raw_reason:
            return raw_reason

    return _REASON_UNKNOWN


def _detail_for_reason(reason: str, error: object) -> str:
    if reason == _REASON_DISK_FULL:
        return "Not enough disk space is available to save the download."
    if reason == _REASON_LIVE_STREAM:
        return "This video is a live stream and cannot be downloaded."
    if reason == _REASON_FFMPEG_MISSING:
        return "FFmpeg is required for this download mode."
    if reason == _REASON_DOWNLOAD_FAILED:
        return "The download failed."
    if isinstance(error, Mapping):
        detail = dict(error).get("detail")
        if isinstance(detail, str) and detail.strip():
            return detail.strip()
    return "An unexpected error occurred while downloading."


def _looks_like_disk_full(error: BaseException, lowered: str) -> bool:
    errno = getattr(error, "errno", None)
    if errno == 28:
        return True

    return any(
        token in lowered
        for token in (
            "no space left on device",
            "not enough space",
            "disk full",
            "enospc",
        )
    )


def _looks_like_live_stream(lowered: str) -> bool:
    return any(
        token in lowered
        for token in (
            "live stream",
            "livestream",
            "live streams are not supported",
        )
    )


def _looks_like_ffmpeg_missing(lowered: str) -> bool:
    return "ffmpeg" in lowered and any(
        token in lowered for token in ("missing", "not found", "could not find")
    )


def _looks_like_download_failure(error: BaseException, lowered: str) -> bool:
    name = error.__class__.__name__.lower()
    if name in {"downloaderror", "extractorerror", "postprocessingerror"}:
        return True

    return any(
        token in lowered
        for token in (
            "download failed",
            "downloaderror",
            "extractorerror",
            "postprocessingerror",
            "post processor error",
            "post-processing error",
        )
    )


def _error_text(error: BaseException) -> str:
    parts = [line.strip() for line in str(error).splitlines() if line.strip()]
    if parts:
        candidate = parts[-1]
        if ": " in candidate:
            prefix, suffix = candidate.split(": ", 1)
            if prefix.endswith(("Error", "Exception")):
                return suffix.strip()
        return candidate

    return error.__class__.__name__
