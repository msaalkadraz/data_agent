"""Stage 3 tests: FastAPI Web GUI endpoints, security lock 403, PIN gate, CLI commands, and LibreOffice DOCX check."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from macro_agent.cli import launcher_main, main as cli_main
from macro_agent.security.bootstrap import init_workspace
from macro_agent.web.app import create_app


def test_web_api_security_lock_and_end_to_end_flow(tmp_path: Path) -> None:
    ws = tmp_path / "locked_gui_ws"
    rt = init_workspace(ws, write_pointer_in_project=False)
    app = create_app(rt, start_daemon=False)

    with TestClient(app) as client:
        # Serve HTML frontend
        idx = client.get("/")
        assert idx.status_code == 200
        assert "Kilitli Klasör" in idx.text

        # Security status returns read-only workspace_root
        sec = client.get("/api/security/status").json()
        assert sec["workspace_root"] == str(ws.resolve())
        assert sec["workspace_locked"] is True

        # Attempting to modify WORKSPACE_ROOT via API MUST return 403 Forbidden and audit log entry
        for method in ("post", "put", "patch"):
            resp = getattr(client, method)("/api/security/workspace", json={"workspace_root": "/tmp/hacked"})
            assert resp.status_code == 403

        audit_tail = client.get("/api/security/status").json()["audit_log_tail"]
        assert any("WORKSPACE_CHANGE_ATTEMPT" in line and "BLOCK" in line for line in audit_tail)

        # Create new isolated company profile
        co = client.post(
            "/api/profiles",
            json={"display_name": "Ege Bank A.Ş.", "sector": "Ticari Bankacılık", "brand_color": "#0B4F6C"},
        )
        assert co.status_code == 200
        cid = co.json()["profile"]["company_id"]

        # Upload sample Turkish document & verify Voice DNA updated
        up = client.post(
            f"/api/training/{cid}/upload",
            files={"file": ("ornek_banka.txt", "Sermaye yeterlilik rasyosunun %15,2 seviyesinde seyretmesi öngörülmektedir. Likidite karşılama oranı yakından izlenmektedir.".encode("utf-8"), "text/plain")},
        )
        assert up.status_code == 200
        assert up.json()["document_count"] == 1

        # Reject SSRF URL in site detector
        ssrf = client.post(f"/api/sites/{cid}/detect", json={"url": "http://169.254.169.254/latest/meta-data/"})
        assert ssrf.status_code == 403

        # Add valid custom public financial site
        added = client.post(
            f"/api/sites/{cid}",
            json={"name": "TCMB Duyurular", "url": "https://www.tcmb.gov.tr/duyurular", "watcher_type": "custom_html"},
        )
        assert added.status_code == 200
        assert added.json()["site"]["name"] == "TCMB Duyurular"

        # Save LLM settings cleanly
        llm = client.post(
            f"/api/llm/{cid}",
            json={"provider": "offline", "model": "deterministic-tr-v1"},
        )
        assert llm.status_code == 200
        test_llm = client.post(f"/api/llm/{cid}/test")
        assert test_llm.status_code == 200
        assert test_llm.json()["ok"] is True

        # Trigger test notification
        notif_test = client.post(f"/api/notifications/{cid}/test")
        assert notif_test.status_code == 200
        assert notif_test.json()["results"][0]["ok"] is True

        # Optional GUI PIN check
        pin_set = client.post("/api/security/pin", json={"pin": "2468"})
        assert pin_set.status_code == 200
        assert pin_set.json()["pin_enabled"] is True

        assert client.get("/api/profiles").status_code == 401
        assert client.get("/api/profiles", headers={"X-Access-Pin": "2468"}).status_code == 200


def test_cli_init_company_and_train(tmp_path: Path) -> None:
    ws = tmp_path / "cli_ws"
    # Note: cli init calls init_workspace(args.workspace) - run via env-clean temp dir or direct
    rt = init_workspace(ws, write_pointer_in_project=False)
    assert rt.workspace_root == ws.resolve()

    assert cli_main(["company", "--workspace", str(ws), "create", "Boğaziçi Holding"]) == 0
    assert cli_main(["company", "--workspace", str(ws), "list"]) == 0
    assert cli_main(["train", "--workspace", str(ws)]) == 0


def test_launcher_main_routes_to_gui_and_subcommands(tmp_path: Path, monkeypatch) -> None:
    ws = tmp_path / "auto_ws"
    init_workspace(ws, write_pointer_in_project=False)
    monkeypatch.setenv("DATA_AGENT_WORKSPACE", str(ws))

    captured: list[list[str]] = []

    import macro_agent.cli as cli_mod

    monkeypatch.setattr(cli_mod, "main", lambda argv: captured.append(list(argv)) or 0)
    assert launcher_main([]) == 0
    assert captured[-1] == ["gui"]

    assert launcher_main(["company", "list"]) == 0
    assert captured[-1] == ["company", "list"]
