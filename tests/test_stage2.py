"""Stage 2 tests: 7-pillar classifier, Voice DNA, RAG/edit-diff training, site detector, scanner & notifier."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from docx import Document

import macro_agent.connectors.base as conn_base
import macro_agent.connectors.site_detector as detector_mod
import macro_agent.notify.dispatcher as disp_mod
from macro_agent.brain.classifier import classify_financial_item
from macro_agent.brain.synthesizer import BriefSynthesizer
from macro_agent.brain.trainer import CompanyTrainer
from macro_agent.connectors.db import StateDB
from macro_agent.connectors.registry import fetch_site_items
from macro_agent.connectors.site_detector import detect_website_source
from macro_agent.llm.secrets import SecretStore
from macro_agent.notify.channels import EventHub
from macro_agent.notify.dispatcher import NotificationDispatcher, is_within_quiet_hours
from macro_agent.profiles.manager import ProfileManager
from macro_agent.renderer.builder import WordRenderer
from macro_agent.scanner.scheduler import ScanCoordinator
from macro_agent.security.bootstrap import init_workspace


def test_seven_pillar_classifier_and_noise_gate() -> None:
    macro = classify_financial_item("IMF World Economic Outlook: Inflation and Policy Rate Paths")
    assert macro["is_financial"] is True
    assert "macro_central_banking" in macro["pillars"]

    esg = classify_financial_item("Carbon Border Adjustment Mechanism and Green Bond Taxonomy")
    assert esg["is_financial"] is True
    assert "commodities_esg" in esg["pillars"]

    cbdc = classify_financial_item("Central Bank Digital Currency and Instant Payment Settlement")
    assert cbdc["is_financial"] is True
    assert "fintech_cbdc" in cbdc["pillars"]

    hr_noise = classify_financial_item("Job Vacancy: Administrative Assistant Recruitment Notice")
    assert hr_noise["is_financial"] is False


def test_company_voice_rag_and_learn_from_edit(tmp_path: Path) -> None:
    rt = init_workspace(tmp_path / "ws", write_pointer_in_project=False)
    pm = ProfileManager(rt.guard)
    co_a = pm.create_profile("Katılım Finans A.Ş.", sector="Bankacılık")
    co_b = pm.create_profile("Sanayi Holding A.Ş.", sector="Üretim & İhracat")

    # Upload distinctive Turkish samples for Company A
    sample_doc = Document()
    sample_doc.add_heading("Yönetici Özeti", level=1)
    sample_doc.add_paragraph(
        "Küresel likidite koşullarının sıkılaşması nedeniyle çekirdek sermaye yeterlilik rasyosunun %14,5 "
        "seviyesinde korunması öngörülmektedir. Hazine birimimizce likidite karşılama oranı yakından izlenmektedir."
    )
    sample_doc.add_paragraph(
        "Dış finansman maliyetlerindeki artış dikkate alınarak kısa vadeli tahvil durasyonu dengelenmektedir."
    )
    doc_bytes_io = tmp_path / "sample_a.docx"
    sample_doc.save(str(doc_bytes_io))
    pm.save_training_document(co_a.company_id, "hazine_notu.docx", doc_bytes_io.read_bytes())

    # Company B gets totally different export/tariff voice
    pm.save_training_document(
        co_b.company_id,
        "ihracat_bulteni.txt",
        (
            "Avrupa Birliği sınırda karbon vergisi tarifeleri ihracat marjlarımızı etkilemektedir. "
            "Tedarik zinciri maliyetleri aylık bazda analiz edilmelidir."
        ).encode("utf-8"),
    )

    trainer = CompanyTrainer(rt.guard, pm)
    res_a = trainer.train_company_brain(co_a.company_id)
    res_b = trainer.train_company_brain(co_b.company_id)

    assert res_a["voice_dna"]["document_count"] == 1
    assert res_b["voice_dna"]["document_count"] == 1
    assert res_a["voice_dna"]["number_format"].startswith("%14,2")

    # Verify Company A RAG retrieves banking doc, never Company B doc
    ex_a = trainer.retrieve_style_examples(co_a.company_id, "likidite çekirdek sermaye", top_k=2)
    assert len(ex_a) >= 1
    assert all(x["source_file"] == "hazine_notu.docx" for x in ex_a)

    # Generate offline report for Company A, then simulate analyst editing it
    db = StateDB(rt.guard)
    sites = db.list_watched_sites(co_a.company_id)
    item, _ = db.insert_discovered_item(
        company_id=co_a.company_id,
        site_id=sites[0]["id"],
        source_name="BIS",
        external_id="bis-test-1",
        url="https://www.bis.org/publ/test1.htm",
        title="Basel III Liquidity Coverage Ratio Review",
        summary="Global CET1 ratio reached 14.2% while LCR remained at 132%.",
        financial_pillars=["banking_regulation"],
    )
    synth = BriefSynthesizer(
        guard=rt.guard,
        db=db,
        profile_manager=pm,
        trainer=trainer,
        secrets=SecretStore(rt.guard, use_keyring=False),
        renderer=WordRenderer(rt.guard, pm),
    )
    gen = synth.generate_for_item(
        co_a.company_id,
        item["id"],
        preloaded_source_text="Basel III global CET1 ratio reached 14.2% and LCR stood at 132% across large banks.",
    )
    orig_rel = gen["docx_rel_path"]
    orig_abs = rt.guard.resolve_inside(orig_rel)
    assert orig_abs.exists()

    # Edit generated docx and feed back into learn_from_edited_docx
    edited_doc = Document(str(orig_abs))
    edited_doc.paragraphs[2].text = "Kurumumuzca güncellenen analist değerlendirmesi: CET1 rasyosu %14,2 olarak teyit edilmiştir."
    edited_tmp = tmp_path / "edited.docx"
    edited_doc.save(str(edited_tmp))

    diff_res = trainer.learn_from_edited_docx(co_a.company_id, orig_rel, edited_tmp.read_bytes())
    assert diff_res["changes_detected"] >= 1
    assert len(trainer.load_learned_edits(co_a.company_id)) >= 1


def test_site_detector_rss_and_html(monkeypatch) -> None:
    rss_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel><title>TCMB Duyurular</title>
    <item><title>Para Politikasi Kurulu Karari</title>
    <link>https://www.tcmb.gov.tr/wps/wcm/connect/TR/tcmb+tr/ppk-2026</link>
    <description>Politika faizi karari metni.</description></item>
    </channel></rss>"""

    html_page = b"""<html><head><title>Central Bank of Example | News</title>
    <link rel="alternate" type="application/rss+xml" href="/rss/news.xml" />
    </head><body><a href="/reports/stability-2026.pdf">Financial Stability Report</a></body></html>"""

    def fake_get(url: str, **kwargs):
        if url.endswith("/rss/news.xml") or url.endswith(".rss"):
            return 200, rss_xml, {"content-type": "application/rss+xml"}, url
        return 200, html_page, {"content-type": "text/html"}, url

    monkeypatch.setattr(detector_mod, "conditional_get", fake_get)
    detected = detect_website_source("https://www.tcmb.gov.tr/duyurular")
    assert detected["ok"] is True
    assert detected["watcher_type"] == "custom_rss"
    assert detected["feed_url"].endswith("/rss/news.xml")
    assert len(detected["sample_items"]) == 1


