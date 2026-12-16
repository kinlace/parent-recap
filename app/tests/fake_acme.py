"""A fake ACME server (RFC 8555) on 127.0.0.1, in the role Let's Encrypt plays for the Agent
Relay's certificates (ADR 0062, #1261), so no test reaches a real certificate authority.

It checks what Let's Encrypt checks: each request's JWS signature (ES256) under the account's key,
its nonce and URL; and it validates TLS-ALPN-01 (RFC 8737) for real: it opens a TLS connection to
`validate_at` (the gateway's SNI listener) with the order's hostname as SNI and `acme-tls/1` as
the only ALPN protocol, and accepts only a self-signed certificate for exactly that name with the
critical acmeIdentifier extension holding the SHA-256 of the key authorization. On finalize it
checks the CSR's signature and name and issues a certificate from its own CA, `root_pem`.

`bodies` keeps every request body it was sent, `validated` each hostname it validated, and
`orders` counts new orders. `fail_validation` makes every challenge fail; `before_validation`
runs (in the server's thread) just before it validates, as a hook for what an agent sees then.
"""
from __future__ import annotations

import base64
import datetime
import hashlib
import json
import secrets
import socket
import ssl
import threading
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from cryptography import x509
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature
from cryptography.x509.oid import NameOID, ObjectIdentifier

ACME_IDENTIFIER = ObjectIdentifier("1.3.6.1.5.5.7.1.31")


def b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def jwk_key(jwk: dict) -> ec.EllipticCurvePublicKey:
    assert jwk["kty"] == "EC" and jwk["crv"] == "P-256"
    return ec.EllipticCurvePublicNumbers(int.from_bytes(unb64(jwk["x"])),
                                         int.from_bytes(unb64(jwk["y"])), ec.SECP256R1()).public_key()


def thumbprint(jwk: dict) -> str:
    fields = {k: jwk[k] for k in ("crv", "kty", "x", "y")}
    return b64(hashlib.sha256(json.dumps(fields, separators=(",", ":"), sort_keys=True).encode()).digest())


class Problem(Exception):
    def __init__(self, kind: str, detail: str, status: int = 400) -> None:
        super().__init__(detail)
        self.kind, self.detail, self.status = kind, detail, status


