"""The computer gets and renews its own certificate for its relay hostname (ADR 0062, #1261),
driven end to end on real sockets: the gateway's SNI forwarding (ops/gateway/agent_relay.py) with
a test computer connected through family_brief/agent_relay.py, and a fake ACME server
(tests/fake_acme.py) in Let's Encrypt's place, which validates TLS-ALPN-01 by connecting to the
hostname through the gateway, as Let's Encrypt will. No test reaches a real certificate authority.

The computer's ordinary TLS server, which serves agents, takes its certificate from the keeper;
an agent then sees the issued certificate through the gateway. Also: the key stays on the
computer, readable by its user only; renewal comes well before expiry, survives a restart, and
doesn't interrupt agents; a failure is kept where doctor can read it, with when to try again."""
from __future__ import annotations

import asyncio
import datetime
import importlib.util
import socket
import ssl
import stat
import sys
from pathlib import Path
from typing import Any

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import serialization
from family_brief import agent_relay as mac
from family_brief import relay_certificate as rc
from fake_acme import FakeAcme, b64
from test_agent_relay import QUESTION, FakeKeys, ask, connect, gateway, run

# The Agent Relay is Mac only for now (ADR 0062); the key's file modes need macOS or Linux.
pytestmark = pytest.mark.posix

ANSWER = b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nok"


@pytest.fixture
def acme() -> Any:
    server = FakeAcme().start()
    yield server
    server.stop()


