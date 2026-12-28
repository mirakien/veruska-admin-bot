from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import aiosqlite

SCHEMA_SQL = """
PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS processed_emails (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    gmail_message_id TEXT NOT NULL UNIQUE,
    thread_id TEXT NOT NULL,
    source_box TEXT NOT NULL,
    sender TEXT NOT NULL,
    subject TEXT NOT NULL,
    classification TEXT NOT NULL,
    urgency TEXT NOT NULL,
    summary_es TEXT NOT NULL,
    document_id INTEGER,
    processed_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS documents (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source TEXT NOT NULL,
    category TEXT NOT NULL,
    title TEXT NOT NULL,
    sender_org TEXT NOT NULL,
    doc_date TEXT,
    amount REAL,
    currency TEXT,
    due_date TEXT,
    expiry_date TEXT,
    expiry_reminded_stages TEXT NOT NULL DEFAULT '[]',
    iban_or_ref TEXT,
    drive_file_id TEXT,
    drive_link TEXT,
    summary_es TEXT NOT NULL,
    searchable_text TEXT NOT NULL,
    gmail_thread_id TEXT,
    gmail_message_id TEXT,
    rfc_message_id TEXT,
    detected_language TEXT NOT NULL DEFAULT 'es',
    contact_email TEXT,
    created_at TEXT NOT NULL
);

CREATE VIRTUAL TABLE IF NOT EXISTS documents_fts USING fts5(
    title,
    sender_org,
    category,
    summary_es,
    searchable_text,
    content='documents',
    content_rowid='id'
);

CREATE TRIGGER IF NOT EXISTS documents_ai AFTER INSERT ON documents BEGIN
    INSERT INTO documents_fts(rowid, title, sender_org, category, summary_es, searchable_text)
    VALUES (new.id, new.title, new.sender_org, new.category, new.summary_es, new.searchable_text);
END;

CREATE TABLE IF NOT EXISTS tasks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    document_id INTEGER,
    title_es TEXT NOT NULL,
    description_es TEXT NOT NULL,
    category TEXT NOT NULL,
    urgency TEXT NOT NULL,
    amount REAL,
    currency TEXT,
    due_date TEXT,
    status TEXT NOT NULL DEFAULT 'pending',
    snooze_until TEXT,
    grace_until TEXT,
    reminded_stages TEXT NOT NULL DEFAULT '[]',
    escalated_to_karim_at TEXT,
    ha_todo_uid TEXT,
    calendar_event_id TEXT,
    telegram_message_id INTEGER,
    needs_initial_alert INTEGER NOT NULL DEFAULT 0,
    task_kind TEXT NOT NULL DEFAULT 'action',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS email_failures (
    gmail_message_id TEXT PRIMARY KEY,
    fail_count INTEGER NOT NULL DEFAULT 1,
    last_error TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS calendar_dedup (
    source_key TEXT PRIMARY KEY,
    event_id TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS draft_replies (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    gmail_thread_id TEXT,
    gmail_message_id TEXT,
    to_email TEXT,
    subject TEXT NOT NULL,
    target_language TEXT NOT NULL,
    body_formal TEXT NOT NULL,
    summary_es TEXT NOT NULL,
    attachment_doc_ids TEXT NOT NULL DEFAULT '[]',
    status TEXT NOT NULL DEFAULT 'pending_confirm',
    sent_at TEXT,
    sent_thread_id TEXT,
    sent_message_id TEXT,
    followup_status TEXT NOT NULL DEFAULT 'none',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS conversation_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS system_state (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS user_profile (
    field_key TEXT PRIMARY KEY,
    field_value TEXT NOT NULL,
    source_doc_id INTEGER,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS school_grades (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    document_id INTEGER,
    student_name TEXT NOT NULL DEFAULT '',
    subject TEXT NOT NULL,
    subject_norm TEXT NOT NULL,
    grade_text TEXT NOT NULL,
    grade_numeric REAL,
    scale_max INTEGER,
    absenteeism_pct REAL,
    term TEXT NOT NULL DEFAULT '',
    term_norm TEXT NOT NULL DEFAULT '',
    comment_es TEXT,
    is_below_average INTEGER NOT NULL DEFAULT 0,
    recorded_date TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE(subject_norm, term_norm)
);

CREATE TABLE IF NOT EXISTS school_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    document_id INTEGER,
    source_uid TEXT UNIQUE,
    student_name TEXT NOT NULL DEFAULT '',
    event_type TEXT NOT NULL,
    title_es TEXT NOT NULL,
    event_date TEXT,
    summary_es TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
"""


_STOPWORDS = frozenset(
    {
        "el", "la", "los", "las", "de", "del", "un", "una", "unos", "unas",
        "por", "para", "con", "sin", "en", "a", "al", "y", "o", "que",
        "mi", "mis", "tu", "tus", "su", "sus", "me", "te", "le", "se",
        "els", "les", "d", "l", "amb", "per", "com", "sobre", "es", "son",
        "est", "the", "of", "and", "to", "in", "du", "des", "au", "aux",
    }
)