class FakeAcme:
    def __init__(self, lifetime: datetime.timedelta = datetime.timedelta(days=90)) -> None:
        self.lifetime = lifetime
        self.validate_at: tuple[str, int] | None = None
        self.fail_validation = False
        self.before_validation: Callable[[str], None] | None = None
        self.bodies: list[bytes] = []
        self.validated: list[str] = []
        self.orders = 0
        self.nonces: set[str] = set()
        self.accounts: dict[str, dict] = {}  # account URL: jwk
        self.by_thumbprint: dict[str, str] = {}
        self.objects: dict[str, dict[str, Any]] = {}
        self.lock = threading.Lock()
        self.ca_key = ec.generate_private_key(ec.SECP256R1())
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Fake ACME root")])
        now = datetime.datetime.now(datetime.UTC)
        self.ca = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
                   .public_key(self.ca_key.public_key()).serial_number(x509.random_serial_number())
                   .not_valid_before(now - datetime.timedelta(days=1))
                   .not_valid_after(now + datetime.timedelta(days=3650))
                   .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
                   .add_extension(x509.KeyUsage(False, False, False, False, False, True, True, False,
                                                False), critical=True)
                   .add_extension(x509.SubjectKeyIdentifier.from_public_key(self.ca_key.public_key()),
                                  critical=False)
                   .sign(self.ca_key, hashes.SHA256()))
        self.root_pem = self.ca.public_bytes(serialization.Encoding.PEM).decode()
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    @property
    def base(self) -> str:
        return f"http://127.0.0.1:{self.server.server_address[1]}"

    @property
    def directory(self) -> str:
        return self.base + "/directory"

    def start(self) -> "FakeAcme":
        self.thread.start()
        return self

    def stop(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    # ── Requests

    def nonce(self) -> str:
        value = secrets.token_urlsafe(16)
        with self.lock:
            self.nonces.add(value)
        return value

    def verify(self, url: str, body: bytes) -> tuple[dict, dict | None, str | None]:
        """The protected header, the payload (None for POST-as-GET) and the account URL (None
        for a request signed with a jwk). Raises Problem for anything Let's Encrypt refuses."""
        jws = json.loads(body)
        header = json.loads(unb64(jws["protected"]))
        if header.get("alg") != "ES256":
            raise Problem("badSignatureAlgorithm", "only ES256 here")
        with self.lock:
            if header.get("nonce") not in self.nonces:
                raise Problem("badNonce", "unknown nonce")
            self.nonces.discard(header["nonce"])
        if header.get("url") != url:
            raise Problem("unauthorized", "the url in the header isn't the request's")
        if ("jwk" in header) == ("kid" in header):
            raise Problem("malformed", "exactly one of jwk and kid")
        account = header.get("kid")
        if account is not None and account not in self.accounts:
            raise Problem("accountDoesNotExist", "no such account", 400)
        jwk = header["jwk"] if account is None else self.accounts[account]
        signature = unb64(jws["signature"])
        if len(signature) != 64:
            raise Problem("malformed", "an ES256 signature is 64 bytes")
        try:
            jwk_key(jwk).verify(encode_dss_signature(int.from_bytes(signature[:32]),
                                                     int.from_bytes(signature[32:])),
                                f"{jws['protected']}.{jws['payload']}".encode(),
                                ec.ECDSA(hashes.SHA256()))
        except InvalidSignature:
            raise Problem("unauthorized", "the signature doesn't verify", 403) from None
        payload = json.loads(unb64(jws["payload"])) if jws["payload"] else None
        return header, payload, account

    def handle(self, path: str, body: bytes) -> tuple[int, dict | str, dict[str, str]]:
        url = self.base + path
        header, payload, account = self.verify(url, body)
        if path == "/new-account":
            jwk = header.get("jwk")
            if jwk is None:
                raise Problem("malformed", "new-account takes a jwk")
            if not (payload or {}).get("termsOfServiceAgreed"):
                raise Problem("userActionRequired", "agree to the terms")
            existing = self.by_thumbprint.get(thumbprint(jwk))
            if existing:
                return 200, {"status": "valid"}, {"Location": existing}
            location = f"{self.base}/account/{len(self.accounts) + 1}"
            self.accounts[location] = jwk
            self.by_thumbprint[thumbprint(jwk)] = location
            return 201, {"status": "valid"}, {"Location": location}
        if account is None:
            raise Problem("malformed", "this request takes a kid")
        if path == "/new-order":
            (identifier,) = payload["identifiers"]
            assert identifier["type"] == "dns"
            self.orders += 1
            n = self.orders
            token = secrets.token_urlsafe(32)
            host = identifier["value"]
            self.objects[f"/authz/{n}"] = {
                "status": "pending", "identifier": identifier, "account": account,
                "challenges": [
                    {"type": "http-01", "url": f"{self.base}/challenge/{n}/http",
                     "token": secrets.token_urlsafe(32), "status": "pending"},
                    {"type": "tls-alpn-01", "url": f"{self.base}/challenge/{n}",
                     "token": token, "status": "pending"}]}
            self.objects[f"/order/{n}"] = {
                "status": "pending", "identifiers": [identifier], "host": host, "account": account,
                "authorizations": [f"{self.base}/authz/{n}"],
                "finalize": f"{self.base}/finalize/{n}"}
            return 201, self.public(f"/order/{n}"), {"Location": f"{self.base}/order/{n}"}
        if path.startswith("/challenge/") and not path.endswith("/http"):
            n = path.rsplit("/", 1)[1]
            authz, order = self.objects[f"/authz/{n}"], self.objects[f"/order/{n}"]
            challenge = authz["challenges"][1]
            authz["status"] = challenge["status"] = "processing"
            threading.Thread(target=self._validate, args=(authz, order, challenge),
                             daemon=True).start()
            return 200, {k: v for k, v in challenge.items()}, {}
        if path.startswith("/finalize/"):
            n = path.rsplit("/", 1)[1]
            order = self.objects[f"/order/{n}"]
            if order["status"] != "ready":
                raise Problem("orderNotReady", f"the order is {order['status']}", 403)
            csr = x509.load_der_x509_csr(unb64(payload["csr"]))
            if not csr.is_signature_valid:
                raise Problem("badCSR", "the CSR's signature doesn't verify")
            names = csr.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
            if names.get_values_for_type(x509.DNSName) != [order["host"]]:
                raise Problem("badCSR", "the CSR names another host")
            order["status"] = "processing"
            order["pem"] = self.issue(csr, order["host"])
            order["certificate"] = f"{self.base}/certificate/{n}"
            return 200, self.public(f"/order/{n}"), {"Location": f"{self.base}/order/{n}"}
        if path.startswith("/certificate/"):
            order = self.objects["/order/" + path.rsplit("/", 1)[1]]
            return 200, order["pem"] + self.root_pem, {"Content-Type": "application/pem-certificate-chain"}
        if path in self.objects:  # POST-as-GET of an order or authorization
            obj = self.objects[path]
            if obj["account"] != account:
                raise Problem("unauthorized", "not this account's", 403)
            if path.startswith("/order/") and obj["status"] == "processing":
                obj["status"] = "valid"  # one poll sees it processing
                return 200, {**self.public(path), "status": "processing"}, {"Retry-After": "0"}
            return 200, self.public(path), {}
        raise Problem("malformed", f"no {path}", 404)

    def public(self, path: str) -> dict:
        return {k: v for k, v in self.objects[path].items() if k not in ("account", "host", "pem")}

    # ── TLS-ALPN-01 and issuing

    def _validate(self, authz: dict, order: dict, challenge: dict) -> None:
        host = authz["identifier"]["value"]
        if self.before_validation is not None:
            self.before_validation(host)
        ok = not self.fail_validation and self._check(host, challenge["token"], authz["account"])
        challenge["status"] = authz["status"] = "valid" if ok else "invalid"
        if ok:
            self.validated.append(host)
            order["status"] = "ready"
        else:
            challenge["error"] = {"type": "urn:ietf:params:acme:error:connection",
                                  "detail": "no TLS-ALPN-01 answer for " + host}
            order["status"] = "invalid"

    def _check(self, host: str, token: str, account: str) -> bool:
        if self.validate_at is None:
            return False
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE
        ctx.set_alpn_protocols(["acme-tls/1"])
        try:
            with socket.create_connection(self.validate_at, timeout=5) as raw, \
                    ctx.wrap_socket(raw, server_hostname=host) as tls:
                if tls.selected_alpn_protocol() != "acme-tls/1":
                    return False
                cert = x509.load_der_x509_certificate(tls.getpeercert(binary_form=True))
        except (OSError, ssl.SSLError):
            return False
        names = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
        if names.get_values_for_type(x509.DNSName) != [host]:
            return False
        try:
            ext = cert.extensions.get_extension_for_oid(ACME_IDENTIFIER)
        except x509.ExtensionNotFound:
            return False
        authorization = f"{token}.{thumbprint(self.accounts[account])}".encode()
        return ext.critical and ext.value.value == b"\x04\x20" + hashlib.sha256(authorization).digest()

    def issue(self, csr: x509.CertificateSigningRequest, host: str) -> str:
        now = datetime.datetime.now(datetime.UTC)
        cert = (x509.CertificateBuilder().subject_name(x509.Name([]))
                .issuer_name(self.ca.subject).public_key(csr.public_key())
                .serial_number(x509.random_serial_number())
                .not_valid_before(now - datetime.timedelta(minutes=1))
                .not_valid_after(now + self.lifetime)
                .add_extension(x509.SubjectAlternativeName([x509.DNSName(host)]), critical=True)
                .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(
                    self.ca_key.public_key()), critical=False)
                .add_extension(x509.ExtendedKeyUsage([x509.oid.ExtendedKeyUsageOID.SERVER_AUTH]),
                               critical=False)
                .sign(self.ca_key, hashes.SHA256()))
        return cert.public_bytes(serialization.Encoding.PEM).decode()

    def _handler(self) -> type[BaseHTTPRequestHandler]:
        acme = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_a: Any) -> None:
                pass

            def _send(self, status: int, body: dict | str, headers: dict[str, str]) -> None:
                data = body.encode() if isinstance(body, str) else json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Replay-Nonce", acme.nonce())
                self.send_header("Content-Type", headers.pop("Content-Type", "application/json"))
                for name, value in headers.items():
                    self.send_header(name, value)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(data)

            def do_HEAD(self) -> None:
                self._send(200, "", {})

            def do_GET(self) -> None:
                if self.path == "/directory":
                    self._send(200, {"newNonce": acme.base + "/new-nonce",
                                     "newAccount": acme.base + "/new-account",
                                     "newOrder": acme.base + "/new-order",
                                     "meta": {"termsOfService": acme.base + "/terms"}}, {})
                else:
                    self._send(405 if self.path != "/new-nonce" else 204, "", {})

            def do_POST(self) -> None:
                body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
                acme.bodies.append(body)
                try:
                    if self.headers.get("Content-Type") != "application/jose+json":
                        raise Problem("malformed", "not application/jose+json", 415)
                    status, answer, headers = acme.handle(self.path, body)
                except Problem as p:
                    status, headers = p.status, {"Content-Type": "application/problem+json"}
                    answer = {"type": "urn:ietf:params:acme:error:" + p.kind, "detail": p.detail}
                self._send(status, answer, headers)

        return Handler
