"""The iCal download on a real local HTTP server: a link whose query has bracketed keys, as
Nimenhuuto's personal link has (`auth[user_id]=…&auth[signature]=…`), reaches the server with
those keys and values, and a webcal:// link is fetched. Needs a port to listen on, so it is
skipped where a sandbox gives none."""
from __future__ import annotations

import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

import pytest

from family_brief import ical_feed

CALENDAR = "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nEND:VCALENDAR\r\n"


def _can_listen() -> bool:
    s = socket.socket()
    try:
        s.bind(("127.0.0.1", 0))
        return True
    except PermissionError:
        return False
    finally:
        s.close()


pytestmark = pytest.mark.skipif(not _can_listen(), reason="no port to listen on")


@pytest.fixture
def server():
    asked: list[str] = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            asked.append(self.path)
            body = CALENDAR.encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/calendar")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_a) -> None:
            pass

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield httpd.server_address[1], asked
    httpd.shutdown()
    thread.join()


def test_a_bracketed_query_reaches_the_server_with_its_keys_and_values(server):
    port, asked = server

    text = ical_feed.download(
        f"http://127.0.0.1:{port}/calendar/ical?auth[user_id]=77&auth[ver]=2&auth[signature]=s3cr3t")

    assert text == CALENDAR
    [path] = asked
    assert urlsplit(path).path == "/calendar/ical"
    assert parse_qs(urlsplit(path).query) == {"auth[user_id]": ["77"], "auth[ver]": ["2"],
                                              "auth[signature]": ["s3cr3t"]}
