"""``send()`` argument handling, checked before anything is sent.

* A text message is a NUL-terminated string in libdatachannel's C API
  (``rtcSendMessage`` with a negative size), so a ``str`` holding
  ``"\\x00"`` used to be cut short at the NUL without any error:
  ``send("ab\\x00cd")`` delivered ``"ab"``. It now raises ``ValueError``.
* ``bytearray`` / ``memoryview`` reach the native layer as they are,
  without an intermediate ``bytes`` copy.
* Bad arguments fail before ``send()`` suspends, whatever the channel's
  state.
"""

from __future__ import annotations

import os

import pytest

if os.environ.get("AIOLIB_REQUIRE_NATIVE"):
    pytest.skip(
        "fake-only — inspects what reaches _fake_native",
        allow_module_level=True,
    )

from aiolibdatachannel._native import _dcs  # type: ignore[attr-defined]

from aiolibdatachannel import (
    PeerConnection,
    _native,  # type: ignore[attr-defined]
)


async def _open_dc(pc: PeerConnection, label: str):  # type: ignore[no-untyped-def]
    dc = await pc.create_data_channel(label)
    _dcs[dc._native._handle]["open"] = True  # type: ignore[attr-defined]
    return dc


@pytest.mark.asyncio
async def test_text_with_nul_is_rejected_not_truncated() -> None:
    async with PeerConnection() as pc:
        dc = await _open_dc(pc, "nul")
        with pytest.raises(ValueError, match="NUL"):
            await dc.send("ab\x00cd")
        assert _dcs[dc._native._handle]["messages_sent"] == []  # type: ignore[attr-defined]


@pytest.mark.asyncio
async def test_bytes_with_nul_are_fine() -> None:
    async with PeerConnection() as pc:
        dc = await _open_dc(pc, "nul-bytes")
        await dc.send(b"ab\x00cd")
        assert _dcs[dc._native._handle]["messages_sent"] == [b"ab\x00cd"]  # type: ignore[attr-defined]


@pytest.mark.asyncio
@pytest.mark.parametrize("make", [bytearray, memoryview])
async def test_buffer_types_are_passed_without_copy(make, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    async with PeerConnection() as pc:
        dc = await _open_dc(pc, "buffer")
        seen: list[object] = []
        native_send = _native.send_bytes

        def spy(handle: int, data: object) -> None:
            seen.append(data)
            native_send(handle, data)

        monkeypatch.setattr(_native, "send_bytes", spy)
        payload = make(b"payload")
        await dc.send(payload)
        assert len(seen) == 1
        assert seen[0] is payload


@pytest.mark.asyncio
async def test_bad_type_fails_before_suspending() -> None:
    async with PeerConnection() as pc:
        dc = await _open_dc(pc, "type")
        coro = dc.send(123)  # type: ignore[arg-type]
        # The first step of the coroutine raises; it never suspends.
        with pytest.raises(TypeError, match="bytes or str"):
            coro.send(None)


@pytest.mark.asyncio
async def test_nul_text_fails_even_on_a_closed_channel() -> None:
    """The argument error wins: it is the caller's bug either way."""
    async with PeerConnection() as pc:
        dc = await _open_dc(pc, "closed")
        _dcs[dc._native._handle]["closed"] = True  # type: ignore[attr-defined]
        with pytest.raises(ValueError, match="NUL"):
            await dc.send("a\x00")
