"""Configuration dataclasses passed to :class:`PeerConnection`."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import TypeAlias
from urllib.parse import quote

from .enums import CertificateType, TransportPolicy

__all__ = ["DataChannelOptions", "IceServer", "IceServerLike", "RTCConfiguration"]


@dataclass(slots=True, frozen=True, kw_only=True)
class IceServer:
    """Structured STUN / TURN server entry.

    Either pass a bare URL string to :class:`RTCConfiguration.ice_servers`,
    or build an :class:`IceServer` with ``username`` / ``credential`` for
    TURN authentication. libdatachannel expects credentials inlined in
    the URL (``turn:user:pass@host:port``); :meth:`to_url` does that for
    you, URL-encoding any reserved characters.
    """

    url: str
    username: str | None = None
    credential: str | None = None

    def to_url(self) -> str:
        """Flatten to the ``scheme:[user:pass@]host`` form libdatachannel parses."""

        if self.username is None and self.credential is None:
            return self.url

        # Split off the scheme we'll put the creds after.
        scheme, _, remainder = self.url.partition(":")
        if not remainder:
            raise ValueError(f"IceServer.url is not a scheme-prefixed URL: {self.url!r}")

        # Don't let a pre-existing `user:pass@` in the URL get clobbered.
        if "@" in remainder.split("/", 1)[0]:
            raise ValueError(
                f"IceServer.url already carries credentials; pass them via "
                f"username/credential instead of embedding them in the URL: {self.url!r}"
            )

        user = quote(self.username or "", safe="")
        cred = quote(self.credential or "", safe="")
        return f"{scheme}:{user}:{cred}@{remainder}"


IceServerLike: TypeAlias = str | IceServer


# PKCS#8 and traditional PEM forms of a password-protected key.
_ENCRYPTED_KEY_MARKERS = ("-----BEGIN ENCRYPTED PRIVATE KEY-----", "Proc-Type: 4,ENCRYPTED")


@dataclass(slots=True, kw_only=True)
class RTCConfiguration:
    """PeerConnection configuration.

    Mirrors ``rtcConfiguration`` from ``<rtc/rtc.h>`` with Python-friendly
    defaults. Any value left at its default lets libdatachannel pick the
    implementation default.
    """

    ice_servers: Sequence[IceServerLike] = field(default_factory=list)
    port_range_begin: int = 0
    port_range_end: int = 0
    mtu: int = 0
    max_message_size: int = 0
    enable_ice_tcp: bool = False
    # Default True: the async API drives negotiation explicitly via
    # set_local_description / create_offer so we don't want libdatachannel
    # to fire off an offer the moment a DataChannel is added.
    disable_auto_negotiation: bool = True
    certificate_type: CertificateType = CertificateType.DEFAULT
    ice_transport_policy: TransportPolicy = TransportPolicy.ALL
    # DTLS certificate and unencrypted key as PEM text, not file paths.
    # Leave both None to generate a certificate per connection.
    certificate_pem: str | None = None
    key_pem: str | None = field(default=None, repr=False)

    def __post_init__(self) -> None:
        _validate_certificate_pem(self.certificate_pem, self.key_pem)


@dataclass(slots=True, kw_only=True)
class DataChannelOptions:
    """Options for :meth:`PeerConnection.create_data_channel`.

    The defaults produce an *ordered, reliable* channel, matching the
    behaviour of the JavaScript WebRTC API.
    """

    ordered: bool = True
    max_packet_lifetime_ms: int | None = None
    max_retransmits: int | None = None
    protocol: str = ""
    negotiated: bool = False
    stream_id: int | None = None


def _validate_certificate_pem(certificate_pem: str | None, key_pem: str | None) -> None:
    """Reject incomplete pairs, certificate paths, and encrypted keys."""
    if certificate_pem is None and key_pem is None:
        return
    if certificate_pem is None or key_pem is None:
        raise ValueError("certificate_pem and key_pem must be set both or neither")
    if "\0" in certificate_pem or "\0" in key_pem:
        raise ValueError("certificate_pem and key_pem must not contain NUL bytes")
    # libdatachannel reads a value without this header as a file path.
    if "-----BEGIN CERTIFICATE-----" not in certificate_pem:
        raise ValueError("certificate_pem must be PEM text, not a file path")
    # OpenSSL would prompt on the terminal for the passphrase and block the caller.
    if any(marker in key_pem for marker in _ENCRYPTED_KEY_MARKERS):
        raise ValueError("key_pem must be unencrypted")
