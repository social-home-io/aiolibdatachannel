"""Persistent DTLS certificate: a supplied certificate is the one the connection uses.

The self-signed cert and key below are a throwaway pair generated for this
test only, via::

    openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:P-256 \\
        -keyout k.pem -out c.pem -days 3650 -nodes -subj /CN=test
"""

from __future__ import annotations

import asyncio
import base64
import ctypes
import hashlib
import re

import pytest

from aiolibdatachannel import PeerConnection, RTCConfiguration, _native

# Real libdatachannel behaviour required (DTLS certificate handling).
pytestmark = pytest.mark.native

CERTIFICATE_PEM = """-----BEGIN CERTIFICATE-----
MIIBczCCARmgAwIBAgIUfYZjY9BYqDZ8nqQRz0B7MK5uWOowCgYIKoZIzj0EAwIw
DzENMAsGA1UEAwwEdGVzdDAeFw0yNjA3MjAxMDE4NDhaFw0zNjA3MTcxMDE4NDha
MA8xDTALBgNVBAMMBHRlc3QwWTATBgcqhkjOPQIBBggqhkjOPQMBBwNCAAQKGqFu
D1fo+wOe05xJR0obV4OGwSyNLMxoZ/7+NRd9muuTLc7ehRz/pSPolo6lE9tSkA53
WedOsKbzHsVp41R6o1MwUTAdBgNVHQ4EFgQUQ88UCGqXq0zOdRGzLsDYLAylJDkw
HwYDVR0jBBgwFoAUQ88UCGqXq0zOdRGzLsDYLAylJDkwDwYDVR0TAQH/BAUwAwEB
/zAKBggqhkjOPQQDAgNIADBFAiEAyJp/lq/js0Ctp1kcQvv51jqFooaRL9QCtMKp
dnpactMCIDZtG1MYVaOjG0TQJ/Fnko+krF95C11T456J/zYRKepk
-----END CERTIFICATE-----
"""

KEY_PEM = """-----BEGIN PRIVATE KEY-----
MIGHAgEAMBMGByqGSM49AgEGCCqGSM49AwEHBG0wawIBAQQgnnh/v2Tp4+6pu+O3
fD8olWgqGTD68ME7XoRPGBK1CMqhRANCAAQKGqFuD1fo+wOe05xJR0obV4OGwSyN
LMxoZ/7+NRd9muuTLc7ehRz/pSPolo6lE9tSkA53WedOsKbzHsVp41R6
-----END PRIVATE KEY-----
"""

_FINGERPRINT_RE = re.compile(r"a=fingerprint:sha-256 ([0-9A-F:]+)")


def _expected_fingerprint(pem: str) -> str:
    """SHA-256 of the certificate DER, stdlib-only (no cryptography dep)."""

    der = base64.b64decode(
        "".join(line for line in pem.strip().splitlines() if not line.startswith("-----"))
    )
    digest = hashlib.sha256(der).hexdigest()
    return ":".join(digest[i : i + 2] for i in range(0, len(digest), 2)).upper()


async def _forward(src: PeerConnection, dst: PeerConnection) -> None:
    """Drain ICE candidates from ``src`` into ``dst`` until gathering ends."""

    async for cand in src.ice_candidates():
        await dst.add_remote_candidate(cand.candidate, cand.mid)


@pytest.mark.asyncio
async def test_supplied_certificate_leaves_openssl_error_queue_empty() -> None:
    # Resolve OpenSSL through the extension so we inspect the same libcrypto it uses.
    crypto = ctypes.CDLL(_native.__file__)
    if not hasattr(crypto, "ERR_peek_error"):
        pytest.skip("Native extension does not expose OpenSSL")
    crypto.ERR_peek_error.restype = ctypes.c_ulong
    config = RTCConfiguration(certificate_pem=CERTIFICATE_PEM, key_pem=KEY_PEM)
    crypto.ERR_clear_error()
    async with PeerConnection(config):
        assert crypto.ERR_peek_error() == 0


@pytest.mark.asyncio
async def test_supplied_certificate_is_used_for_the_connection() -> None:
    config = RTCConfiguration(certificate_pem=CERTIFICATE_PEM, key_pem=KEY_PEM)
    async with PeerConnection(config) as offerer, PeerConnection() as answerer:
        channel = await offerer.create_data_channel("probe")
        offerer.spawn_task(_forward(offerer, answerer))
        answerer.spawn_task(_forward(answerer, offerer))

        offer = await offerer.set_local_description("offer")
        match = _FINGERPRINT_RE.search(offer.sdp)
        assert match, f"no fingerprint found in offer SDP:\n{offer.sdp}"
        assert match.group(1) == _expected_fingerprint(CERTIFICATE_PEM)

        await answerer.set_remote_description(offer.sdp, offer.type)
        answer = await answerer.set_local_description("answer")
        await offerer.set_remote_description(answer.sdp, answer.type)

        # The DTLS handshake only completes when the key matches the certificate.
        await asyncio.wait_for(channel.wait_open(), timeout=10.0)
