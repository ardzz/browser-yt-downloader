"""Persistent output-folder configuration helpers."""

from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
from typing import cast

CONFIG_DIR_NAME = ".ytconverter-browser"
CONFIG_FILE_NAME = "config.json"
CONFIG_VERSION = 1

STATUS_READY = "ready"
STATUS_FOLDER_SELECTION_REQUIRED = "folder_selection_required"
STATUS_FOLDER_RESELECTION_REQUIRED = "folder_reselection_required"

REASON_CONFIG_MISSING = "config_missing"
REASON_MALFORMED_CONFIG = "malformed_config"
REASON_MISSING_OUTPUT_FOLDER = "missing_output_folder"


@dataclass(frozen=True, slots=True)
class OutputFolderState:
    """Structured state for the configured download output folder."""

    status: str
    output_folder: Path | None = None
    reason: str | None = None
    detail: str | None = None


def default_config_path() -> Path:
    """Return the local config file path used for folder persistence."""

    return Path.home() / CONFIG_DIR_NAME / CONFIG_FILE_NAME


def output_folder_ready(output_folder: Path) -> OutputFolderState:
    """Return a ready state for an existing output folder."""

    return OutputFolderState(
        status=STATUS_READY,
        output_folder=output_folder,
    )


def folder_selection_required(*, reason: str, detail: str) -> OutputFolderState:
    """Return the first-run or malformed-config selection-required state."""

    return OutputFolderState(
        status=STATUS_FOLDER_SELECTION_REQUIRED,
        reason=reason,
        detail=detail,
    )


def folder_reselection_required(
    output_folder: Path,
    *,
    reason: str,
    detail: str,
) -> OutputFolderState:
    """Return the stable state used when a saved folder is no longer usable."""

    return OutputFolderState(
        status=STATUS_FOLDER_RESELECTION_REQUIRED,
        output_folder=output_folder,
        reason=reason,
        detail=detail,
    )


def validate_output_folder(output_folder: Path | str) -> OutputFolderState:
    """Validate that an output folder exists and is a directory."""

    folder = Path(output_folder).expanduser()
    if folder.exists() and folder.is_dir():
        return output_folder_ready(folder.resolve())

    return folder_reselection_required(
        folder,
        reason=REASON_MISSING_OUTPUT_FOLDER,
        detail="Configured output folder is unavailable.",
    )


def load_output_folder_state(
    config_path: Path | None = None,
) -> OutputFolderState:
    """Load the persisted output folder state from disk.

    Missing or malformed config files are treated as safe selection-required
    states instead of falling back to another directory.
    """

    path = config_path or default_config_path()
    if not path.exists():
        return folder_selection_required(
            reason=REASON_CONFIG_MISSING,
            detail="No output folder has been configured yet.",
        )

    try:
        raw_data = cast(object, json.loads(path.read_text(encoding="utf-8")))
    except (OSError, json.JSONDecodeError):
        return folder_selection_required(
            reason=REASON_MALFORMED_CONFIG,
            detail="Saved output folder config could not be read.",
        )

    if not isinstance(raw_data, dict):
        return folder_selection_required(
            reason=REASON_MALFORMED_CONFIG,
            detail="Saved output folder config has an invalid shape.",
        )

    raw = cast(dict[str, object], raw_data)
    output_folder = raw.get("output_folder")
    if not isinstance(output_folder, str) or not output_folder.strip():
        return folder_selection_required(
            reason=REASON_MALFORMED_CONFIG,
            detail="Saved output folder config is missing the output_folder field.",
        )

    return validate_output_folder(output_folder)


def save_output_folder_state(
    output_folder: Path | str,
    config_path: Path | None = None,
) -> OutputFolderState:
    """Persist a validated output folder to the local config file."""

    folder_state = validate_output_folder(output_folder)
    if folder_state.status != STATUS_READY or folder_state.output_folder is None:
        raise FileNotFoundError(str(folder_state.output_folder or output_folder))

    path = config_path or default_config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    payload: dict[str, object] = {
        "version": CONFIG_VERSION,
        "output_folder": str(folder_state.output_folder),
    }
    _ = path.write_text(
        json.dumps(payload, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return folder_state
