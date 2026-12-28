from __future__ import annotations

import asyncio
import base64
import email.message
import email.utils
import html
import re
from typing import Any, Literal

from veruska_bot.models import Attachment, EmailMessage

MIN_INLINE_IMAGE_BYTES = 15_360
MAX_ATTACHMENT_BYTES = 20 * 1024 * 1024

_BILLING_RENEWAL_KEYWORDS = (
    "factura",
    "recibo",
    "rebut",
    "renovación",
    "renovacio",
    "renovació",
    "suscripción",
    "subscripcio",
    "subscripció",
    "subscription",
    "renewal",
    "invoice",
    "billing",
    "cobro",
    "cobrament",
    "pago",
    "pagament",
    "vencimiento",
    "venciment",
    "abonnement",
    "prélèvement",
    "trial",
    "prueba gratuita",
    "multa",
    "sanció",
    "citació",
    "cita",
    "hacienda",
    "agència",
    "ajuntament",
)

_NOREPLY_RE = re.compile(r"(no[-_.]?reply|donotreply|do[-_.]?not[-_.]?reply)", re.IGNORECASE)
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_LEADING_SUBJECT_RE = re.compile(r"^\s*(?:asunto|assumpte|subject)\s*:\s*[^\n]*\n+", re.IGNORECASE)
_BULLET_LINE_RE = re.compile(r"^\s*(?:[-•*]|\d+[.)])\s+(.+)$")
_CLOSING_START_RE = re.compile(
    r"^(?:un\s+cordial\s+saludo|un\s+saludo|saludos|atentamente|atentament|cordialment|salutacions|moltes\s+gràcies|muchas\s+gracias)",
    re.IGNORECASE,
)


