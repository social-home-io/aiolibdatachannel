"""Regression: ``send()`` must yield to the event loop on every call.

When the send buffer sat at or below the low-water threshold, ``send()``
ran to completion without suspending. A producer loop
(``while True: await dc.send(...)``) then never gave the loop back:
other tasks starved, timers never fired, and a ``cancel()`` from another
task was never delivered. On a fast runner the nightly stress test
``test_cancel_during_high_volume_send_is_clean`` hung until CI killed it.

The fake native keeps ``buffered_amount`` at 0, so every send takes the
"below threshold" path that never awaited.
"""

from __future__ import annotations

import asyncio
import os

import pytest

if os.environ.get("AIOLIB_REQUIRE_NATIVE"):
    pytest.skip(
        "fake-only — drives buffered_amount via _fake_native state",
        allow_module_level=True,
    )

from aiolibdatachannel._native import _dcs  # type: ignore[attr-defined]

from aiolibdatachannel import ConnectionClosedError, PeerConnection

_SENDS = 1_000


@pytest.mark.asyncio
async def test_send_loop_lets_other_tasks_run() -> None:
    async with PeerConnection() as pc:
        dc = await pc.create_data_channel("yield")
        handle = dc._native._handle  # type: ignore[attr-defined]
        _dcs[handle]["open"] = True
        _dcs[handle]["buffered_amount"] = 0

        ticks = 0

        async def ticker() -> None:
            nonlocal ticks
            while True:
                ticks += 1
                await asyncio.sleep(0)

        tick_task = asyncio.create_task(ticker())
        await asyncio.sleep(0)
        ticks_before = ticks
        for i in range(_SENDS):
            await dc.send(f"{i}".encode())
        ticks_during = ticks - ticks_before
        tick_task.cancel()

        assert ticks_during > 0, "send() never yielded to the event loop"


@pytest.mark.asyncio
async def test_flood_producer_can_be_cancelled() -> None:
    async with PeerConnection() as pc:
        dc = await pc.create_data_channel("cancel")
        handle = dc._native._handle  # type: ignore[attr-defined]
        _dcs[handle]["open"] = True
        _dcs[handle]["buffered_amount"] = 0

        sent = 0

        async def flood() -> None:
            nonlocal sent
            # Bounded so a regression fails the assert instead of hanging.
            while sent < 200_000:
                try:
                    await dc.send(b"x")
                except ConnectionClosedError:
                    return
                sent += 1

        flooder = asyncio.create_task(flood())
        await asyncio.sleep(0.01)
        flooder.cancel()
        with pytest.raises(asyncio.CancelledError):
            await flooder
        assert sent < 200_000, "the flood ran to its bound without being cancelled"
