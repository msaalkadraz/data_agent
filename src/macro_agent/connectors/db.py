"""Local SQLite state & audit database stored strictly inside WORKSPACE_ROOT/data/state.db."""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from macro_agent.profiles.schema import CompanyProfile
from macro_agent.security.sandbox import WorkspaceGuard


def _validate_cid(company_id: str, *, allow_global: bool = False) -> str:
    if allow_global and company_id == "_global":
        return "_global"
    return CompanyProfile.validate_slug(company_id)


def utcnow_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


BUILTIN_CORE_SITES: list[dict[str, Any]] = [
    {
        "site_key": "bis",
        "name": "BIS — Bank for International Settlements",
        "url": "https://www.bis.org/doclist/bispapers.rss",
        "watcher_type": "builtin_bis",
        "feed_url": "https://www.bis.org/doclist/bispapers.rss",
        "link_pattern": r"(bis\.org/publications/|bis\.org/publ/|bis\.org/speeches/|bis\.org/review/)",
        "interval_minutes": 60,
        "is_builtin": 1,
    },
    {
        "site_key": "wb",
        "name": "World Bank — Documents & Reports API",
        "url": "https://search.worldbank.org/api/v3/wds?format=json&rows=20&os=0&docty_exact=Policy+Research+Working+Paper",
        "watcher_type": "builtin_wb",
        "feed_url": "https://search.worldbank.org/api/v3/wds?format=json&rows=20&os=0&docty_exact=Policy+Research+Working+Paper",
        "link_pattern": r"worldbank\.org",
        "interval_minutes": 60,
        "is_builtin": 1,
    },
    {
        "site_key": "wto",
        "name": "WTO — World Trade Organization",
        "url": "https://www.wto.org/library/rss/latest_news_e.xml",
        "watcher_type": "builtin_wto",
        "feed_url": "https://www.wto.org/library/rss/latest_news_e.xml",
        "link_pattern": r"wto\.org/(english/)?(news_e|res_e|tratop_e)/",
        "interval_minutes": 60,
        "is_builtin": 1,
    },
    {
        "site_key": "imf",
        "name": "IMF — International Monetary Fund",
        "url": "https://www.imf.org/en/Publications",
        "watcher_type": "builtin_imf",
        "feed_url": "https://www.imf.org/en/News/rss",
        "link_pattern": r"imf\.org/en/(Publications|News|Blogs)/",
        "interval_minutes": 60,
        "is_builtin": 1,
    },
    {
        "site_key": "oecd",
        "name": "OECD — Organisation for Economic Co-operation and Development",
        "url": "https://www.oecd.org/en/newsroom.html",
        "watcher_type": "builtin_oecd",
        "feed_url": "",
        "link_pattern": r"oecd\.org/en/(publications|newsroom|topics)/",
        "interval_minutes": 60,
        "is_builtin": 1,
    },
    {
        "site_key": "unctad",
        "name": "UNCTAD — UN Trade and Development",
        "url": "https://unctad.org/publications",
        "watcher_type": "builtin_unctad",
        "feed_url": "https://unctad.org/rss.xml",
        "link_pattern": r"unctad\.org/(publication|news|press-material)/",
        "interval_minutes": 60,
        "is_builtin": 1,
    },
]


