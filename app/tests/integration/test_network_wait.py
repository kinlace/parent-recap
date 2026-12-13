"""`family_brief.run.wait_for_network`, which holds a run that starts as the computer wakes until
the network is back (#1207). Callers' tests fake it in conftest.py's harness.

The outside edges are faked: the connection to the probe host, and the clock."""
from __future__ import annotations

import socket

import pytest

from family_brief import run


class Network:
    """A network that comes back `up_after` seconds into the wait, on a clock that the wait's
    sleeps move on."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, up_after: float) -> None:
        self.now = 0.0
        self.up_after = up_after
        self.connected_at: float | None = None
        monkeypatch.setattr(run.time, "time", lambda: self.now)
        monkeypatch.setattr(run.time, "sleep", self.sleep)
        monkeypatch.setattr(socket, "create_connection", self.connect)

    def sleep(self, seconds: float) -> None:
        self.now += seconds

    def connect(self, address, timeout=None):
        if self.now < self.up_after:
            raise socket.gaierror(8, "nodename nor servname provided, or not known")
        self.connected_at = self.now
        return socket.socket()


def test_a_network_that_takes_minutes_to_come_back_is_waited_for(monkeypatch):
    # A Mac woken from sleep whose Wi-Fi took four minutes: every networked Source read before
    # it was back failed (#1207).
    network = Network(monkeypatch, up_after=4 * 60)
    run.wait_for_network(probe_host="api.example")
    assert network.connected_at is not None and network.connected_at < 5 * 60


def test_a_network_that_never_comes_back_holds_the_run_five_minutes_at_most(monkeypatch):
    network = Network(monkeypatch, up_after=float("inf"))
    run.wait_for_network(probe_host="api.example")
    assert network.connected_at is None
    assert 5 * 60 <= network.now <= 5 * 60 + 8  # the last pause, 8 s at most, may pass the limit