def format_email_parts(body: str) -> tuple[str, str]:
    """Normalize LLM email text and return (clean_plain_text, polished_html_email)."""
    text = (body or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    text = _LEADING_SUBJECT_RE.sub("", text).strip()
    # Strip stray Markdown formatting that looks ugly in real emails
    text = re.sub(r"\*\*(.+?)\*\*", r"\1", text)
    text = re.sub(r"__(.+?)__", r"\1", text)
    text = re.sub(r"^#{1,6}\s+", "", text, flags=re.MULTILINE)
    text = re.sub(r"\n{3,}", "\n\n", text)

    blocks = [b.strip() for b in text.split("\n\n") if b.strip()]
    if not blocks:
        blocks = [""]

    clean_plain = "\n\n".join(blocks)
    html_blocks: list[str] = []

    for idx, block in enumerate(blocks):
        lines = [ln.strip() for ln in block.split("\n") if ln.strip()]
        is_last = idx == len(blocks) - 1
        is_signature = is_last and len(lines) <= 4 and (
            any("veruska" in ln.lower() for ln in lines)
            or (bool(lines) and bool(_CLOSING_START_RE.match(lines[0])))
        )
        if is_signature:
            rendered_lines = []
            for ln in lines:
                esc = html.escape(ln)
                if "veruska" in ln.lower():
                    rendered_lines.append(f"<strong>{esc}</strong>")
                else:
                    rendered_lines.append(esc)
            html_blocks.append(
                '<div style="margin-top:20px;padding-top:14px;border-top:1px solid #e5e7eb;color:#374151;">'
                + "<br>".join(rendered_lines)
                + "</div>"
            )
            continue

        # Split normal lines and bullet lines cleanly within a block
        para_buf: list[str] = []
        bullet_buf: list[str] = []

        for ln in lines:
            m = _BULLET_LINE_RE.match(ln)
            if m:
                if para_buf:
                    joined = "<br>".join(html.escape(p) for p in para_buf)
                    html_blocks.append(f'<p style="margin:0 0 14px 0;">{joined}</p>')
                    para_buf.clear()
                bullet_buf.append(m.group(1).strip())
            else:
                if bullet_buf:
                    items = "".join(
                        f'<li style="margin:0 0 6px 0;">{html.escape(item)}</li>'
                        for item in bullet_buf
                    )
                    html_blocks.append(f'<ul style="margin:0 0 14px 0;padding-left:20px;">{items}</ul>')
                    bullet_buf.clear()
                para_buf.append(ln)
        if para_buf:
            joined = "<br>".join(html.escape(p) for p in para_buf)
            html_blocks.append(f'<p style="margin:0 0 14px 0;">{joined}</p>')
        if bullet_buf:
            items = "".join(
                f'<li style="margin:0 0 6px 0;">{html.escape(item)}</li>'
                for item in bullet_buf
            )
            html_blocks.append(f'<ul style="margin:0 0 14px 0;padding-left:20px;">{items}</ul>')

    html_body = (
        "<!DOCTYPE html>"
        '<html><body style="margin:0;padding:16px;background-color:#ffffff;'
        "font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Helvetica,Arial,sans-serif;"
        'font-size:15px;line-height:1.6;color:#1f2937;">'
        '<div style="max-width:620px;">'
        + "".join(html_blocks)
        + "</div></body></html>"
    )
    return clean_plain, html_body


def should_prefilter_skip(label_ids: list[str], subject: str, snippet: str) -> bool:
    """Skip Promotions/Social tabs unless billing/renewal/official keywords are present."""
    labels = set(label_ids or [])
    if not (labels & {"CATEGORY_PROMOTIONS", "CATEGORY_SOCIAL"}):
        return False
    combined = f"{subject} {snippet}".lower()
    return not any(kw in combined for kw in _BILLING_RENEWAL_KEYWORDS)


def _decode_b64url(data: str) -> bytes:
    padding = "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode(data + padding)


def _strip_html(raw_html: str) -> str:
    text = re.sub(r"(?is)<(script|style).*?>.*?</\1>", " ", raw_html)
    text = _HTML_TAG_RE.sub(" ", text)
    return re.sub(r"\s+", " ", html.unescape(text)).strip()


class GmailService:
    """Gmail API wrapper for INBOX+TRASH monitoring, labeling, recovery, and replies."""

    def __init__(self, gmail_client: Any) -> None:
        self._client = gmail_client
        self._label_cache: dict[str, str] = {}
        # google-api-python-client (httplib2) is NOT thread-safe; serialize all calls on this client
        self._io_lock = asyncio.Lock()

    async def _run_sync(self, fn: Any) -> Any:
        async with self._io_lock:
            return await asyncio.to_thread(fn)

    def _get_or_create_label_sync(self, label_name: str) -> str:
        if label_name in self._label_cache:
            return self._label_cache[label_name]

        existing = self._client.users().labels().list(userId="me").execute().get("labels", [])
        for lbl in existing:
            self._label_cache[str(lbl["name"])] = str(lbl["id"])
        if label_name in self._label_cache:
            return self._label_cache[label_name]

        created = (
            self._client.users()
            .labels()
            .create(
                userId="me",
                body={
                    "name": label_name,
                    "labelListVisibility": "labelShow",
                    "messageListVisibility": "show",
                },
            )
            .execute()
        )
        label_id = str(created["id"])
        self._label_cache[label_name] = label_id
        return label_id

    async def apply_label(self, message_id: str, label_name: str) -> None:
        def _apply() -> None:
            label_id = self._get_or_create_label_sync(label_name)
            self._client.users().messages().modify(
                userId="me", id=message_id, body={"addLabelIds": [label_id]}
            ).execute()

        await self._run_sync(_apply)

    async def recover_from_trash_to_archive(self, message_id: str) -> None:
        """Pull important deleted message out of Trash into Archive with AdminBot/Recuperado."""

        def _recover() -> None:
            self._client.users().messages().untrash(userId="me", id=message_id).execute()
            label_id = self._get_or_create_label_sync("AdminBot/Recuperado")
            self._client.users().messages().modify(
                userId="me",
                id=message_id,
                body={"removeLabelIds": ["INBOX"], "addLabelIds": [label_id]},
            ).execute()

        await self._run_sync(_recover)

    def _extract_parts_sync(
        self, message_id: str, payload: dict[str, Any]
    ) -> tuple[str, list[Attachment]]:
        plain_chunks: list[str] = []
        html_chunks: list[str] = []
        attachments: list[Attachment] = []

        def _walk(part: dict[str, Any]) -> None:
            mime = str(part.get("mimeType") or "").lower()
            filename = str(part.get("filename") or "").strip()
            body = part.get("body") or {}

            if part.get("parts"):
                for sub in part["parts"]:
                    _walk(sub)
                return

            if filename and body.get("attachmentId"):
                size = int(body.get("size") or 0)
                if mime.startswith("image/") and size < MIN_INLINE_IMAGE_BYTES:
                    return
                if size > MAX_ATTACHMENT_BYTES:
                    return
                att_res = (
                    self._client.users()
                    .messages()
                    .attachments()
                    .get(userId="me", messageId=message_id, id=body["attachmentId"])
                    .execute()
                )
                raw = _decode_b64url(str(att_res.get("data") or ""))
                if mime.startswith("image/") and len(raw) < MIN_INLINE_IMAGE_BYTES:
                    return
                attachments.append(Attachment(filename=filename, mime_type=mime or "application/octet-stream", data=raw))
                return

            data = body.get("data")
            if not data:
                return
            decoded = _decode_b64url(str(data)).decode("utf-8", errors="replace")
            if mime == "text/plain":
                plain_chunks.append(decoded)
            elif mime == "text/html":
                html_chunks.append(_strip_html(decoded))

        _walk(payload)
        body_text = "\n".join(plain_chunks).strip() or "\n".join(html_chunks).strip()
        return body_text, attachments

    async def fetch_recent_messages(
        self,
        source_box: Literal["inbox", "trash"],
        lookback_days: int,
        max_results: int = 100,
        skip_ids: set[str] | None = None,
    ) -> list[EmailMessage]:
        query = f"in:{source_box} newer_than:{max(1, lookback_days)}d"
        if source_box == "inbox":
            query += (
                " -label:AdminBot/Archivado -label:AdminBot/Urgente"
                " -label:AdminBot/Ignorado -label:AdminBot/Recuperado"
            )
        include_spam_trash = source_box == "trash"
        excluded = skip_ids or set()

        def _fetch() -> list[EmailMessage]:
            stubs: list[dict[str, Any]] = []
            page_token: str | None = None
            while len(stubs) < max_results:
                list_kwargs: dict[str, Any] = {
                    "userId": "me",
                    "q": query,
                    "includeSpamTrash": include_spam_trash,
                    "maxResults": min(50, max_results - len(stubs)),
                }
                if page_token:
                    list_kwargs["pageToken"] = page_token
                listed = self._client.users().messages().list(**list_kwargs).execute()
                batch = listed.get("messages") or []
                stubs.extend(batch)
                page_token = listed.get("nextPageToken")
                if not page_token or not batch:
                    break

            results: list[EmailMessage] = []
            for stub in stubs:
                mid = str(stub["id"])
                if mid in excluded:
                    continue
                full = (
                    self._client.users()
                    .messages()
                    .get(userId="me", id=mid, format="full")
                    .execute()
                )
                label_ids = list(full.get("labelIds") or [])
                payload = full.get("payload") or {}
                headers = {
                    str(h["name"]).lower(): str(h["value"])
                    for h in payload.get("headers") or []
                }
                subject = headers.get("subject", "")
                snippet = str(full.get("snippet") or "")
                if source_box == "inbox" and should_prefilter_skip(label_ids, subject, snippet):
                    continue

                sender = headers.get("from", "")
                _, sender_email = email.utils.parseaddr(sender)
                reply_to = headers.get("reply-to", "")
                _, reply_to_email = email.utils.parseaddr(reply_to)
                effective_email = reply_to_email or sender_email
                is_replyable = bool(effective_email) and not bool(_NOREPLY_RE.search(effective_email))
                rfc_msg_id = headers.get("message-id")

                body_text, attachments = self._extract_parts_sync(mid, payload)
                results.append(
                    EmailMessage(
                        message_id=mid,
                        thread_id=str(full.get("threadId") or ""),
                        rfc_message_id=rfc_msg_id,
                        source_box=source_box,
                        sender=sender,
                        sender_email=effective_email,
                        subject=subject,
                        body_text=body_text or snippet,
                        received_at=headers.get("date"),
                        label_ids=label_ids,
                        is_replyable=is_replyable,
                        attachments=attachments,
                    )
                )
            return results

        return await self._run_sync(_fetch)

    @staticmethod
    def _build_raw_mime(
        to_email: str,
        subject: str,
        body: str,
        reply_to_message_id: str | None = None,
        attachments: list[Attachment] | None = None,
    ) -> str:
        msg = email.message.EmailMessage()
        msg["To"] = to_email
        msg["Subject"] = subject
        if reply_to_message_id and "@" in reply_to_message_id:
            msg["In-Reply-To"] = reply_to_message_id
            msg["References"] = reply_to_message_id
        plain_body, html_body = format_email_parts(body)
        msg.set_content(plain_body)
        msg.add_alternative(html_body, subtype="html")
        total_bytes = 0
        for att in (attachments or [])[:3]:
            if total_bytes + len(att.data) > 10 * 1024 * 1024:
                break
            total_bytes += len(att.data)
            mime = (att.mime_type or "application/octet-stream").split(";")[0].strip()
            parts = mime.split("/", 1) if "/" in mime else []
            if len(parts) == 2 and parts[0].strip() and parts[1].strip():
                maintype, subtype = parts[0].strip(), parts[1].strip()
            else:
                maintype, subtype = "application", "octet-stream"
            msg.add_attachment(
                att.data,
                maintype=maintype,
                subtype=subtype,
                filename=att.filename or "documento.bin",
            )
        return base64.urlsafe_b64encode(msg.as_bytes()).decode("ascii")

    async def send_email_detailed(
        self,
        to_email: str,
        subject: str,
        body: str,
        thread_id: str | None = None,
        reply_to_message_id: str | None = None,
        attachments: list[Attachment] | None = None,
    ) -> tuple[str, str]:
        raw = self._build_raw_mime(
            to_email, subject, body, reply_to_message_id, attachments=attachments
        )
        payload: dict[str, Any] = {"raw": raw}
        if thread_id:
            payload["threadId"] = thread_id

        res = await self._run_sync(
            lambda: self._client.users().messages().send(userId="me", body=payload).execute()
        )
        return str(res["id"]), str(res.get("threadId") or thread_id or "")

    async def send_email(
        self,
        to_email: str,
        subject: str,
        body: str,
        thread_id: str | None = None,
        reply_to_message_id: str | None = None,
        attachments: list[Attachment] | None = None,
    ) -> str:
        msg_id, _ = await self.send_email_detailed(
            to_email,
            subject,
            body,
            thread_id=thread_id,
            reply_to_message_id=reply_to_message_id,
            attachments=attachments,
        )
        return msg_id

    async def has_external_reply(self, thread_id: str, sent_message_id: str) -> bool:
        """Return True if any non-SENT/non-DRAFT reply arrived in `thread_id` after `sent_message_id`."""
        def _check() -> bool:
            thread = (
                self._client.users()
                .threads()
                .get(userId="me", id=thread_id, format="minimal")
                .execute()
            )
            messages = list(thread.get("messages") or [])
            found_idx: int | None = None
            for idx, m in enumerate(messages):
                if sent_message_id and str(m.get("id")) == sent_message_id:
                    found_idx = idx
                    break
            if found_idx is None:
                return False
            for m in messages[found_idx + 1 :]:
                labels = set(m.get("labelIds") or [])
                if not (labels & {"SENT", "DRAFT", "SPAM", "TRASH"}):
                    return True
            return False

        return await self._run_sync(_check)

    async def create_draft(
        self,
        to_email: str,
        subject: str,
        body: str,
        thread_id: str | None = None,
        attachments: list[Attachment] | None = None,
    ) -> str:
        raw = self._build_raw_mime(to_email, subject, body, attachments=attachments)
        message_obj: dict[str, Any] = {"raw": raw}
        if thread_id:
            message_obj["threadId"] = thread_id

        res = await self._run_sync(
            lambda: self._client.users()
            .drafts()
            .create(userId="me", body={"message": message_obj})
            .execute()
        )
        return str(res["id"])

    async def search_sender_by_query(self, query: str) -> str | None:
        def _search() -> str | None:
            listed = (
                self._client.users()
                .messages()
                .list(userId="me", q=query, maxResults=5)
                .execute()
            )
            for stub in listed.get("messages") or []:
                meta = (
                    self._client.users()
                    .messages()
                    .get(userId="me", id=stub["id"], format="metadata", metadataHeaders=["From", "Reply-To", "To"])
                    .execute()
                )
                labels = set(meta.get("labelIds") or [])
                headers = {
                    str(h["name"]).lower(): str(h["value"])
                    for h in (meta.get("payload") or {}).get("headers") or []
                }
                keys = ("to",) if "SENT" in labels else ("reply-to", "from")
                for key in keys:
                    _, addr = email.utils.parseaddr(headers.get(key, ""))
                    if addr and not _NOREPLY_RE.search(addr):
                        return addr
            return None

        return await self._run_sync(_search)
