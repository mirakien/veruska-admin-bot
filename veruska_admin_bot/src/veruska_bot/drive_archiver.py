from __future__ import annotations

import asyncio
import csv
import io
import logging
import re
import unicodedata
from typing import Any

from fpdf import FPDF
from googleapiclient.http import MediaIoBaseUpload

from veruska_bot.models import DRIVE_CATEGORIES

logger = logging.getLogger(__name__)


def sanitize_filename_part(text: str, max_len: int = 40) -> str:
    """Strip diacritics and unsafe characters for clean Drive filenames."""
    normalized = unicodedata.normalize("NFKD", text or "")
    ascii_only = normalized.encode("ascii", "ignore").decode("ascii")
    cleaned = re.sub(r"[^A-Za-z0-9]+", "_", ascii_only).strip("_")
    if not cleaned:
        return "Documento"
    return cleaned[:max_len].rstrip("_") or "Documento"


def build_archive_filename(doc_date: str, sender_org: str, title: str, ext: str) -> str:
    """Build standardized YYYY-MM-DD_<Emisor>_<TitreCourt>.<ext> filename."""
    safe_date = re.sub(r"[^0-9-]", "", doc_date)[:10] or "0000-00-00"
    safe_sender = sanitize_filename_part(sender_org, max_len=28)
    safe_title = sanitize_filename_part(title, max_len=36)
    safe_ext = ext if ext.startswith(".") else f".{ext}"
    safe_ext = re.sub(r"[^.A-Za-z0-9]", "", safe_ext).lower() or ".bin"
    return f"{safe_date}_{safe_sender}_{safe_title}{safe_ext}"


def _pdf_safe_text(text: str) -> str:
    replaced = (
        (text or "")
        .replace("€", "EUR")
        .replace("—", "-")
        .replace("–", "-")
        .replace("’", "'")
        .replace("‘", "'")
        .replace("“", '"')
        .replace("”", '"')
        .replace("•", "*")
    )
    return replaced.encode("latin-1", "replace").decode("latin-1")


