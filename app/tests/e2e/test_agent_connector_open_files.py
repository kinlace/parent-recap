"""The hosted Agent Connector's `open` for attachments and printouts (#1255, ADR 0063), driven
through main() by a test MCP client over stdio with the wilma CLI faked at the process boundary
(fake_sources.py). `open` of a news item lists the files it has on Wilma, each with a ref; `open`
of such a ref, or of a printout's ref from school_record, reads the file from Wilma now, a Live
Read within live_reads.py's limits: a text file or a PDF with text comes back as its text, through
the AI filter for agents (ADR 0056); another file as an embedded resource up to 5 MB; a larger one
as a note saying where in Wilma it is. The CLI saves a download in a folder; that folder is gone
when the call ends, nothing is archived, and no message is ever read from Wilma, which would mark
it read. NOW is Sunday 2026-09-27 21:00. All names, Wilmas and files are made up."""
from __future__ import annotations

import base64
import json
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
import time_machine

from conftest import NOW, msg
from test_agent_connector import Client, client  # noqa: F401 (fixture)
from test_agent_connector_open import (ARCHIVED_MESSAGE, ARCHIVED_NEWS, MIA_NUMBER, NEW_NEWS, NEWS_NOW, SCOPE,
                                       read_a_message, ref_of)
from test_agent_connector_school_record import session_saved
from test_wilma_hosted import one
from test_wilma_source import FIRST, MIA

from family_brief import held_back, run_lock
from family_brief.agent_connector import printout_reference
from family_brief.config import Config

MB = 1024 * 1024


def pdf(*lines: str) -> bytes:
    """A one-page PDF whose text is `lines`, as a school's letter or printout is made; with no lines,
    a page with no text, as a scanned letter is."""
    def literal(line: str) -> bytes:
        return b"(" + line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)").encode("cp1252") + b")"
    text = b" ".join(literal(line) + b" Tj 0 -16 Td" for line in lines)
    content = b"BT /F1 12 Tf 72 720 Td " + text + b" ET" if lines else b"0 0 0 rg 72 72 100 100 re f"
    objects = [b"<< /Type /Catalog /Pages 2 0 R >>",
               b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
               b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 4 0 R >> >> "
               b"/Contents 5 0 R >>",
               b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
               b"<< /Length %d >>\nstream\n" % len(content) + content + b"\nendstream"]
    out, offsets = b"%PDF-1.4\n", []
    for n, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % n + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    out += b"".join(b"%010d 00000 n \n" % o for o in offsets)
    return out + b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objects) + 1, xref)


TRIP_LETTER = pdf("Retkikirje: Nuuksio perjantaina.", "Lisatietoja antaa Rehtori Laine, puh. 040 765 4321.")
PNG = b"\x89PNG\r\n\x1a\n" + bytes(range(256)) * 4
REPORT_CARD = {"id": "24719", "title": "Lukuvuositodistus 2025–2026", "path": "/!1001/printouts/24719.pdf"}
SUPPORT_LETTER = {"id": "24722", "title": "Tiedote huoltajalle", "path": "/!1001/printouts/24722.pdf"}
PLAN = {"id": "24721", "title": "Oppimissuunnitelma", "path": "/!1001/printouts/24721.pdf"}
PRINTOUTS = {"students": [{"student": MIA, "printouts": [REPORT_CARD, SUPPORT_LETTER, PLAN]}]}

# The news item's resources as `wilma news read` gives them: two files on Wilma and a link elsewhere.
RESOURCES = [
    {"id": "resource-1", "label": "Retkikirje.pdf", "url": f"{FIRST['url']}/news/77/files/1",
     "authContext": "wilma", "fileName": "Retkikirje.pdf"},
    {"id": "resource-2", "label": "Kartta", "url": f"{FIRST['url']}/news/77/files/2", "authContext": "wilma"},
    {"id": "resource-3", "label": "Nuuksion kansallispuisto", "url": "https://www.nationalparks.fi/nuuksio",
     "authContext": "external"},
]


