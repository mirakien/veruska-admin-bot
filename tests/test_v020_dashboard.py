import json
from unittest.mock import MagicMock

import httpx

from veruska_bot.drive_archiver import DriveArchiver
from veruska_bot.ha_bridge import HomeAssistantBridge


async def test_drive_sync_finance_sheet_creates_and_updates_native_google_sheet():
    client = MagicMock()
    client.files.return_value.list.return_value.execute.return_value = {"files": [{"id": "root-id"}]}
    client.files.return_value.create.return_value.execute.return_value = {
        "id": "sheet-1",
        "webViewLink": "https://docs.google.com/spreadsheets/d/sheet-1",
    }
    client.files.return_value.update.return_value.execute.return_value = {
        "id": "sheet-1",
        "webViewLink": "https://docs.google.com/spreadsheets/d/sheet-1",
    }

    archiver = DriveArchiver(client)
    rows = [
        {
            "doc_date": "2026-12-23",
            "sender_org": "Pepper",
            "title_es": "Cuota financiación",
            "category": "06_Facturas_y_Pagos",
            "amount": 125.5,
            "currency": "EUR",
            "due_date": "2026-12-23",
            "status": "pending",
            "iban_or_ref": "ES91...",
        }
    ]
    fid1, link1 = await archiver.sync_finance_sheet(rows, existing_file_id=None)
    assert fid1 == "sheet-1" and "spreadsheets" in link1
    create_body = client.files.return_value.create.call_args.kwargs["body"]
    assert create_body["mimeType"] == "application/vnd.google-apps.spreadsheet"

    fid2, _ = await archiver.sync_finance_sheet(rows, existing_file_id="sheet-1")
    assert fid2 == "sheet-1"
    assert client.files.return_value.update.call_count == 1


async def test_ha_bridge_publishes_three_finance_dashboard_sensors():
    posted: dict[str, dict] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        posted[request.url.path] = json.loads(request.content.decode("utf-8"))
        return httpx.Response(200, json={})

    tasks = [
        {"title_es": "Cuota Pepper", "amount": 125.5, "currency": "EUR", "due_date": "2026-12-23", "urgency": "high"},
        {"title_es": "Luz Endesa", "amount": 74.5, "currency": "EUR", "due_date": "2027-01-05", "urgency": "medium"},
    ]
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        ha = HomeAssistantBridge("http://supervisor/core/api", "tok", http_client=client)
        ok = await ha.publish_dashboard_sensors(tasks)
        assert ok is True
        assert posted["/core/api/states/sensor.veruska_factures_en_attente"]["state"] == "2"
        assert posted["/core/api/states/sensor.veruska_total_a_payer_eur"]["state"] == "200.0"
        assert posted["/core/api/states/sensor.veruska_prochaine_echeance"]["state"] == "2026-12-23"
