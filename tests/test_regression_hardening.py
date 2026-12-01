"""Comprehensive regression tests for security, Word XML rendering, connectors, brain, scanner, and GUI API."""

from __future__ import annotations

import io
import json
import shutil
import subprocess
import zipfile
from pathlib import Path

import httpx
import pytest
from docx import Document
from fastapi.testclient import TestClient

import macro_agent.brain.synthesizer as synth_mod
import macro_agent.connectors.base as base_mod
import macro_agent.connectors.imf as imf_mod
import macro_agent.connectors.oecd as oecd_mod
import macro_agent.connectors.site_detector as detector_mod
import macro_agent.connectors.unctad as unctad_mod
import macro_agent.connectors.wb as wb_mod
import macro_agent.extractors.parser as parser_mod
import macro_agent.notify.channels as ch_mod
import macro_agent.notify.dispatcher as disp_mod
import macro_agent.security.bootstrap as boot_mod
from macro_agent.brain.classifier import classify_financial_item
from macro_agent.brain.schemas import verify_numerical_grounding
from macro_agent.brain.synthesizer import _select_prompt_glossary_lines
from macro_agent.brain.trainer import CompanyTrainer
from macro_agent.connectors.base import fetch_rss_or_html, parse_html_links, parse_sitemap_bytes
from macro_agent.connectors.db import StateDB
from macro_agent.connectors.registry import fetch_site_items
from macro_agent.connectors.site_detector import detect_website_source
from macro_agent.extractors.parser import fetch_and_extract_url
from macro_agent.llm.providers import LLMClient, LLMConfig
from macro_agent.llm.secrets import SecretStore
from macro_agent.notify.channels import EventHub, send_os_desktop_notification, send_smtp_email
from macro_agent.notify.dispatcher import NotificationDispatcher
from macro_agent.profiles.manager import ProfileManager
from macro_agent.renderer.builder import WordRenderer
from macro_agent.scanner.scheduler import ScanCoordinator
from macro_agent.security.bootstrap import init_workspace, load_workspace_runtime
from macro_agent.security.sandbox import (
    SecurityBoundaryError,
    WorkspaceGuard,
    safe_extract_zip,
    validate_public_url,
)
from macro_agent.web.app import create_app


def test_workspace_guard_under_symlinked_os_parent(tmp_path: Path) -> None:
    real_parent = tmp_path / "real_parent"
    real_parent.mkdir()
    real_ws = real_parent / "ws"
    real_ws.mkdir()

    sym_parent = tmp_path / "sym_parent"
    sym_parent.symlink_to(real_parent)
    ws_via_symlink = sym_parent / "ws"

    guard = WorkspaceGuard(ws_via_symlink)
    p1 = guard.resolve_inside("profiles/acme/output/report.docx")
    p2 = guard.resolve_inside(ws_via_symlink / "profiles" / "acme" / "output" / "report.docx")
    assert p1 == p2
    assert p1.is_relative_to(real_ws.resolve())

    # External symlink inside workspace is still blocked
    outside = tmp_path / "outside.txt"
    outside.write_text("secret", encoding="utf-8")
    (real_ws / "bad_link").symlink_to(outside)
    with pytest.raises(SecurityBoundaryError):
        guard.resolve_inside("bad_link")


def test_ssrf_allow_local_llm_and_redirect_revalidation(tmp_path: Path, monkeypatch) -> None:
    # Local Ollama loopback allowed, but metadata/RFC1918 still blocked even with allow_local_llm=True
    assert validate_public_url("http://127.0.0.1:11434", allow_local_llm=True) == "http://127.0.0.1:11434"
    assert validate_public_url("http://localhost:11434", allow_local_llm=True) == "http://localhost:11434"
    assert validate_public_url("http://[::1]:11434", allow_local_llm=True) == "http://[::1]:11434"

    for blocked in (
        "http://169.254.169.254/latest/meta-data/",
        "http://10.0.0.5:8080/",
        "http://192.168.1.10/",
        "http://172.16.0.1/",
        "http://metadata.google.internal/",
    ):
        with pytest.raises(SecurityBoundaryError):
            validate_public_url(blocked, allow_local_llm=True)

    # Azure must NOT allow local loopback
    with pytest.raises(SecurityBoundaryError):
        LLMConfig(provider="azure", base_url="http://127.0.0.1:11434").resolved_base_url()

    # HTTP redirect to internal metadata IP must be blocked in conditional_get and fetch_and_extract_url
    def fake_handler(request: httpx.Request) -> httpx.Response:
        if "public.example.com" in str(request.url):
            return httpx.Response(302, headers={"Location": "http://169.254.169.254/latest/meta-data/"})
        raise AssertionError("Should never request blocked redirect target")

    transport = httpx.MockTransport(fake_handler)
    orig_client = httpx.Client
    monkeypatch.setattr(
        base_mod.httpx,
        "Client",
        lambda **kwargs: orig_client(transport=transport, **{k: v for k, v in kwargs.items() if k != "transport"}),
    )
    with pytest.raises(SecurityBoundaryError):
        base_mod.conditional_get("https://public.example.com/feed.rss")

    ws = init_workspace(tmp_path / "ws_redir", write_pointer_in_project=False)
    monkeypatch.setattr(
        parser_mod.httpx,
        "Client",
        lambda **kwargs: orig_client(transport=transport, **{k: v for k, v in kwargs.items() if k != "transport"}),
    )
    with pytest.raises(SecurityBoundaryError):
        fetch_and_extract_url(ws.guard, "https://public.example.com/article.html")


def test_safe_extract_zip_cumulative_limit_and_cleanup(tmp_path: Path) -> None:
    rt = init_workspace(tmp_path / "ws_zip", write_pointer_in_project=False)
    rt.guard.ensure_dir(".cache")
    zpath = rt.guard.resolve_inside(".cache/multi.zip")
    with zipfile.ZipFile(zpath, "w") as zf:
        zf.writestr("a.txt", b"A" * 600)
        zf.writestr("sub/b.txt", b"B" * 600)

    with pytest.raises(SecurityBoundaryError):
        safe_extract_zip(rt.guard, zpath, "profiles/demo/documents", max_total_bytes=1000)

    dest = rt.guard.resolve_inside("profiles/demo/documents")
    assert not (dest / "a.txt").exists()
    assert not (dest / "sub" / "b.txt").exists()


def test_company_pack_import_extension_filter_and_overwrite_guard(tmp_path: Path) -> None:
    rt = init_workspace(tmp_path / "ws_pack_sec", write_pointer_in_project=False)
    pm = ProfileManager(rt.guard)
    prof = pm.create_profile("Alpha Capital", sector="Asset Management")
    prof.notification_mode = "auto_generate_and_notify"
    prof.scan_interval_minutes = 30
    prof.quiet_hours_start = "21:00"
    prof.quiet_hours_end = "08:00"
    prof.enabled_pillars = ["macro_central_banking", "capital_markets_fx"]
    pm.save_profile(prof)

    # Verify clone_profile preserves ALL profile settings
    cloned = pm.clone_profile(prof.company_id, "Alpha Clone")
    assert cloned.notification_mode == "auto_generate_and_notify"
    assert cloned.scan_interval_minutes == 30
    assert cloned.quiet_hours_start == "21:00"
    assert cloned.quiet_hours_end == "08:00"
    assert cloned.enabled_pillars == ["macro_central_banking", "capital_markets_fx"]

    # Export and test silent overwrite refusal
    pack = pm.export_company_pack(prof.company_id)
    with pytest.raises(ValueError, match="already exists"):
        pm.import_company_pack(pack.read_bytes())

    # Malicious extension inside zip pack must be rejected
    evil_buf = io.BytesIO()
    with zipfile.ZipFile(evil_buf, "w") as zf:
        zf.writestr("profile.yaml", f"company_id: evil-pack\ndisplay_name: Evil\n")
        zf.writestr("documents/shell.py", "import os")
    with pytest.raises(SecurityBoundaryError):
        pm.import_company_pack(evil_buf.getvalue(), target_company_id="evil-pack")


def test_web_route_shadowing_download_scoping_pin_and_cross_company(tmp_path: Path) -> None:
    rt = init_workspace(tmp_path / "ws_web_sec", write_pointer_in_project=False)
    pm = ProfileManager(rt.guard)
    co_a = pm.create_profile("Company A")
    co_b = pm.create_profile("Company B")

    renderer = WordRenderer(rt.guard, pm)
    brief = {
        "report_title": "Report A",
        "pillars": ["Makro"],
        "executive_summary": "Executive summary for Company A report.",
        "key_metrics": [],
        "sections": [],
    }
    doc_a = renderer.render(profile=co_a, brief=brief, source_name="BIS", source_url="https://bis.org/1")
    doc_b = renderer.render(profile=co_b, brief={**brief, "report_title": "Report B"}, source_name="BIS", source_url="https://bis.org/2")
    rel_a = rt.guard.relative_path(doc_a)
    rel_b = rt.guard.relative_path(doc_b)

    SecretStore(rt.guard, use_keyring=False).set_secret(co_a.company_id, "llm_api_key_openai", "sk-test-secret")

    app = create_app(rt, start_daemon=False)
    with TestClient(app) as client:
        # /api/reports/download must NOT be shadowed by /api/reports/{company_id}
        dl_ok = client.get(f"/api/reports/download?rel_path={rel_a}&company_id={co_a.company_id}")
        assert dl_ok.status_code == 200
        assert "application/vnd.openxmlformats-officedocument.wordprocessingml.document" in dl_ok.headers["content-type"]
        assert not (rt.workspace_root / "profiles" / "download").exists()

        # Block reading secrets, DB, or another company's report via /api/reports/download
        for bad_rel in ("data/.secret.key", "data/credentials.enc", "data/state.db", rel_b):
            r_blk = client.get(f"/api/reports/download?rel_path={bad_rel}&company_id={co_a.company_id}")
            assert r_blk.status_code == 403

        # Cross-company learn-from-edit blocked
        edited_bytes = doc_a.read_bytes()
        cross = client.post(
            f"/api/training/{co_b.company_id}/learn-from-edit",
            data={"original_rel_path": rel_a},
            files={"edited_file": ("edit.docx", edited_bytes, "application/vnd.openxmlformats-officedocument.wordprocessingml.document")},
        )
        assert cross.status_code == 403

        # Invalid company slug rejected cleanly (400/422, never 500)
        bad_slug = client.get("/api/reports/invalid!slug")
        assert bad_slug.status_code in {400, 422}

        # Invalid interval_minutes in UpdateSiteReq returns 422
        sites = client.get(f"/api/sites/{co_a.company_id}").json()["sites"]
        bad_patch = client.patch(f"/api/sites/{co_a.company_id}/{sites[0]['id']}", json={"interval_minutes": 1})
        assert bad_patch.status_code == 422

        # Secret delete endpoint
        del_sec = client.delete(f"/api/secrets/{co_a.company_id}/llm_api_key_openai")
        assert del_sec.status_code == 200

        # Archive endpoint
        arch = client.post(f"/api/profiles/{co_b.company_id}/archive", json={"archived": True})
        assert arch.status_code == 200
        assert arch.json()["profile"]["archived"] is True

        # PIN protection covers /api/security/status, /api/reports/download, /api/profiles/{cid}/export, /api/events
        assert client.post("/api/security/pin", json={"pin": "9876"}).status_code == 200
        assert client.get("/api/security/status").status_code == 401
        assert client.get(f"/api/reports/download?rel_path={rel_a}&company_id={co_a.company_id}").status_code == 401
        assert client.get(f"/api/profiles/{co_a.company_id}/export").status_code == 401
        assert client.get("/api/events").status_code == 401

        # Unlock sets session cookie so browser downloads/exports work seamlessly
        assert client.post("/api/security/unlock", json={"pin": "wrong"}).status_code == 401
        assert client.post("/api/security/unlock", json={"pin": "9876"}).status_code == 200
        assert client.get("/api/security/status").status_code == 200
        assert client.get(f"/api/reports/download?rel_path={rel_a}&company_id={co_a.company_id}").status_code == 200
        assert client.get(f"/api/profiles/{co_a.company_id}/export").status_code == 200


