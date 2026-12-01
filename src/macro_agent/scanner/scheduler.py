"""Background auto-scanner daemon (APScheduler) and on-demand scan coordinator."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from apscheduler.schedulers.background import BackgroundScheduler

from macro_agent.brain.classifier import classify_financial_item
from macro_agent.brain.synthesizer import BriefSynthesizer
from macro_agent.connectors.db import StateDB
from macro_agent.connectors.registry import fetch_site_items
from macro_agent.notify.dispatcher import NotificationDispatcher
from macro_agent.profiles.manager import ProfileManager


def _minutes_since(iso_ts: str | None) -> float | None:
    if not iso_ts:
        return None
    try:
        dt = datetime.fromisoformat(iso_ts)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return (datetime.now(timezone.utc) - dt).total_seconds() / 60.0
    except Exception:
        return None


class ScanCoordinator:
    """Coordinates crawling watched financial websites, filtering, notifying, and auto-generating briefs."""

    def __init__(
        self,
        *,
        db: StateDB,
        profile_manager: ProfileManager,
        notifier: NotificationDispatcher,
        synthesizer: BriefSynthesizer,
    ) -> None:
        self.db = db
        self.profile_manager = profile_manager
        self.notifier = notifier
        self.synthesizer = synthesizer

    def scan_company_now(
        self,
        company_id: str,
        *,
        site_id: int | None = None,
        limit_per_site: int = 15,
        notify: bool = True,
        auto_generate_override: bool | None = None,
        respect_intervals: bool = False,
    ) -> dict[str, Any]:
        profile = self.profile_manager.get_profile(company_id)

        if respect_intervals and site_id is None:
            recent_runs = self.db.list_scan_runs(company_id, limit=1)
            if recent_runs:
                elapsed = _minutes_since(recent_runs[0].get("started_at"))
                if elapsed is not None and elapsed < max(5, int(profile.scan_interval_minutes)):
                    return {
                        "run_id": None,
                        "skipped": True,
                        "reason": f"Company scan interval ({profile.scan_interval_minutes}m) not elapsed.",
                        "summary": {
                            "sites_checked": 0,
                            "new_items": 0,
                            "financial_items": 0,
                            "notifications_sent": 0,
                            "generated_docs": [],
                            "site_errors": [],
                        },
                        "discovered": [],
                    }

        run_id = self.db.create_scan_run(company_id)

        sites = self.db.list_watched_sites(company_id, only_enabled=(site_id is None))
        if site_id is not None:
            sites = [s for s in sites if s["id"] == site_id]

        sites_checked = 0
        new_items_count = 0
        financial_items_count = 0
        notifications_sent = 0
        generated_docs: list[str] = []
        site_errors: list[dict[str, str]] = []
        discovered_financial: list[dict[str, Any]] = []

        auto_gen = (
            auto_generate_override
            if auto_generate_override is not None
            else (profile.notification_mode == "auto_generate_and_notify")
        )

        for site in sites:
            if respect_intervals and site_id is None:
                site_elapsed = _minutes_since(site.get("last_checked_at"))
                site_interval = max(5, int(site.get("interval_minutes") or 60))
                if site_elapsed is not None and site_elapsed < site_interval:
                    continue

            sites_checked += 1
            outcome = fetch_site_items(site, limit=limit_per_site)
            self.db.update_site_poll_state(
                site["id"],
                status=outcome.status,
                etag=outcome.etag,
                last_modified=outcome.last_modified,
                error=outcome.error,
            )
            if outcome.status == "error":
                site_errors.append({"site": site["name"], "error": outcome.error})
                continue
            if outcome.status == "not_modified":
                continue

            for cand in outcome.items:
                clf = classify_financial_item(
                    cand.title,
                    cand.summary,
                    enabled_pillars=profile.enabled_pillars,
                    source_is_trusted_finance=True,
                )
                item_rec, inserted = self.db.insert_discovered_item(
                    company_id=company_id,
                    site_id=site["id"],
                    source_name=site["name"],
                    external_id=cand.external_id,
                    url=cand.url,
                    title=cand.title,
                    summary=cand.summary,
                    published_at=cand.published_at,
                    pdf_url=cand.pdf_url,
                    financial_pillars=clf["pillars"],
                    relevance_score=clf["relevance_score"],
                    is_financial=bool(clf["is_financial"]),
                )
                if not inserted:
                    continue
                new_items_count += 1
                if not clf["is_financial"]:
                    continue

                financial_items_count += 1
                discovered_financial.append(item_rec)

                doc_note = ""
                if auto_gen:
                    try:
                        gen_res = self.synthesizer.generate_for_item(company_id, item_rec["id"])
                        generated_docs.append(gen_res["docx_rel_path"])
                        doc_note = f"\nKurumsal Word Raporu Oluşturuldu: {gen_res['docx_rel_path']}"
                    except Exception as exc:
                        doc_note = f"\n(Otomatik Word üretimi uyarısı: {exc})"

                if notify:
                    pillars_txt = ", ".join(clf["pillar_labels_tr"] or ["Finans"])
                    alert_title = f"Yeni Finansal Rapor: {site['name']}"
                    alert_msg = f"{cand.title}\nAlanlar: {pillars_txt}{doc_note}"
                    sent_res = self.notifier.notify_item(
                        profile=profile,
                        title=alert_title,
                        message=alert_msg,
                        url=cand.url,
                        item_id=item_rec["id"],
                    )
                    if any(r.get("ok") for r in sent_res):
                        notifications_sent += 1
                        if item_rec["status"] == "new":
                            self.db.update_item_status(company_id, item_rec["id"], "notified")

        if notify:
            self.notifier.flush_queued_notifications(profile)

        summary = {
            "sites_checked": sites_checked,
            "new_items": new_items_count,
            "financial_items": financial_items_count,
            "notifications_sent": notifications_sent,
            "generated_docs": generated_docs,
            "site_errors": site_errors,
            "completed_at": datetime.now(timezone.utc).isoformat(),
        }
        self.db.finish_scan_run(
            run_id,
            sites_checked=sites_checked,
            new_items=new_items_count,
            financial_items=financial_items_count,
            notifications_sent=notifications_sent,
            status="completed" if not site_errors else "completed_with_warnings",
            summary=summary,
        )
        self.notifier.event_hub.publish({"type": "scan_finished", "company_id": company_id, "summary": summary})
        return {"run_id": run_id, "summary": summary, "discovered": discovered_financial}


class AutoScannerDaemon:
    """APScheduler background watcher running automatic periodic scans."""

    def __init__(self, coordinator: ScanCoordinator, profile_manager: ProfileManager) -> None:
        self.coordinator = coordinator
        self.profile_manager = profile_manager
        self._scheduler = BackgroundScheduler(daemon=True)
        self._running = False
        self._interval_minutes = 60

    def start(self, interval_minutes: int | None = None) -> None:
        if interval_minutes is not None:
            self._interval_minutes = max(5, int(interval_minutes))
        if not self._running:
            self._scheduler.start()
            self._running = True
        tick_minutes = min(5, self._interval_minutes)
        self._scheduler.add_job(
            self._tick,
            trigger="interval",
            minutes=tick_minutes,
            id="auto_scan_tick",
            replace_existing=True,
            max_instances=1,
        )

    def stop(self) -> None:
        if self._running:
            self._scheduler.shutdown(wait=False)
            self._running = False
            self._scheduler = BackgroundScheduler(daemon=True)

    def _tick(self) -> None:
        profiles = self.profile_manager.list_profiles(include_archived=False)
        for prof in profiles:
            try:
                self.coordinator.notifier.flush_queued_notifications(prof)
                self.coordinator.scan_company_now(prof.company_id, respect_intervals=True)
            except Exception as exc:
                self.coordinator.db.guard.audit(
                    "AUTO_SCAN_ERROR",
                    f"Daemon tick error for '{prof.company_id}': {exc}",
                    status="ERROR",
                )
                continue

    def status(self) -> dict[str, Any]:
        jobs = self._scheduler.get_jobs() if self._running else []
        next_run = str(jobs[0].next_run_time) if jobs and jobs[0].next_run_time else None
        return {
            "running": self._running,
            "interval_minutes": self._interval_minutes,
            "next_run_at": next_run,
        }