class Computer:
    """A test computer: its connection to the gateway, its keeper, and its ordinary TLS server
    for agents, which uses the keeper's certificate."""

    def __init__(self, connection: Any, keeper: rc.Keeper) -> None:
        self.connection, self.keeper, self.host = connection, keeper, connection.host

    async def start(self) -> None:
        async def answer(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            await reader.read(65536)
            writer.write(ANSWER)
            await writer.drain()
            writer.close()

        self.server = await asyncio.start_server(answer, "127.0.0.1", 0, ssl=self.keeper.context)
        normal = self.server.sockets[0].getsockname()[:2]
        self.task = asyncio.create_task(self.connection.serve(self.keeper.route(normal)))

    async def stop(self) -> None:
        self.connection.close()
        await asyncio.wait_for(self.task, 5)
        self.server.close()


def keeper(folder: Path, acme: FakeAcme, **kw: Any) -> rc.Keeper:
    return rc.Keeper(folder, directory=acme.directory, poll=0.05, **kw)


def trusting(acme: FakeAcme) -> ssl.SSLContext:
    return ssl.create_default_context(cadata=acme.root_pem)


def issued(folder: Path) -> x509.Certificate:
    return x509.load_pem_x509_certificate((folder / rc.CERTIFICATE).read_bytes())


def test_the_computer_gets_a_certificate_for_its_relay_hostname_through_tls_alpn_01_via_the_gateway(
        tmp_path, acme):
    folder = tmp_path / "relay"

    async def scenario() -> None:
        relay = await gateway(tmp_path, FakeKeys())
        acme.validate_at = relay.sni_address  # Let's Encrypt reaches the name through the gateway
        computer = Computer(await connect(relay), keeper(folder, acme))
        await computer.start()

        status = await computer.keeper.renew_if_due(computer.host)

        assert acme.validated == [computer.host]
        assert status.host == computer.host and status.error is None
        shown, answer = await ask(relay, computer.host, trusting(acme), QUESTION)
        cert = x509.load_der_x509_certificate(shown)
        assert cert.issuer == x509.load_pem_x509_certificate(acme.root_pem.encode()).subject
        assert cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value \
            .get_values_for_type(x509.DNSName) == [computer.host]
        assert status.expires == cert.not_valid_after_utc
        assert answer == ANSWER
        await computer.stop()
        await relay.stop()

    run(scenario)


def test_the_key_stays_on_the_computer_readable_by_its_user_only(tmp_path, acme):
    folder = tmp_path / "relay"

    async def scenario() -> None:
        relay = await gateway(tmp_path, FakeKeys())
        acme.validate_at = relay.sni_address
        computer = Computer(await connect(relay), keeper(folder, acme))
        await computer.start()
        await computer.keeper.renew_if_due(computer.host)
        await computer.stop()
        await relay.stop()

    run(scenario)
    key = serialization.load_pem_private_key((folder / rc.KEY).read_bytes(), None)
    assert issued(folder).public_key() == key.public_key()
    private = key.private_numbers().private_value.to_bytes(32)
    der = key.private_bytes(serialization.Encoding.DER, serialization.PrivateFormat.PKCS8,
                            serialization.NoEncryption())
    for body in acme.bodies:  # only the CSR's public key went out, never the private one
        assert b64(private).encode() not in body and b64(der).encode() not in body
        assert b"PRIVATE" not in body
    assert stat.S_IMODE(folder.stat().st_mode) == 0o700
    for f in folder.iterdir():
        assert stat.S_IMODE(f.stat().st_mode) == 0o600, f.name


def test_renewal_comes_well_before_expiry_survives_a_restart_and_agents_keep_connecting(
        tmp_path, acme):
    folder = tmp_path / "relay"
    real = datetime.datetime.now(datetime.UTC)
    seen_during_renewal: list[bytes] = []

    async def scenario() -> None:
        relay = await gateway(tmp_path, FakeKeys())
        acme.validate_at = relay.sni_address
        computer = Computer(await connect(relay), keeper(folder, acme))
        await computer.start()
        await computer.keeper.renew_if_due(computer.host)
        first = issued(folder)
        await computer.stop()

        # The computer restarts: a new keeper reads what's on disk and leaves a fresh certificate.
        for days in (0, 59):
            later = keeper(folder, acme, now=lambda d=days: real + datetime.timedelta(days=d))
            status = await later.renew_if_due(computer.host)
            assert acme.orders == 1 and status.expires == first.not_valid_after_utc

        # Two thirds into its 90 days it renews, while an agent connecting meanwhile still gets
        # the old certificate: the challenge doesn't take over the agents' connections.
        def agent_meanwhile(host: str) -> None:
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE
            with socket.create_connection(relay.sni_address, timeout=5) as raw, \
                    ctx.wrap_socket(raw, server_hostname=host) as tls:
                seen_during_renewal.append(tls.getpeercert(binary_form=True))

        acme.before_validation = agent_meanwhile
        restarted = Computer(await connect(relay),
                             keeper(folder, acme, now=lambda: real + datetime.timedelta(days=61)))
        await restarted.start()
        status = await restarted.keeper.renew_if_due(restarted.host)
        second = issued(folder)

        assert acme.orders == 2 and second.serial_number != first.serial_number
        assert status.expires == second.not_valid_after_utc and status.error is None
        assert seen_during_renewal == [first.public_bytes(serialization.Encoding.DER)]
        shown, _ = await ask(relay, restarted.host, trusting(acme))
        assert shown == second.public_bytes(serialization.Encoding.DER)  # served at once
        await restarted.stop()
        await relay.stop()

    run(scenario)


def test_a_failure_is_kept_for_doctor_with_when_to_try_again_which_a_restart_respects(
        tmp_path, acme):
    folder = tmp_path / "relay"
    real = datetime.datetime.now(datetime.UTC)

    async def scenario() -> None:
        relay = await gateway(tmp_path, FakeKeys())
        acme.validate_at = relay.sni_address
        connection = await connect(relay)
        host = connection.host
        connection.close()  # the computer drops off: Let's Encrypt can't reach it

        status = await keeper(folder, acme).renew_if_due(host)

        assert status.expires is None and status.kind == "challenge"
        assert host in status.error
        assert status.next_try is not None and status.next_try > real + datetime.timedelta(minutes=50)
        assert rc.read_status(folder) == status  # what doctor will read
        assert not (folder / rc.KEY).exists()

        # After a restart nothing is asked before the time to try again, even when connected...
        computer = Computer(await connect(relay), keeper(folder, acme))
        await computer.start()
        assert (await computer.keeper.renew_if_due(host)).kind == "challenge"
        assert acme.orders == 1
        await computer.stop()
        # ...and then it gets one, and the failure is cleared.
        computer = Computer(await connect(relay),
                            keeper(folder, acme, now=lambda: real + datetime.timedelta(hours=2)))
        await computer.start()
        status = await computer.keeper.renew_if_due(host)
        assert status.error is None and status.kind is None and status.next_try is None
        assert status.expires is not None and acme.validated == [host]
        await computer.stop()
        await relay.stop()

    run(scenario)


def test_repeated_failures_back_off_to_once_a_day(tmp_path, acme):
    folder = tmp_path / "relay"
    real = datetime.datetime.now(datetime.UTC)
    acme.fail_validation = True

    async def scenario() -> None:
        waits = []
        now = real
        for _ in range(8):
            status = await keeper(folder, acme, now=lambda n=now: n).renew_if_due("x.relay.example")
            waits.append(status.next_try - now)
            now = status.next_try
        assert waits[0] == datetime.timedelta(hours=1)
        assert waits == sorted(waits) and waits[-1] == datetime.timedelta(hours=24)
        assert acme.orders == 8

    run(scenario)


def test_an_unreachable_certificate_authority_is_reported_as_such(tmp_path):
    closed = socket.socket()
    closed.bind(("127.0.0.1", 0))
    port = closed.getsockname()[1]
    closed.close()

    async def scenario() -> None:
        status = await rc.Keeper(tmp_path / "relay", directory=f"http://127.0.0.1:{port}/directory") \
            .renew_if_due("x.relay.example")
        assert status.kind == "unreachable" and status.next_try is not None

    run(scenario)


def test_a_new_relay_hostname_gets_its_own_certificate(tmp_path, acme):
    folder = tmp_path / "relay"

    async def scenario() -> None:
        relay = await gateway(tmp_path, FakeKeys())
        acme.validate_at = relay.sni_address
        computer = Computer(await connect(relay), keeper(folder, acme))
        await computer.start()
        await computer.keeper.renew_if_due(computer.host)
        await computer.stop()
        (tmp_path / "state" / "relay-hosts.json").unlink()  # the gateway gave it a new name
        await relay.stop()
        relay = await gateway(tmp_path, FakeKeys())
        acme.validate_at = relay.sni_address
        computer = Computer(await connect(relay), keeper(folder, acme))
        await computer.start()

        status = await computer.keeper.renew_if_due(computer.host)

        assert status.host == computer.host and len(set(acme.validated)) == 2
        await computer.stop()
        await relay.stop()

    run(scenario)


def test_keep_gets_the_certificate_and_keeps_going_until_stopped(tmp_path, acme):
    folder = tmp_path / "relay"

    async def scenario() -> None:
        relay = await gateway(tmp_path, FakeKeys())
        acme.validate_at = relay.sni_address
        computer = Computer(await connect(relay), keeper(folder, acme))
        await computer.start()

        keeping = asyncio.create_task(computer.keeper.keep(computer.host))
        while rc.read_status(folder).expires is None:
            assert not keeping.done()
            await asyncio.sleep(0.05)
        await asyncio.sleep(0.2)
        assert not keeping.done() and acme.orders == 1  # waits for renewal, doesn't loop
        keeping.cancel()
        with pytest.raises(asyncio.CancelledError):
            await keeping
        await computer.stop()
        await relay.stop()

    run(scenario)


def test_without_the_cryptography_package_it_says_so_for_doctor(tmp_path, monkeypatch):
    blocker = importlib.util.module_from_spec(importlib.util.spec_from_file_location(
        "no_google", Path(__file__).parents[1] / "no_google" / "sitecustomize.py"))
    blocker.__spec__.loader.exec_module(blocker)
    for name in list(sys.modules):
        if name.split(".")[0] == "cryptography":
            monkeypatch.delitem(sys.modules, name)
    monkeypatch.setattr(sys, "meta_path", [blocker.Blocker(), *sys.meta_path])

    status = asyncio.run(rc.Keeper(tmp_path / "relay").renew_if_due("x.relay.example"))

    assert status.kind == "unavailable" and "cryptography" in status.error
    assert rc.read_status(tmp_path / "relay") == status


def test_only_https_reaches_a_certificate_authority_off_this_computer():
    with pytest.raises(rc.CertificateError):
        rc.Keeper(Path("/nonexistent"), directory="http://acme.example/directory")
    assert rc.Keeper(Path("/nonexistent")).directory == rc.LETS_ENCRYPT
    assert rc.LETS_ENCRYPT.startswith("https://acme-v02.api.letsencrypt.org/")


def test_mac_side_reads_the_client_hello_name_and_alpn():
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.set_alpn_protocols(["acme-tls/1"])
    incoming, outgoing = ssl.MemoryBIO(), ssl.MemoryBIO()
    tls = ctx.wrap_bio(incoming, outgoing, server_hostname="k3f9x2.relay.example")
    with pytest.raises(ssl.SSLWantReadError):
        tls.do_handshake()
    assert mac.client_hello(outgoing.read()) == ("k3f9x2.relay.example", ["acme-tls/1"])
    assert mac.client_hello(b"\x16\x03\x01\x00") == (None, [])