def test_word_renderer_xml_escaping_language_secondary_color_and_libreoffice(tmp_path: Path) -> None:
    rt = init_workspace(tmp_path / "ws_docx", write_pointer_in_project=False)
    pm = ProfileManager(rt.guard)
    prof = pm.create_profile(
        "Finans & Kurumsal Strateji A.Ş.",
        sector="S&P 500 & M&A <Advisory>",
        brand_color="#1B365D",
        secondary_color="#0E7490",
        language="en",
    )
    renderer = WordRenderer(rt.guard, pm)
    brief = {
        "report_title": "Q4 Macro & M&A <Outlook> & >5% Yield",
        "pillars": ["Macroeconomics & Central Banking"],
        "executive_summary": "S&P 500 & corporate credit spreads tightened while policy rate stayed at 4.5%.",
        "key_metrics": [
            {"label": "S&P 500 & Return", "value": "+12.4%", "context": ""},
            {"label": "M&A <Deal> Count", "value": "340", "context": "Q4"},
        ],
        "sections": [
            {"heading": "Rates & FX <Analysis>", "body": "Yields < 5% & spreads > 120 bps remained resilient."}
        ],
        "market_impact_tr": "M&A & FX volatility stayed contained.",
        "strategic_takeaways_tr": "Monitor S&P 500 & Treasury yields.",
    }
    out_docx = renderer.render(
        profile=prof,
        brief=brief,
        source_name="BIS & IMF",
        source_url="https://www.bis.org/?a=1&b=2",
        source_date="2026-12-01",
    )
    doc = Document(str(out_docx))
    full_text = "\n".join(p.text for p in doc.paragraphs)
    assert "Finans & Kurumsal Strateji A.Ş." in full_text
    assert "S&P 500 & M&A <Advisory>" in full_text
    assert "Q4 Macro & M&A <Outlook> & >5% Yield" in full_text
    assert "1. Executive Summary" in full_text
    assert "• S&P 500 & Return: +12.4%" in full_text
    assert "()" not in full_text  # Empty context must NOT produce trailing ()

    # Convert with LibreOffice if installed to prove valid WordprocessingML
    soffice = shutil.which("soffice") or shutil.which("libreoffice")
    if soffice:
        pdf_out_dir = tmp_path / "pdf_out"
        pdf_out_dir.mkdir()
        proc = subprocess.run(
            [soffice, "--headless", "--convert-to", "pdf", "--outdir", str(pdf_out_dir), str(out_docx)],
            capture_output=True,
            text=True,
            timeout=45,
        )
        assert proc.returncode == 0, proc.stderr
        pdfs = list(pdf_out_dir.glob("*.pdf"))
        assert len(pdfs) == 1
        assert pdfs[0].stat().st_size > 1000


def test_classifier_grounding_and_glossary_selection() -> None:
    # Word boundary regex must NOT false-match sec->second, oil->soil, fed->feedback, kur->kurumsal
    noise_free = classify_financial_item(
        "Second Annual Soil Feedback Survey",
        "Team feedback summary",
        source_is_trusted_finance=False,
    )
    assert noise_free["is_financial"] is False

    kur_only = classify_financial_item(
        "Kurumsal iletişim bülteni",
        "",
        enabled_pillars=["capital_markets_fx"],
        source_is_trusted_finance=False,
    )
    assert kur_only["is_financial"] is False  # 'kur' in capital_markets_fx must NOT match 'kurumsal'

    # Obviously non-financial item from trusted source must NOT be labeled financial
    picnic = classify_financial_item("Annual Picnic Announcement", source_is_trusted_finance=True)
    assert picnic["is_financial"] is False

    # Legitimate concise institution title still works with accurate reason
    wp = classify_financial_item("Working Paper No. 1210", source_is_trusted_finance=True)
    assert wp["is_financial"] is True
    assert wp["reason"] == "Trusted financial institution fallback"

    # Numerical grounding token matching: "5%" must NOT pass against "50%" and sections must be checked
    ground_bad = verify_numerical_grounding(
        {
            "key_metrics": [{"label": "Rate", "value": "5%", "context": ""}],
            "executive_summary": "Summary with 50% baseline.",
            "sections": [{"heading": "Sec 1", "body": "Hallucinated 19.5% jump."}],
            "market_impact_tr": "Impact with 88.8% shift.",
            "strategic_takeaways_tr": "Takeaway.",
        },
        source_text="Baseline index rose 50% in 2026.",
    )
    assert ground_bad["grounding_ok"] is False
    assert any("5%" in u for u in ground_bad["unverified"])
    assert any("19.5%" in u for u in ground_bad["unverified"])
    assert any("88.8%" in u for u in ground_bad["unverified"])

    # Custom company terms must never be cut off from prompt glossary
    glossary = {
        f"pillar_{i}": {f"term_{i}_{j}": f"tr_{i}_{j}" for j in range(15)}
        for i in range(7)
    }
    glossary["custom_company_terms"] = {"my_secret_term": "Özel Şirket Karşılığı"}
    selected = _select_prompt_glossary_lines(glossary, "my_secret_term term_3_4")
    joined = "\n".join(selected)
    assert "my_secret_term => Özel Şirket Karşılığı" in joined
    assert "term_3_4 => tr_3_4" in joined


def test_connectors_fallback_wb_dict_html_domain_sitemap_and_embedded_pdf(tmp_path: Path, monkeypatch) -> None:
    # 1) WB cdata! dict parsing
    wb_json = json.dumps(
        {
            "documents": {
                "D99": {
                    "display_title": "Monetary Policy Paper",
                    "url": "https://documents.worldbank.org/en/D99",
                    "abstracts": {"cdata!": "<p>Inflation <b>analysis</b> report.</p>"},
                }
            }
        }
    ).encode("utf-8")
    monkeypatch.setattr(wb_mod, "conditional_get", lambda *a, **k: (200, wb_json, {}, "https://search.worldbank.org/api/v3/wds"))
    wb_res = wb_mod.fetch_world_bank_site({"name": "WB", "url": "https://search.worldbank.org/api/v3/wds"})
    assert wb_res.status == "ok"
    assert wb_res.items[0].summary == "Inflation analysis report."

    # 2) fetch_rss_or_html HTTP 403 on feed falls back cleanly to HTML without reusing feed ETag
    calls: list[tuple[str, str]] = []

    def fake_cond_get(url: str, *, etag: str = "", last_modified: str = "", **kwargs):
        calls.append((url, etag))
        if url.endswith(".rss"):
            raise httpx.HTTPStatusError("403", request=httpx.Request("GET", url), response=httpx.Response(403))
        return (
            200,
            b'<html><body><nav><a href="/nav-link">Navigation Link Long Enough</a></nav>'
            b'<main><a href="/publications/paper-1">Central Bank Policy Report 2026</a>'
            b'<a href="https://evilbis.org/publications/spoof">Spoofed External Link</a></main></body></html>',
            {"content-type": "text/html"},
            url,
        )

    monkeypatch.setattr(base_mod, "conditional_get", fake_cond_get)
    fb_res = fetch_rss_or_html(
        site_name="TestBank",
        feed_url="https://www.bis.org/feed.rss",
        fallback_html_url="https://www.bis.org/publications",
        etag='"feed-etag"',
    )
    assert fb_res.status == "ok"
    assert calls[0] == ("https://www.bis.org/feed.rss", '"feed-etag"')
    assert calls[1] == ("https://www.bis.org/publications", "")  # Feed ETag NOT reused
    assert len(fb_res.items) == 1
    assert fb_res.items[0].url == "https://www.bis.org/publications/paper-1"

    # 3) Sitemap index recursion
    idx_xml = b'<?xml version="1.0"?><sitemapindex><sitemap><loc>https://example.org/sm1.xml</loc></sitemap></sitemapindex>'
    child_xml = b'<?xml version="1.0"?><urlset><url><loc>https://example.org/reports/annual-2026</loc></url></urlset>'
    monkeypatch.setattr(base_mod, "conditional_get", lambda u, **k: (200, child_xml, {}, u))
    sm_items = parse_sitemap_bytes(idx_xml, "Ex", limit=5)
    assert len(sm_items) == 1 and sm_items[0].url == "https://example.org/reports/annual-2026"

    # 4) Site detector returns ok=False when 0 preview items detected
    monkeypatch.setattr(detector_mod, "conditional_get", lambda u, **k: (200, b"<html><body>No links</body></html>", {"content-type": "text/html"}, u))
    det = detect_website_source("https://example.org/empty")
    assert det["ok"] is False

    # 5) Crossref fallback for IMF, OECD, UNCTAD when primary returns 403
    cr_payload = json.dumps(
        {
            "message": {
                "items": [
                    {
                        "title": ["Global Financial &amp; Economic Outlook"],
                        "URL": "https://doi.org/10.5089/12345",
                        "DOI": "10.5089/12345",
                        "container-title": ["Finance &amp; Development"],
                        "published": {"date-parts": [[2026, 12, 1]]},
                        "abstract": "<jats:p>Inflation and monetary policy analysis.</jats:p>",
                    }
                ]
            }
        }
    ).encode("utf-8")
    monkeypatch.setattr(base_mod, "conditional_get", lambda u, **k: (200, cr_payload, {}, u))
    for mod in (imf_mod, oecd_mod, unctad_mod):
        monkeypatch.setattr(mod, "fetch_rss_or_html", lambda **k: base_mod.FetchOutcome(status="error", error="403"))

    assert fetch_site_items({"name": "IMF", "watcher_type": "builtin_imf", "url": "https://www.imf.org"}).items[0].title == "Global Financial & Economic Outlook"
    assert fetch_site_items({"name": "OECD", "watcher_type": "builtin_oecd", "url": "https://www.oecd.org"}).status == "ok"
    assert fetch_site_items({"name": "UNCTAD", "watcher_type": "builtin_unctad", "url": "https://unctad.org"}).status == "ok"

    # 6) Embedded PDF link following in fetch_and_extract_url
    ws_ext = init_workspace(tmp_path / "ws_ext_pdf", write_pointer_in_project=False)
    sample_pdf_bytes = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF"
    seen_ext_urls: list[str] = []

    def ext_handler(request: httpx.Request) -> httpx.Response:
        seen_ext_urls.append(str(request.url))
        if str(request.url).endswith(".pdf"):
            return httpx.Response(200, content=sample_pdf_bytes, headers={"content-type": "application/pdf"})
        return httpx.Response(
            200,
            content=b'<html><body><p>Short landing</p><a href="/publications/paper-177.pdf">Download PDF</a></body></html>',
            headers={"content-type": "text/html"},
        )

    ext_transport = httpx.MockTransport(ext_handler)
    orig_client = httpx.Client
    monkeypatch.setattr(
        parser_mod.httpx,
        "Client",
        lambda **kwargs: orig_client(transport=ext_transport, **{k: v for k, v in kwargs.items() if k != "transport"}),
    )
    ext_res = fetch_and_extract_url(ws_ext.guard, "https://www.bis.org/publications/paper-177")
    assert any(u.endswith("paper-177.pdf") for u in seen_ext_urls)
    assert ext_res["fetched_url"] == "https://www.bis.org/publications/paper-177"
    # Verify .cache cleaned up
    assert list((ws_ext.workspace_root / ".cache").iterdir()) == []


