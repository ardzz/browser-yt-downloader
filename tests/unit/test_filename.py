from importlib import util
from pathlib import Path
from typing import Callable, cast


_MODULE_PATH = Path(__file__).resolve().parents[2] / "host" / "filename.py"
_SPEC = util.spec_from_file_location("host.filename", _MODULE_PATH)
assert _SPEC is not None and _SPEC.loader is not None
_MODULE = util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_MODULE)
sanitize_filename: Callable[[str], str] = cast(
    Callable[[str], str], _MODULE.sanitize_filename
)


def test_traversal_segments_are_stripped() -> None:
    assert sanitize_filename("../../some/../video name.mp4") == "some video name.mp4"


def test_windows_reserved_name_is_rewritten() -> None:
    assert sanitize_filename("con.txt") == "_con.txt"


def test_unicode_is_preserved_while_sanitizing() -> None:
    assert sanitize_filename("naïve 東京 title.mp4") == "naïve 東京 title.mp4"


def test_invalid_separators_and_symbols_are_rewritten() -> None:
    assert (
        sanitize_filename(r"folder\\sub/clip:name?.mp4") == "folder sub clip_name_.mp4"
    )


def test_long_filename_is_truncated_to_two_hundred_characters() -> None:
    title = "a" * 205 + ".mp4"

    result = sanitize_filename(title)

    assert len(result) == 200
    assert result.endswith(".mp4")
    assert result == "a" * 196 + ".mp4"


def test_empty_or_traversal_only_input_falls_back_to_default() -> None:
    assert sanitize_filename("../..") == "download"