class Files:
    """What Wilma has to download now: each file by the CLI command that downloads it (`news <id>
    download <resource>` or `printouts <id>`), as its label, content type and bytes, or None for a
    link that answers with a web page. `folders` are the folders the CLI was told to save in."""

    def __init__(self) -> None:
        self.files: dict[tuple[str, ...], tuple[str, str, bytes] | None] = {
            ("news", "77", "download", "resource-1"): ("Retkikirje.pdf", "application/pdf", TRIP_LETTER),
            ("news", "77", "download", "resource-2"): ("Kartta", "image/png", PNG),
            ("printouts", "24719"): ("Lukuvuositodistus 2025–2026", "application/pdf",
                                     pdf("Lukuvuositodistus", "Matematiikka 9", "Aidinkieli 8")),
            ("printouts", "24722"): ("Tiedote huoltajalle", "application/pdf",
                                     pdf("Kiusaamisesta valitunnilla: soitamme huomenna.")),
        }
        self.folders: list[Path] = []

    def download(self, args: list[str]) -> Any:
        """The CLI's answer to a download: the file saved in --output, as the real CLI saves it."""
        folder = Path(args[args.index("--output") + 1])
        self.folders.append(folder)
        key = tuple(a for a in args[:args.index("--student")] if a != "--output")
        if key not in self.files:  # a news item's file it hasn't, or Wilma failing a printout's
            code = "not_found" if key[0] == "news" else "http_error"
            return 1, {"status": "error", "code": code, "message": f"{' '.join(key)} failed"}
        source = ({"printoutId": key[1]} if key[0] == "printouts" else {"newsId": int(key[1]), "resourceId": key[3]})
        file = self.files[key]
        if file is None:
            return {"status": "not_a_file", "student": MIA, **source, "label": "Ilmoittautuminen",
                    "url": "https://forms.example.com/x", "message": "The link answered with a web page."}
        label, content_type, data = file
        path = folder / label.replace("/", "_")
        path.write_bytes(data)
        return {"status": "downloaded", "student": MIA, **source, "label": label, "path": str(path),
                "contentType": content_type, "sizeBytes": len(data)}


def news_read(args: list[str]) -> Any:
    """`wilma news read <id>`: the news item now, with its resources."""
    item = NEWS_NOW if args[2] == "77" else NEW_NEWS
    return {"student": MIA, "news": {"wilmaId": int(args[2]), "title": item.subject,
                                     "published": item.timestamp.isoformat(), "author": item.sender,
                                     "content": item.body, "resources": RESOURCES if args[2] == "77" else []}}


@pytest.fixture
def files(harness):
    """A Hosted Household with one Wilma sign-in for Mia, its session saved half an hour ago, an
    evening archived last night, and Wilma now giving the news item with its files and Mia's
    printouts."""
    harness.config["hosted"] = True
    one(harness)
    harness.set_up_sources()
    harness.write_archive("2026-09-26", {
        "generated_at": "2026-09-26T21:00:00+03:00",
        "messages": [m.to_dict() for m in (ARCHIVED_MESSAGE, ARCHIVED_NEWS, LINKING_MESSAGE)],
        "summary": {"per_kid": []}, "calendar_created": [], "delivered": True})
    harness.sources["wilma"] = [NEWS_NOW, NEW_NEWS]
    session_saved(NOW - timedelta(minutes=30))
    fake = harness.source_fakes["wilma"]
    fake.wilma_files = Files()

    def printouts(args: list[str]) -> Any:
        return PRINTOUTS if len(args) == 1 else fake.wilma_files.download(args)

    fake.answers[("news", "read")] = news_read
    fake.answers[("news", "77", "download")] = fake.wilma_files.download
    fake.answers[("news", "78", "download")] = fake.wilma_files.download
    fake.answers[("printouts",)] = printouts
    return fake


# A message whose text links a file on its Wilma, which the wilma CLI can't fetch.
LINKING_MESSAGE = msg(
    "wilma", f"message:{SCOPE}:303", "2026-09-26T11:00:00+03:00",
    f"Retken ohjeet liitteenä: Ohjeet.pdf ({FIRST['url']}/messages/303/attachment/1)",
    sender="Opettaja Saarinen", subject="Retken ohjeet", kid="Mia", chat="message",
    metadata={"wilma_kind": "message", "raw_id": 303, "student_number": MIA_NUMBER, "addressee_count": 30,
              "wilma_url": FIRST["url"]})

NEWS_REF = ref_of(ARCHIVED_NEWS)
LETTER_REF, MAP_REF = f"{NEWS_REF}/1", f"{NEWS_REF}/2"
CARD_REF = printout_reference(MIA_NUMBER, REPORT_CARD["id"])
SUPPORT_REF = printout_reference(MIA_NUMBER, SUPPORT_LETTER["id"])
PLAN_REF = printout_reference(MIA_NUMBER, PLAN["id"])


