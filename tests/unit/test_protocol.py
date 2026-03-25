from __future__ import annotations

import io
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import sys
import types
from typing import Protocol, cast

import pytest

_PROTOCOL_PATH = Path(__file__).resolve().parents[2] / "host" / "protocol.py"
_PROTOCOL_SPEC = spec_from_file_location("host.protocol", _PROTOCOL_PATH)
assert _PROTOCOL_SPEC is not None and _PROTOCOL_SPEC.loader is not None
_PROTOCOL = module_from_spec(_PROTOCOL_SPEC)
_PROTOCOL_SPEC.loader.exec_module(_PROTOCOL)


class _ProtocolModule(Protocol):
    def read_message(self, stream: io.BufferedIOBase | None = None) -> bytes | None: ...

    def write_message(
        self,
        message: bytes | bytearray | memoryview,
        stream: io.BufferedIOBase | None = None,
    ) -> None: ...


_protocol = cast(_ProtocolModule, cast(object, _PROTOCOL))
read_message = _protocol.read_message
write_message = _protocol.write_message


class FlushTrackingBuffer(io.BytesIO):
    flush_calls: int

    def __init__(self, initial_bytes: bytes = b"") -> None:
        super().__init__(initial_bytes)
        self.flush_calls = 0

    def flush(self) -> None:  # pyright: ignore[reportImplicitOverride]
        self.flush_calls += 1


def test_write_message_uses_exact_length_prefix_and_payload(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    buffer = FlushTrackingBuffer()
    _ = monkeypatch.setattr(sys, "stdout", types.SimpleNamespace(buffer=buffer))

    write_message(b"hello")

    assert buffer.getvalue() == b"\x05\x00\x00\x00hello"
    assert buffer.flush_calls == 1


def test_read_message_round_trip_from_framed_bytes() -> None:
    buffer = io.BytesIO(b"\x04\x00\x00\x00test")

    assert read_message(buffer) == b"test"


def test_round_trip_write_then_read_message() -> None:
    buffer = FlushTrackingBuffer()

    write_message(b"payload", stream=buffer)
    _ = buffer.seek(0)

    assert read_message(buffer) == b"payload"


def test_read_message_eof_returns_none(monkeypatch: pytest.MonkeyPatch) -> None:
    _ = monkeypatch.setattr(sys, "stdin", types.SimpleNamespace(buffer=io.BytesIO(b"")))

    assert read_message() is None