class StateDB:
    """Thread-safe SQLite store strictly bound to <WORKSPACE_ROOT>/data/state.db."""

    def __init__(self, guard: WorkspaceGuard) -> None:
        self.guard = guard
        self.db_path: Path = self.guard.resolve_inside("data/state.db")
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.db_path, timeout=30.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    def _init_schema(self) -> None:
        with self.connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS watched_sites (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    company_id TEXT NOT NULL,
                    site_key TEXT NOT NULL,
                    name TEXT NOT NULL,
                    url TEXT NOT NULL,
                    watcher_type TEXT NOT NULL,
                    feed_url TEXT DEFAULT '',
                    link_pattern TEXT DEFAULT '',
                    interval_minutes INTEGER NOT NULL DEFAULT 60,
                    enabled INTEGER NOT NULL DEFAULT 1,
                    etag TEXT DEFAULT '',
                    last_modified TEXT DEFAULT '',
                    last_checked_at TEXT DEFAULT '',
                    last_status TEXT DEFAULT 'pending',
                    last_error TEXT DEFAULT '',
                    is_builtin INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    UNIQUE(company_id, site_key)
                );

                CREATE TABLE IF NOT EXISTS discovered_items (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    company_id TEXT NOT NULL,
                    site_id INTEGER NOT NULL,
                    source_name TEXT NOT NULL,
                    external_id TEXT NOT NULL,
                    url TEXT NOT NULL,
                    title TEXT NOT NULL,
                    summary TEXT DEFAULT '',
                    published_at TEXT DEFAULT '',
                    pdf_url TEXT DEFAULT '',
                    financial_pillars_json TEXT DEFAULT '[]',
                    relevance_score REAL DEFAULT 0.0,
                    is_financial INTEGER NOT NULL DEFAULT 1,
                    status TEXT NOT NULL DEFAULT 'new',
                    detected_at TEXT NOT NULL,
                    doc_path TEXT DEFAULT '',
                    FOREIGN KEY(site_id) REFERENCES watched_sites(id) ON DELETE CASCADE,
                    UNIQUE(company_id, url)
                );

                CREATE TABLE IF NOT EXISTS scan_runs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    company_id TEXT NOT NULL,
                    started_at TEXT NOT NULL,
                    finished_at TEXT DEFAULT '',
                    sites_checked INTEGER DEFAULT 0,
                    new_items INTEGER DEFAULT 0,
                    financial_items INTEGER DEFAULT 0,
                    notifications_sent INTEGER DEFAULT 0,
                    status TEXT DEFAULT 'running',
                    summary_json TEXT DEFAULT '{}'
                );

                CREATE TABLE IF NOT EXISTS notifications (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    company_id TEXT NOT NULL,
                    item_id INTEGER DEFAULT NULL,
                    channel TEXT NOT NULL,
                    title TEXT NOT NULL,
                    message TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'sent',
                    created_at TEXT NOT NULL,
                    read_at TEXT DEFAULT ''
                );

                CREATE TABLE IF NOT EXISTS reports (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    company_id TEXT NOT NULL,
                    item_id INTEGER DEFAULT NULL,
                    title TEXT NOT NULL,
                    source_name TEXT NOT NULL,
                    source_url TEXT DEFAULT '',
                    docx_rel_path TEXT NOT NULL,
                    provider TEXT DEFAULT '',
                    model TEXT DEFAULT '',
                    grounding_ok INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS app_settings (
                    company_id TEXT NOT NULL,
                    key TEXT NOT NULL,
                    value_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (company_id, key)
                );
                """
            )

    def seed_builtin_sites(self, company_id: str) -> None:
        company_id = _validate_cid(company_id)
        now = utcnow_iso()
        with self.connect() as conn:
            for site in BUILTIN_CORE_SITES:
                conn.execute(
                    """
                    INSERT OR IGNORE INTO watched_sites
                    (company_id, site_key, name, url, watcher_type, feed_url, link_pattern,
                     interval_minutes, enabled, is_builtin, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
                    """,
                    (
                        company_id,
                        site["site_key"],
                        site["name"],
                        site["url"],
                        site["watcher_type"],
                        site["feed_url"],
                        site["link_pattern"],
                        site["interval_minutes"],
                        site["is_builtin"],
                        now,
                    ),
                )
            # Migrate stale built-in BIS pattern / WB unfiltered URL without overwriting user edits
            conn.execute(
                """
                UPDATE watched_sites SET link_pattern = ?
                WHERE company_id = ? AND site_key = 'bis' AND is_builtin = 1
                  AND link_pattern = '(bis\\.org/publ/|bis\\.org/speeches/|bis\\.org/review/)'
                """,
                (BUILTIN_CORE_SITES[0]["link_pattern"], company_id),
            )
            conn.execute(
                """
                UPDATE watched_sites SET url = ?, feed_url = ?
                WHERE company_id = ? AND site_key = 'wb' AND is_builtin = 1
                  AND url = 'https://search.worldbank.org/api/v3/wds?format=json&rows=20&os=0'
                """,
                (BUILTIN_CORE_SITES[1]["url"], BUILTIN_CORE_SITES[1]["feed_url"], company_id),
            )

    def list_watched_sites(self, company_id: str, *, only_enabled: bool = False) -> list[dict[str, Any]]:
        company_id = _validate_cid(company_id)
        self.seed_builtin_sites(company_id)
        query = "SELECT * FROM watched_sites WHERE company_id = ?"
        params: list[Any] = [company_id]
        if only_enabled:
            query += " AND enabled = 1"
        query += " ORDER BY is_builtin DESC, id ASC"
        with self.connect() as conn:
            rows = conn.execute(query, params).fetchall()
        return [dict(r) for r in rows]

    def get_watched_site(self, company_id: str, site_id: int) -> dict[str, Any] | None:
        company_id = _validate_cid(company_id)
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM watched_sites WHERE company_id = ? AND id = ?",
                (company_id, site_id),
            ).fetchone()
        return dict(row) if row else None

    def upsert_watched_site(
        self,
        company_id: str,
        *,
        site_key: str,
        name: str,
        url: str,
        watcher_type: str,
        feed_url: str = "",
        link_pattern: str = "",
        interval_minutes: int = 60,
        enabled: bool = True,
        is_builtin: bool = False,
    ) -> dict[str, Any]:
        company_id = _validate_cid(company_id)
        now = utcnow_iso()
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO watched_sites
                (company_id, site_key, name, url, watcher_type, feed_url, link_pattern,
                 interval_minutes, enabled, is_builtin, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(company_id, site_key) DO UPDATE SET
                    name = excluded.name,
                    url = excluded.url,
                    watcher_type = excluded.watcher_type,
                    feed_url = excluded.feed_url,
                    link_pattern = excluded.link_pattern,
                    interval_minutes = excluded.interval_minutes,
                    enabled = excluded.enabled
                """,
                (
                    company_id,
                    site_key,
                    name,
                    url,
                    watcher_type,
                    feed_url,
                    link_pattern,
                    interval_minutes,
                    1 if enabled else 0,
                    1 if is_builtin else 0,
                    now,
                ),
            )
            row = conn.execute(
                "SELECT * FROM watched_sites WHERE company_id = ? AND site_key = ?",
                (company_id, site_key),
            ).fetchone()
        assert row is not None
        return dict(row)

    def update_site_settings(
        self,
        company_id: str,
        site_id: int,
        *,
        enabled: bool | None = None,
        interval_minutes: int | None = None,
        name: str | None = None,
        link_pattern: str | None = None,
    ) -> dict[str, Any] | None:
        site = self.get_watched_site(company_id, site_id)
        if not site:
            return None
        with self.connect() as conn:
            conn.execute(
                """
                UPDATE watched_sites SET
                    enabled = COALESCE(?, enabled),
                    interval_minutes = COALESCE(?, interval_minutes),
                    name = COALESCE(?, name),
                    link_pattern = COALESCE(?, link_pattern)
                WHERE company_id = ? AND id = ?
                """,
                (
                    None if enabled is None else (1 if enabled else 0),
                    interval_minutes,
                    name,
                    link_pattern,
                    company_id,
                    site_id,
                ),
            )
        return self.get_watched_site(company_id, site_id)

    def delete_custom_site(self, company_id: str, site_id: int) -> bool:
        company_id = _validate_cid(company_id)
        with self.connect() as conn:
            cur = conn.execute(
                "DELETE FROM watched_sites WHERE company_id = ? AND id = ? AND is_builtin = 0",
                (company_id, site_id),
            )
            return cur.rowcount > 0

    def update_site_poll_state(
        self,
        site_id: int,
        *,
        status: str,
        etag: str | None = None,
        last_modified: str | None = None,
        error: str = "",
    ) -> None:
        with self.connect() as conn:
            conn.execute(
                """
                UPDATE watched_sites SET
                    last_checked_at = ?,
                    last_status = ?,
                    etag = COALESCE(?, etag),
                    last_modified = COALESCE(?, last_modified),
                    last_error = ?
                WHERE id = ?
                """,
                (utcnow_iso(), status, etag, last_modified, error, site_id),
            )

    def insert_discovered_item(
        self,
        *,
        company_id: str,
        site_id: int,
        source_name: str,
        external_id: str,
        url: str,
        title: str,
        summary: str = "",
        published_at: str = "",
        pdf_url: str = "",
        financial_pillars: list[str] | None = None,
        relevance_score: float = 0.0,
        is_financial: bool = True,
    ) -> tuple[dict[str, Any], bool]:
        """Insert a discovered item if new for this company. Returns (item_dict, inserted_bool)."""
        company_id = _validate_cid(company_id)
        pillars_json = json.dumps(financial_pillars or [], ensure_ascii=False)
        now = utcnow_iso()
        with self.connect() as conn:
            existing = conn.execute(
                "SELECT * FROM discovered_items WHERE company_id = ? AND url = ?",
                (company_id, url),
            ).fetchone()
            if existing:
                return dict(existing), False

            cur = conn.execute(
                """
                INSERT INTO discovered_items
                (company_id, site_id, source_name, external_id, url, title, summary,
                 published_at, pdf_url, financial_pillars_json, relevance_score,
                 is_financial, status, detected_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'new', ?)
                """,
                (
                    company_id,
                    site_id,
                    source_name,
                    external_id,
                    url,
                    title,
                    summary,
                    published_at,
                    pdf_url,
                    pillars_json,
                    relevance_score,
                    1 if is_financial else 0,
                    now,
                ),
            )
            row = conn.execute(
                "SELECT * FROM discovered_items WHERE id = ?",
                (cur.lastrowid,),
            ).fetchone()
        assert row is not None
        return dict(row), True

    def list_discovered_items(
        self,
        company_id: str,
        *,
        limit: int = 100,
        only_financial: bool | None = None,
        status: str | None = None,
        exclude_dismissed: bool = True,
    ) -> list[dict[str, Any]]:
        company_id = _validate_cid(company_id)
        query = "SELECT * FROM discovered_items WHERE company_id = ?"
        params: list[Any] = [company_id]
        if only_financial is not None:
            query += " AND is_financial = ?"
            params.append(1 if only_financial else 0)
        if status:
            query += " AND status = ?"
            params.append(status)
        elif exclude_dismissed:
            query += " AND status != 'dismissed'"
        query += " ORDER BY COALESCE(NULLIF(published_at, ''), detected_at) DESC, id DESC LIMIT ?"
        params.append(limit)
        with self.connect() as conn:
            rows = conn.execute(query, params).fetchall()
        results = []
        for r in rows:
            d = dict(r)
            try:
                d["financial_pillars"] = json.loads(d.get("financial_pillars_json") or "[]")
            except Exception:
                d["financial_pillars"] = []
            results.append(d)
        return results

    def get_discovered_item(self, company_id: str, item_id: int) -> dict[str, Any] | None:
        company_id = _validate_cid(company_id)
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM discovered_items WHERE company_id = ? AND id = ?",
                (company_id, item_id),
            ).fetchone()
        if not row:
            return None
        d = dict(row)
        try:
            d["financial_pillars"] = json.loads(d.get("financial_pillars_json") or "[]")
        except Exception:
            d["financial_pillars"] = []
        return d

    def update_item_status(self, company_id: str, item_id: int, status: str, doc_path: str | None = None) -> None:
        company_id = _validate_cid(company_id)
        with self.connect() as conn:
            conn.execute(
                """
                UPDATE discovered_items SET
                    status = ?,
                    doc_path = COALESCE(?, doc_path)
                WHERE company_id = ? AND id = ?
                """,
                (status, doc_path, company_id, item_id),
            )

    def create_scan_run(self, company_id: str) -> int:
        company_id = _validate_cid(company_id)
        with self.connect() as conn:
            cur = conn.execute(
                "INSERT INTO scan_runs (company_id, started_at, status) VALUES (?, ?, 'running')",
                (company_id, utcnow_iso()),
            )
            return int(cur.lastrowid)

    def finish_scan_run(
        self,
        run_id: int,
        *,
        sites_checked: int,
        new_items: int,
        financial_items: int,
        notifications_sent: int,
        status: str = "completed",
        summary: dict[str, Any] | None = None,
    ) -> None:
        with self.connect() as conn:
            conn.execute(
                """
                UPDATE scan_runs SET
                    finished_at = ?,
                    sites_checked = ?,
                    new_items = ?,
                    financial_items = ?,
                    notifications_sent = ?,
                    status = ?,
                    summary_json = ?
                WHERE id = ?
                """,
                (
                    utcnow_iso(),
                    sites_checked,
                    new_items,
                    financial_items,
                    notifications_sent,
                    status,
                    json.dumps(summary or {}, ensure_ascii=False),
                    run_id,
                ),
            )

    def list_scan_runs(self, company_id: str, limit: int = 30) -> list[dict[str, Any]]:
        company_id = _validate_cid(company_id)
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM scan_runs WHERE company_id = ? ORDER BY id DESC LIMIT ?",
                (company_id, limit),
            ).fetchall()
        return [dict(r) for r in rows]

    def add_notification(
        self,
        *,
        company_id: str,
        channel: str,
        title: str,
        message: str,
        status: str = "sent",
        item_id: int | None = None,
    ) -> dict[str, Any]:
        company_id = _validate_cid(company_id)
        now = utcnow_iso()
        with self.connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO notifications (company_id, item_id, channel, title, message, status, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (company_id, item_id, channel, title, message, status, now),
            )
            row = conn.execute("SELECT * FROM notifications WHERE id = ?", (cur.lastrowid,)).fetchone()
        assert row is not None
        return dict(row)

    def list_notifications(self, company_id: str, limit: int = 50, unread_only: bool = False) -> list[dict[str, Any]]:
        company_id = _validate_cid(company_id)
        query = "SELECT * FROM notifications WHERE company_id = ?"
        params: list[Any] = [company_id]
        if unread_only:
            query += " AND (read_at IS NULL OR read_at = '')"
        query += " ORDER BY id DESC LIMIT ?"
        params.append(limit)
        with self.connect() as conn:
            rows = conn.execute(query, params).fetchall()
        return [dict(r) for r in rows]

    def list_queued_notifications(self, company_id: str) -> list[dict[str, Any]]:
        company_id = _validate_cid(company_id)
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM notifications WHERE company_id = ? AND status = 'queued_quiet_hours' ORDER BY id ASC",
                (company_id,),
            ).fetchall()
        return [dict(r) for r in rows]

    def update_notification_status(self, notification_id: int, status: str) -> None:
        with self.connect() as conn:
            conn.execute("UPDATE notifications SET status = ? WHERE id = ?", (status, notification_id))

    def mark_notifications_read(self, company_id: str) -> None:
        company_id = _validate_cid(company_id)
        with self.connect() as conn:
            conn.execute(
                "UPDATE notifications SET read_at = ? WHERE company_id = ? AND (read_at IS NULL OR read_at = '')",
                (utcnow_iso(), company_id),
            )

    def add_report_record(
        self,
        *,
        company_id: str,
        title: str,
        source_name: str,
        source_url: str,
        docx_rel_path: str,
        provider: str,
        model: str,
        grounding_ok: bool,
        item_id: int | None = None,
    ) -> dict[str, Any]:
        company_id = _validate_cid(company_id)
        now = utcnow_iso()
        with self.connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO reports
                (company_id, item_id, title, source_name, source_url, docx_rel_path, provider, model, grounding_ok, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    company_id,
                    item_id,
                    title,
                    source_name,
                    source_url,
                    docx_rel_path,
                    provider,
                    model,
                    1 if grounding_ok else 0,
                    now,
                ),
            )
            row = conn.execute("SELECT * FROM reports WHERE id = ?", (cur.lastrowid,)).fetchone()
        assert row is not None
        return dict(row)

    def list_reports(self, company_id: str, limit: int = 100) -> list[dict[str, Any]]:
        company_id = _validate_cid(company_id)
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM reports WHERE company_id = ? ORDER BY id DESC LIMIT ?",
                (company_id, limit),
            ).fetchall()
        return [dict(r) for r in rows]

    def set_setting(self, company_id: str, key: str, value: Any) -> None:
        company_id = _validate_cid(company_id, allow_global=True)
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO app_settings (company_id, key, value_json, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(company_id, key) DO UPDATE SET
                    value_json = excluded.value_json,
                    updated_at = excluded.updated_at
                """,
                (company_id, key, json.dumps(value, ensure_ascii=False), utcnow_iso()),
            )

    def get_setting(self, company_id: str, key: str, default: Any = None) -> Any:
        company_id = _validate_cid(company_id, allow_global=True)
        with self.connect() as conn:
            row = conn.execute(
                "SELECT value_json FROM app_settings WHERE company_id = ? AND key = ?",
                (company_id, key),
            ).fetchone()
        if not row:
            return default
        try:
            return json.loads(row["value_json"])
        except Exception:
            return default
