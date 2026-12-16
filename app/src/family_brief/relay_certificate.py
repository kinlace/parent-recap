"""The computer's own certificate for its relay hostname (ADR 0062, #1261): got and renewed from
Let's Encrypt with ACME (RFC 8555) and the TLS-ALPN-01 challenge (RFC 8737), whose check arrives
as a TLS connection to the hostname, which the gateway forwards by SNI over the computer's
connection like any agent's (agent_relay.py). The key is made here and never leaves the computer:
Let's Encrypt gets only a CSR. The gateway needs no plain-HTTP route and no DNS credentials.

`Keeper.route` gives `Connection.serve` the address for each forwarded stream: the challenge's own
TLS server while one is pending and the ClientHello asks for `acme-tls/1`, otherwise the
computer's ordinary TLS server, which serves agents with `Keeper.context`. A renewal reloads that
context, so new connections get the new certificate at once and agents connecting during a
renewal are never sent to the challenge.

Everything is kept in ~/.family/relay/, a folder only this Mac account can open, each file
readable by it only: the ACME account key, the certificate's key and chain, and certificate.json,
the state doctor reads (`read_status`): the hostname, the expiry, and the last failure with when
to try again, so a restart neither forgets a failure nor asks Let's Encrypt again too soon.
A certificate is renewed once two thirds of its lifetime has passed (30 days before a 90-day
certificate expires, as Let's Encrypt recommends), which also holds as lifetimes get shorter.

Needs `cryptography`, which a default install leaves out (google_packages.py); it is imported
here only, and nothing runs this unless the Agent Relay is turned on, which is off by default.
"""
from __future__ import annotations

import asyncio
import base64
import contextlib
import datetime
import hashlib
import ipaddress
import json
import os
import shutil
import ssl
import tempfile
import time
from collections.abc import AsyncIterator, Callable
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import requests

from .agent_relay import Address, client_hello

LETS_ENCRYPT = "https://acme-v02.api.letsencrypt.org/directory"
ALPN = "acme-tls/1"
ACME_IDENTIFIER = "1.3.6.1.5.5.7.1.31"  # RFC 8737's id-pe-acmeIdentifier

ACCOUNT = "account.key"
KEY = "certificate.key"
CERTIFICATE = "certificate.pem"
STATUS = "certificate.json"

TIMEOUT = 30.0  # each request to the certificate authority
PATIENCE = 120.0  # for a check or an order to finish
RENEW_AFTER = 2 / 3  # of the certificate's lifetime
FIRST_WAIT = datetime.timedelta(hours=1)
LONGEST_WAIT = datetime.timedelta(hours=24)
CHECK_EVERY = 3600.0  # how often `keep` looks, at most
USER_AGENT = "parent-recap-relay"


def folder() -> Path:
    return Path.home() / ".family" / "relay"


class CertificateError(Exception):
    """Getting the certificate failed. `kind` says how, for doctor: unreachable (the certificate
    authority couldn't be reached), challenge (its check couldn't reach this computer through the
    gateway), rate_limited, or refused (any other answer it gave). A Status can also say
    unavailable: the cryptography package isn't installed."""

    def __init__(self, kind: str, message: str, retry_after: float | None = None) -> None:
        super().__init__(message)
        self.kind, self.retry_after = kind, retry_after


@dataclass(frozen=True)
class Status:
    """What doctor shows about the certificate (certificate.json)."""

    host: str | None = None
    expires: datetime.datetime | None = None
    error: str | None = None
    kind: str | None = None
    next_try: datetime.datetime | None = None
    failures: int = 0

    def to_json(self) -> str:
        data = asdict(self)
        for name in ("expires", "next_try"):
            data[name] = data[name].isoformat() if data[name] else None
        return json.dumps(data, indent=2) + "\n"

    @classmethod
    def from_json(cls, text: str) -> "Status":
        data = json.loads(text)
        for name in ("expires", "next_try"):
            data[name] = datetime.datetime.fromisoformat(data[name]) if data.get(name) else None
        return cls(**{k: data.get(k) for k in cls.__dataclass_fields__ if k in data})