def call(client: Client, ref: str) -> dict[str, Any]:
    with time_machine.travel(NOW, tick=False):
        answer = client.call("open", ref=ref)
    assert answer["isError"] is False, answer
    assert json.loads(answer["content"][0]["text"]) == answer["structuredContent"]
    return answer


def opened(client: Client, ref: str) -> dict[str, Any]:
    return call(client, ref)["structuredContent"]


def refused(client: Client, ref: str) -> str:
    with time_machine.travel(NOW, tick=False):
        answer = client.call("open", ref=ref)
    assert answer["isError"] is True
    said = answer["content"][0]["text"]
    assert "\n" not in said
    return said


def everything_under(home: Path) -> dict[str, bytes]:
    return {str(p.relative_to(home)): p.read_bytes() for p in home.rglob("*") if p.is_file()}


def nothing_kept(harness, files, before: dict[str, bytes], *secrets: bytes) -> None:
    """Nothing the call read is left on disk: the folder the CLI saved in is gone, no file is new
    but the Live Reads' count and lock, the tool calls' count and the config the test wrote, and
    none holds what was read."""
    assert files.wilma_files.folders and not any(f.exists() for f in files.wilma_files.folders)
    after = everything_under(harness.home)
    new = {Path(p).name for p in set(after) - set(before)}
    assert new <= {"agent-connector-live-reads.json", "agent-connector-live-read.lock",
                   "agent-connector-calls.json", "config.yaml"}, new
    for data in after.values():
        for secret in secrets:
            assert secret not in data


# ── A news item's files

def test_a_news_item_opened_lists_its_files_on_wilma_each_with_a_ref(harness, client, files):
    result = opened(client, NEWS_REF)

    assert result["attachments"] == [{"name": "Retkikirje.pdf", "ref": LETTER_REF},
                                     {"name": "Kartta", "ref": MAP_REF}]
    assert "nationalparks" not in json.dumps(result["attachments"])  # a link elsewhere stays in the text
    assert any("attachments" in n and "open" in n for n in result["notes"])


def test_a_pdf_attachment_comes_back_as_its_text_through_the_ai_filter(harness, client, files):
    before = everything_under(harness.home)

    answer = call(client, LETTER_REF)

    result = answer["structuredContent"]
    assert [a[:4] for a in files.ran] == [["news", "77", "download", "resource-1"]]
    assert files.ran[0][4:6] == ["--student", MIA_NUMBER]
    assert result["opened"] is True and result["read_from"] == "Wilma"
    assert (result["ref"], result["source"], result["kind"], result["kid"]) == (LETTER_REF, "Wilma", "attachment",
                                                                               "Mia")
    assert result["file"] == {"name": "Retkikirje.pdf", "type": "application/pdf", "size_bytes": len(TRIP_LETTER)}
    assert "Nuuksio perjantaina" in result["text"]
    assert "[phone 1]" in result["text"] and "040 765 4321" not in result["text"]
    assert "Laine" not in result["text"]  # the news item's sender, as a placeholder
    assert len(answer["content"]) == 1  # the text only, no file
    assert "Nuuksio" not in client.stderr
    nothing_kept(harness, files, before, b"765 4321", TRIP_LETTER)


def test_an_image_attachment_comes_back_as_an_embedded_resource(harness, client, files):
    before = everything_under(harness.home)

    answer = call(client, MAP_REF)

    result = answer["structuredContent"]
    assert result["opened"] is True and "text" not in result
    assert result["file"] == {"name": "Kartta", "type": "image/png", "size_bytes": len(PNG)}
    resource = answer["content"][1]
    assert resource["type"] == "resource"
    assert resource["resource"]["mimeType"] == "image/png" and MAP_REF in resource["resource"]["uri"]
    assert base64.b64decode(resource["resource"]["blob"]) == PNG
    assert "blob" not in json.dumps(result)  # the file is in the resource only
    assert any("as it is" in n for n in result["notes"])
    nothing_kept(harness, files, before, PNG)


