"""Received messages reach the loop in batches.

The binding queues each received message in a per-channel inbox without
the GIL and fires ``CB_DC_MESSAGE`` only when the inbox goes from empty
to non-empty; the loop thread collects the batch with ``take_messages``.
Before, every message took the GIL on a worker thread and cost its own
``call_soon_threadsafe`` (a self-pipe write and a loop wake-up).

These run against the fake, whose ``deliver`` plays the trampoline.
"""

from __future__ import annotations

import asyncio
import os

import pytest

if os.environ.get("AIOLIB_REQUIRE_NATIVE"):
    pytest.skip(
        "fake-only — drives the inbox via _fake_native.deliver",
        allow_module_level=True,
    )

from aiolibdatachannel._native import (  # type: ignore[attr-defined]
    CB_DC_CLOSED,
    _dcs,
    deliver,
    emit,
    take_messages,
)

from aiolibdatachannel import (
    ConnectionClosedError,
    PeerConnection,
    _native,  # type: ignore[attr-defined]
)

_TIMEOUT = 1.0


async def _open_dc(pc: PeerConnection, label: str):  # type: ignore[no-untyped-def]
    dc = await pc.create_data_channel(label)
    _dcs[dc._native._handle]["open"] = True  # type: ignore[attr-defined]
    return dc


def _count_wakes(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    wakes: list[int] = []
    real_emit = _native.emit

    def spy(kind: int, handle: int, *payload: object) -> None:
        if kind == _native.CB_DC_MESSAGE:
            wakes.append(handle)
        real_emit(kind, handle, *payload)

    monkeypatch.setattr(_native, "emit", spy)
    return wakes


@pytest.mark.asyncio
async def test_a_burst_costs_one_wake_and_arrives_in_order(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    async with PeerConnection() as pc:
        dc = await _open_dc(pc, "burst")
        handle = dc._native._handle  # type: ignore[attr-defined]
        wakes = _count_wakes(monkeypatch)

        burst: list[bytes | str] = [b"one", "two", b"\x00three"]
        for data in burst:
            deliver(handle, data)
        assert wakes == [handle]

        got = [await asyncio.wait_for(dc.recv(), _TIMEOUT) for _ in burst]
        assert got == burst


@pytest.mark.asyncio
async def test_a_message_after_a_drain_wakes_again(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """No lost wake-up: once the batch is taken, the next message fires."""
    async with PeerConnection() as pc:
        dc = await _open_dc(pc, "again")
        handle = dc._native._handle  # type: ignore[attr-defined]
        wakes = _count_wakes(monkeypatch)

        deliver(handle, b"first")
        assert await asyncio.wait_for(dc.recv(), _TIMEOUT) == b"first"
        deliver(handle, b"second")
        assert await asyncio.wait_for(dc.recv(), _TIMEOUT) == b"second"
        assert wakes == [handle, handle]


@pytest.mark.asyncio
async def test_messages_before_close_are_delivered_before_it() -> None:
    async with PeerConnection() as pc:
        dc = await _open_dc(pc, "close")
        handle = dc._native._handle  # type: ignore[attr-defined]

        deliver(handle, b"a")
        deliver(handle, b"b")
        # Close fires before the loop has run the drain.
        emit(CB_DC_CLOSED, handle)

        assert await asyncio.wait_for(dc.recv(), _TIMEOUT) == b"a"
        assert await asyncio.wait_for(dc.recv(), _TIMEOUT) == b"b"
        with pytest.raises(ConnectionClosedError):
            await asyncio.wait_for(dc.recv(), _TIMEOUT)


@pytest.mark.asyncio
async def test_inbox_goes_with_the_channel() -> None:
    async with PeerConnection() as pc:
        dc = await _open_dc(pc, "gone")
        handle = dc._native._handle  # type: ignore[attr-defined]
        deliver(handle, b"late")
        dc._native.destroy()  # type: ignore[attr-defined]
        assert take_messages(handle) == []
        assert dc._native.take_messages() == []  # type: ignore[attr-defined]
