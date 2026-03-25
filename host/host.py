"""Native messaging host runtime loop.

Reads length-prefixed JSON messages from *stdin*, dispatches them to the
appropriate handler, and writes length-prefixed JSON responses to
*stdout*.  All diagnostic logging is routed to *stderr* so the binary
protocol stream remains uncontaminated.

Supported message types
-----------------------
- ``ping``   – returns ``{type: "pong"}``
- ``health`` – runs startup validation and returns results
- ``set_folder`` – stores a user-selected output folder
- ``download`` – validates preconditions and runs the download

First-run / missing-folder flow
-------------------------------
When a ``download`` is requested but the output folder is not yet
configured (or is no longer valid), the host returns a
``folder_reselection_required`` / ``folder_selection_required`` message
instead of starting the download.  The extension is expected to prompt
the user for a folder, send a ``set_folder`` message, and then re-send
the original download request.
"""

from __future__ import annotations

import json
import logging
import sys
from typing import Any, BinaryIO

from host.config import (
    STATUS_FOLDER_RESELECTION_REQUIRED,
    STATUS_FOLDER_SELECTION_REQUIRED,
    STATUS_READY,
    load_output_folder_state,
    save_output_folder_state,
)
from host.downloader import (
    execute_download,
    prepare_download,
)
from host.errors import normalize_error
from host.protocol import read_message, write_message
from host.startup import validate_startup

# ---------------------------------------------------------------------------
# Logging — stderr only
# ---------------------------------------------------------------------------

logger = logging.getLogger("host")


def _configure_logging() -> None:
    """Set up stderr-only logging; must be called before the loop starts."""

    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(
        logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    )
    root = logging.getLogger()
    root.handlers.clear()
    root.addHandler(handler)
    root.setLevel(logging.DEBUG)


# ---------------------------------------------------------------------------
# Response helpers
# ---------------------------------------------------------------------------


def _send(msg: dict[str, Any], stream: BinaryIO | None = None) -> None:
    """Serialize *msg* as JSON and write a framed protocol message."""

    payload = json.dumps(msg, separators=(",", ":")).encode("utf-8")
    write_message(payload, stream)


def _error_response(reason: str, detail: str) -> dict[str, str]:
    return {"type": "error", "reason": reason, "detail": detail}


# ---------------------------------------------------------------------------
# Message handlers
# ---------------------------------------------------------------------------


def _handle_ping() -> dict[str, str]:
    return {"type": "pong"}


def _handle_health(ffmpeg_path: str | None = None) -> dict[str, Any]:
    result = validate_startup(ffmpeg_path=ffmpeg_path)
    return {"type": "health", **result}


def _handle_set_folder(msg: dict[str, Any]) -> dict[str, Any]:
    """Persist a user-selected output folder.

    The extension sends ``{type: "set_folder", folder: "/some/path"}``
    after the user picks a directory.  We validate and persist it, then
    return the new folder state.
    """

    folder = msg.get("folder")
    if not isinstance(folder, str) or not folder.strip():
        return _error_response(
            "invalid_folder",
            "A non-empty folder path is required.",
        )

    try:
        state = save_output_folder_state(folder.strip())
    except FileNotFoundError:
        return _error_response(
            "folder_not_found",
            f"The folder does not exist: {folder.strip()}",
        )

    return {
        "type": "folder_saved",
        "status": state.status,
        "output_folder": str(state.output_folder),
    }


