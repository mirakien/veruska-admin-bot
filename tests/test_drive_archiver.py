from unittest.mock import MagicMock

from veruska_bot.drive_archiver import (
    DriveArchiver,
    build_archive_filename,
    render_summary_pdf,
)


def test_catalan_filename_sanitization_and_pdf_generation():
    name = build_archive_filename(
        "2026-12-27", "Ajuntament d'Òrrius / IBI", "Facturació: aigua & llum", ".pdf"
    )
    assert name.startswith("2026-12-27_")
    assert "/" not in name and "'" not in name and ":" not in name
    assert name.endswith(".pdf")

    pdf_bytes = render_summary_pdf(
        "Factura IBI — 2026",
        "Ajuntament de Barcelona",
        "2026-12-27",
        "Resumen en español con € y ñ",
        "Text original en català: pagament obligatori d'Òrrius (€120)",
    )
    assert pdf_bytes.startswith(b"%PDF")


async def test_drive_archiver_creates_root_category_year_and_caches():
    client = MagicMock()
    client.files.return_value.list.return_value.execute.return_value = {"files": []}
    ids = iter(["root-id", "cat-id", "yr-id"])
    client.files.return_value.create.return_value.execute.side_effect = lambda: {"id": next(ids)}

    archiver = DriveArchiver(client)
    f1 = await archiver.ensure_folder_path("03_Ayuntamiento_y_Generalitat", "2026")
    f2 = await archiver.ensure_folder_path("03_Ayuntamiento_y_Generalitat", "2026")
    assert f1 == "yr-id" and f2 == "yr-id"
    assert client.files.return_value.create.call_count == 3


async def test_drive_archiver_upload_and_download():
    client = MagicMock()
    client.files.return_value.list.return_value.execute.return_value = {
        "files": [{"id": "existing-folder"}]
    }
    client.files.return_value.create.return_value.execute.return_value = {
        "id": "file-99",
        "webViewLink": "https://drive.google.com/file/d/file-99/view",
    }
    client.files.return_value.get.return_value.execute.return_value = {
        "name": "factura.pdf",
        "mimeType": "application/pdf",
    }
    client.files.return_value.get_media.return_value.execute.return_value = b"%PDF-1.4-content"

    archiver = DriveArchiver(client)
    fid, link = await archiver.upload_bytes(
        "06_Facturas_y_Pagos", "2026", "factura.pdf", b"%PDF-1.4-content", "application/pdf"
    )
    assert fid == "file-99"
    assert "file-99" in link

    content, fname, mtype = await archiver.download_bytes("file-99")
    assert content == b"%PDF-1.4-content"
    assert fname == "factura.pdf"
    assert mtype == "application/pdf"