def test_azure_query_url_scanner_intervals_and_quiet_hours_flush(tmp_path: Path, monkeypatch) -> None:
    # Azure query string preserved cleanly
    captured_urls: list[str] = []

    def fake_post(request: httpx.Request) -> httpx.Response:
        captured_urls.append(str(request.url))
        return httpx.Response(200, json={"choices": [{"message": {"content": "OK"}}]})

    transport = httpx.MockTransport(fake_post)
    orig_client = httpx.Client
    import macro_agent.llm.providers as prov_mod

    monkeypatch.setattr(
        prov_mod.httpx,
        "Client",
        lambda **kwargs: orig_client(transport=transport, **{k: v for k, v in kwargs.items() if k != "transport"}),
    )
    cfg = LLMConfig(
        provider="azure",
        api_key="az-key",
        base_url="https://myres.openai.azure.com/openai/deployments/gpt4o?api-version=2024-02-15-preview",
    )
    assert LLMClient(cfg).complete_text("sys", "usr") == "OK"
    assert captured_urls[0] == "https://myres.openai.azure.com/openai/deployments/gpt4o/chat/completions?api-version=2024-02-15-preview"

    # Quiet hours queuing + flush + scanner interval respect
    rt = init_workspace(tmp_path / "ws_q", write_pointer_in_project=False)
    pm = ProfileManager(rt.guard)
    prof = pm.create_profile("Quiet Corp")
    db = StateDB(rt.guard)
    secrets = SecretStore(rt.guard, use_keyring=False)
    hub = EventHub()
    disp = NotificationDispatcher(db, secrets, hub)

    monkeypatch.setattr(disp_mod, "is_within_quiet_hours", lambda *a, **k: True)
    q_out = disp.notify_item(profile=prof, title="Alert 1", message="Msg 1", url="https://bis.org/1")
    assert q_out[0]["quiet"] is True
    assert len(db.list_queued_notifications(prof.company_id)) == 1

    monkeypatch.setattr(disp_mod, "is_within_quiet_hours", lambda *a, **k: False)
    flushed = disp.flush_queued_notifications(prof)
    assert len(flushed) == 1
    assert len(db.list_queued_notifications(prof.company_id)) == 0

    # Respect intervals: second call with respect_intervals=True skips
    for s in db.list_watched_sites(prof.company_id):
        db.update_site_settings(prof.company_id, s["id"], enabled=(s["site_key"] == "bis"))
    import macro_agent.connectors.bis as bis_mod

    monkeypatch.setattr(bis_mod, "conditional_get", lambda u, **k: (304, b"", {}, u))
    coord = ScanCoordinator(
        db=db,
        profile_manager=pm,
        notifier=disp,
        synthesizer=synth_mod.BriefSynthesizer(
            guard=rt.guard,
            db=db,
            profile_manager=pm,
            trainer=CompanyTrainer(rt.guard, pm),
            secrets=secrets,
            renderer=WordRenderer(rt.guard, pm),
        ),
    )
    first = coord.scan_company_now(prof.company_id, respect_intervals=True)
    assert first.get("skipped") is not True
    second = coord.scan_company_now(prof.company_id, respect_intervals=True)
    assert second.get("skipped") is True


def test_smtp_modes_desktop_returncode_bootstrap_fallback_and_keyring_check(tmp_path: Path, monkeypatch) -> None:
    # SMTP 465 SSL vs 587 STARTTLS
    called: list[str] = []

    class DummySMTP:
        def __init__(self, host, port, timeout=15):
            called.append(f"plain:{port}")

        def __enter__(self):
            return self

        def __exit__(self, *a):
            pass

        def ehlo(self):
            pass

        def has_extn(self, name):
            return name == "starttls"

        def starttls(self):
            called.append("starttls")

        def login(self, u, p):
            called.append("login")

        def send_message(self, msg):
            called.append("send")

    class DummySSL(DummySMTP):
        def __init__(self, host, port, timeout=15):
            called.append(f"ssl:{port}")

    monkeypatch.setattr(ch_mod.smtplib, "SMTP", DummySMTP)
    monkeypatch.setattr(ch_mod.smtplib, "SMTP_SSL", DummySSL)
    send_smtp_email(smtp_host="smtp.test", smtp_port=465, username="u", password="p", to_email="t@x.com", subject="s", body="b")
    assert "ssl:465" in called and "starttls" not in called
    called.clear()
    send_smtp_email(smtp_host="smtp.test", smtp_port=587, username="u", password="p", to_email="t@x.com", subject="s", body="b")
    assert "plain:587" in called and "starttls" in called

    # Desktop notification checks return code
    monkeypatch.setattr(ch_mod.platform, "system", lambda: "Linux")
    monkeypatch.setattr(
        ch_mod.subprocess,
        "run",
        lambda *a, **k: type("P", (), {"returncode": 1, "stderr": "no daemon"})(),
    )
    res_desk = send_os_desktop_notification("T", "M")
    assert res_desk["ok"] is False

    # Bootstrap non-editable fallback pointer
    ptr_file = tmp_path / "cfg" / "workspace_root"
    ws_dir = tmp_path / "non_edit_ws"
    monkeypatch.setattr(boot_mod, "_package_project_root", lambda: None)
    monkeypatch.setattr(boot_mod, "_user_config_pointer_path", lambda: ptr_file)
    monkeypatch.delenv("DATA_AGENT_WORKSPACE", raising=False)
    monkeypatch.chdir(tmp_path)
    init_workspace(ws_dir, write_pointer_in_project=True)
    rt_loaded = load_workspace_runtime()
    assert rt_loaded.workspace_root == ws_dir.resolve()

    # Keyring availability check never throws
    assert isinstance(SecretStore.is_keyring_available(), bool)


def test_xss_url_scheme_filter_xml_ctrl_chars_global_slug_and_en_grounding(tmp_path: Path, monkeypatch) -> None:
    # 1) Feed/sitemap/crossref parsers must strip javascript:/file:// links
    evil_rss = (
        b'<?xml version="1.0"?><rss version="2.0"><channel><title>Feed</title>'
        b'<item><title>XSS Link</title><link>javascript:alert(1)</link></item>'
        b'<item><title>File Link</title><link>file:///etc/passwd</link></item>'
        b'<item><title>Good Link</title><link>https://www.bis.org/publ/ok.htm</link></item>'
        b"</channel></rss>"
    )
    rss_items = base_mod.parse_rss_bytes(evil_rss, "Feed")
    assert [i.url for i in rss_items] == ["https://www.bis.org/publ/ok.htm"]

    evil_cr = json.dumps(
        {
            "message": {
                "items": [
                    {"title": ["Bad"], "URL": "javascript:alert(1)"},
                    {"title": ["Good"], "URL": "https://doi.org/10.5089/ok"},
                ]
            }
        }
    ).encode("utf-8")
    cr_items = base_mod.parse_crossref_items(evil_cr, "IMF")
    assert [i.url for i in cr_items] == ["https://doi.org/10.5089/ok"]

    # 2) WordRenderer must sanitize PDF control chars (\x0c, \x0b, \x00) without splitting/merging words
    rt = init_workspace(tmp_path / "ws_ctrl", write_pointer_in_project=False)
    pm = ProfileManager(rt.guard)
    prof = pm.create_profile("Ctrl Corp", language="en")
    renderer = WordRenderer(rt.guard, pm)
    out_docx = renderer.render(
        profile=prof,
        brief={
            "report_title": "Test\x0cReport & <XML>",
            "pillars": ["Macro"],
            "executive_summary": "Summary\x0cpart\x0btwo\x00end.",
            "key_metrics": [],
            "sections": [{"heading": "H1", "body": "Line\x0cbreak\x0bspace"}],
        },
        source_name="BIS",
        source_url="https://bis.org",
    )
    doc = Document(str(out_docx))
    full_text = "\n".join(p.text for p in doc.paragraphs)
    assert "Test Report & <XML>" in full_text
    assert "Summary part twoend." in full_text
    assert "Line break space" in full_text

    # 3) _global must be rejected on /api/llm/_global
    app = create_app(rt, start_daemon=False)
    with TestClient(app) as client:
        r_glob = client.get("/api/llm/_global")
        assert r_glob.status_code in {400, 422}

    # 4) English grounding note + custom_company_terms priority in offline brief
    g_en = verify_numerical_grounding(
        {"key_metrics": [{"label": "CPI", "value": "3.2%", "context": ""}], "executive_summary": ""},
        "CPI rose 3.2% YoY.",
        language="en",
    )
    assert g_en["grounding_ok"] is True
    assert "Numerical grounding verified" in g_en["note"]

    glossary = {
        "macro_central_banking": {f"term{i}": f"tr{i}" for i in range(10)},
        "custom_company_terms": {"special_ratio": "Özel Rasyo"},
    }
    src_txt = " ".join(f"term{i}" for i in range(10)) + " special_ratio"
    off = synth_mod._build_offline_brief(
        profile=prof,
        voice_dna={},
        source_name="BIS",
        title="Brief",
        summary="",
        extracted_text=src_txt,
        pillars=["macro_central_banking"],
        glossary=glossary,
    )
    assert "special_ratio -> Özel Rasyo" in off["sections"][0]["body"]

    # 5) Subdomain landing page -> parent domain PDF link allowed
    found_pdf = parser_mod._find_embedded_pdf_url(
        '<a href="https://www.imf.org/external/pubs/wp2601.pdf">PDF</a>',
        "https://research.imf.org/papers/wp2601",
    )
    assert found_pdf == "https://www.imf.org/external/pubs/wp2601.pdf"