def test_scanner_conditional_304_and_notifications(tmp_path: Path, monkeypatch) -> None:
    rt = init_workspace(tmp_path / "ws", write_pointer_in_project=False)
    pm = ProfileManager(rt.guard)
    prof = pm.create_profile("Marmara Portföy")
    prof.quiet_hours_start = "23:00"
    prof.quiet_hours_end = "06:00"
    pm.save_profile(prof)

    assert is_within_quiet_hours("23:00", "06:00", datetime(2026, 12, 1, 1, 30)) is True
    assert is_within_quiet_hours("23:00", "06:00", datetime(2026, 12, 1, 12, 0)) is False

    db = StateDB(rt.guard)
    # Keep only WB enabled for fast deterministic test
    for s in db.list_watched_sites(prof.company_id):
        db.update_site_settings(prof.company_id, s["id"], enabled=(s["site_key"] == "wb"))

    wb_payload = json.dumps(
        {
            "documents": {
                "D1": {
                    "display_title": "Türkiye Economic Monitor: Monetary Tightening & Growth",
                    "url": "https://documents.worldbank.org/en/publication/D1",
                    "pdfurl": "https://documents.worldbank.org/curated/D1.pdf",
                    "docdt": "2026-11-20",
                    "docty": "Inflation and fiscal policy analysis",
                }
            }
        }
    ).encode("utf-8")

    call_count = {"n": 0}

    def fake_cond_get(url: str, **kwargs):
        call_count["n"] += 1
        if call_count["n"] == 1:
            return 200, wb_payload, {"etag": '"v1"'}, url
        return 304, b"", {"etag": '"v1"'}, url

    import macro_agent.connectors.wb as wb_mod

    monkeypatch.setattr(wb_mod, "conditional_get", fake_cond_get)

    webhook_calls: list[dict[str, str]] = []
    monkeypatch.setattr(
        disp_mod,
        "send_webhook_notification",
        lambda webhook_url, title, message, url="": webhook_calls.append({"title": title, "url": url}) or {"ok": True},
    )
    monkeypatch.setattr(disp_mod, "is_within_quiet_hours", lambda *a, **k: False)

    secrets = SecretStore(rt.guard, use_keyring=False)
    secrets.set_secret(prof.company_id, "notify_webhook_url", "https://hooks.slack.com/services/TEST/WEBHOOK")
    db.set_setting(prof.company_id, "notify_channels", {"in_app": True, "webhook_enabled": True})

    hub = EventHub()
    notifier = NotificationDispatcher(db, secrets, hub)
    trainer = CompanyTrainer(rt.guard, pm)
    synth = BriefSynthesizer(
        guard=rt.guard,
        db=db,
        profile_manager=pm,
        trainer=trainer,
        secrets=secrets,
        renderer=WordRenderer(rt.guard, pm),
    )
    coord = ScanCoordinator(db=db, profile_manager=pm, notifier=notifier, synthesizer=synth)

    # First scan finds new WB paper and dispatches webhook + in_app alert
    r1 = coord.scan_company_now(prof.company_id)
    assert r1["summary"]["financial_items"] == 1
    assert r1["summary"]["notifications_sent"] == 1
    assert len(webhook_calls) == 1
    assert len(db.list_notifications(prof.company_id)) >= 2

    # Second scan receives 304 Not Modified
    r2 = coord.scan_company_now(prof.company_id)
    assert r2["summary"]["new_items"] == 0
