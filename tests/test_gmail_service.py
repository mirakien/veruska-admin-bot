import base64
from unittest.mock import MagicMock

from veruska_bot.gmail_service import GmailService, should_prefilter_skip


def test_prefilter_skips_promos_unless_billing_keywords():
    assert should_prefilter_skip(["INBOX", "CATEGORY_PROMOTIONS"], "¡50% en zapatos!", "Solo hoy") is True
    assert (
        should_prefilter_skip(
            ["INBOX", "CATEGORY_PROMOTIONS"],
            "Renovación automática de tu suscripción",
            "Se cobrará 12€",
        )
        is False
    )
    assert should_prefilter_skip(["INBOX", "CATEGORY_UPDATES"], "Cita médica", "Confirmación") is False


async def test_extracts_attachments_ignoring_small_signature_images():
    client = MagicMock()
    real_pdf = base64.urlsafe_b64encode(b"%PDF-1.4" + b"0" * 20000).decode()
    client.users.return_value.messages.return_value.list.return_value.execute.return_value = {
        "messages": [{"id": "m1"}]
    }
    client.users.return_value.messages.return_value.get.return_value.execute.return_value = {
        "id": "m1",
        "threadId": "t1",
        "labelIds": ["INBOX"],
        "snippet": "Factura",
        "payload": {
            "headers": [
                {"name": "From", "value": "Endesa <no-reply@endesa.es>"},
                {"name": "Subject", "value": "Factura luz"},
            ],
            "parts": [
                {
                    "mimeType": "text/plain",
                    "body": {"data": base64.urlsafe_b64encode(b"Hola factura").decode()},
                },
                {
                    "mimeType": "image/png",
                    "filename": "logo.png",
                    "body": {"size": 2000, "attachmentId": "att-logo"},
                },
                {
                    "mimeType": "application/pdf",
                    "filename": "factura.pdf",
                    "body": {"size": 20008, "attachmentId": "att-pdf"},
                },
            ],
        },
    }
    client.users.return_value.messages.return_value.attachments.return_value.get.return_value.execute.side_effect = [
        {"data": real_pdf},
    ]
    svc = GmailService(client)
    msgs = await svc.fetch_recent_messages("inbox", lookback_days=7)
    assert len(msgs) == 1
    assert [a.filename for a in msgs[0].attachments] == ["factura.pdf"]
    assert msgs[0].is_replyable is False
    assert msgs[0].sender_email == "no-reply@endesa.es"


async def test_recover_from_trash_moves_to_archive_with_recuperado_label():
    client = MagicMock()
    client.users.return_value.labels.return_value.list.return_value.execute.return_value = {
        "labels": [{"id": "lbl-rec", "name": "AdminBot/Recuperado"}]
    }
    svc = GmailService(client)
    await svc.recover_from_trash_to_archive("m-del-1")
    client.users.return_value.messages.return_value.untrash.assert_called_once_with(
        userId="me", id="m-del-1"
    )
    mod = client.users.return_value.messages.return_value.modify.call_args.kwargs["body"]
    assert "INBOX" in mod["removeLabelIds"] and "lbl-rec" in mod["addLabelIds"]


async def test_send_email_and_create_draft():
    client = MagicMock()
    client.users.return_value.messages.return_value.send.return_value.execute.return_value = {
        "id": "sent-1"
    }
    client.users.return_value.drafts.return_value.create.return_value.execute.return_value = {
        "id": "draft-1"
    }
    svc = GmailService(client)
    sent_id = await svc.send_email("atc@gencat.cat", "Re: IBI", "Benvolguts...", thread_id="thr-1")
    draft_id = await svc.create_draft("atc@gencat.cat", "Re: IBI", "Benvolguts...", thread_id="thr-1")
    assert sent_id == "sent-1"
    assert draft_id == "draft-1"
