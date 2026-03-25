"""Binary-safe native messaging protocol helpers."""

from __future__ import annotations

import struct
import sys
from typing import BinaryIO, cast


_LENGTH_PREFIX = struct.Struct("<I")


def read_message(stream: BinaryIO | None = None) -> bytes | None:
    """Read one framed message from a binary stream.

    Returns ``None`` when the stream is already at EOF before a length prefix is
    available.
    """

    source = stream if stream is not None else sys.stdin.buffer
    header = source.read(_LENGTH_PREFIX.size)
    if header == b"":
        return None
    if len(header) != _LENGTH_PREFIX.size:
        raise EOFError("Unexpected EOF while reading message length")

    length = cast(int, _LENGTH_PREFIX.unpack(header)[0])
    payload = source.read(length)
    if len(payload) != length:
        raise EOFError("Unexpected EOF while reading message payload")
    return payload


def write_message(
    message: bytes | bytearray | memoryview, stream: BinaryIO | None = None
) -> None:
    """Write one framed message to a binary stream and flush it."""

    target = stream if stream is not None else sys.stdout.buffer
    payload = bytes(message)
    _ = target.write(_LENGTH_PREFIX.pack(len(payload)))
    _ = target.write(payload)
    flush = getattr(target, "flush", None)
    if callable(flush):
        _ = flush()