def _handle_download(
    msg: dict[str, Any],
    *,
    out_stream: BinaryIO | None = None,
    ffmpeg_path: str | None = None,
) -> dict[str, Any]:
    """Validate preconditions and run the download.

    If the output folder requires (re)selection, returns the appropriate
    gating message instead of starting the download.
    """

    url = msg.get("url")
    if not isinstance(url, str) or not url.strip():
        return _error_response("invalid_url", "A YouTube URL is required.")

    mode = msg.get("mode")
    if not isinstance(mode, str) or mode not in {"mp3", "mp4"}:
        return _error_response(
            "invalid_mode",
            "Download mode must be 'mp3' or 'mp4'.",
        )

    # --- Folder gate -------------------------------------------------------
    folder_state = load_output_folder_state()

    if folder_state.status in (
        STATUS_FOLDER_SELECTION_REQUIRED,
        STATUS_FOLDER_RESELECTION_REQUIRED,
    ):
        return {
            "type": folder_state.status,
            "reason": folder_state.reason,
            "detail": folder_state.detail,
            "output_folder": (
                str(folder_state.output_folder) if folder_state.output_folder else None
            ),
        }

    # --- Prepare -----------------------------------------------------------
    def _progress_callback(normalized: dict[str, object | None]) -> None:
        _send(normalized, out_stream)

    try:
        ctx = prepare_download(
            url=url.strip(),
            mode=mode,
            folder_state=folder_state,
            ffmpeg_path=ffmpeg_path,
            progress_callback=_progress_callback,
        )
    except Exception as exc:  # noqa: BLE001
        return normalize_error(exc)

    # --- Execute -----------------------------------------------------------
    result = execute_download(
        url=url.strip(),
        ytdlp_opts=ctx["ytdlp_opts"],
    )
    return result


# ---------------------------------------------------------------------------
# Dispatch table
# ---------------------------------------------------------------------------

_HANDLERS: dict[str, str] = {
    "ping": "_handle_ping",
    "health": "_handle_health",
    "set_folder": "_handle_set_folder",
    "download": "_handle_download",
}


def _dispatch(
    msg: dict[str, Any],
    *,
    out_stream: BinaryIO | None = None,
    ffmpeg_path: str | None = None,
) -> dict[str, Any]:
    """Route a decoded message dict to the correct handler."""

    msg_type = msg.get("type")
    if not isinstance(msg_type, str) or msg_type not in _HANDLERS:
        return _error_response(
            "unknown_message_type",
            f"Unsupported message type: {msg_type!r}",
        )

    if msg_type == "ping":
        return _handle_ping()
    if msg_type == "health":
        return _handle_health(ffmpeg_path=ffmpeg_path)
    if msg_type == "set_folder":
        return _handle_set_folder(msg)
    if msg_type == "download":
        return _handle_download(msg, out_stream=out_stream, ffmpeg_path=ffmpeg_path)

    # Unreachable due to the guard above, but keeps type-checkers happy.
    return _error_response("unknown_message_type", f"Unsupported: {msg_type!r}")


# ---------------------------------------------------------------------------
# Main loop
# ---------------------------------------------------------------------------


def run(
    *,
    in_stream: BinaryIO | None = None,
    out_stream: BinaryIO | None = None,
    ffmpeg_path: str | None = None,
) -> None:
    """Run the native messaging host loop until EOF.

    Parameters
    ----------
    in_stream:
        Override for stdin (testing).
    out_stream:
        Override for stdout (testing).
    ffmpeg_path:
        Explicit FFmpeg location (falls back to PATH resolution).
    """

    _configure_logging()
    logger.info("Host starting")

    while True:
        try:
            raw = read_message(in_stream)
        except EOFError:
            logger.warning("Unexpected EOF while reading message")
            break

        if raw is None:
            logger.info("EOF on stdin — shutting down")
            break

        # Decode JSON -------------------------------------------------------
        try:
            msg = json.loads(raw)
        except (json.JSONDecodeError, UnicodeDecodeError):
            response = _error_response(
                "invalid_json",
                "Could not decode the incoming message as JSON.",
            )
            _send(response, out_stream)
            continue

        if not isinstance(msg, dict):
            response = _error_response(
                "invalid_message",
                "Expected a JSON object.",
            )
            _send(response, out_stream)
            continue

        # Dispatch -----------------------------------------------------------
        logger.debug("Received message type=%s", msg.get("type"))
        try:
            response = _dispatch(msg, out_stream=out_stream, ffmpeg_path=ffmpeg_path)
        except Exception:  # noqa: BLE001
            # Last-resort guard — never leak tracebacks to the extension.
            logger.exception("Unhandled exception in dispatch")
            response = _error_response(
                "internal_error",
                "An internal error occurred.",
            )

        _send(response, out_stream)

    logger.info("Host exiting")


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


def main() -> None:
    """CLI entry point — ``python -m host.host``."""

    run()


if __name__ == "__main__":
    main()