def test_a_pdf_without_text_comes_back_as_an_embedded_resource(harness, client, files):
    scanned = pdf()
    files.wilma_files.files[("news", "77", "download", "resource-1")] = ("Retkikirje.pdf", "application/pdf", scanned)

    answer = call(client, LETTER_REF)

    assert answer["content"][1]["resource"]["mimeType"] == "application/pdf"
    assert base64.b64decode(answer["content"][1]["resource"]["blob"]) == scanned


def test_a_text_file_comes_back_as_its_text(harness, client, files):
    files.wilma_files.files[("news", "77", "download", "resource-2")] = (
        "Varusteet.txt", "text/plain", "Eväät, juomapullo ja sadetakki.".encode())

    result = opened(client, MAP_REF)

    assert result["text"] == "Eväät, juomapullo ja sadetakki."


def test_a_file_over_5_mb_comes_back_as_a_note_saying_where_it_is_in_wilma(harness, client, files):
    files.wilma_files.files[("news", "77", "download", "resource-2")] = ("Kartta", "image/png", b"\0" * (5 * MB + 1))
    before = everything_under(harness.home)

    answer = call(client, MAP_REF)

    result = answer["structuredContent"]
    assert len(answer["content"]) == 1 and result["opened"] is False and "text" not in result
    said = " ".join(result["notes"])
    assert "5 MB" in said and "Tiedotteet" in said and "Kartta" in said and "Syysloma" in said
    nothing_kept(harness, files, before)


def test_a_link_that_answers_with_a_web_page_says_so(harness, client, files):
    files.wilma_files.files[("news", "77", "download", "resource-2")] = None

    result = opened(client, MAP_REF)

    assert result["opened"] is False and "web page" in " ".join(result["notes"])


def test_a_file_of_a_news_item_since_the_evening_run_is_found_in_wilma_s_list(harness, client, files):
    files.wilma_files.files[("news", "78", "download", "resource-1")] = ("Lupa.txt", "text/plain", b"Kuvauslupa")

    result = opened(client, f"{ref_of(NEW_NEWS)}/1")

    assert [a[:2] for a in files.ran] == [["messages", "list"], ["news", "list"], ["news", "78"]]
    assert result["text"] == "Kuvauslupa"


@pytest.mark.parametrize("ai_filter", [True, False])
def test_a_file_of_a_held_back_news_item_is_only_counted_as_the_item_is_and_never_read(harness, client, files,
                                                                                        ai_filter):
    # A Hosted Household's archive keeps a Held-back Message without its text (#1133); Wilma still
    # lists the news item and gives its file (#1327).
    said = dict(body="Ohjeet huoltajille liitteenä.", sender="Rehtori Laine", subject="Kiusaamisesta välitunnilla",
                kid="Mia", chat="news")
    held = msg("wilma", f"news:{SCOPE}:79", "2026-09-26T09:00:00+03:00", **said,
               metadata={"wilma_kind": "news", "raw_id": 79, "student_number": MIA_NUMBER})
    harness.write_archive("2026-09-25", {
        "generated_at": "2026-09-25T21:00:00+03:00", "messages": [held_back.as_listed(held)],
        "summary": {"per_kid": []}, "calendar_created": [], "delivered": True})
    harness.sources["wilma"].append(msg("wilma", "news:79", "2026-09-26T09:00:00+03:00", **said,
                                        metadata={"student_number": MIA_NUMBER}))
    files.wilma_files.files[("news", "79", "download", "resource-1")] = ("Ohjeet.txt", "text/plain", b"Ohjeet")
    files.answers[("news", "79", "download")] = files.wilma_files.download
    harness.config["ai_filter"] = {"enabled": ai_filter}

    item = opened(client, ref_of(held))
    result = opened(client, f"{ref_of(held)}/1")

    assert not files.wilma_files.folders  # nothing downloaded
    assert item["opened"] is False and result["opened"] is False
    assert result["held_back"] == item["held_back"] == [{
        "source": "Wilma", "count": 1, "where": "Read them in Wilma itself, or in the evening Brief, which lists them."}]
    assert result["notes"] == item["notes"]
    assert (result["ref"], result["kind"]) == (f"{ref_of(held)}/1", "attachment")
    assert "file" not in result and "text" not in result and "news_item" not in result
    assert "Kiusaamisesta" not in json.dumps(result, ensure_ascii=False)


def test_a_file_number_the_news_item_hasn_t_is_said_plainly(harness, client, files):
    said = refused(client, f"{NEWS_REF}/7")

    assert NEWS_REF in said and "file" in said and "open" in said


