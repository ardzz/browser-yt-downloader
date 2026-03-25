from __future__ import annotations

from importlib import import_module
import json
from pathlib import Path

config = import_module("host.config")

REASON_CONFIG_MISSING = config.REASON_CONFIG_MISSING
REASON_MALFORMED_CONFIG = config.REASON_MALFORMED_CONFIG
REASON_MISSING_OUTPUT_FOLDER = config.REASON_MISSING_OUTPUT_FOLDER
STATUS_FOLDER_RESELECTION_REQUIRED = config.STATUS_FOLDER_RESELECTION_REQUIRED
STATUS_FOLDER_SELECTION_REQUIRED = config.STATUS_FOLDER_SELECTION_REQUIRED
STATUS_READY = config.STATUS_READY
load_output_folder_state = config.load_output_folder_state
save_output_folder_state = config.save_output_folder_state


def test_first_run_without_config_returns_selection_required(tmp_path: Path) -> None:
    config_path = tmp_path / "config.json"

    state = load_output_folder_state(config_path)

    assert state.status == STATUS_FOLDER_SELECTION_REQUIRED
    assert state.reason == REASON_CONFIG_MISSING
    assert state.output_folder is None


def test_save_and_load_valid_existing_output_folder(tmp_path: Path) -> None:
    config_path = tmp_path / "config.json"
    output_folder = tmp_path / "downloads"
    output_folder.mkdir()

    saved_state = save_output_folder_state(output_folder, config_path)
    loaded_state = load_output_folder_state(config_path)

    assert saved_state.status == STATUS_READY
    assert saved_state.output_folder == output_folder.resolve()
    assert loaded_state.status == STATUS_READY
    assert loaded_state.output_folder == output_folder.resolve()
    assert json.loads(config_path.read_text(encoding="utf-8"))["output_folder"] == str(
        output_folder.resolve()
    )


def test_deleted_saved_output_folder_requires_reselection(tmp_path: Path) -> None:
    config_path = tmp_path / "config.json"
    output_folder = tmp_path / "downloads"
    output_folder.mkdir()
    save_output_folder_state(output_folder, config_path)
    output_folder.rmdir()

    state = load_output_folder_state(config_path)

    assert state.status == STATUS_FOLDER_RESELECTION_REQUIRED
    assert state.reason == REASON_MISSING_OUTPUT_FOLDER
    assert state.output_folder == output_folder.resolve()
    assert not state.output_folder.exists()


def test_malformed_config_recovers_on_reload_and_save(tmp_path: Path) -> None:
    config_path = tmp_path / "config.json"
    output_folder = tmp_path / "downloads"
    output_folder.mkdir()
    _ = config_path.write_text("{not valid json", encoding="utf-8")

    malformed_state = load_output_folder_state(config_path)
    recovered_state = save_output_folder_state(output_folder, config_path)
    reloaded_state = load_output_folder_state(config_path)

    assert malformed_state.status == STATUS_FOLDER_SELECTION_REQUIRED
    assert malformed_state.reason == REASON_MALFORMED_CONFIG
    assert recovered_state.status == STATUS_READY
    assert reloaded_state.status == STATUS_READY
    assert reloaded_state.output_folder == output_folder.resolve()