def test_crossref_current_year_filter_and_date_ordering(tmp_path: Path, monkeypatch) -> None:
    from datetime import date
    from macro_agent.connectors.base import fetch_crossref_recent, normalize_pub_date

    assert normalize_pub_date("Mon, 30 Nov 2026 00:00:00 GMT") == "2026-11-30"
    assert normalize_pub_date("2026-12") == "2026-12-01"
    assert normalize_pub_date("2026-11-12T00:00:00Z") == "2026-11-12"

    seen_urls: list[str] = []
    cr_json = json.dumps(
        {
            "message": {
                "items": [
                    {
                        "DOI": "10.18356/wir2026",
                        "title": ["World Investment Report 2026"],
                        "published": {"date-parts": [[2026, 7, 7]]},
                    }
                ]
            }
        }
    ).encode("utf-8")

    def fake_cr_get(url: str, **kwargs):
        seen_urls.append(url)
        return 200, cr_json, {}, url

    monkeypatch.setattr(base_mod, "conditional_get", fake_cr_get)
    res = fetch_crossref_recent({"name": "UNCTAD"}, prefix="10.18356", extra_filter="type:monograph")
    assert res.status == "ok"
    assert f"from-pub-date:{date.today().year}-01-01" in seen_urls[0]
    assert res.items[0].published_at == "2026-07-07"

    # Newest published_at comes first even when older year was inserted later (higher id)
    rt = init_workspace(tmp_path / "sort_ws", write_pointer_in_project=False)
    db = StateDB(rt.guard)
    sites = db.list_watched_sites("sirket")
    db.insert_discovered_item(
        company_id="sirket",
        site_id=sites[0]["id"],
        source_name="UNCTAD",
        external_id="new1",
        url="https://example.org/2026",
        title="World Investment Report 2026",
        published_at="2026-07-07",
    )
    db.insert_discovered_item(
        company_id="sirket",
        site_id=sites[0]["id"],
        source_name="UNCTAD",
        external_id="old1",
        url="https://example.org/2023",
        title="Older Report 2023",
        published_at="2023-12-14",
    )
    ordered = db.list_discovered_items("sirket")
    assert ordered[0]["title"] == "World Investment Report 2026"
    assert ordered[1]["title"] == "Older Report 2023"


def test_gemini_default_model_fallback_and_thought_filtering(monkeypatch) -> None:
    import macro_agent.llm.providers as prov_mod
    from macro_agent.llm.providers import LLMClient, LLMConfig

    assert LLMConfig(provider="gemini").resolved_model() == "gemini-3.8-flash"

    called_urls: list[str] = []

    class FakeResp:
        def __init__(self, status_code: int, body: dict) -> None:
            self.status_code = status_code
            self._body = body

        def raise_for_status(self) -> None:
            if self.status_code >= 400:
                raise httpx.HTTPStatusError("err", request=httpx.Request("POST", "https://example.com"), response=httpx.Response(self.status_code))

        def json(self) -> dict:
            return self._body

    class FakeClient:
        def __init__(self, *a, **kw) -> None:
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def post(self, url: str, headers=None, json=None):
            called_urls.append(url)
            if "gemini-2.5-flash" in url:
                return FakeResp(404, {"error": {"code": 404}})
            if "gemini-3.8-flash" in url:
                return FakeResp(503, {"error": {"code": 503}})
            return FakeResp(
                200,
                {
                    "candidates": [
                        {
                            "content": {
                                "parts": [
                                    {"text": "internal reasoning", "thought": True},
                                    {"text": "OK_FILTERED"},
                                ]
                            }
                        }
                    ]
                },
            )

    monkeypatch.setattr(prov_mod.httpx, "Client", FakeClient)
    out = LLMClient(LLMConfig(provider="gemini", model="gemini-2.5-flash", api_key="test-key")).complete_text("sys", "usr")
    assert out == "OK_FILTERED"
    assert any("gemini-2.5-flash" in u for u in called_urls)
    assert any("gemini-3.8-flash" in u for u in called_urls)
    assert any("gemini-flash-latest" in u for u in called_urls)

    # Also verify 503/429 cascades through gemini-3.1-flash-lite and retries transient 503
    called2: list[str] = []
    slept: list[float] = []
    monkeypatch.setattr(prov_mod.time, "sleep", lambda s: slept.append(s))

    class FakeClient2:
        def __init__(self, *a, **kw) -> None:
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def post(self, url: str, headers=None, json=None):
            called2.append(url)
            if "gemini-3.1-flash-lite" in url and sum("gemini-3.1-flash-lite" in x for x in called2) >= 2:
                return FakeResp(200, {"candidates": [{"content": {"parts": [{"text": "OK_RETRY"}]}}]})
            if "gemini-3.8-flash" in url or "gemini-flash-latest" in url:
                return FakeResp(429, {"error": {"code": 429}})
            return FakeResp(503, {"error": {"code": 503}})

    monkeypatch.setattr(prov_mod.httpx, "Client", FakeClient2)
    out2 = LLMClient(LLMConfig(provider="gemini", model="gemini-3.8-flash", api_key="test-key")).complete_text("sys", "usr")
    assert out2 == "OK_RETRY"
    assert slept == [1.5]
    assert any("gemini-3.1-flash-lite" in u for u in called2)
    assert any("gemini-flash-lite-latest" in u for u in called2)


def test_adaptive_document_mirror_layout_avoids_canned_template(tmp_path: Path) -> None:
    from macro_agent.brain.trainer import CompanyTrainer

    rt = init_workspace(tmp_path / "mirror_ws", write_pointer_in_project=False)
    pm = ProfileManager(rt.guard)
    prof = pm.create_profile("Hazinedar Yatırım")
    sample_txt = (
        "Finans Notları\n"
        "05.08.2026\n"
        "Konu: Tahvil getirilerinde yeni denge arayışı\n\n"
        "Küresel piyasalarda uzun vadeli tahvil faizlerinin reel getirilerle birlikte yukarı yönlü seyrini "
        "koruduğu gözlemlenmektedir. Enflasyon beklentilerindeki katılık risk primlerini desteklemektedir.\n"
    )
    pm.save_training_document(prof.company_id, "ornek_not.txt", sample_txt.encode("utf-8"))
    trainer = CompanyTrainer(rt.guard, pm)
    train_res = trainer.train_company_brain(prof.company_id)
    vdna = train_res["voice_dna"]
    assert vdna["layout_dna"]["date_style"] == "dd.mm.yyyy"
    assert vdna["layout_dna"]["uses_konu_line"] is True
    assert vdna["layout_dna"]["narrative_mode"] == "prose_essay"

    out_path = WordRenderer(rt.guard, pm).render(
        profile=prof,
        brief={
            "masthead": "Finans Notları",
            "report_title": "Küresel Tahvil Görünümü",
            "subject_line": "Konu: Küresel tahvil faizlerinde yükseliş eğilimi sürüyor",
            "executive_summary": "Merkez bankalarının temkinli duruşu uzun vadeli tahvil faizlerini yüksek tutmaktadır.",
            "key_metrics": [],
            "sections": [{"heading": "Piyasa Değerlendirmesi", "body": "Likidite koşulları yakından takip edilmektedir."}],
            "market_impact_tr": "Gelişmekte olan ülke tahvil spreadleri dengeli seyretmektedir.",
            "strategic_takeaways_tr": "",
        },
        source_name="BIS",
        source_url="https://www.bis.org/example",
        source_date="2026-12-01",
        voice_dna=vdna,
    )
    parsed = Document(str(out_path))
    assert len(parsed.tables) == 0  # No artificial metadata box in body
    joined = "\n".join(p.text for p in parsed.paragraphs)
    header_texts = [p.text for p in parsed.sections[0].header.paragraphs]
    for tbl in parsed.sections[0].header.tables:
        for row in tbl.rows:
            for cell in row.cells:
                header_texts.extend(p.text for p in cell.paragraphs)
    header_joined = "\n".join(header_texts)
    assert "01.12.2026" in header_joined
    assert "Finans Notları" in header_joined
    assert "Konu:" in joined
    assert "1. Yönetici Özeti" not in joined
    assert "Doğrulama ve Kurumsal Dil Notu" not in joined