# ── Printouts

def test_a_printout_comes_back_by_its_ref_from_school_record(harness, client, files):
    before = everything_under(harness.home)

    result = opened(client, CARD_REF)

    assert [a[:2] for a in files.ran] == [["printouts"], ["printouts", "24719"]]
    assert files.ran[1][2:4] == ["--student", MIA_NUMBER]
    assert result["opened"] is True and result["kind"] == "printout" and result["kid"] == "Mia"
    assert result["title"] == "Lukuvuositodistus 2025–2026"
    assert "Matematiikka 9" in result["text"]
    nothing_kept(harness, files, before, b"Matematiikka")


def test_a_printout_whose_title_looks_sensitive_is_only_counted_and_never_downloaded(harness, client, files):
    result = opened(client, PLAN_REF)

    assert files.ran == [["printouts"]]
    assert result["opened"] is False and "text" not in result and "title" not in result
    assert result["held_back"] == [{"source": "Wilma", "count": 1,
                                    "where": "Read it in Wilma itself, on its printouts (Tulosteet)."}]


def test_a_printout_whose_text_looks_sensitive_is_only_counted(harness, client, files):
    result = opened(client, SUPPORT_REF)

    assert result["opened"] is False and "text" not in result
    assert result["held_back"][0]["count"] == 1
    assert "Kiusaamisesta" not in json.dumps(result, ensure_ascii=False)


def test_with_the_ai_filter_off_a_sensitive_printout_is_given(harness, client, files):
    harness.config["ai_filter"] = {"enabled": False}

    result = opened(client, SUPPORT_REF)

    assert "Kiusaamisesta" in result["text"]


def test_a_printout_wilma_no_longer_lists_is_said_after_looking(harness, client, files):
    said = refused(client, "p-0123456789ab")

    assert files.ran == [["printouts"]]
    assert "p-0123456789ab" in said and "school_record" in said


# ── What open of files never does, and its limits

def test_no_message_is_read_from_wilma_and_a_message_s_wilma_file_is_left_to_wilma(harness, client, files):
    for ref in (LETTER_REF, MAP_REF, CARD_REF, PLAN_REF):
        opened(client, ref)
    message = opened(client, ref_of(LINKING_MESSAGE))
    said = refused(client, f"{ref_of(ARCHIVED_MESSAGE)}/1")

    assert files.ran and not read_a_message(files.ran)
    assert message["opened"] is True and "attachments" not in message
    assert any("file" in n and "Wilma" in n for n in message["notes"])
    assert "message" in said and "Wilma" in said


def test_a_file_is_a_live_read_and_the_21st_in_15_minutes_is_refused(harness, client, files):
    for minute in range(20):
        with time_machine.travel(NOW + timedelta(minutes=minute // 2), tick=False):
            client.answer("open", ref=CARD_REF if minute % 2 else LETTER_REF)
    files.ran.clear()

    with time_machine.travel(NOW + timedelta(minutes=10), tick=False):
        letter = client.call("open", ref=LETTER_REF)
        card = client.call("open", ref=CARD_REF)

    assert letter["isError"] is True and card["isError"] is True
    assert "20" in card["content"][0]["text"] and files.ran == []


def test_no_file_is_read_while_the_evening_run_reads_wilma(harness, client, files):
    cfg = Config.model_validate(harness.config)

    with run_lock.exclusive(cfg):
        said = refused(client, CARD_REF)
        letter = refused(client, LETTER_REF)

    assert files.ran == [] and "evening run" in said and "evening run" in letter


def test_a_download_wilma_can_t_give_is_said_in_one_line_and_leaves_nothing(harness, client, files):
    del files.wilma_files.files[("printouts", "24719")]
    before = everything_under(harness.home)

    said = refused(client, CARD_REF)

    assert "Wilma couldn't" in said and "Lukuvuositodistus" not in client.stderr
    nothing_kept(harness, files, before)


def test_a_ref_open_takes_now_says_what_it_opens(harness, client):
    harness.config["hosted"] = True

    answers = client.session({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})

    tool = next(t for t in answers[2]["result"]["tools"] if t["name"] == "open")
    for words in ("attachment", "printout", "school_record", "5 MB", "never marks"):
        assert words in tool["description"], words
    assert "printout" in tool["inputSchema"]["properties"]["ref"]["description"]