def read_status(where: Path | None = None) -> Status:
    """The certificate's state as last kept, or an empty Status when there is none yet."""
    try:
        return Status.from_json(((where or folder()) / STATUS).read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return Status()


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _now() -> datetime.datetime:
    return datetime.datetime.now(datetime.UTC)


def _loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


# ── ACME, over requests (run in a thread)


class _Acme:
    def __init__(self, directory: str, key: Any) -> None:
        from cryptography.hazmat.primitives.asymmetric import ec

        self.key = key
        numbers = key.public_key().public_numbers()
        self.jwk = {"crv": "P-256", "kty": "EC", "x": _b64(numbers.x.to_bytes(32)),
                    "y": _b64(numbers.y.to_bytes(32))}
        self.ecdsa = ec.ECDSA
        self.session = requests.Session()
        self.session.headers["User-Agent"] = USER_AGENT
        self.kid: str | None = None
        self.nonce: str | None = None
        self.urls = self._answer(self.session.get, directory).json()

    def _answer(self, call: Callable[..., requests.Response], url: str,
                **kw: Any) -> requests.Response:
        try:
            response = call(url, timeout=TIMEOUT, **kw)
        except requests.RequestException as e:
            raise CertificateError("unreachable", "couldn't reach the certificate authority "
                                   f"({e.__class__.__name__})") from None
        if "Replay-Nonce" in response.headers:
            self.nonce = response.headers["Replay-Nonce"]
        return response

    def thumbprint(self) -> str:
        return _b64(hashlib.sha256(json.dumps(self.jwk, separators=(",", ":"), sort_keys=True)
                                   .encode()).digest())

    def post(self, url: str, payload: dict | None, retried: bool = False) -> requests.Response:
        """A signed POST (POST-as-GET when `payload` is None). Raises CertificateError for an
        error answer, after trying a refused nonce once more as RFC 8555 asks."""
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature

        if self.nonce is None:
            self._answer(self.session.head, self.urls["newNonce"])
        header: dict[str, Any] = {"alg": "ES256", "nonce": self.nonce, "url": url}
        header.update({"kid": self.kid} if self.kid else {"jwk": self.jwk})
        self.nonce = None
        protected = _b64(json.dumps(header).encode())
        body = "" if payload is None else _b64(json.dumps(payload).encode())
        r, s = decode_dss_signature(self.key.sign(f"{protected}.{body}".encode(),
                                                  self.ecdsa(hashes.SHA256())))
        response = self._answer(
            self.session.post, url,
            data=json.dumps({"protected": protected, "payload": body,
                             "signature": _b64(r.to_bytes(32) + s.to_bytes(32))}),
            headers={"Content-Type": "application/jose+json"})
        if response.status_code < 400:
            return response
        try:
            problem = response.json()
        except ValueError:
            problem = {}
        kind = str(problem.get("type", "")).rsplit(":", 1)[-1]
        if kind == "badNonce" and not retried:
            return self.post(url, payload, retried=True)
        detail = problem.get("detail") or f"answered {response.status_code}"
        if kind == "rateLimited":
            raise CertificateError("rate_limited", f"the certificate authority's limit: {detail}",
                                   _retry_after(response))
        raise CertificateError("refused", f"the certificate authority refused: {detail}")

    def register(self) -> None:
        response = self.post(self.urls["newAccount"], {"termsOfServiceAgreed": True})
        self.kid = response.headers["Location"]


def _retry_after(response: requests.Response) -> float | None:
    try:
        return float(response.headers.get("Retry-After", ""))
    except ValueError:
        return None


# ── The keeper


class Keeper:
    """Gets and renews the certificate for one relay hostname, in `where` (default
    ~/.family/relay). `directory` is the ACME server: Let's Encrypt's production one unless a
    test or a maintainer names another; plain http only to this computer."""

    def __init__(self, where: Path | None = None, directory: str = LETS_ENCRYPT, *,
                 now: Callable[[], datetime.datetime] = _now, poll: float = 2.0) -> None:
        url = urlsplit(directory)
        if not (url.scheme == "https" or (url.scheme == "http" and _loopback(url.hostname or ""))):
            raise CertificateError("refused", "the certificate authority's address must be https")
        self.folder = where or folder()
        self.directory, self.now, self.poll = directory, now, poll
        self.pending: dict[str, Address] = {}
        self.context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self.context.minimum_version = ssl.TLSVersion.TLSv1_2
        if (self.folder / CERTIFICATE).exists() and (self.folder / KEY).exists():
            with contextlib.suppress(ssl.SSLError, OSError):
                self.context.load_cert_chain(self.folder / CERTIFICATE, self.folder / KEY)

    def route(self, normal: Address) -> Callable[[bytes], Address]:
        """For `Connection.serve`: the challenge's server for Let's Encrypt's check, `normal` for
        everything else."""
        def pick(record: bytes) -> Address:
            name, protocols = client_hello(record)
            if ALPN in protocols and name in self.pending:
                return self.pending[name]
            return normal
        return pick

    def status(self) -> Status:
        return read_status(self.folder)

    async def renew_if_due(self, host: str) -> Status:
        """Gets a certificate for `host` when there is none for it, or two thirds of its lifetime
        has passed; after a failure, not before the time it set to try again. Returns the state
        it kept."""
        now, kept = self.now(), self.status()
        try:
            import cryptography  # noqa: F401 - not in a default install
        except ImportError:
            return self._keep(Status(host, error="the cryptography package isn't installed",
                                     kind="unavailable"))
        current = self._current(host)
        if current is not None and now < _renew_at(current):
            return self._keep(Status(host, current.not_valid_after_utc))
        if kept.host == host and kept.next_try is not None and now < kept.next_try:
            return kept
        try:
            expires = await self._obtain(host)
        except CertificateError as e:
            failures = kept.failures + 1 if kept.host == host else 1
            wait = min(FIRST_WAIT * 2 ** (failures - 1), LONGEST_WAIT)
            if e.retry_after:
                wait = max(wait, datetime.timedelta(seconds=e.retry_after))
            return self._keep(Status(
                host, current.not_valid_after_utc if current and now < current.not_valid_after_utc
                else None, str(e), e.kind, now + wait, failures))
        return self._keep(Status(host, expires))

    async def keep(self, host: str) -> None:
        """Keeps the certificate for `host` current until cancelled: what the resident process
        runs (#1264)."""
        while True:
            status = await self.renew_if_due(host)
            current = self._current(host)
            due = status.next_try or (_renew_at(current) if current else self.now())
            await asyncio.sleep(min(max((due - self.now()).total_seconds(), 60.0), CHECK_EVERY))

    # Getting one

    async def _obtain(self, host: str) -> datetime.datetime:
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import ec
        from cryptography.x509.oid import NameOID

        self._prepare_folder()
        account_key = await asyncio.to_thread(self._account_key)
        acme = await asyncio.to_thread(_Acme, self.directory, account_key)
        await asyncio.to_thread(acme.register)
        response = await asyncio.to_thread(acme.post, acme.urls["newOrder"],
                                           {"identifiers": [{"type": "dns", "value": host}]})
        order, order_url = response.json(), response.headers["Location"]
        for authz_url in order["authorizations"]:
            authz = (await asyncio.to_thread(acme.post, authz_url, None)).json()
            if authz["status"] == "valid":
                continue
            challenge = next((c for c in authz.get("challenges", [])
                              if c.get("type") == "tls-alpn-01"), None)
            if challenge is None:
                raise CertificateError("refused", "the certificate authority offered no TLS-ALPN-01")
            authorization = f"{challenge['token']}.{acme.thumbprint()}"
            async with self._answering(host, hashlib.sha256(authorization.encode()).digest()):
                await asyncio.to_thread(acme.post, challenge["url"], {})
                authz = await self._wait(acme, authz_url, "challenge")
            if authz["status"] != "valid":
                detail = next((c.get("error", {}).get("detail") for c in authz.get("challenges", [])
                               if c.get("type") == "tls-alpn-01" and c.get("error")), None)
                raise CertificateError("challenge", f"the certificate authority's check couldn't "
                                       f"reach {host} through the gateway"
                                       + (f": {detail}" if detail else ""))
        key = ec.generate_private_key(ec.SECP256R1())
        csr = (x509.CertificateSigningRequestBuilder()
               .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, host)]))
               .add_extension(x509.SubjectAlternativeName([x509.DNSName(host)]), critical=False)
               .sign(key, hashes.SHA256()))
        await asyncio.to_thread(acme.post, order["finalize"],
                                {"csr": _b64(csr.public_bytes(serialization.Encoding.DER))})
        order = await self._wait(acme, order_url, "refused")
        if order["status"] != "valid" or not order.get("certificate"):
            raise CertificateError("refused", f"the certificate authority's order is {order['status']}")
        chain = (await asyncio.to_thread(acme.post, order["certificate"], None)).text
        try:
            leaf = x509.load_pem_x509_certificate(chain.encode())
        except ValueError:
            raise CertificateError("refused", "the certificate authority sent no certificate") from None
        if leaf.public_key() != key.public_key() or _names(leaf) != [host]:
            raise CertificateError("refused", "the certificate authority sent another certificate")
        self._write(KEY, key.private_bytes(serialization.Encoding.PEM,
                                           serialization.PrivateFormat.PKCS8,
                                           serialization.NoEncryption()))
        self._write(CERTIFICATE, chain.encode())
        self.context.load_cert_chain(self.folder / CERTIFICATE, self.folder / KEY)
        return leaf.not_valid_after_utc

    async def _wait(self, acme: _Acme, url: str, kind: str) -> dict:
        """The authorization or order at `url` once it is no longer pending or processing."""
        deadline = time.monotonic() + PATIENCE
        while True:
            response = await asyncio.to_thread(acme.post, url, None)
            answer = response.json()
            if answer.get("status") not in ("pending", "processing"):
                return answer
            if time.monotonic() > deadline:
                raise CertificateError(kind, "the certificate authority took too long")
            await asyncio.sleep(max(self.poll, min(_retry_after(response) or 0, 30.0)))

    @contextlib.asynccontextmanager
    async def _answering(self, host: str, digest: bytes) -> AsyncIterator[None]:
        """A TLS server that answers TLS-ALPN-01 for `host` with a throwaway self-signed
        certificate holding `digest`, routed to while the check runs."""
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import ec

        key = ec.generate_private_key(ec.SECP256R1())
        name = x509.Name([])
        start = datetime.datetime.now(datetime.UTC)
        cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
                .public_key(key.public_key()).serial_number(x509.random_serial_number())
                .not_valid_before(start - datetime.timedelta(minutes=5))
                .not_valid_after(start + datetime.timedelta(days=7))
                .add_extension(x509.SubjectAlternativeName([x509.DNSName(host)]), critical=False)
                .add_extension(x509.UnrecognizedExtension(x509.ObjectIdentifier(ACME_IDENTIFIER),
                                                          b"\x04\x20" + digest), critical=True)
                .sign(key, hashes.SHA256()))
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        context.set_alpn_protocols([ALPN])
        scratch = Path(tempfile.mkdtemp(dir=self.folder))  # 0700; load_cert_chain reads files
        try:
            (scratch / "c").write_bytes(cert.public_bytes(serialization.Encoding.PEM))
            (scratch / "k").write_bytes(key.private_bytes(serialization.Encoding.PEM,
                                                          serialization.PrivateFormat.PKCS8,
                                                          serialization.NoEncryption()))
            context.load_cert_chain(scratch / "c", scratch / "k")
        finally:
            shutil.rmtree(scratch, ignore_errors=True)

        async def handshake_only(_r: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            writer.close()

        server = await asyncio.start_server(handshake_only, "127.0.0.1", 0, ssl=context)
        self.pending[host] = server.sockets[0].getsockname()[:2]
        try:
            yield
        finally:
            self.pending.pop(host, None)
            server.close()

    # Keeping it

    def _current(self, host: str) -> Any:
        """The certificate on disk if it is for `host` and has its key, else None."""
        from cryptography import x509

        try:
            cert = x509.load_pem_x509_certificate((self.folder / CERTIFICATE).read_bytes())
        except (OSError, ValueError):
            return None
        if not (self.folder / KEY).exists() or _names(cert) != [host]:
            return None
        return cert

    def _account_key(self) -> Any:
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import ec

        path = self.folder / ACCOUNT
        if path.exists():
            return serialization.load_pem_private_key(path.read_bytes(), None)
        key = ec.generate_private_key(ec.SECP256R1())
        self._write(ACCOUNT, key.private_bytes(serialization.Encoding.PEM,
                                               serialization.PrivateFormat.PKCS8,
                                               serialization.NoEncryption()))
        return key

    def _keep(self, status: Status) -> Status:
        self._prepare_folder()
        self._write(STATUS, status.to_json().encode())
        return status

    def _prepare_folder(self) -> None:
        self.folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(self.folder, 0o700)

    def _write(self, name: str, data: bytes) -> None:
        """Writes `name` readable by this Mac account only, replacing it whole."""
        path = self.folder / name
        temporary = path.with_name(f".{name}.new")
        with open(os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "wb") as f:
            os.fchmod(f.fileno(), 0o600)
            f.write(data)
        os.replace(temporary, path)


def _names(cert: Any) -> list[str]:
    from cryptography import x509

    try:
        names = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    except x509.ExtensionNotFound:
        return []
    return names.get_values_for_type(x509.DNSName)


def _renew_at(cert: Any) -> datetime.datetime:
    return cert.not_valid_before_utc + (cert.not_valid_after_utc - cert.not_valid_before_utc) * RENEW_AFTER