def _make_minimal_pdf_bytes(pages_lines: list[list[str]]) -> bytes:
    """Build a valid multi-page A4 PDF in pure Python for deterministic pdfplumber/pypdf tests."""
    objects: list[bytes] = []

    def _pdf_escape(s: str) -> str:
        ascii_s = (
            s.replace("ı", "i")
            .replace("İ", "I")
            .replace("ş", "s")
            .replace("Ş", "S")
            .replace("ğ", "g")
            .replace("Ğ", "G")
        )
        return ascii_s.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")

    # 1: Catalog, 2: Pages, 3: Font, then pairs of (Page, Content)
    page_ids: list[int] = []
    next_id = 4
    page_objs: list[tuple[int, int, bytes]] = []
    for lines in pages_lines:
        pid = next_id
        cid = next_id + 1
        next_id += 2
        page_ids.append(pid)
        stream_cmds = ["BT", "/F1 11 Tf"]
        y = 780
        for ln in lines:
            stream_cmds.append(f"1 0 0 1 56 {y} Tm ({_pdf_escape(ln)}) Tj")
            y -= 16
        stream_cmds.append("ET")
        stream_bytes = "\n".join(stream_cmds).encode("latin-1", "replace")
        page_objs.append((pid, cid, stream_bytes))

    kids_str = " ".join(f"{pid} 0 R" for pid in page_ids)
    objects.append(b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n")
    objects.append(f"2 0 obj\n<< /Type /Pages /Kids [{kids_str}] /Count {len(page_ids)} >>\nendobj\n".encode("ascii"))
    objects.append(b"3 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>\nendobj\n")

    for pid, cid, stream_bytes in page_objs:
        objects.append(
            f"{pid} 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595.32 841.92] "
            f"/Resources << /Font << /F1 3 0 R >> >> /Contents {cid} 0 R >>\nendobj\n".encode("ascii")
        )
        objects.append(
            f"{cid} 0 obj\n<< /Length {len(stream_bytes)} >>\nstream\n".encode("ascii")
            + stream_bytes
            + b"\nendstream\nendobj\n"
        )

    buf = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for obj in objects:
        offsets.append(len(buf))
        buf.extend(obj)
    xref_pos = len(buf)
    buf.extend(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode("ascii"))
    for off in offsets[1:]:
        buf.extend(f"{off:010d} 00000 n \n".encode("ascii"))
    buf.extend(
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("ascii")
    )
    return bytes(buf)


def test_pdf_noise_filtering_yuzde_format_and_multi_variant_learning(tmp_path: Path) -> None:
    from macro_agent.brain.trainer import CompanyTrainer

    rt = init_workspace(tmp_path / "multi_var_ws", write_pointer_in_project=False)
    pm = ProfileManager(rt.guard)
    prof = pm.create_profile("Anatolia Research", sector="Makroekonomi")

    pdf1 = _make_minimal_pdf_bytes(
        [
            [
                "Finans Bülteni",
                "05.08.2026",
                "Konu: ABD tahvil piyasalarındaki güncel fiyatlamalar",
                "Küresel tahvil piyasalarında reel getiriler son 25 yılın zirvesine ulaşmıştır.",
                "ABD enflasyon beklentileri uzun vadede yüzde 2 seviyesinde dengelenmektedir.",
                "5 Yıl 10 yıl",
                "ABD Tahvilleri Reel Getirileri (%)",
                "4.8.98 4.8.02 4.8.06 4.8.10 4.8.14 4.8.18 4.8.22 4.8.26",
                "1 / 2",
            ],
            [
                "Finans Bülteni",
                "05.08.2026",
                "GOOGLE META NVDIA APPLE AMAZON",
                "Tahvil Piyasalarındaki Göstergeler",
                "Yüksek borçlanma maliyetleri şirketlerin bilanço esnekliğini test edebilir.",
                "Finansal koşulların sıkılaşması kredi spreadlerini yukarı çekmelidir.",
                "2 / 2",
            ],
        ]
    )
    pdf2 = _make_minimal_pdf_bytes(
        [
            [
                "17.08.2026",
                "Küresel Piyasalar Görünümü Notu",
                "ABD enflasyon verileri yavaşlarken Fed faiz artışı ihtimali yüzde 90 seviyesine inmiştir.",
                "Tahvil getirilerindeki yükseliş risk iştahını sınırlamaya devam etmektedir.",
                "1 / 2",
            ],
            [
                "17.08.2026",
                "1.1 Tahviller",
                "Gelişmiş Ülkeler 5 Yıllık Tahvil Faizleri (Yüzde)",
                "ABD Bazlı Spreadler (10 Yıllık-Yüzde)",
                "JP Morgan GOÜ Tahvilleri Ortalama Spreadi (Baz Puan)",
                "Bankalar",
                "Yatırım Fonları",
                "Crude Petrol",
                "Bakır",
                "19.8.24 19.2.25 19.8.25 19.2.26",
                "2 / 2",
            ],
        ]
    )

    pm.save_training_document(prof.company_id, "Finans_Notlari_1.pdf", pdf1)
    pm.save_training_document(prof.company_id, "Kuresel_Gorunum_2.pdf", pdf2)

    trainer = CompanyTrainer(rt.guard, pm)
    res = trainer.train_company_brain(prof.company_id)
    vdna = res["voice_dna"]

    # Noise must be excluded from TF-IDF index and headings
    idx_data = json.loads(rt.guard.resolve_inside(f"profiles/{prof.company_id}/knowledge/tfidf_index.json").read_text())
    all_chunk_txt = "\n".join(c["text"] for c in idx_data["chunks"])
    assert "GOOGLE META NVDIA" not in all_chunk_txt
    assert "4.8.98 4.8.02" not in all_chunk_txt
    assert "5 Yıl 10 yıl" not in all_chunk_txt
    assert "Bankalar" not in all_chunk_txt
    assert "Crude Petrol" not in all_chunk_txt
    assert "ABD Bazlı Spreadler" not in all_chunk_txt
    assert "1 / 2" not in all_chunk_txt
    assert "[Tablo " not in all_chunk_txt
    assert not any("(%" in h or "GOOGLE" in h or h == "Finans Bülteni" for h in vdna["typical_headings"])
    assert vdna["avg_sentence_length"] < 25.0
    assert "yüzde" in vdna["number_format"].lower()

    # Broadened verb-ending detection must capture non-mektedir endings too
    endings_joined = " ".join(vdna["preferred_endings"])
    assert any(sfx in endings_joined for sfx in ("mistir", "mıştır", "miştir", "abilir", "ebilir", "malidir", "melidir"))

    # Multi-variant detection: memo_konu + titled_essay both preserved, masthead NOT stamped on titled_essay
    variants = {v["variant_id"]: v for v in vdna["layout_dna"]["variants"]}
    assert "memo_konu" in variants
    assert "titled_essay" in variants
    assert variants["memo_konu"]["masthead"] == "Finans Bülteni"
    assert variants["memo_konu"]["uses_konu_line"] is True
    assert variants["titled_essay"]["masthead"] == ""
    assert variants["titled_essay"]["uses_konu_line"] is False
    assert variants["titled_essay"]["subheadings_expected"] == "0"

    # Offline prose_essay synthesis produces zero template boilerplate across both variants
    for v_id in ("memo_konu", "titled_essay"):
        off = synth_mod._build_offline_brief(
            profile=prof,
            voice_dna=vdna,
            source_name="BIS",
            title="Küresel Tahvil Piyasalarında Likidite Dinamikleri",
            summary="Tahvil getirileri yüzde 4,5 düzeyinde seyretmektedir.",
            extracted_text="Küresel tahvil getirileri yüzde 4,5 düzeyinde seyretmektedir ve likidite koşulları sıkılaşmaktadır.",
            pillars=["macro_central_banking"],
            glossary={},
            active_variant=variants[v_id],
        )
        assert off["key_metrics"] == []
        assert off["format_variant"] == v_id
        dumped = json.dumps(off, ensure_ascii=False)
        assert "Kaynak Metin Derlemesi:" not in dumped
        assert "Kurumsal Finansal Risk ve Operasyonel Değerlendirme" not in dumped
        assert "1)" not in off["strategic_takeaways_tr"]
        if v_id == "titled_essay":
            assert off["masthead"] == ""
            assert off["subject_line"] == ""
            assert off["sections"][0]["heading"] == ""
        else:
            assert off["masthead"] == "Finans Bülteni"
            assert off["subject_line"].startswith("Konu:")

    # Number format 0 >= 0 bug check: explicit international "14.2%" Turkish doc must NOT default to %14,2
    prof_intl = pm.create_profile("Intl Format Co")
    pm.save_training_document(
        prof_intl.company_id,
        "intl.txt",
        "Enflasyon oranı 14.2% seviyesinde gerçekleşmiştir ve büyüme 3.5% olmuştur.".encode("utf-8"),
    )
    vdna_intl = trainer.train_company_brain(prof_intl.company_id)["voice_dna"]
    assert "14.2%" in vdna_intl["number_format"]


def test_word_renderer_mirror_geometry_xml_fields_and_midbody_table(tmp_path: Path) -> None:
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import RGBColor
    from macro_agent.brain.trainer import CompanyTrainer

    rt = init_workspace(tmp_path / "mirror_geom_ws", write_pointer_in_project=False)
    pm = ProfileManager(rt.guard)
    prof = pm.create_profile("Mirror Geometry A.Ş.", brand_color="#1B365D")

    # Create a .docx training sample with NO top metadata table, only an ordinary mid-body data table
    ref_doc = Document()
    p1 = ref_doc.add_paragraph(
        "Küresel piyasalarda tahvil getirileri ve enflasyon beklentileri arasındaki ayrışma dikkat çekmektedir. "
        "Uzun vadeli faiz hadlerindeki hareketlilik sermaye akımlarını etkilemektedir."
    )
    p1.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
    p2 = ref_doc.add_paragraph(
        "Merkez bankalarının politika duruşu likidite koşulları açısından belirleyici olmaya devam etmektedir."
    )
    p2.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
    tbl = ref_doc.add_table(rows=2, cols=3)
    tbl.cell(0, 0).text = "Ülke"
    tbl.cell(0, 1).text = "Faiz"
    tbl.cell(0, 2).text = "Enflasyon"
    tbl.cell(1, 0).text = "ABD"
    tbl.cell(1, 1).text = "4,5"
    tbl.cell(1, 2).text = "2,6"
    ref_path = tmp_path / "mid_table.docx"
    ref_doc.save(str(ref_path))
    pm.save_training_document(prof.company_id, "mid_table.docx", ref_path.read_bytes())

    trainer = CompanyTrainer(rt.guard, pm)
    vdna = trainer.train_company_brain(prof.company_id)["voice_dna"]
    assert vdna["layout_dna"]["has_metadata_table"] is False
    assert vdna["layout_dna"]["narrative_mode"] == "prose_essay"

    # Force A4 layout geometry and render titled_essay with inline bold-italic markdown
    vdna["layout_dna"]["page_size"] = "A4"
    vdna["layout_dna"]["page_width_in"] = 8.27
    vdna["layout_dna"]["page_height_in"] = 11.69
    vdna["layout_dna"]["body_alignment"] = "justify"
    vdna["layout_dna"]["heading_color"] = "#000000"

    out_docx = WordRenderer(rt.guard, pm).render(
        profile=prof,
        brief={
            "format_variant": "titled_essay",
            "masthead": "",
            "report_title": "Küresel Tahvil ve Likidite Görünümü Notu",
            "subject_line": "Gölgelememesi Gereken Alt Başlık",
            "executive_summary": "İlk paragrafta ***reel faizler ile uzun dönem beklentiler*** vurgulanmaktadır.",
            "key_metrics": [],
            "sections": [
                {
                    "heading": "Bölgesel Değerlendirme",
                    "body": "İkinci paragrafta **Fed bilanço küçültme adımları** ele alınmaktadır.",
                }
            ],
            "market_impact_tr": "",
            "strategic_takeaways_tr": "",
        },
        source_name="IMF",
        source_url="https://www.imf.org/example",
        report_date="2026-12-01",
        voice_dna=vdna,
    )

    doc = Document(str(out_docx))
    sec0 = doc.sections[0]
    assert round(sec0.page_width.inches, 2) == 8.27
    assert round(sec0.page_height.inches, 2) == 11.69
    assert len(doc.tables) == 0  # Mirrored mode, not docxtpl metadata table

    # Title must NOT be shadowed by subject_line and must be centered pure black
    title_p = doc.paragraphs[0]
    assert title_p.text == "Küresel Tahvil ve Likidite Görünümü Notu"
    assert title_p.alignment == WD_ALIGN_PARAGRAPH.CENTER
    assert title_p.runs[0].font.color.rgb == RGBColor(0x00, 0x00, 0x00)

    # Body paragraph justified, pure black, and inline bold-italic runs parsed
    body_p = doc.paragraphs[1]
    assert body_p.alignment == WD_ALIGN_PARAGRAPH.JUSTIFY
    assert "*" not in body_p.text
    assert any(r.bold and r.italic and "reel faizler" in r.text for r in body_p.runs)
    assert all(r.font.color.rgb == RGBColor(0x00, 0x00, 0x00) for r in body_p.runs)

    # Subheading pure black (#000000), NOT brand_color #1B365D
    sub_p = doc.paragraphs[2]
    assert sub_p.text == "Bölgesel Değerlendirme"
    assert sub_p.runs[0].font.color.rgb == RGBColor(0x00, 0x00, 0x00)

    # Running header has date-only right-aligned (no masthead) and footer has PAGE / NUMPAGES XML fields
    hdr_tbl = sec0.header.tables[0]
    assert hdr_tbl.cell(0, 1).text.strip() == "01.12.2026"
    footer_xml = sec0.footer.paragraphs[0]._p.xml
    assert "PAGE" in footer_xml and "NUMPAGES" in footer_xml
    assert "https://www.imf.org" not in sec0.footer.paragraphs[0].text
    assert "https://www.imf.org/example" in doc.paragraphs[-1].text


def test_numerical_grounding_comma_thousands_yuzde_and_prose_checks() -> None:
    # 1,500 in source must normalize to 1500, NOT 1.5
    g_bad_split = verify_numerical_grounding(
        {
            "report_title": "Büyüme Notu",
            "subject_line": "",
            "executive_summary": "Toplam hacim 1,5 milyar dolara gerilemiştir.",
            "key_metrics": [],
            "sections": [],
        },
        source_text="Total volume reached 1,500 million dollars in 2026.",
    )
    assert g_bad_split["grounding_ok"] is False

    g_good_thousands = verify_numerical_grounding(
        {
            "report_title": "Tahvil İhracı yüzde 70 Arttı",
            "subject_line": "Konu: Hacim 1,500 milyon sınırında",
            "executive_summary": "İhraç hacmi 1,500 milyon dolar düzeyinde ve artış oranı yüzde 70 olarak gerçekleşmiştir.",
            "key_metrics": [],
            "sections": [{"heading": "", "body": "Uzun dönem beklenti yüzde 2 civarındadır."}],
        },
        source_text="Issuance rose 70% to 1,500 million while long-run inflation stayed at 2%.",
    )
    assert g_good_thousands["grounding_ok"] is True

    # Hallucinated 'yüzde 35' in title or prose must be caught even when key_metrics is empty
    g_hallucinated_yuzde = verify_numerical_grounding(
        {
            "report_title": "Piyasalarda yüzde 35 Artış Beklentisi",
            "subject_line": "",
            "executive_summary": "Tahvil getirileri yükselmektedir.",
            "key_metrics": [],
            "sections": [],
        },
        source_text="Bond yields increased by 2% in 2026.",
    )
    assert g_hallucinated_yuzde["grounding_ok"] is False
    assert any("yüzde 35" in u for u in g_hallucinated_yuzde["unverified"])

    # Turkish dot-thousands (1.500) + suffixed 'baz puanlık' grounding
    g_tr_thousands = verify_numerical_grounding(
        {
            "report_title": "Tahvil Spread Notu",
            "subject_line": "",
            "executive_summary": "İhraç tutarı 1.500 milyon dolara çıkarken risk primi 100 baz puanlık artış göstermiştir.",
            "key_metrics": [],
            "sections": [],
        },
        source_text="Issuance reached 1,500 million dollars while risk premium widened 100 bps.",
    )
    assert g_tr_thousands["grounding_ok"] is True

    g_bad_bps = verify_numerical_grounding(
        {
            "report_title": "Tahvil Spread Notu",
            "subject_line": "",
            "executive_summary": "Risk primi 200 baz puanlık artış göstermiştir.",
            "key_metrics": [],
            "sections": [],
        },
        source_text="Risk premium widened 100 bps.",
    )
    assert g_bad_bps["grounding_ok"] is False
    assert any("200" in u for u in g_bad_bps["unverified"])


def test_synthesizer_multi_variant_prompt_isolation_and_postparse_enforcement(tmp_path: Path, monkeypatch) -> None:
    rt = init_workspace(tmp_path / "synth_var_ws", write_pointer_in_project=False)
    pm = ProfileManager(rt.guard)
    prof = pm.create_profile("Synth Var A.Ş.", sector="Makroekonomi")
    db = StateDB(rt.guard)
    secrets = SecretStore(rt.guard, use_keyring=False)
    trainer = CompanyTrainer(rt.guard, pm)
    renderer = WordRenderer(rt.guard, pm)

    pdf1 = _make_minimal_pdf_bytes(
        [
            [
                "Finans Notlari",
                "05.08.2026",
                "Konu: Tahvil piyasalarinda reel getiriler",
                "Kuresel tahvil piyasalarinda reel getiriler yukselmeye devam etmektedir.",
                "1 / 1",
            ]
        ]
    )
    pdf2 = _make_minimal_pdf_bytes(
        [
            [
                "17.08.2026",
                "Kuresel Piyasalar Gorunumu Notu",
                "ABD enflasyon verileri yavaslarken tahvil faizleri yatay seyretmektedir.",
                "1 / 1",
            ]
        ]
    )
    pm.save_training_document(prof.company_id, "doc1.pdf", pdf1)
    pm.save_training_document(prof.company_id, "doc2.pdf", pdf2)
    trainer.train_company_brain(prof.company_id)

    db.set_setting(prof.company_id, "llm_config", {"provider": "gemini", "model": "gemini-3.8-flash"})
    secrets.set_secret(prof.company_id, "llm_api_key_gemini", "fake-key")

    site_id = db.list_watched_sites(prof.company_id)[0]["id"]
    inserted_item, _ = db.insert_discovered_item(
        company_id=prof.company_id,
        site_id=site_id,
        source_name="BIS",
        external_id="bis-var-1",
        url="https://www.bis.org/var1",
        title="Global Bond Yields",
        summary="Bond yields rose 2% in 2026.",
    )
    item_id = inserted_item["id"]

    captured_sys: list[str] = []

    def fake_generate_json(self, sys_prompt: str, usr_prompt: str, schema_cls=None):
        captured_sys.append(sys_prompt)
        return {
            "format_variant": "titled_essay",
            "masthead": "Finans Notlari",
            "report_title": "Konu: Kuresel Tahvil Gorunumu",
            "subject_line": "Konu: Kuresel Tahvil Gorunumu",
            "pillars": ["Makro"],
            "executive_summary": "Tahvil getirileri yuzde 2 artis gostermistir.",
            "key_metrics": [],
            "sections": [{"heading": "Yapay Ara Baslik", "body": "Likidite kosullari izlenmektedir."}],
            "market_impact_tr": "",
            "strategic_takeaways_tr": "",
        }

    monkeypatch.setattr(LLMClient, "generate_json", fake_generate_json)
    synth = synth_mod.BriefSynthesizer(
        guard=rt.guard,
        db=db,
        profile_manager=pm,
        trainer=trainer,
        secrets=secrets,
        renderer=renderer,
    )
    res = synth.generate_for_item(
        prof.company_id,
        item_id,
        preloaded_source_text="Global bond yields increased by 2% in 2026.",
        format_variant="titled_essay",
    )
    assert "titled_essay" in captured_sys[0]
    assert "Finans Notlari\n05.08.2026" not in captured_sys[0]
    brief = res["brief"]
    assert brief["format_variant"] == "titled_essay"
    assert brief["masthead"] == ""
    assert brief["subject_line"] == ""
    assert not brief["report_title"].startswith("Konu:")
    assert brief["sections"][0]["heading"] == ""


def test_html_article_and_table_extraction_and_llm_limits(monkeypatch) -> None:
    from macro_agent.extractors.parser import extract_text_from_html
    import macro_agent.llm.providers as prov_mod

    article_body = (
        "Global central banks maintained restrictive monetary stances across major economies throughout the third quarter "
        "as core services inflation proved persistent and labor markets adjusted gradually to elevated real policy rates. "
        "Long-dated sovereign bond yields rose alongside higher term premiums and heavier fiscal issuance schedules "
        "across advanced and emerging bond markets, tightening cross-border corporate credit conditions."
    )
    assert len(article_body) > 400
    html_doc = f"""
    <html><body>
      <nav>Top Navigation Menu Links Should Be Dropped Completely</nav>
      <aside>Sidebar Advertisement Noise Outside Article</aside>
      <div>Outer Unrelated Promo Banner Text</div>
      <article>
        <h1>Monetary Policy &amp; Bond Yields</h1>
        <p>{article_body}</p>
        <table>
          <thead><tr><th>Country</th><th>Policy Rate</th><th>10Y Yield</th></tr></thead>
          <tbody>
            <tr><td>United States</td><td>4.50%</td><td>4.25%</td></tr>
            <tr><td>Euro Area</td><td>3.25%</td><td>2.65%</td></tr>
            <tr><td>United Kingdom</td><td>4.75%</td><td>4.40%</td></tr>
          </tbody>
        </table>
      </article>
    </body></html>
    """
    extracted = extract_text_from_html(html_doc)
    assert "Top Navigation Menu" not in extracted
    assert "Sidebar Advertisement" not in extracted
    assert "Outer Unrelated Promo" not in extracted
    assert "| Country | Policy Rate | 10Y Yield |" in extracted
    assert "| United States | 4.50% | 4.25% |" in extracted
    assert "| United Kingdom | 4.75% | 4.40% |" in extracted

    # Layout <table> wrapping <article> must NOT destroy <article>
    wrapped_html = f"""
    <html><body>
      <table class="page-layout"><tr><td>
        <div>Outside Sidebar Wrapper</div>
        <article>
          <p>{article_body}</p>
          <table><tr><th>Metric</th><th>Val</th></tr><tr><td>CPI</td><td>2.8%</td></tr></table>
        </article>
      </td></tr></table>
    </body></html>
    """
    extracted_wrapped = extract_text_from_html(wrapped_html)
    assert "Outside Sidebar Wrapper" not in extracted_wrapped
    assert "Global central banks maintained restrictive" in extracted_wrapped
    assert "| CPI | 2.8% |" in extracted_wrapped

    # Verify default timeout=120.0 and maxOutputTokens/max_tokens=8192 across providers
    assert LLMConfig().timeout_seconds == 120.0
    captured_payloads: list[dict] = []

    class FakeResp:
        def __init__(self, body: dict) -> None:
            self.status_code = 200
            self._body = body

        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict:
            return self._body

    class FakeClient:
        def __init__(self, *a, **kw) -> None:
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def post(self, url: str, headers=None, json=None):
            captured_payloads.append(json or {})
            if "generateContent" in url:
                return FakeResp({"candidates": [{"content": {"parts": [{"text": "OK"}]}}]})
            if "/messages" in url:
                return FakeResp({"content": [{"type": "text", "text": "OK"}]})
            return FakeResp({"choices": [{"message": {"content": "OK"}}]})

    monkeypatch.setattr(prov_mod.httpx, "Client", FakeClient)
    LLMClient(LLMConfig(provider="gemini", api_key="k")).complete_text("s", "u")
    LLMClient(LLMConfig(provider="openai", api_key="k")).complete_text("s", "u")
    LLMClient(LLMConfig(provider="anthropic", api_key="k")).complete_text("s", "u")
    assert captured_payloads[0]["generationConfig"]["maxOutputTokens"] == 8192
    assert captured_payloads[1]["max_tokens"] == 8192
    assert captured_payloads[2]["max_tokens"] == 8192


def test_extracted_logo_colors_depth_charts_rendering_and_grounding(tmp_path: Path, monkeypatch) -> None:
    from PIL import Image, ImageDraw
    from pypdf import PdfReader, PdfWriter
    from macro_agent.brain.trainer import CompanyTrainer

    rt = init_workspace(tmp_path / "logo_chart_ws", write_pointer_in_project=False)
    pm = ProfileManager(rt.guard)
    prof = pm.create_profile("Yatirim Ofisi Test", sector="Makroekonomi")
    assert prof.brand_color == "#1B365D"

    # Build a 2-page PDF where Page 1 embeds a full-page 595x842 letterhead image
    # with crimson (#E30A17) crest in top 18% and teal (#156082) accent lower down
    letterhead_img = Image.new("RGB", (595, 842), (255, 255, 255))
    draw = ImageDraw.Draw(letterhead_img)
    draw.rectangle([36, 24, 150, 88], fill=(227, 10, 23))  # Crimson header logo crest
    draw.rectangle([162, 38, 420, 74], fill=(20, 20, 20))  # Dark title text bar in header
    draw.rectangle([60, 420, 240, 440], fill=(21, 96, 130))  # Teal chart bar in lower body
    bg_pdf_buf = io.BytesIO()
    letterhead_img.save(bg_pdf_buf, format="PDF", resolution=72.0)

    text_pdf_bytes = _make_minimal_pdf_bytes(
        [
            [
                "05.08.2026",
                "Kuresel Tahvil Gorunumu Notu",
                "Kuresel tahvil piyasalarinda reel getiriler yukselmeye devam ederken enflasyon beklentileri dengelenmektedir.",
                "Merkez bankalarinin para politikasi durusu ve likidite adimlari uzun vadeli tahvil faizlerini etkilemektedir.",
                "1 / 2",
            ],
            [
                "05.08.2026",
                "Ekonomik aktivite ve finansal kosullar gelismekte olan ulkelerde sermaye akimlari acisindan belirleyicidir.",
                "Kurumsal borclanma maliyetlerindeki artis bilanco dayanikliligini test etmektedir.",
                "2 / 2",
            ],
        ]
    )

    bg_reader = PdfReader(io.BytesIO(bg_pdf_buf.getvalue()))
    txt_reader = PdfReader(io.BytesIO(text_pdf_bytes))
    writer = PdfWriter()
    p0 = writer.add_page(txt_reader.pages[0])
    p0.merge_page(bg_reader.pages[0])
    writer.add_page(txt_reader.pages[1])
    merged_pdf_buf = io.BytesIO()
    writer.write(merged_pdf_buf)

    pm.save_training_document(prof.company_id, "ornek_antetli_2sayfa.pdf", merged_pdf_buf.getvalue())
    trainer = CompanyTrainer(rt.guard, pm)
    train_res = trainer.train_company_brain(prof.company_id)
    vdna = train_res["voice_dna"]
    layout = vdna["layout_dna"]

    # Extracted logo saved and returned by get_logo_path(); manual logo takes priority
    extracted_logo_path = pm.get_logo_path(prof.company_id)
    assert extracted_logo_path is not None
    assert extracted_logo_path.name == "extracted_logo.png"
    with Image.open(extracted_logo_path) as logo_im:
        assert logo_im.height < 220  # Cropped header band, NOT full 842px page!
        assert logo_im.width >= 100

    # Brand colors & depth extracted
    assert layout["target_pages"] == 2
    assert layout["target_word_count"] > 0
    colors = layout["colors"]
    assert colors["primary"] != "#1B365D"
    updated_prof = pm.get_profile(prof.company_id)
    assert updated_prof.brand_color != "#1B365D"

    # Grounding validates chart values & rejects fabricated chart numbers
    bad_g = verify_numerical_grounding(
        {
            "report_title": "Chart Test",
            "executive_summary": "Policy rate is 4.5%.",
            "charts": [
                {
                    "title": "Rates",
                    "unit": "%",
                    "chart_type": "bar",
                    "labels": ["US", "EU", "UK"],
                    "series": [{"name": "Policy", "values": [4.5, 99.9, 4.75]}],
                }
            ],
        },
        "US policy rate 4.5%, UK 4.75%.",
    )
    assert bad_g["grounding_ok"] is False
    assert bad_g["valid_charts"] == []
    assert any("99.9" in u for u in bad_g["unverified"])

    good_g = verify_numerical_grounding(
        {
            "report_title": "Chart Test",
            "executive_summary": "Rates compared.",
            "charts": [
                {
                    "title": "Policy Rates",
                    "unit": "%",
                    "chart_type": "bar",
                    "labels": ["US", "EU", "UK"],
                    "series": [{"name": "2026", "values": [4.5, 3.25, 4.75]}],
                }
            ],
        },
        "US 4.5%, EU 3.25%, UK 4.75%.",
    )
    assert good_g["grounding_ok"] is True
    assert len(good_g["valid_charts"]) == 1

    # WordRenderer renders embedded header logo + Pillow chart panel without errors
    renderer = WordRenderer(rt.guard, pm)
    out_docx = renderer.render(
        profile=updated_prof,
        brief={
            "format_variant": "titled_essay",
            "report_title": "Küresel Tahvil ve Politika Faizi Görünümü",
            "executive_summary": "İlk paragrafta küresel para politikası görünümü özetlenmektedir.",
            "key_metrics": [],
            "sections": [
                {"heading": "", "body": "İkinci bölümde ülke karşılaştırmaları ele alınmaktadır.\n\nÜçüncü paragrafta risk primleri değerlendirilmektedir."}
            ],
            "charts": [
                {
                    "title": "Politika Faizleri",
                    "unit": "%",
                    "chart_type": "bar",
                    "labels": ["ABD", "Euro Bölgesi", "İngiltere"],
                    "series": [{"name": "2026", "values": [4.5, 3.25, 4.75]}],
                },
                {
                    "title": "10 Yıllık Tahvil Getirileri",
                    "unit": "%",
                    "chart_type": "line",
                    "labels": ["Q1", "Q2", "Q3"],
                    "series": [{"name": "ABD", "values": [4.1, 4.25, 4.4]}],
                },
            ],
        },
        source_name="BIS",
        source_url="https://www.bis.org/example",
        report_date="2026-12-01",
        voice_dna=vdna,
    )
    rendered_doc = Document(str(out_docx))
    assert len(rendered_doc.inline_shapes) >= 1  # Body chart panel PNG
    hdr_logo_xml = rendered_doc.sections[0].header.tables[0].cell(0, 0)._tc.xml
    assert "pic:pic" in hdr_logo_xml or "a:blip" in hdr_logo_xml  # Embedded header logo PNG
    assert list((rt.workspace_root / ".cache").iterdir()) == []

    # Manual logo upload overrides extracted_logo.png priority
    manual_buf = io.BytesIO()
    Image.new("RGB", (120, 40), (10, 50, 120)).save(manual_buf, format="PNG")
    pm.save_company_logo(prof.company_id, "manual.png", manual_buf.getvalue())
    assert pm.get_logo_path(prof.company_id).name == "logo.png"

    # Synthesizer strips fabricated chart before rendering while keeping grounded chart
    db = StateDB(rt.guard)
    secrets = SecretStore(rt.guard, use_keyring=False)
    db.set_setting(prof.company_id, "llm_config", {"provider": "gemini", "model": "gemini-3.8-flash"})
    secrets.set_secret(prof.company_id, "llm_api_key_gemini", "fake-key")
    site_id = db.list_watched_sites(prof.company_id)[0]["id"]
    item_rec, _ = db.insert_discovered_item(
        company_id=prof.company_id,
        site_id=site_id,
        source_name="BIS",
        external_id="bis-chart-test",
        url="https://www.bis.org/chart-test",
        title="Global Policy Rates",
        summary="US 4.5%, EU 3.25%, UK 4.75%.",
    )
    monkeypatch.setattr(
        LLMClient,
        "generate_json",
        lambda self, s, u, schema_cls=None: {
            "format_variant": "titled_essay",
            "report_title": "Politika Faizi Karşılaştırması",
            "executive_summary": "ABD faizi %4,5 düzeyindedir.",
            "key_metrics": [],
            "sections": [{"heading": "", "body": "Euro Bölgesi %3,25 ve İngiltere %4,75 seviyesindedir."}],
            "charts": [
                {
                    "title": "Grounded",
                    "unit": "%",
                    "chart_type": "bar",
                    "labels": ["US", "EU", "UK"],
                    "series": [{"name": "Rate", "values": [4.5, 3.25, 4.75]}],
                },
                {
                    "title": "Fabricated",
                    "unit": "%",
                    "chart_type": "bar",
                    "labels": ["A", "B", "C"],
                    "series": [{"name": "Fake", "values": [12.3, 45.6, 78.9]}],
                },
            ],
        },
    )
    synth = synth_mod.BriefSynthesizer(
        guard=rt.guard, db=db, profile_manager=pm, trainer=trainer, secrets=secrets, renderer=renderer
    )
    synth_res = synth.generate_for_item(
        prof.company_id,
        item_rec["id"],
        preloaded_source_text="US 4.5%, EU 3.25%, UK 4.75%.",
    )
    assert len(synth_res["brief"]["charts"]) == 1
    assert synth_res["brief"]["charts"][0]["title"] == "Grounded"

    # FinancialBrief must tolerate explicit null fields from LLMs
    from macro_agent.brain.schemas import FinancialBrief
    null_brief = FinancialBrief(
        report_title="Null Tolerance Brief",
        subject_line=None,
        masthead=None,
        charts=None,
        key_metrics=None,
        sections=[{"heading": None, "body": "Body text."}],
    )
    assert null_brief.charts == []
    assert null_brief.subject_line == ""
    assert null_brief.sections[0].heading == ""

    # Offline prose_essay builds multi-paragraph (~700+ words) brief across 60+ wrapped lines
    wrapped_src = "\n".join(
        f"Global bond yield dynamics and term premium adjustments remained elevated at {i % 5 + 1}.5% across sovereign curves in quarter three."
        for i in range(65)
    )
    off_long = synth_mod._build_offline_brief(
        profile=prof,
        voice_dna=vdna,
        source_name="BIS",
        title="Multi-Page Yield Analysis",
        summary="",
        extracted_text=wrapped_src,
        pillars=["macro_central_banking"],
        glossary={},
    )
    off_words = len((off_long["executive_summary"] + " " + off_long["sections"][0]["body"]).split())
    assert off_words >= 700
    assert off_long["sections"][0]["body"].count("\n\n") >= 5

    # Deleting logo PDF while keeping a text doc clears stale extracted_logo.png (without touching manual logo)
    pm.save_training_document(prof.company_id, "plain.txt", "Küresel likidite değerlendirilmektedir.".encode("utf-8"))
    pm.delete_training_document(prof.company_id, "ornek_antetli_2sayfa.pdf")
    trainer.train_company_brain(prof.company_id)
    assert not rt.guard.resolve_inside(f"profiles/{prof.company_id}/templates/extracted_logo.png").exists()
    assert pm.get_logo_path(prof.company_id).name == "logo.png"

    # 2x2 Pillow chart panel renders negative, large, and long-titled series cleanly
    from macro_agent.renderer.builder import _render_charts_panel_png
    panel_2x2 = _render_charts_panel_png(
        [
            {"title": "Çok Uzun Kurumsal Tahvil Getiri Karşılaştırması Başlığı Testi 2026", "unit": "%", "chart_type": "bar", "labels": ["ABD", "AB", "UK"], "series": [{"name": "Politika Faizi Oranı", "values": [4.5, -1.25, 4.75]}, {"name": "10 Yıllık Tahvil", "values": [4.2, 2.6, 4.4]}]},
            {"title": "Büyük Hacimler", "unit": "Milyon $", "chart_type": "bar", "labels": ["2024", "2025", "2026"], "series": [{"name": "Hacim", "values": [1250000, 1850000, 2400000]}]},
            {"title": "Çizgi Grafik", "unit": "bps", "chart_type": "line", "labels": ["Q1", "Q2", "Q3"], "series": [{"name": "Spread", "values": [120, 145, 130]}]},
            {"title": "Dördüncü Panel", "unit": "%", "chart_type": "line", "labels": ["A", "B", "C"], "series": [{"name": "S1", "values": [2.1, 2.5, 2.9]}]},
        ]
    )
    assert panel_2x2 is not None and len(panel_2x2) > 5000


def test_llm_switcher_activate_preserves_keys_and_branding_logo_endpoint(tmp_path: Path) -> None:
    from PIL import Image

    rt = init_workspace(tmp_path / "ai_switch_ws", write_pointer_in_project=False)
    pm = ProfileManager(rt.guard)
    prof = pm.create_profile("Switcher Corp")
    cid = prof.company_id
    app = create_app(rt, start_daemon=False)

    with TestClient(app) as client:
        # Initially no logo -> 404
        assert client.get(f"/api/branding/{cid}/logo").status_code == 404

        # Upload logo -> GET returns 200 image/png
        buf = io.BytesIO()
        Image.new("RGB", (80, 40), (200, 16, 46)).save(buf, format="PNG")
        up = client.post(
            f"/api/branding/{cid}/logo",
            files={"file": ("logo.png", buf.getvalue(), "image/png")},
        )
        assert up.status_code == 200
        dl_logo = client.get(f"/api/branding/{cid}/logo")
        assert dl_logo.status_code == 200
        assert dl_logo.headers["content-type"].startswith("image/png")

        # Save Gemini & OpenAI credentials/models
        r_gem = client.post(
            f"/api/llm/{cid}",
            json={"provider": "gemini", "model": "gemini-3.8-flash", "api_key": "gem-secret-1"},
        )
        assert r_gem.status_code == 200
        r_oa = client.post(
            f"/api/llm/{cid}",
            json={"provider": "openai", "model": "gpt-4.1-mini", "api_key": "oa-secret-2"},
        )
        assert r_oa.status_code == 200
        st_map = {p["provider"]: p for p in r_oa.json()["providers_status"]}
        assert st_map["gemini"]["has_auth"] is True
        assert st_map["gemini"]["saved_model"] == "gemini-3.8-flash"
        assert st_map["openai"]["has_auth"] is True
        assert st_map["openai"]["active"] is True

        # Switch back to Gemini via /activate without wiping OpenAI key or saved model
        r_act = client.post(f"/api/llm/{cid}/activate", json={"provider": "gemini"})
        assert r_act.status_code == 200
        act_data = r_act.json()
        assert act_data["config"]["provider"] == "gemini"
        assert act_data["config"]["model"] == "gemini-3.8-flash"
        act_map = {p["provider"]: p for p in act_data["providers_status"]}
        assert act_map["gemini"]["active"] is True
        assert act_map["openai"]["active"] is False
        assert act_map["openai"]["has_auth"] is True
        assert act_map["openai"]["saved_model"] == "gpt-4.1-mini"

        # Switch to Anthropic with custom model (not yet configured -> has_auth False)
        r_ant = client.post(
            f"/api/llm/{cid}/activate",
            json={"provider": "anthropic", "model": "claude-3-7-sonnet-latest"},
        )
        assert r_ant.status_code == 200
        ant_map = {p["provider"]: p for p in r_ant.json()["providers_status"]}
        assert ant_map["anthropic"]["active"] is True
        assert ant_map["anthropic"]["has_auth"] is False
        assert ant_map["anthropic"]["saved_model"] == "claude-3-7-sonnet-latest"
        assert ant_map["gemini"]["has_auth"] is True
        assert ant_map["openai"]["has_auth"] is True


def test_rejected_chart_recomputes_clean_grounding_verdict(tmp_path: Path, monkeypatch) -> None:
    from macro_agent.brain.trainer import CompanyTrainer
    from macro_agent.brain.synthesizer import BriefSynthesizer
    from macro_agent.connectors.db import StateDB
    from macro_agent.llm.secrets import SecretStore
    from macro_agent.renderer.builder import WordRenderer

    rt = init_workspace(tmp_path / "chart_reground_ws", write_pointer_in_project=False)
    pm = ProfileManager(rt.guard)
    prof = pm.ensure_default_profile()
    db = StateDB(rt.guard)
    db.seed_builtin_sites(prof.company_id)
    sites = db.list_watched_sites(prof.company_id)
    secrets = SecretStore(rt.guard, use_keyring=False)
    secrets.set_secret(prof.company_id, "llm_api_key_gemini", "dummy-key")
    db.set_setting(prof.company_id, "llm_config", {"provider": "gemini", "model": "gemini-3.8-flash"})
    item_rec, _ = db.insert_discovered_item(
        company_id=prof.company_id,
        site_id=sites[0]["id"],
        source_name="WTO",
        external_id="wto-agri-1",
        title="Tarım Raporu",
        url="https://www.wto.org/english/news_e/agri.htm",
        published_at="2026-11-24",
        summary="2025 ihracatı 1,5 trilyon dolara ulaştı.",
        financial_pillars=["macro_central_banking"],
    )

    def fake_generate_json(self, system_prompt, user_prompt, schema_cls=None):
        return {
            "format_variant": "titled_essay",
            "masthead": "",
            "report_title": "Tarım Raporu Değerlendirmesi",
            "subject_line": "",
            "pillars": ["macro_central_banking"],
            "executive_summary": "Küresel tarım ihracatı 2025 yılında 1,5 trilyon dolara yükselmiştir.",
            "key_metrics": [],
            "sections": [{"heading": "", "body": "Bölgesel talep 2025 yılında 1,5 trilyon dolar düzeyini aşmıştır."}],
            "charts": [
                {
                    "title": "Dönüşümlü Grafik",
                    "unit": "Milyar USD",
                    "chart_type": "bar",
                    "labels": ["2015", "2020", "2025"],
                    "series": [{"name": "İhracat", "values": [970.0, 1200.0, 1500.0]}],
                }
            ],
            "market_impact_tr": "",
            "strategic_takeaways_tr": "",
        }

    from macro_agent.llm import providers as prov_mod
    monkeypatch.setattr(prov_mod.LLMClient, "generate_json", fake_generate_json)

    synth = BriefSynthesizer(
        guard=rt.guard,
        db=db,
        profile_manager=pm,
        trainer=CompanyTrainer(rt.guard, pm),
        secrets=secrets,
        renderer=WordRenderer(rt.guard, pm),
    )
    out = synth.generate_for_item(
        prof.company_id,
        int(item_rec["id"]),
        preloaded_source_text="2025 yılında küresel tarım ihracatı 1,5 trilyon dolara ulaşmıştır.",
    )
    assert out["brief"]["charts"] == []
    assert out["grounding"]["grounding_ok"] is True
    assert bool(out["report"]["grounding_ok"]) is True


def test_frozen_pyinstaller_resource_paths_and_entry(tmp_path: Path, monkeypatch) -> None:
    import sys
    from macro_agent.brain import trainer as tr_mod
    from macro_agent.renderer import builder as bld_mod
    from macro_agent.security import bootstrap as bs_mod
    from macro_agent.web import app as app_mod

    meipass = tmp_path / "meipass"
    static_dir = meipass / "macro_agent" / "web" / "static"
    tpl_file = meipass / "macro_agent" / "renderer" / "templates" / "default_template.docx"
    gloss_file = meipass / "macro_agent" / "brain" / "knowledge" / "starter_financial_glossary.yaml"
    static_dir.mkdir(parents=True)
    tpl_file.parent.mkdir(parents=True)
    gloss_file.parent.mkdir(parents=True)
    (static_dir / "index.html").write_text("<html>frozen</html>", encoding="utf-8")
    tpl_file.write_bytes(b"PK\x03\x04")
    gloss_file.write_text("pillars: {}\n", encoding="utf-8")

    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(meipass), raising=False)

    assert bs_mod._package_project_root() is None
    assert app_mod._resolve_static_dir() == static_dir
    assert bld_mod._bundled_template_path() == tpl_file
    assert tr_mod._starter_glossary_path() == gloss_file