def render_summary_pdf(
    title: str,
    sender_org: str,
    doc_date: str,
    summary_es: str,
    original_text: str,
) -> bytes:
    """Render a lightweight archival PDF containing Spanish summary and original text."""
    pdf = FPDF()
    pdf.set_auto_page_break(auto=True, margin=15)
    pdf.add_page()

    pdf.set_font("Helvetica", "B", 14)
    pdf.multi_cell(0, 8, _pdf_safe_text(title))
    pdf.ln(2)

    pdf.set_font("Helvetica", "", 10)
    pdf.multi_cell(0, 6, _pdf_safe_text(f"Emisor: {sender_org} | Fecha: {doc_date}"))
    pdf.ln(3)

    pdf.set_font("Helvetica", "B", 11)
    pdf.cell(0, 7, _pdf_safe_text("Resumen (Español)"), new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", "", 10)
    pdf.multi_cell(0, 6, _pdf_safe_text(summary_es))
    pdf.ln(4)

    pdf.set_font("Helvetica", "B", 11)
    pdf.cell(0, 7, _pdf_safe_text("Contenido original"), new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", "", 9)
    pdf.multi_cell(0, 5, _pdf_safe_text((original_text or "")[:12000]))

    raw = pdf.output()
    return bytes(raw)


class DriveArchiver:
    """Manages Veruska's 10-category archival tree in Google Drive."""

    FOLDER_MIME = "application/vnd.google-apps.folder"
    SHEET_MIME = "application/vnd.google-apps.spreadsheet"

    def __init__(
        self,
        drive_client: Any,
        root_folder_name: str = "Administración Veruska",
    ) -> None:
        self._client = drive_client
        self.root_folder_name = root_folder_name
        self._folder_cache: dict[tuple[str | None, str], str] = {}
        # google-api-python-client (httplib2) is NOT thread-safe; serialize all calls on this client
        self._io_lock = asyncio.Lock()

    async def _run_sync(self, fn: Any) -> Any:
        async with self._io_lock:
            return await asyncio.to_thread(fn)

    def _find_or_create_folder_sync(self, name: str, parent_id: str | None) -> str:
        cache_key = (parent_id, name)
        if cache_key in self._folder_cache:
            return self._folder_cache[cache_key]

        escaped = name.replace("'", "\\'")
        q_parts = [
            f"name = '{escaped}'",
            f"mimeType = '{self.FOLDER_MIME}'",
            "trashed = false",
        ]
        if parent_id:
            q_parts.append(f"'{parent_id}' in parents")
        query = " and ".join(q_parts)

        res = (
            self._client.files()
            .list(q=query, spaces="drive", fields="files(id, name)", pageSize=1)
            .execute()
        )
        files = res.get("files", [])
        if files:
            folder_id = str(files[0]["id"])
        else:
            metadata: dict[str, Any] = {"name": name, "mimeType": self.FOLDER_MIME}
            if parent_id:
                metadata["parents"] = [parent_id]
            created = self._client.files().create(body=metadata, fields="id").execute()
            folder_id = str(created["id"])

        self._folder_cache[cache_key] = folder_id
        return folder_id

    async def ensure_folder_path(self, category: str, year: str) -> str:
        safe_cat = category if category in DRIVE_CATEGORIES else "10_Otros_Documentos"
        safe_year = re.sub(r"[^0-9]", "", year)[:4] or "2026"

        def _ensure() -> str:
            root_id = self._find_or_create_folder_sync(self.root_folder_name, None)
            cat_id = self._find_or_create_folder_sync(safe_cat, root_id)
            return self._find_or_create_folder_sync(safe_year, cat_id)

        return await self._run_sync(_ensure)

    async def upload_bytes(
        self,
        category: str,
        year: str,
        filename: str,
        content: bytes,
        mime_type: str,
    ) -> tuple[str, str]:
        parent_id = await self.ensure_folder_path(category, year)

        def _upload() -> tuple[str, str]:
            metadata = {"name": filename, "parents": [parent_id]}
            media = MediaIoBaseUpload(io.BytesIO(content), mimetype=mime_type, resumable=False)
            created = (
                self._client.files()
                .create(body=metadata, media_body=media, fields="id, webViewLink")
                .execute()
            )
            return str(created["id"]), str(created.get("webViewLink") or "")

        return await self._run_sync(_upload)

    async def download_bytes(self, file_id: str) -> tuple[bytes, str, str]:
        def _download() -> tuple[bytes, str, str]:
            meta = self._client.files().get(fileId=file_id, fields="name, mimeType").execute()
            data = self._client.files().get_media(fileId=file_id).execute()
            return (
                bytes(data),
                str(meta.get("name") or "documento.pdf"),
                str(meta.get("mimeType") or "application/octet-stream"),
            )

        return await self._run_sync(_download)

    @staticmethod
    def _safe_csv_cell(val: object) -> str:
        text = str(val or "")
        if text and text[0] in ("=", "+", "-", "@", "\t", "\r"):
            return f"'{text}"
        return text

    async def sync_finance_sheet(
        self,
        rows: list[dict[str, Any]],
        existing_file_id: str | None = None,
        sheet_name: str = "Control_Facturas_Veruska",
    ) -> tuple[str, str]:
        """Create or update a native Google Sheet in Drive root using only drive.file scope."""
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(["Fecha", "Organismo", "Concepto", "Categoría", "Importe", "Moneda", "Fecha límite", "Estado", "IBAN / Ref"])
        status_labels = {
            "pending": "Pendiente",
            "snoozed": "Aplazado",
            "done": "Pagado / Hecho",
            "handled_by_karim": "Gestionado por Karim",
        }
        for r in rows:
            writer.writerow(
                [
                    self._safe_csv_cell(r.get("doc_date")),
                    self._safe_csv_cell(r.get("sender_org")),
                    self._safe_csv_cell(r.get("title_es")),
                    self._safe_csv_cell(r.get("category")),
                    f"{float(r['amount']):.2f}" if r.get("amount") is not None else "",
                    self._safe_csv_cell(r.get("currency") or "EUR"),
                    self._safe_csv_cell(r.get("due_date")),
                    status_labels.get(str(r.get("status") or ""), str(r.get("status") or "")),
                    self._safe_csv_cell(r.get("iban_or_ref")),
                ]
            )
        csv_bytes = buf.getvalue().encode("utf-8-sig")

        def _sync() -> tuple[str, str]:
            if existing_file_id:
                try:
                    media_upd = MediaIoBaseUpload(io.BytesIO(csv_bytes), mimetype="text/csv", resumable=False)
                    updated = (
                        self._client.files()
                        .update(
                            fileId=existing_file_id,
                            media_body=media_upd,
                            fields="id, webViewLink",
                        )
                        .execute()
                    )
                    return str(updated["id"]), str(updated.get("webViewLink") or "")
                except Exception as exc:  # noqa: BLE001
                    logger.warning("Finance sheet update failed (%s), recreating cleanly.", exc)

            root_id = self._find_or_create_folder_sync(self.root_folder_name, None)
            metadata = {
                "name": sheet_name,
                "mimeType": self.SHEET_MIME,
                "parents": [root_id],
            }
            media_new = MediaIoBaseUpload(io.BytesIO(csv_bytes), mimetype="text/csv", resumable=False)
            created = (
                self._client.files()
                .create(body=metadata, media_body=media_new, fields="id, webViewLink")
                .execute()
            )
            return str(created["id"]), str(created.get("webViewLink") or "")

        return await self._run_sync(_sync)
