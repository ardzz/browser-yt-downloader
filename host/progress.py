"""Progress hook normalization for yt-dlp payloads."""

from __future__ import annotations

from collections.abc import Mapping


def normalize_progress_payload(payload: object) -> dict[str, object | None]:
    """Normalize yt-dlp progress-hook payloads into a fixed extension schema."""

    base: dict[str, object | None] = {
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

    if not isinstance(payload, Mapping):
        return base

    data: dict[str, object] = dict(payload)

    status = _string_value(data.get("status")) or _string_value(data.get("state"))
    status = status or "unknown"

    title = _extract_title(data)
    filename = _string_value(
        _first_present(data, "filename", "tmpfilename", "filepath")
    )
    downloaded_bytes = _coerce_int(
        _first_present(data, "downloaded_bytes", "downloaded", "bytes_downloaded")
    )
    total_bytes = _coerce_int(
        _first_present(data, "total_bytes", "total_bytes_estimate")
    )
    percent = _coerce_percent(
        data, downloaded_bytes=downloaded_bytes, total_bytes=total_bytes
    )
    speed = _coerce_float(data.get("speed"))
    eta = _coerce_int(data.get("eta"))

    detail = _detail_for_status(status, title=title, filename=filename, percent=percent)
    if status == "error":
        detail = "Download failed."

    return {
        "type": "progress",
        "status": status,
        "detail": detail,
        "title": title,
        "filename": filename,
        "downloaded_bytes": downloaded_bytes,
        "total_bytes": total_bytes,
        "percent": percent,
        "speed": speed,
        "eta": eta,
    }


def _extract_title(payload: dict[str, object]) -> str | None:
    for candidate in (
        payload.get("title"),
        payload.get("fulltitle"),
    ):
        title = _string_value(candidate)
        if title:
            return title

    info = payload.get("info_dict")
    if isinstance(info, Mapping):
        info_data = dict(info)
        for candidate in (info_data.get("title"), info_data.get("fulltitle")):
            title = _string_value(candidate)
            if title:
                return title

    return None


def _detail_for_status(
    status: str, *, title: str | None, filename: str | None, percent: float | None
) -> str:
    if status == "downloading":
        target = title or filename
        if target:
            if percent is not None:
                return f"Downloading {target} ({percent:.1f}%)"
            return f"Downloading {target}"
        if percent is not None:
            return f"Downloading ({percent:.1f}%)"
        return "Downloading"

    if status == "finished":
        target = title or filename
        return f"Finished {target}" if target else "Download complete"

    if status == "error":
        return "Download failed."

    if title:
        return title
    if filename:
        return filename
    return "Progress update"


def _coerce_percent(
    payload: dict[str, object],
    *,
    downloaded_bytes: int | None,
    total_bytes: int | None,
) -> float | None:
    raw_percent = payload.get("_percent_str") or payload.get("percent")
    percent = _coerce_float(raw_percent)
    if percent is not None:
        return percent

    if downloaded_bytes is not None and total_bytes:
        return round((downloaded_bytes / total_bytes) * 100, 1)

    return None


def _first_present(payload: dict[str, object], *keys: str) -> object:
    for key in keys:
        if key in payload:
            return payload[key]

    return None


def _string_value(value: object) -> str | None:
    if value is None or isinstance(value, bool):
        return None

    text = str(value).strip()
    return text or None


def _coerce_int(value: object) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)

    text = str(value).strip().replace(",", "")
    if not text:
        return None

    try:
        return int(float(text))
    except ValueError:
        return None


def _coerce_float(value: object) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)

    text = str(value).strip().rstrip("%").replace(",", "")
    if not text:
        return None

    try:
        return float(text)
    except ValueError:
        return None
