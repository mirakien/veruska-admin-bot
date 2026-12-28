from __future__ import annotations

import logging
from typing import Any

import httpx

from veruska_bot.db import Database

logger = logging.getLogger(__name__)


class HomeAssistantBridge:
    """Async Home Assistant REST client for bidirectional todo sync and optional Alexa alerts."""

    def __init__(
        self,
        base_url: str,
        token: str,
        todo_entity: str = "todo.cosas_que_hacer_urgente",
        alexa_notify_service: str | None = None,
        enable_alexa: bool = False,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.token = token
        self.todo_entity = todo_entity
        self.alexa_notify_service = alexa_notify_service
        self.enable_alexa = enable_alexa
        self._owns_client = http_client is None
        self._client = http_client or httpx.AsyncClient(timeout=10.0)

    async def close(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self.token}",
            "Content-Type": "application/json",
        }

    async def _get_all_todo_items(self) -> list[dict[str, Any]]:
        url = f"{self.base_url}/services/todo/get_items"
        resp = await self._client.post(
            url,
            params={"return_response": "true"},
            headers=self._headers(),
            json={"entity_id": self.todo_entity},
        )
        resp.raise_for_status()
        data = resp.json()
        container = data.get("service_response", data)
        entity_block = container.get(self.todo_entity, {})
        items = entity_block.get("items", [])
        return list(items) if isinstance(items, list) else []

    async def add_urgent_todo(
        self, summary: str, due_date: str | None = None
    ) -> str | None:
        payload: dict[str, Any] = {
            "entity_id": self.todo_entity,
            "item": summary[:120],
        }
        if due_date:
            payload["due_date"] = due_date
        try:
            resp = await self._client.post(
                f"{self.base_url}/services/todo/add_item",
                headers=self._headers(),
                json=payload,
            )
            resp.raise_for_status()
            items = await self._get_all_todo_items()
            for item in reversed(items):
                if item.get("summary") == payload["item"]:
                    return str(item.get("uid") or payload["item"])
            return payload["item"]
        except (httpx.HTTPError, ValueError) as exc:
            logger.warning("HA add_urgent_todo failed: %s", exc)
            return None

    async def complete_todo(self, item_identifier: str) -> bool:
        if not item_identifier:
            return False
        try:
            resp = await self._client.post(
                f"{self.base_url}/services/todo/update_item",
                headers=self._headers(),
                json={
                    "entity_id": self.todo_entity,
                    "item": item_identifier,
                    "status": "completed",
                },
            )
            resp.raise_for_status()
            return True
        except (httpx.HTTPError, ValueError) as exc:
            logger.warning("HA complete_todo failed for %s: %s", item_identifier, exc)
            return False

    async def fetch_completed_item_identifiers(self) -> set[str]:
        try:
            items = await self._get_all_todo_items()
        except (httpx.HTTPError, ValueError) as exc:
            logger.warning("HA fetch_completed_item_identifiers failed: %s", exc)
            return set()
        completed: set[str] = set()
        for item in items:
            if item.get("status") == "completed":
                if item.get("uid"):
                    completed.add(str(item["uid"]))
                if item.get("summary"):
                    completed.add(str(item["summary"]))
        return completed

    async def sync_completions_from_ha(self, db: Database) -> list[int]:
        completed = await self.fetch_completed_item_identifiers()
        if not completed:
            return []
        synced_ids: list[int] = []
        for task in await db.list_active_tasks():
            uid = task.get("ha_todo_uid")
            if uid and str(uid) in completed:
                await db.update_task_status(int(task["id"]), "done")
                synced_ids.append(int(task["id"]))
        return synced_ids

    async def send_alexa_alert(self, message_es: str) -> bool:
        if not self.enable_alexa or not self.alexa_notify_service:
            return False
        service = self.alexa_notify_service.strip()
        if "." in service:
            domain, service_name = service.split(".", 1)
        else:
            domain, service_name = "notify", service
        try:
            resp = await self._client.post(
                f"{self.base_url}/services/{domain}/{service_name}",
                headers=self._headers(),
                json={"message": message_es, "data": {"type": "announce"}},
            )
            resp.raise_for_status()
            return True
        except (httpx.HTTPError, ValueError) as exc:
            logger.warning("HA send_alexa_alert failed: %s", exc)
            return False

    async def publish_dashboard_sensors(
        self,
        active_tasks: list[dict[str, Any]],
        monthly_spend_eur: float | None = None,
    ) -> bool:
        """Push live finance/admin sensors directly to Home Assistant for dashboard cards."""
        bills = [t for t in active_tasks if t.get("amount") is not None]
        total_eur = round(
            sum(
                float(t["amount"])
                for t in bills
                if str(t.get("currency") or "EUR").upper() == "EUR"
            ),
            2,
        )
        dated = sorted(
            [t for t in active_tasks if t.get("due_date")],
            key=lambda x: str(x["due_date"]),
        )
        next_due = str(dated[0]["due_date"])[:10] if dated else "none"
        next_title = str(dated[0]["title_es"]) if dated else ""

        sensors = [
            (
                "sensor.veruska_factures_en_attente",
                {
                    "state": str(len(active_tasks)),
                    "attributes": {
                        "friendly_name": "Veruska — Affaires en attente",
                        "icon": "mdi:file-document-alert",
                        "bills_count": len(bills),
                        "items": [
                            {
                                "title": t["title_es"],
                                "amount": t.get("amount"),
                                "due_date": t.get("due_date"),
                                "urgency": t.get("urgency"),
                            }
                            for t in active_tasks[:15]
                        ],
                    },
                },
            ),
            (
                "sensor.veruska_total_a_payer_eur",
                {
                    "state": str(total_eur),
                    "attributes": {
                        "friendly_name": "Veruska — Total factures à payer",
                        "unit_of_measurement": "EUR",
                        "device_class": "monetary",
                        "icon": "mdi:currency-eur",
                    },
                },
            ),
            (
                "sensor.veruska_prochaine_echeance",
                {
                    "state": next_due,
                    "attributes": {
                        "friendly_name": "Veruska — Prochaine échéance",
                        "icon": "mdi:calendar-alert",
                        "title": next_title,
                    },
                },
            ),
        ]
        if monthly_spend_eur is not None:
            sensors.append(
                (
                    "sensor.veruska_depenses_mois_eur",
                    {
                        "state": str(round(float(monthly_spend_eur), 2)),
                        "attributes": {
                            "friendly_name": "Veruska — Dépenses du mois",
                            "unit_of_measurement": "EUR",
                            "device_class": "monetary",
                            "icon": "mdi:chart-line",
                        },
                    },
                )
            )
        try:
            for entity_id, payload in sensors:
                resp = await self._client.post(
                    f"{self.base_url}/states/{entity_id}",
                    headers=self._headers(),
                    json=payload,
                )
                resp.raise_for_status()
            return True
        except (httpx.HTTPError, ValueError) as exc:
            logger.warning("HA publish_dashboard_sensors failed: %s", exc)
            return False
