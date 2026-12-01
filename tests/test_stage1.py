"""Stage 1 tests: StateDB, SecretStore, LLMConfig, and WordRenderer (.docx validation)."""

from __future__ import annotations

from pathlib import Path

from docx import Document

from macro_agent.connectors.db import StateDB
from macro_agent.llm.providers import LLMClient, LLMConfig
from macro_agent.llm.secrets import SecretStore
from macro_agent.profiles.manager import ProfileManager
from macro_agent.renderer.builder import WordRenderer
from macro_agent.security.bootstrap import init_workspace


def test_statedb_and_builtin_sites(tmp_path: Path) -> None:
    rt = init_workspace(tmp_path / "ws", write_pointer_in_project=False)
    db = StateDB(rt.guard)
    assert db.db_path.is_relative_to(rt.workspace_root)

    sites = db.list_watched_sites("sirket-a")
    keys = {s["site_key"] for s in sites}
    assert keys == {"bis", "wb", "wto", "imf", "oecd", "unctad"}

    # Company isolation check
    sites_a = {s["site_key"]: s for s in sites}
    item_a, inserted = db.insert_discovered_item(
        company_id="sirket-a",
        site_id=sites_a["bis"]["id"],
        source_name="BIS",
        external_id="bis-1",
        url="https://www.bis.org/publ/wp1000.htm",
        title="Global Liquidity Trends",
        financial_pillars=["macro_central_banking"],
        is_financial=True,
    )
    assert inserted is True
    assert len(db.list_discovered_items("sirket-a")) == 1
    assert len(db.list_discovered_items("sirket-b")) == 0


def test_secret_store_inside_workspace(tmp_path: Path) -> None:
    rt = init_workspace(tmp_path / "ws", write_pointer_in_project=False)
    store = SecretStore(rt.guard, use_keyring=False)
    where = store.set_secret("acme", "gemini_api_key", "AIzaSyTestSecret123456789")
    assert where == "workspace_vault"
    assert store.get_secret("acme", "gemini_api_key") == "AIzaSyTestSecret123456789"
    assert store.get_secret("other-co", "gemini_api_key") is None
    assert (rt.workspace_root / "data" / "credentials.enc").exists()


def test_word_renderer_generates_valid_docx(tmp_path: Path) -> None:
    rt = init_workspace(tmp_path / "ws", write_pointer_in_project=False)
    pm = ProfileManager(rt.guard)
    prof = pm.create_profile("Anadolu Yatırım A.Ş.", sector="Sermaye Piyasaları", brand_color="#0F4C81")

    renderer = WordRenderer(rt.guard, pm)
    tpl = renderer.ensure_bundled_template()
    assert tpl.exists()

    brief = {
        "report_title": "BIS Küresel Likidite ve Bankacılık Görünümü",
        "pillars": ["Makroekonomi & Merkez Bankacılığı", "Bankacılık & Düzenleme"],
        "executive_summary": "Küresel kredi koşulları sıkılaşırken çekirdek sermaye rasyoları güçlü seyretmektedir.",
        "key_metrics": [
            {"label": "Küresel Kredi/GSYH Açığı", "value": "%-1,8", "context": "2026 Q2"},
            {"label": "CET1 Oranı", "value": "%14,2", "context": "Büyük uluslararası bankalar"},
        ],
        "sections": [
            {
                "heading": "Politika Faizi ve Likidite Dinamikleri",
                "body": "Merkez bankalarının ihtiyatlı duruşu tahvil oynaklığını sınırlamaktadır.",
            }
        ],
        "market_impact_tr": "TL likidite ve Eurobond spreadleri açısından dengeli bir dış görünüm söz konusudur.",
        "strategic_takeaways_tr": "Hazine yönetiminde kısa-orta vade durasyon dengesi korunmalıdır.",
    }

    out_docx = renderer.render(
        profile=prof,
        brief=brief,
        source_name="BIS",
        source_url="https://www.bis.org/publ/qtrpdf/r_qt2609.htm",
        source_date="2026-09-15",
    )
    assert out_docx.exists()
    assert out_docx.is_relative_to(rt.workspace_root / "profiles" / prof.company_id / "output")

    parsed = Document(str(out_docx))
    full_text = "\n".join(p.text for p in parsed.paragraphs)
    assert "Anadolu Yatırım A.Ş." in full_text
    assert "BIS Küresel Likidite ve Bankacılık Görünümü" in full_text
    assert "%-1,8" in full_text


def test_offline_llm_config() -> None:
    res = LLMClient(LLMConfig(provider="offline")).test_connection()
    assert res["ok"] is True