def _now_iso() -> str:
    return datetime.now(UTC).isoformat()


def _meaningful_tokens(query: str) -> list[str]:
    raw = re.findall(r"[0-9A-Za-zÀ-ÿ]+", query)
    filtered = [t for t in raw if len(t) >= 2 and t.lower() not in _STOPWORDS]
    return filtered[:8]


def _sanitize_fts_query(query: str, operator: str = "AND") -> str:
    tokens = _meaningful_tokens(query)
    if not tokens:
        return ""
    return f" {operator} ".join(f'"{t}"*' for t in tokens)


class Database:
    """Async SQLite + FTS5 persistence layer."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self._conn: aiosqlite.Connection | None = None

    @property
    def conn(self) -> aiosqlite.Connection:
        if self._conn is None:
            raise RuntimeError("Database not connected; call connect() first.")
        return self._conn

    async def connect(self) -> None:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = await aiosqlite.connect(self.db_path)
        self._conn.row_factory = aiosqlite.Row
        await self._conn.executescript(SCHEMA_SQL)
        # Idempotent schema upgrades for existing databases
        for ddl in (
            "ALTER TABLE documents ADD COLUMN rfc_message_id TEXT",
            "ALTER TABLE documents ADD COLUMN detected_language TEXT NOT NULL DEFAULT 'es'",
            "ALTER TABLE documents ADD COLUMN expiry_date TEXT",
            "ALTER TABLE documents ADD COLUMN expiry_reminded_stages TEXT NOT NULL DEFAULT '[]'",
            "ALTER TABLE tasks ADD COLUMN needs_initial_alert INTEGER NOT NULL DEFAULT 0",
            "ALTER TABLE tasks ADD COLUMN task_kind TEXT NOT NULL DEFAULT 'action'",
            "ALTER TABLE draft_replies ADD COLUMN attachment_doc_ids TEXT NOT NULL DEFAULT '[]'",
            "ALTER TABLE draft_replies ADD COLUMN sent_at TEXT",
            "ALTER TABLE draft_replies ADD COLUMN sent_thread_id TEXT",
            "ALTER TABLE draft_replies ADD COLUMN sent_message_id TEXT",
            "ALTER TABLE draft_replies ADD COLUMN followup_status TEXT NOT NULL DEFAULT 'none'",
            "ALTER TABLE school_grades ADD COLUMN student_name TEXT NOT NULL DEFAULT ''",
            "ALTER TABLE school_grades ADD COLUMN scale_max INTEGER",
            "ALTER TABLE school_grades ADD COLUMN absenteeism_pct REAL",
            "ALTER TABLE school_events ADD COLUMN student_name TEXT NOT NULL DEFAULT ''",
        ):
            try:
                await self._conn.execute(ddl)
            except aiosqlite.OperationalError:
                pass
        await self._conn.commit()

    async def close(self) -> None:
        if self._conn is not None:
            await self._conn.close()
            self._conn = None

    async def is_email_processed(self, gmail_message_id: str) -> bool:
        async with self.conn.execute(
            "SELECT 1 FROM processed_emails WHERE gmail_message_id = ?",
            (gmail_message_id,),
        ) as cur:
            return (await cur.fetchone()) is not None

    async def list_known_email_ids(self, max_failures: int = 3) -> set[str]:
        ids: set[str] = set()
        async with self.conn.execute("SELECT gmail_message_id FROM processed_emails") as cur:
            for row in await cur.fetchall():
                ids.add(str(row["gmail_message_id"]))
        async with self.conn.execute(
            "SELECT gmail_message_id FROM email_failures WHERE fail_count >= ?",
            (max_failures,),
        ) as cur:
            for row in await cur.fetchall():
                ids.add(str(row["gmail_message_id"]))
        return ids

    async def record_email_failure(self, gmail_message_id: str, error_text: str) -> int:
        await self.conn.execute(
            """
            INSERT INTO email_failures (gmail_message_id, fail_count, last_error, updated_at)
            VALUES (?, 1, ?, ?)
            ON CONFLICT(gmail_message_id) DO UPDATE SET
                fail_count = email_failures.fail_count + 1,
                last_error = excluded.last_error,
                updated_at = excluded.updated_at
            """,
            (gmail_message_id, error_text[:500], _now_iso()),
        )
        await self.conn.commit()
        return await self.get_email_fail_count(gmail_message_id)

    async def get_email_fail_count(self, gmail_message_id: str) -> int:
        async with self.conn.execute(
            "SELECT fail_count FROM email_failures WHERE gmail_message_id = ?",
            (gmail_message_id,),
        ) as cur:
            row = await cur.fetchone()
            return int(row["fail_count"]) if row else 0

    async def clear_email_failures(self) -> None:
        await self.conn.execute("DELETE FROM email_failures")
        await self.conn.commit()

    async def record_processed_email(
        self,
        gmail_message_id: str,
        thread_id: str,
        source_box: str,
        sender: str,
        subject: str,
        classification: str,
        urgency: str,
        summary_es: str,
        document_id: int | None,
    ) -> bool:
        try:
            await self.conn.execute(
                """
                INSERT INTO processed_emails
                (gmail_message_id, thread_id, source_box, sender, subject, classification, urgency, summary_es, document_id, processed_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    gmail_message_id,
                    thread_id,
                    source_box,
                    sender,
                    subject,
                    classification,
                    urgency,
                    summary_es,
                    document_id,
                    _now_iso(),
                ),
            )
            await self.conn.commit()
            return True
        except aiosqlite.IntegrityError:
            return False

    async def create_document(
        self,
        source: str,
        category: str,
        title: str,
        sender_org: str,
        doc_date: str | None,
        amount: float | None,
        currency: str | None,
        due_date: str | None,
        iban_or_ref: str | None,
        drive_file_id: str | None,
        drive_link: str | None,
        summary_es: str,
        searchable_text: str,
        gmail_thread_id: str | None = None,
        gmail_message_id: str | None = None,
        contact_email: str | None = None,
        rfc_message_id: str | None = None,
        detected_language: str = "es",
        expiry_date: str | None = None,
    ) -> int:
        cur = await self.conn.execute(
            """
            INSERT INTO documents
            (source, category, title, sender_org, doc_date, amount, currency, due_date, expiry_date, iban_or_ref,
             drive_file_id, drive_link, summary_es, searchable_text, gmail_thread_id, gmail_message_id,
             rfc_message_id, detected_language, contact_email, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                source,
                category,
                title,
                sender_org,
                doc_date,
                amount,
                currency,
                due_date,
                expiry_date,
                iban_or_ref,
                drive_file_id,
                drive_link,
                summary_es,
                searchable_text,
                gmail_thread_id,
                gmail_message_id,
                rfc_message_id,
                detected_language,
                contact_email,
                _now_iso(),
            ),
        )
        await self.conn.commit()
        assert cur.lastrowid is not None
        return int(cur.lastrowid)

    async def get_document(self, document_id: int) -> dict[str, Any] | None:
        async with self.conn.execute("SELECT * FROM documents WHERE id = ?", (document_id,)) as cur:
            row = await cur.fetchone()
            return dict(row) if row else None

    async def search_documents(self, query: str, limit: int = 5) -> list[dict[str, Any]]:
        tokens = _meaningful_tokens(query)
        if not tokens:
            return []
        for op in ("AND", "OR"):
            if op == "OR" and len(tokens) == 1:
                continue
            fts_query = _sanitize_fts_query(query, operator=op)
            if not fts_query:
                continue
            try:
                async with self.conn.execute(
                    """
                    SELECT d.*
                    FROM documents_fts f
                    JOIN documents d ON d.id = f.rowid
                    WHERE documents_fts MATCH ?
                    ORDER BY rank, d.created_at DESC
                    LIMIT ?
                    """,
                    (fts_query, limit),
                ) as cur:
                    rows = [dict(r) for r in await cur.fetchall()]
                    if rows:
                        return rows
            except aiosqlite.OperationalError:
                pass
            # If multi-word AND returned nothing, avoid leaking unrelated single-token hits unless a single token is >= 4 chars
            if op == "AND" and len(tokens) >= 2:
                return []

        like_pattern = f"%{' '.join(tokens)}%"
        async with self.conn.execute(
            """
            SELECT * FROM documents
            WHERE title LIKE ? OR sender_org LIKE ? OR summary_es LIKE ? OR searchable_text LIKE ?
            ORDER BY created_at DESC
            LIMIT ?
            """,
            (like_pattern, like_pattern, like_pattern, like_pattern, limit),
        ) as cur:
            return [dict(r) for r in await cur.fetchall()]

    async def find_known_sender_email(self, org_query: str) -> str | None:
        pattern = f"%{org_query.strip()}%"
        async with self.conn.execute(
            """
            SELECT contact_email FROM documents
            WHERE contact_email IS NOT NULL AND contact_email != ''
              AND (sender_org LIKE ? OR title LIKE ? OR searchable_text LIKE ?)
            ORDER BY created_at DESC
            LIMIT 1
            """,
            (pattern, pattern, pattern),
        ) as cur:
            row = await cur.fetchone()
            if row:
                return str(row["contact_email"])
        return None

    async def create_task(
        self,
        document_id: int | None,
        title_es: str,
        description_es: str,
        category: str,
        urgency: str,
        amount: float | None,
        currency: str | None,
        due_date: str | None,
        grace_until: str | None = None,
        ha_todo_uid: str | None = None,
        calendar_event_id: str | None = None,
        created_at: str | None = None,
        needs_initial_alert: bool = False,
        task_kind: str = "action",
    ) -> int:
        ts = created_at or _now_iso()
        cur = await self.conn.execute(
            """
            INSERT INTO tasks
            (document_id, title_es, description_es, category, urgency, amount, currency, due_date,
             status, grace_until, ha_todo_uid, calendar_event_id, needs_initial_alert, task_kind, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                document_id,
                title_es,
                description_es,
                category,
                urgency,
                amount,
                currency,
                due_date,
                grace_until,
                ha_todo_uid,
                calendar_event_id,
                1 if needs_initial_alert else 0,
                task_kind,
                ts,
                ts,
            ),
        )
        await self.conn.commit()
        assert cur.lastrowid is not None
        return int(cur.lastrowid)

    async def clear_task_initial_alert(self, task_id: int) -> None:
        await self.conn.execute(
            "UPDATE tasks SET needs_initial_alert = 0, updated_at = ? WHERE id = ?",
            (_now_iso(), task_id),
        )
        await self.conn.commit()

    async def get_task(self, task_id: int) -> dict[str, Any] | None:
        async with self.conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)) as cur:
            row = await cur.fetchone()
            return dict(row) if row else None

    async def list_active_tasks(self) -> list[dict[str, Any]]:
        async with self.conn.execute(
            """
            SELECT * FROM tasks
            WHERE status IN ('pending', 'snoozed')
            ORDER BY
                CASE WHEN due_date IS NULL THEN 1 ELSE 0 END,
                due_date ASC,
                created_at DESC
            """
        ) as cur:
            return [dict(r) for r in await cur.fetchall()]

    async def update_task_status(
        self,
        task_id: int,
        status: str,
        snooze_until: str | None = None,
    ) -> None:
        await self.conn.execute(
            "UPDATE tasks SET status = ?, snooze_until = ?, updated_at = ? WHERE id = ?",
            (status, snooze_until, _now_iso(), task_id),
        )
        await self.conn.commit()

    async def set_task_ha_uid(self, task_id: int, ha_todo_uid: str) -> None:
        await self.conn.execute(
            "UPDATE tasks SET ha_todo_uid = ?, updated_at = ? WHERE id = ?",
            (ha_todo_uid, _now_iso(), task_id),
        )
        await self.conn.commit()

    async def set_task_calendar_event_id(self, task_id: int, calendar_event_id: str) -> None:
        await self.conn.execute(
            "UPDATE tasks SET calendar_event_id = ?, updated_at = ? WHERE id = ?",
            (calendar_event_id, _now_iso(), task_id),
        )
        await self.conn.commit()

    async def has_calendar_event_for_source(self, source_key: str) -> bool:
        async with self.conn.execute(
            "SELECT 1 FROM calendar_dedup WHERE source_key = ?", (source_key,)
        ) as cur:
            return (await cur.fetchone()) is not None

    async def record_calendar_event(self, source_key: str, event_id: str) -> None:
        await self.conn.execute(
            "INSERT OR IGNORE INTO calendar_dedup (source_key, event_id, created_at) VALUES (?, ?, ?)",
            (source_key, event_id, _now_iso()),
        )
        await self.conn.commit()

    async def has_reminder_stage_sent(self, task_id: int, stage: str) -> bool:
        task = await self.get_task(task_id)
        if not task:
            return True
        stages: list[str] = json.loads(task.get("reminded_stages") or "[]")
        return stage in stages

    async def mark_reminder_stage_sent(self, task_id: int, stage: str) -> bool:
        task = await self.get_task(task_id)
        if not task:
            return False
        stages: list[str] = json.loads(task.get("reminded_stages") or "[]")
        if stage in stages:
            return False
        stages.append(stage)
        await self.conn.execute(
            "UPDATE tasks SET reminded_stages = ?, updated_at = ? WHERE id = ?",
            (json.dumps(stages), _now_iso(), task_id),
        )
        await self.conn.commit()
        return True

    async def mark_task_escalated(self, task_id: int, escalated_at_iso: str) -> None:
        await self.conn.execute(
            "UPDATE tasks SET escalated_to_karim_at = ?, updated_at = ? WHERE id = ?",
            (escalated_at_iso, _now_iso(), task_id),
        )
        await self.conn.commit()

    async def create_draft_reply(
        self,
        gmail_thread_id: str | None,
        gmail_message_id: str | None,
        to_email: str | None,
        subject: str,
        target_language: str,
        body_formal: str,
        summary_es: str,
        attachment_doc_ids: list[int] | None = None,
    ) -> int:
        cur = await self.conn.execute(
            """
            INSERT INTO draft_replies
            (gmail_thread_id, gmail_message_id, to_email, subject, target_language, body_formal, summary_es, attachment_doc_ids, status, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'pending_confirm', ?)
            """,
            (
                gmail_thread_id,
                gmail_message_id,
                to_email,
                subject,
                target_language,
                body_formal,
                summary_es,
                json.dumps(list(attachment_doc_ids or [])),
                _now_iso(),
            ),
        )
        await self.conn.commit()
        assert cur.lastrowid is not None
        return int(cur.lastrowid)

    async def get_draft_reply(self, draft_id: int) -> dict[str, Any] | None:
        async with self.conn.execute(
            "SELECT * FROM draft_replies WHERE id = ?", (draft_id,)
        ) as cur:
            row = await cur.fetchone()
            return dict(row) if row else None

    async def update_draft_status(self, draft_id: int, status: str) -> None:
        await self.conn.execute(
            "UPDATE draft_replies SET status = ? WHERE id = ?",
            (status, draft_id),
        )
        await self.conn.commit()

    async def update_draft_body(
        self, draft_id: int, body_formal: str, summary_es: str
    ) -> None:
        await self.conn.execute(
            "UPDATE draft_replies SET body_formal = ?, summary_es = ? WHERE id = ?",
            (body_formal, summary_es, draft_id),
        )
        await self.conn.commit()

    async def update_draft_to_email(self, draft_id: int, to_email: str) -> None:
        await self.conn.execute(
            "UPDATE draft_replies SET to_email = ? WHERE id = ?",
            (to_email.strip(), draft_id),
        )
        await self.conn.commit()

    async def mark_draft_sent(
        self,
        draft_id: int,
        sent_message_id: str,
        sent_thread_id: str | None,
        sent_at: str,
    ) -> None:
        await self.conn.execute(
            """
            UPDATE draft_replies
            SET status = 'sent',
                sent_message_id = ?,
                sent_thread_id = COALESCE(NULLIF(?, ''), gmail_thread_id),
                sent_at = ?,
                followup_status = CASE
                    WHEN COALESCE(NULLIF(?, ''), gmail_thread_id) IS NOT NULL
                         AND COALESCE(NULLIF(?, ''), gmail_thread_id) != ''
                    THEN 'watching'
                    ELSE 'none'
                END
            WHERE id = ?
            """,
            (sent_message_id, sent_thread_id or "", sent_at, sent_thread_id or "", sent_thread_id or "", draft_id),
        )
        await self.conn.commit()

    async def list_watching_sent_drafts(self) -> list[dict[str, Any]]:
        async with self.conn.execute(
            """
            SELECT * FROM draft_replies
            WHERE status = 'sent'
              AND followup_status = 'watching'
              AND sent_at IS NOT NULL
              AND COALESCE(sent_thread_id, gmail_thread_id) IS NOT NULL
            ORDER BY sent_at ASC
            """
        ) as cur:
            return [dict(r) for r in await cur.fetchall()]

    async def update_draft_followup_status(self, draft_id: int, followup_status: str) -> None:
        await self.conn.execute(
            "UPDATE draft_replies SET followup_status = ? WHERE id = ?",
            (followup_status, draft_id),
        )
        await self.conn.commit()

    async def append_conversation(
        self, user_id: int, role: str, content: str, max_history: int = 12
    ) -> None:
        await self.conn.execute(
            "INSERT INTO conversation_history (user_id, role, content, created_at) VALUES (?, ?, ?, ?)",
            (user_id, role, content, _now_iso()),
        )
        await self.conn.execute(
            """
            DELETE FROM conversation_history
            WHERE user_id = ? AND id NOT IN (
                SELECT id FROM conversation_history
                WHERE user_id = ?
                ORDER BY id DESC
                LIMIT ?
            )
            """,
            (user_id, user_id, max_history),
        )
        await self.conn.commit()

    async def get_conversation(self, user_id: int, limit: int = 12) -> list[dict[str, Any]]:
        async with self.conn.execute(
            """
            SELECT role, content, created_at FROM (
                SELECT id, role, content, created_at
                FROM conversation_history
                WHERE user_id = ?
                ORDER BY id DESC
                LIMIT ?
            ) ORDER BY id ASC
            """,
            (user_id, limit),
        ) as cur:
            return [dict(r) for r in await cur.fetchall()]

    async def get_state(self, key: str) -> str | None:
        async with self.conn.execute(
            "SELECT value FROM system_state WHERE key = ?", (key,)
        ) as cur:
            row = await cur.fetchone()
            return str(row["value"]) if row else None

    async def set_state(self, key: str, value: str) -> None:
        await self.conn.execute(
            """
            INSERT INTO system_state (key, value, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at
            """,
            (key, value, _now_iso()),
        )
        await self.conn.commit()

    async def get_weekly_stats(self, since_iso: str) -> dict[str, Any]:
        try:
            parsed = datetime.fromisoformat(since_iso)
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=UTC)
            since_utc = parsed.astimezone(UTC).isoformat()
        except ValueError:
            since_utc = since_iso
        async with self.conn.execute(
            "SELECT COUNT(*) AS cnt FROM documents WHERE created_at >= ?", (since_utc,)
        ) as cur:
            archived_count = int((await cur.fetchone())["cnt"])
        active_tasks = await self.list_active_tasks()
        urgent_tasks = [t for t in active_tasks if t["urgency"] in ("high", "critical")]
        return {
            "archived_count": archived_count,
            "active_tasks": active_tasks,
            "urgent_tasks": urgent_tasks,
        }

    async def list_expiring_documents(self) -> list[dict[str, Any]]:
        async with self.conn.execute(
            """
            SELECT * FROM documents
            WHERE expiry_date IS NOT NULL AND expiry_date != ''
            ORDER BY expiry_date ASC
            """
        ) as cur:
            return [dict(r) for r in await cur.fetchall()]

    async def has_expiry_stage_sent(self, document_id: int, stage: str) -> bool:
        doc = await self.get_document(document_id)
        if not doc:
            return True
        stages: list[str] = json.loads(doc.get("expiry_reminded_stages") or "[]")
        return stage in stages

    async def mark_expiry_stage_sent(self, document_id: int, stage: str) -> bool:
        doc = await self.get_document(document_id)
        if not doc:
            return False
        stages: list[str] = json.loads(doc.get("expiry_reminded_stages") or "[]")
        if stage in stages:
            return False
        stages.append(stage)
        await self.conn.execute(
            "UPDATE documents SET expiry_reminded_stages = ? WHERE id = ?",
            (json.dumps(stages), document_id),
        )
        await self.conn.commit()
        return True

    async def get_morning_brief_items(self, today_iso: str) -> list[dict[str, Any]]:
        async with self.conn.execute(
            """
            SELECT * FROM tasks
            WHERE status IN ('pending', 'snoozed')
              AND due_date IS NOT NULL
              AND due_date <= ?
            ORDER BY due_date ASC,
                CASE urgency
                    WHEN 'critical' THEN 0
                    WHEN 'high' THEN 1
                    WHEN 'medium' THEN 2
                    ELSE 3
                END ASC
            """,
            (today_iso[:10],),
        ) as cur:
            return [dict(r) for r in await cur.fetchall()]

    async def list_finance_rows(self) -> list[dict[str, Any]]:
        async with self.conn.execute(
            """
            SELECT
                t.id,
                COALESCE(d.doc_date, substr(t.created_at, 1, 10)) AS doc_date,
                COALESCE(d.sender_org, t.title_es) AS sender_org,
                t.title_es,
                t.category,
                t.amount,
                COALESCE(t.currency, 'EUR') AS currency,
                t.due_date,
                t.status,
                d.iban_or_ref
            FROM tasks t
            LEFT JOIN documents d ON d.id = t.document_id
            WHERE t.amount IS NOT NULL
            ORDER BY
                CASE WHEN t.status IN ('pending', 'snoozed') THEN 0 ELSE 1 END,
                CASE WHEN t.due_date IS NULL THEN 1 ELSE 0 END,
                t.due_date ASC
            """
        ) as cur:
            return [dict(r) for r in await cur.fetchall()]

    async def set_profile_field(
        self,
        key: str,
        value: str,
        source_doc_id: int | None = None,
        overwrite: bool = True,
    ) -> bool:
        clean_key = key.strip().lower()
        clean_val = value.strip()
        if not clean_key or not clean_val:
            return False
        if not overwrite:
            async with self.conn.execute(
                "SELECT field_value FROM user_profile WHERE field_key = ?", (clean_key,)
            ) as cur:
                existing = await cur.fetchone()
                if existing and str(existing["field_value"]).strip():
                    return False
        await self.conn.execute(
            """
            INSERT INTO user_profile (field_key, field_value, source_doc_id, updated_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(field_key) DO UPDATE SET
                field_value = excluded.field_value,
                source_doc_id = COALESCE(excluded.source_doc_id, user_profile.source_doc_id),
                updated_at = excluded.updated_at
            """,
            (clean_key, clean_val, source_doc_id, _now_iso()),
        )
        await self.conn.commit()
        return True

    async def delete_profile_field(self, key: str) -> bool:
        cur = await self.conn.execute(
            "DELETE FROM user_profile WHERE field_key = ?", (key.strip().lower(),)
        )
        await self.conn.commit()
        return (cur.rowcount or 0) > 0

    async def get_profile(self) -> dict[str, str]:
        async with self.conn.execute(
            "SELECT field_key, field_value FROM user_profile ORDER BY field_key ASC"
        ) as cur:
            return {str(r["field_key"]): str(r["field_value"]) for r in await cur.fetchall()}

    async def get_previous_org_amount(
        self,
        sender_org: str,
        currency: str,
        exclude_doc_id: int,
        category: str | None = None,
    ) -> float | None:
        org = (sender_org or "").strip().lower()
        cur_code = (currency or "EUR").strip().upper()
        if not org or org == "desconocido":
            return None
        if category:
            sql = """
                SELECT amount FROM documents
                WHERE LOWER(sender_org) = ?
                  AND UPPER(COALESCE(currency, 'EUR')) = ?
                  AND category = ?
                  AND id != ?
                  AND amount IS NOT NULL
                  AND amount > 0
                ORDER BY COALESCE(doc_date, substr(created_at, 1, 10)) DESC, id DESC
                LIMIT 1
            """
            params: tuple[Any, ...] = (org, cur_code, category, exclude_doc_id)
        else:
            sql = """
                SELECT amount FROM documents
                WHERE LOWER(sender_org) = ?
                  AND UPPER(COALESCE(currency, 'EUR')) = ?
                  AND id != ?
                  AND amount IS NOT NULL
                  AND amount > 0
                ORDER BY COALESCE(doc_date, substr(created_at, 1, 10)) DESC, id DESC
                LIMIT 1
            """
            params = (org, cur_code, exclude_doc_id)
        async with self.conn.execute(sql, params) as cur:
            row = await cur.fetchone()
            return float(row["amount"]) if row else None

    async def get_monthly_spending(self, year_month: str) -> dict[str, Any]:
        prefix = f"{year_month[:7]}%"
        async with self.conn.execute(
            """
            SELECT id, title, sender_org, category, amount,
                   COALESCE(doc_date, substr(created_at, 1, 10)) AS eff_date
            FROM documents
            WHERE COALESCE(doc_date, substr(created_at, 1, 10)) LIKE ?
              AND UPPER(COALESCE(currency, 'EUR')) = 'EUR'
              AND amount IS NOT NULL
              AND amount > 0
            ORDER BY amount DESC, id DESC
            """,
            (prefix,),
        ) as cur:
            rows = [dict(r) for r in await cur.fetchall()]
        total = round(sum(float(r["amount"]) for r in rows), 2)
        cat_totals: dict[str, float] = {}
        for r in rows:
            cat = str(r["category"])
            cat_totals[cat] = round(cat_totals.get(cat, 0.0) + float(r["amount"]), 2)
        by_category = sorted(cat_totals.items(), key=lambda kv: kv[1], reverse=True)
        return {
            "year_month": year_month[:7],
            "total_eur": total,
            "by_category": by_category,
            "items": rows,
        }

    async def upsert_school_grades(
        self,
        document_id: int | None,
        grades: list[Any],
        recorded_date: str,
    ) -> tuple[int, list[Any]]:
        """Upsert grades (guarding against stale overwrites); return (saved_count, newly_failing_grades)."""
        saved = 0
        newly_failing: list[Any] = []
        now_iso = _now_iso()
        rec_date = recorded_date[:10]
        for g in grades:
            subject = str(g.subject).strip()
            grade_text = str(g.grade_text).strip()
            if not subject or not grade_text:
                continue
            student_name = str(getattr(g, "student_name", "") or "").strip()
            term = str(g.term or "").strip()
            base_subj_norm = re.sub(r"\s+", " ", subject.lower())
            student_norm = re.sub(r"\s+", " ", student_name.lower())
            subj_norm = f"{student_norm}::{base_subj_norm}" if student_norm else base_subj_norm
            term_norm = re.sub(r"\s+", " ", term.lower())

            async with self.conn.execute(
                "SELECT is_below_average, recorded_date FROM school_grades WHERE subject_norm = ? AND term_norm = ?",
                (subj_norm, term_norm),
            ) as cur:
                prev = await cur.fetchone()

            if prev is not None and str(prev["recorded_date"]) > rec_date:
                # Never overwrite a newer grade with an older bulletin/email
                continue

            was_already_failing = prev is not None and int(prev["is_below_average"]) == 1
            await self.conn.execute(
                """
                INSERT INTO school_grades
                (document_id, student_name, subject, subject_norm, grade_text, grade_numeric, scale_max, absenteeism_pct, term, term_norm, comment_es, is_below_average, recorded_date, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(subject_norm, term_norm) DO UPDATE SET
                    document_id = COALESCE(excluded.document_id, school_grades.document_id),
                    student_name = COALESCE(NULLIF(TRIM(excluded.student_name), ''), school_grades.student_name),
                    subject = excluded.subject,
                    grade_text = excluded.grade_text,
                    grade_numeric = excluded.grade_numeric,
                    scale_max = COALESCE(excluded.scale_max, school_grades.scale_max),
                    absenteeism_pct = COALESCE(excluded.absenteeism_pct, school_grades.absenteeism_pct),
                    term = excluded.term,
                    comment_es = COALESCE(NULLIF(TRIM(excluded.comment_es), ''), school_grades.comment_es),
                    is_below_average = excluded.is_below_average,
                    recorded_date = excluded.recorded_date
                WHERE excluded.recorded_date >= school_grades.recorded_date
                """,
                (
                    document_id,
                    student_name,
                    subject,
                    subj_norm,
                    grade_text,
                    g.grade_numeric,
                    getattr(g, "scale_max", None),
                    getattr(g, "absenteeism_pct", None),
                    term,
                    term_norm,
                    g.comment_es,
                    1 if g.is_below_average else 0,
                    rec_date,
                    now_iso,
                ),
            )
            saved += 1
            if g.is_below_average and not was_already_failing:
                newly_failing.append(g)
        if saved:
            await self.conn.commit()
        return saved, newly_failing

    async def list_school_grades(self, term: str | None = None) -> list[dict[str, Any]]:
        if term:
            async with self.conn.execute(
                """
                SELECT * FROM school_grades
                WHERE term_norm = ?
                ORDER BY student_name ASC, subject ASC
                """,
                (re.sub(r"\s+", " ", term.strip().lower()),),
            ) as cur:
                return [dict(r) for r in await cur.fetchall()]
        async with self.conn.execute(
            """
            SELECT * FROM school_grades
            ORDER BY student_name ASC, term DESC, subject ASC
            """
        ) as cur:
            return [dict(r) for r in await cur.fetchall()]

    async def record_school_event(
        self,
        document_id: int | None,
        event: Any,
        source_uid: str | None = None,
    ) -> int:
        ev_id, _ = await self.record_school_event_with_status(
            document_id, event, source_uid=source_uid
        )
        return ev_id

    async def record_school_event_with_status(
        self,
        document_id: int | None,
        event: Any,
        source_uid: str | None = None,
    ) -> tuple[int, bool]:
        """Atomically insert/upsert school event and return (id, is_new)."""
        student_name = str(getattr(event, "student_name", "") or "").strip()
        if source_uid:
            async with self.conn.execute(
                "SELECT id FROM school_events WHERE source_uid = ?", (source_uid,)
            ) as cur:
                existed = (await cur.fetchone()) is not None
            async with self.conn.execute(
                """
                INSERT INTO school_events
                (document_id, source_uid, student_name, event_type, title_es, event_date, summary_es, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(source_uid) DO UPDATE SET
                    student_name = COALESCE(NULLIF(TRIM(excluded.student_name), ''), school_events.student_name),
                    event_type = excluded.event_type,
                    title_es = excluded.title_es,
                    event_date = excluded.event_date,
                    summary_es = excluded.summary_es
                RETURNING id
                """,
                (
                    document_id,
                    source_uid,
                    student_name,
                    str(event.event_type),
                    str(event.title_es),
                    event.event_date,
                    str(event.summary_es or ""),
                    _now_iso(),
                ),
            ) as cur:
                row = await cur.fetchone()
            await self.conn.commit()
            assert row is not None
            return int(row["id"]), not existed

        cur = await self.conn.execute(
            """
            INSERT INTO school_events
            (document_id, source_uid, student_name, event_type, title_es, event_date, summary_es, created_at)
            VALUES (?, NULL, ?, ?, ?, ?, ?, ?)
            """,
            (
                document_id,
                student_name,
                str(event.event_type),
                str(event.title_es),
                event.event_date,
                str(event.summary_es or ""),
                _now_iso(),
            ),
        )
        await self.conn.commit()
        assert cur.lastrowid is not None
        return int(cur.lastrowid), True

    async def list_upcoming_school_events(
        self, today_iso: str, limit: int = 12
    ) -> list[dict[str, Any]]:
        async with self.conn.execute(
            """
            SELECT * FROM school_events
            WHERE event_date IS NOT NULL AND event_date >= ?
              AND event_type IN ('exam', 'homework', 'trip', 'meeting')
            ORDER BY event_date ASC, id ASC
            LIMIT ?
            """,
            (today_iso[:10], limit),
        ) as cur:
            return [dict(r) for r in await cur.fetchall()]

    async def list_recent_school_events(
        self, event_types: tuple[str, ...] | None = None, limit: int = 10
    ) -> list[dict[str, Any]]:
        if event_types:
            placeholders = ",".join("?" for _ in event_types)
            async with self.conn.execute(
                f"""
                SELECT * FROM school_events
                WHERE event_type IN ({placeholders})
                ORDER BY COALESCE(event_date, substr(created_at, 1, 10)) DESC, id DESC
                LIMIT ?
                """,
                (*event_types, limit),
            ) as cur:
                return [dict(r) for r in await cur.fetchall()]
        async with self.conn.execute(
            """
            SELECT * FROM school_events
            ORDER BY COALESCE(event_date, substr(created_at, 1, 10)) DESC, id DESC
            LIMIT ?
            """,
            (limit,),
        ) as cur:
            return [dict(r) for r in await cur.fetchall()]
