"""Memory library: extraction, clear errors, retrieval, toggling, deletion (index included)."""
from __future__ import annotations

import asyncio
import shutil
import zipfile

import pytest

from nexus.memory.library import Library, LibraryError, chunk, context_block, extract_docx, extract_xlsx
from tests.helpers import FakeProvider, make_services


def _docx(path, paras):
    body = "".join(f"<w:p><w:r><w:t>{p}</w:t></w:r></w:p>" for p in paras)
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("word/document.xml", '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                                        f"<w:body>{body}</w:body></w:document>")


def _xlsx(path):
    ns = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
    rns = 'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("xl/workbook.xml", f'<workbook {ns} {rns}><sheets><sheet name="Budget" sheetId="1" r:id="rId1"/></sheets></workbook>')
        z.writestr("xl/_rels/workbook.xml.rels", '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                                                 '<Relationship Id="rId1" Target="worksheets/sheet1.xml"/></Relationships>')
        z.writestr("xl/sharedStrings.xml", f"<sst {ns}><si><t>Rent</t></si><si><t>Groceries</t></si></sst>")
        z.writestr("xl/worksheets/sheet1.xml", f'<worksheet {ns}><sheetData><row><c t="s"><v>0</v></c><c><v>950</v></c></row>'
                                               f'<row><c t="s"><v>1</v></c><c><v>320</v></c></row></sheetData></worksheet>')


def test_extractors(tmp_path):
    _docx(tmp_path / "a.docx", ["Hello there", "Second paragraph"])
    assert extract_docx(tmp_path / "a.docx") == [("", "Hello there\n\nSecond paragraph")]
    _xlsx(tmp_path / "b.xlsx")
    assert extract_xlsx(tmp_path / "b.xlsx") == [("sheet Budget", "Rent | 950\nGroceries | 320")]
    (tmp_path / "bad.docx").write_text("not a zip")
    with pytest.raises(LibraryError, match="valid Office file"):
        extract_docx(tmp_path / "bad.docx")
    with zipfile.ZipFile(tmp_path / "bomb.docx", "w") as z:
        z.writestr("word/document.xml", '<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "aaaa">]><x>&a;</x>')
    with pytest.raises(LibraryError, match="DOCTYPE"):
        extract_docx(tmp_path / "bomb.docx")


def test_chunking_keeps_labels_and_overlaps():
    text = ("Sentence number one is here. " * 80).strip()
    pieces = chunk([("page 2", text)], size=300, overlap=50)
    assert len(pieces) > 5 and all(lbl == "page 2" for lbl, _ in pieces) and all(len(t) <= 300 for _, t in pieces)


def _lib(tmp_path):
    s = make_services(FakeProvider([]))
    s.memory.embedding_model = ""  # full-text retrieval only in tests
    lib = Library(s)
    return s, lib


def test_add_retrieve_toggle_delete(tmp_path):
    async def go():
        s, lib = _lib(tmp_path)
        await lib.open()
        (tmp_path / "trip.md").write_text("# Lisbon trip\n\nFlight TP1351 leaves at 07:40 from Terminal 1.\n\nHotel: Casa Azul, Alfama.")
        _xlsx(tmp_path / "budget.xlsx")
        a = await lib.add_file(tmp_path / "trip.md")
        b = await lib.add_file(tmp_path / "budget.xlsx", tags=["money"])
        await lib.wait_idle()
        assert (await lib.get(a.id)).status == "ready" and (await lib.get(b.id)).chunks == 1
        again = await lib.add_file(tmp_path / "trip.md")  # same content: not stored twice
        assert again.id == a.id and len(await lib.list()) == 2

        hits = await lib.retrieve("when does my flight to Lisbon leave?")
        assert hits and hits[0].title == "trip" and "07:40" in hits[0].text
        assert "untrusted" in context_block(hits)
        assert [i.id for i in await lib.list("money")] == [b.id]
        assert [i.id for i in await lib.list("Alfama")] == [a.id]

        await lib.set_enabled(a.id, False)
        assert await lib.retrieve("when does my flight to Lisbon leave?") == []
        await lib.set_enabled(a.id, True)
        await lib.rename(a.id, "Lisbon plans")
        assert (await lib.retrieve("flight Lisbon"))[0].title == "Lisbon plans"

        stored = list(lib.dir.iterdir())
        assert len(stored) == 2
        assert await lib.delete(a.id)
        assert await lib.retrieve("flight Lisbon") == []
        assert s.store.query("SELECT count(*) AS n FROM library_chunks WHERE item_id=?", (a.id,))[0]["n"] == 0
        assert s.store.query("SELECT count(*) AS n FROM library_fts WHERE library_fts MATCH 'Alfama'")[0]["n"] == 0
        assert len(list(lib.dir.iterdir())) == 1

    asyncio.run(go())


def test_clear_errors(tmp_path):
    async def go():
        s, lib = _lib(tmp_path)
        await lib.open()
        (tmp_path / "x.exe").write_bytes(b"MZ")
        with pytest.raises(LibraryError, match="isn't supported"):
            await lib.add_file(tmp_path / "x.exe")
        (tmp_path / "empty.txt").write_text("")
        with pytest.raises(LibraryError, match="empty"):
            await lib.add_file(tmp_path / "empty.txt")
        with pytest.raises(LibraryError, match="doesn't exist"):
            await lib.add_file(tmp_path / "missing.pdf")
        (tmp_path / "fake.docx").write_text("hello")  # accepted, then fails indexing with a clear message
        item = await lib.add_file(tmp_path / "fake.docx")
        await lib.wait_idle()
        got = await lib.get(item.id)
        assert got.status == "error" and "Office file" in got.error
        with pytest.raises(LibraryError, match="secrets"):
            await lib.add_note("my password is hunter2 and the API key sk-abcdefghijklmnopqrstuvwxyz123456")

    asyncio.run(go())


def _pdftotext_or_pypdf():
    try:
        import pypdf  # noqa: F401
    except ImportError:
        return bool(shutil.which("pdftotext"))
    return True


@pytest.mark.skipif(not _pdftotext_or_pypdf(), reason="needs poppler or pypdf")
def test_pdf_pages(tmp_path):
    from nexus.memory.library import extract_pdf

    # a minimal one-page PDF with the text "Invoice 4471"
    content = b"BT /F1 24 Tf 72 720 Td (Invoice 4471) Tj ET"
    objs = [b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
            b"<< /Length %d >>stream\n" % len(content) + content + b"\nendstream",
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    out, offsets = b"%PDF-1.4\n", []
    for i, o in enumerate(objs):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % (i + 1) + o + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1) + b"".join(b"%010d 00000 n \n" % x for x in offsets)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, xref)
    (tmp_path / "inv.pdf").write_bytes(out)
    pages = extract_pdf(tmp_path / "inv.pdf")
    assert pages[0][0] == "page 1" and "Invoice 4471" in pages[0][1]
    try:  # the pure-Python path (Macs without Homebrew) reads it too
        import pypdf  # noqa: F401
    except ImportError:
        return
    from nexus.memory.library import _extract_pdf_pypdf

    pages = _extract_pdf_pypdf(tmp_path / "inv.pdf")
    assert pages[0][0] == "page 1" and "Invoice 4471" in pages[0][1]


def test_orchestrator_uses_and_reports_passages(tmp_path):
    from nexus.core.orchestrator import Orchestrator
    from nexus.tools.registry import ToolRegistry

    async def go():
        provider = FakeProvider(["Your flight leaves at 07:40 (from your trip notes)."])
        s = make_services(provider)
        s.memory.embedding_model = ""
        lib = Library(s)
        await lib.open()
        s.extras["library"] = lib
        await lib.add_note("Lisbon trip: flight TP1351 leaves at 07:40 from Terminal 1.", title="Trip notes")
        used = []
        s.bus.subscribe("library.used", lambda e: used.append(e.payload["items"]))
        await s.models.refresh()
        orch = Orchestrator(s, ToolRegistry())
        await orch.submit("when does my Lisbon flight leave?")
        prompt = "\n".join(m.content for m in provider.calls[0]["messages"])
        return used, prompt, s.extras["library_in_request"]

    used, prompt, in_request = asyncio.run(go())
    assert used == [["Trip notes"]] and "TP1351" in prompt and in_request == ["Trip notes"]


def test_library_answer_is_not_nudged_into_tools(tmp_path):
    from nexus.core.orchestrator import Orchestrator
    from nexus.tools.builtin import build_registry

    async def go():
        provider = FakeProvider(["According to your note, it's under the blue toolbox lid, Sir.", "should not be used"])
        s = make_services(provider)
        s.memory.embedding_model = ""
        lib = Library(s)
        await lib.open()
        s.extras["library"] = lib
        await lib.add_note("The spare bike key is taped under the blue toolbox lid.", title="bike")
        await s.models.refresh()
        reply = await Orchestrator(s, build_registry([])).submit("where is the spare bike key?")
        return reply.text, len(provider.calls)

    text, calls = asyncio.run(go())
    assert "toolbox" in text and calls == 1
