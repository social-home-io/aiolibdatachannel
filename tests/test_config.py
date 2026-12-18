"""Configuration dataclass tests."""

from __future__ import annotations

import os

import pytest

from aiolibdatachannel import IceServer, PeerConnection, RTCConfiguration


def test_ice_server_without_credentials_is_passthrough() -> None:
    server = IceServer(url="stun:stun.l.google.com:19302")
    assert server.to_url() == "stun:stun.l.google.com:19302"


def test_ice_server_embeds_credentials_into_url() -> None:
    server = IceServer(
        url="turn:turn.example.com:3478",
        username="alice",
        credential="s3cret",
    )
    assert server.to_url() == "turn:alice:s3cret@turn.example.com:3478"


def test_ice_server_url_encodes_reserved_chars() -> None:
    server = IceServer(
        url="turn:turn.example.com:3478",
        username="alice@realm",
        credential="p@ss word",
    )
    assert server.to_url() == "turn:alice%40realm:p%40ss%20word@turn.example.com:3478"


def test_ice_server_rejects_url_already_with_credentials() -> None:
    server = IceServer(
        url="turn:alice:old@turn.example.com:3478",
        username="bob",
        credential="new",
    )
    with pytest.raises(ValueError, match="already carries credentials"):
        server.to_url()


def test_ice_server_rejects_unscheemed_url() -> None:
    server = IceServer(url="turn.example.com", username="alice", credential="pw")
    with pytest.raises(ValueError, match="not a scheme-prefixed URL"):
        server.to_url()


@pytest.mark.asyncio
async def test_rtc_configuration_accepts_mixed_str_and_dataclass() -> None:
    # The PeerConnection creation just needs to not raise when we mix
    # IceServer with plain strings.
    config = RTCConfiguration(
        ice_servers=[
            "stun:stun.l.google.com:19302",
            IceServer(url="turn:turn.example.com:3478", username="u", credential="p"),
        ]
    )
    async with PeerConnection(config):
        pass


_CERTIFICATE_PEM = "-----BEGIN CERTIFICATE-----\nAAAA\n-----END CERTIFICATE-----\n"
_KEY_PEM = "-----BEGIN PRIVATE KEY-----\nBBBB\n-----END PRIVATE KEY-----\n"


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"certificate_pem": _CERTIFICATE_PEM}, "both or neither"),
        ({"key_pem": "key"}, "both or neither"),
        ({"certificate_pem": "/data/cert.pem", "key_pem": "key"}, "not a file path"),
        (
            {
                "certificate_pem": _CERTIFICATE_PEM,
                "key_pem": "-----BEGIN ENCRYPTED PRIVATE KEY-----\nAAAA\n",
            },
            "unencrypted",
        ),
        (
            {
                "certificate_pem": _CERTIFICATE_PEM,
                "key_pem": "-----BEGIN EC PRIVATE KEY-----\nProc-Type: 4,ENCRYPTED\n",
            },
            "unencrypted",
        ),
    ],
)
def test_rtc_configuration_rejects_invalid_certificate_fields(
    kwargs: dict[str, str], message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        RTCConfiguration(**kwargs)


def test_rtc_configuration_repr_hides_key_pem() -> None:
    config = RTCConfiguration(certificate_pem=_CERTIFICATE_PEM, key_pem="secret-key-text")
    assert "secret-key-text" not in repr(config)


@pytest.mark.asyncio
@pytest.mark.skipif(bool(os.environ.get("AIOLIB_REQUIRE_NATIVE")), reason="requires fake native")
async def test_peer_connection_forwards_certificate_pem_and_key_pem() -> None:
    from aiolibdatachannel._native import _pcs  # type: ignore[attr-defined]

    config = RTCConfiguration(certificate_pem=_CERTIFICATE_PEM, key_pem=_KEY_PEM)
    async with PeerConnection(config):
        (info,) = _pcs.values()
        assert info["certificate_pem"] == _CERTIFICATE_PEM
        assert info["key_pem"] == _KEY_PEM


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("key_pem", None, "both or neither"),
        ("certificate_pem", "/data/cert.pem", "not a file path"),
        ("certificate_pem", "/data/cert.pem\0" + _CERTIFICATE_PEM, "NUL"),
        ("key_pem", "-----BEGIN ENCRYPTED PRIVATE KEY-----\nAAAA\n", "unencrypted"),
    ],
)
async def test_peer_connection_rejects_certificate_fields_mutated_after_construction(
    field: str, value: str | None, message: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    from aiolibdatachannel import _native

    def unexpected_native_call(*args: object, **kwargs: object) -> None:
        pytest.fail("Invalid certificate fields reached the native layer")

    monkeypatch.setattr(_native, "create_peer_connection", unexpected_native_call)
    config = RTCConfiguration(certificate_pem=_CERTIFICATE_PEM, key_pem=_KEY_PEM)
    setattr(config, field, value)

    with pytest.raises(ValueError, match=message):
        PeerConnection(config)
