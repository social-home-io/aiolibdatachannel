"""Error translation tests."""

from __future__ import annotations

import pytest

from aiolibdatachannel import DataChannelOptions, PeerConnection, RTCConfiguration, RTCError

# Real libdatachannel behaviour required (DTLS / ICE / state machine).
pytestmark = pytest.mark.native


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("config", "field"),
    [
        (RTCConfiguration(port_range_begin=-1), "port_range_begin"),
        (RTCConfiguration(port_range_end=65536), "port_range_end"),
    ],
)
async def test_port_range_cannot_wrap(config: RTCConfiguration, field: str) -> None:
    with pytest.raises(ValueError, match=field):
        async with PeerConnection(config):
            pass


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("options", "field"),
    [
        (DataChannelOptions(stream_id=-1), "stream_id"),
        (DataChannelOptions(stream_id=65536), "stream_id"),
        (DataChannelOptions(max_retransmits=-1), "max_retransmits"),
        (DataChannelOptions(max_packet_lifetime_ms=-1), "max_packet_lifetime_ms"),
    ],
)
async def test_channel_options_cannot_wrap(options: DataChannelOptions, field: str) -> None:
    async with PeerConnection() as pc:
        with pytest.raises(ValueError, match=field):
            await pc.create_data_channel("invalid", options)


@pytest.mark.asyncio
async def test_valid_unsigned_boundaries() -> None:
    async with PeerConnection(RTCConfiguration(port_range_begin=1, port_range_end=65535)) as pc:
        options = DataChannelOptions(negotiated=True, stream_id=0, max_retransmits=0)
        channel = await pc.create_data_channel("zero", options)
        assert channel.stream_id == 0


@pytest.mark.asyncio
async def test_invalid_remote_description_raises() -> None:
    async with PeerConnection() as pc:
        with pytest.raises(RTCError):
            await pc.set_remote_description("not-a-valid-sdp", "offer")


@pytest.mark.asyncio
async def test_invalid_candidate_raises() -> None:
    """A malformed candidate must raise once the connection has a
    remote description applied. (Without a remote description the
    wrapper *buffers* the candidate — see
    ``test_remote_candidate_buffering.py`` — so the raise only
    happens after the offer/answer SDP exchange is complete.)
    """
    async with (
        PeerConnection() as offerer,
        PeerConnection() as answerer,
    ):
        await offerer.create_data_channel("dummy")
        offer = await offerer.set_local_description("offer")
        await answerer.set_remote_description(offer.sdp, offer.type)
        # answerer now has a remote description — invalid candidate
        # bypasses the buffer and goes straight to libdatachannel.
        with pytest.raises(RTCError):
            await answerer.add_remote_candidate("not-a-candidate-line", "0")
