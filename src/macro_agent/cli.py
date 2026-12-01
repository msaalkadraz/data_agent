"""CLI entrypoint for `macro-agent` (init, gui, scan, company, train)."""

from __future__ import annotations

import argparse
import sys
import threading
import time
import webbrowser
from pathlib import Path

import httpx
import uvicorn
from rich.console import Console
from rich.table import Table

from macro_agent.brain.synthesizer import BriefSynthesizer
from macro_agent.brain.trainer import CompanyTrainer
from macro_agent.connectors.db import StateDB
from macro_agent.llm.secrets import SecretStore
from macro_agent.notify.dispatcher import NotificationDispatcher
from macro_agent.profiles.manager import ProfileManager
from macro_agent.renderer.builder import WordRenderer
from macro_agent.scanner.scheduler import ScanCoordinator
from macro_agent.security.bootstrap import init_workspace, load_workspace_runtime

console = Console()


def _build_services(workspace_arg: str | None = None):
    rt = load_workspace_runtime(workspace_arg)
    db = StateDB(rt.guard)
    pm = ProfileManager(rt.guard)
    pm.ensure_default_profile()
    secrets = SecretStore(rt.guard, use_keyring=False)
    notifier = NotificationDispatcher(db, secrets)
    trainer = CompanyTrainer(rt.guard, pm)
    renderer = WordRenderer(rt.guard, pm)
    renderer.ensure_bundled_template()
    synth = BriefSynthesizer(
        guard=rt.guard,
        db=db,
        profile_manager=pm,
        trainer=trainer,
        secrets=secrets,
        renderer=renderer,
    )
    coord = ScanCoordinator(db=db, profile_manager=pm, notifier=notifier, synthesizer=synth)
    return rt, db, pm, trainer, coord


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="macro-agent",
        description="Multi-company financial intelligence agent & corporate Turkish Word generator",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_init = sub.add_parser("init", help="Initialize and lock the single WORKSPACE_ROOT folder")
    p_init.add_argument("--workspace", required=True, help="Single folder path that the agent is jailed inside")
    p_init.add_argument("--pending-onboarding", action="store_true", help="Leave GUI first-run onboarding open once")

    sub.add_parser("setup", help="Interactive first-run setup: secure folder + OAuth / BYOK AI login")

    p_gui = sub.add_parser("gui", help="Launch local Web GUI (default 127.0.0.1:8765)")
    p_gui.add_argument("--workspace", default=None, help="Optional workspace path override before lock")
    p_gui.add_argument("--host", default="127.0.0.1")
    p_gui.add_argument("--port", type=int, default=8765)
    p_gui.add_argument("--no-browser", action="store_true")
    p_gui.add_argument("--no-daemon", action="store_true")

    p_scan = sub.add_parser("scan", help="Run an immediate scan for the active or named company")
    p_scan.add_argument("--workspace", default=None)
    p_scan.add_argument("--company", default=None)
    p_scan.add_argument("--limit", type=int, default=10)

    p_train = sub.add_parser("train", help="Rebuild Voice DNA & RAG index from company training documents")
    p_train.add_argument("--workspace", default=None)
    p_train.add_argument("--company", default=None)

    p_co = sub.add_parser("company", help="Manage isolated company profiles")
    p_co.add_argument("--workspace", default=None)
    co_sub = p_co.add_subparsers(dest="company_cmd", required=True)
    co_sub.add_parser("list")
    p_co_new = co_sub.add_parser("create")
    p_co_new.add_argument("name")
    p_co_new.add_argument("--sector", default="Finans & Kurumsal Strateji")
    p_co_sw = co_sub.add_parser("switch")
    p_co_sw.add_argument("company_id")

    args = parser.parse_args(argv)

    if args.command == "init":
        rt = init_workspace(args.workspace, onboarding_completed=not args.pending_onboarding)
        db = StateDB(rt.guard)
        pm = ProfileManager(rt.guard)
        prof = pm.ensure_default_profile()
        db.seed_builtin_sites(prof.company_id)
        console.print(f"[green]Kilitli çalışma klasörü başlatıldı:[/green] {rt.workspace_root}")
        console.print(f"Varsayılan şirket profili: [bold]{prof.display_name}[/bold] ({prof.company_id})")
        return 0

    if args.command == "setup":
        _interactive_first_run_setup()
        return main(["gui"])

    if args.command == "gui":
        from macro_agent.web.app import create_app

        rt = load_workspace_runtime(args.workspace)
        url = f"http://{args.host}:{args.port}"
        browser_host = "127.0.0.1" if args.host in {"0.0.0.0", "::"} else args.host
        browser_url = f"http://{browser_host}:{args.port}"

        # If GUI is already running on target host:port, open browser and return cleanly
        try:
            health = httpx.get(f"{browser_url}/api/health", timeout=1.0)
            if health.status_code == 200 and health.json().get("ok"):
                console.print(f"[green]Macro Report Agent zaten çalışıyor:[/green] {browser_url}")
                if not args.no_browser:
                    try:
                        webbrowser.open(browser_url)
                    except Exception:
                        pass
                return 0
        except Exception:
            pass

        app = create_app(rt, start_daemon=not args.no_daemon)
        console.print(f"[green]Macro Report Agent Web GUI başlatılıyor:[/green] {browser_url}")
        console.print(f"[cyan]Kilitli Çalışma Klasörü:[/cyan] {rt.workspace_root}")
        if not args.no_browser:
            def _open_when_ready() -> None:
                for _ in range(25):
                    try:
                        r = httpx.get(f"{browser_url}/api/health", timeout=0.5)
                        if r.status_code == 200:
                            webbrowser.open(browser_url)
                            return
                    except Exception:
                        time.sleep(0.2)
            threading.Thread(target=_open_when_ready, daemon=True).start()
        uvicorn.run(app, host=args.host, port=args.port, log_level="info")
        return 0

    if args.command == "scan":
        rt, _db, pm, _trainer, coord = _build_services(args.workspace)
        cid = args.company or pm.get_active_company_id()
        res = coord.scan_company_now(cid, limit_per_site=args.limit)
        s = res["summary"]
        console.print(
            f"[green]Tarama tamamlandı ({cid}):[/green] {s['sites_checked']} site, "
            f"{s['financial_items']} yeni finansal yayın, {s['notifications_sent']} bildirim."
        )
        for err in s.get("site_errors") or []:
            console.print(f"[yellow]Uyarı ({err.get('site', 'site')}):[/yellow] {err.get('error', '')}")
        return 0

    if args.command == "train":
        _rt, _db, pm, trainer, _coord = _build_services(args.workspace)
        cid = args.company or pm.get_active_company_id()
        res = trainer.train_company_brain(cid)
        console.print(f"[green]Kurumsal dil eğitimi tamamlandı ({cid}):[/green] {res['document_count']} doküman, {res['indexed_chunks']} indeks parçası.")
        return 0

    if args.command == "company":
        _rt, db, pm, _trainer, _coord = _build_services(args.workspace)
        if args.company_cmd == "list":
            active = pm.get_active_company_id()
            table = Table(title="Şirket Profilleri")
            table.add_column("Aktif")
            table.add_column("Slug")
            table.add_column("Şirket Adı")
            table.add_column("Sektör")
            for p in pm.list_profiles():
                table.add_row("*" if p.company_id == active else "", p.company_id, p.display_name, p.sector)
            console.print(table)
            return 0
        if args.company_cmd == "create":
            prof = pm.create_profile(args.name, sector=args.sector)
            pm.set_active_company_id(prof.company_id)
            db.seed_builtin_sites(prof.company_id)
            console.print(f"[green]Oluşturuldu ve aktif edildi:[/green] {prof.company_id}")
            return 0
        if args.company_cmd == "switch":
            prof = pm.set_active_company_id(args.company_id)
            console.print(f"[green]Aktif şirket:[/green] {prof.display_name} ({prof.company_id})")
            return 0

    return 1


def _interactive_first_run_setup() -> Path:
    """Ask at entry which folder to lock as WORKSPACE_ROOT and let the user pick OAuth/BYOK via Web GUI."""
    default_ws = Path.home() / "data_agent_workspace"
    chosen = default_ws
    completed_cli = False
    if sys.stdin and sys.stdin.isatty():
        console.print("\n[bold cyan]=== Macro Data Agent — İlk Kurulum ===[/bold cyan]")
        raw = input(
            f"1) Hangi klasörü güvenli çalışma klasörü yapmak istersiniz?\n"
            f"   (Ajan yalnızca bu tek klasör içine yazabilir; GUI'de seçmek için boş bırakın)\n"
            f"   [Varsayılan / GUI seçimi: {default_ws}]: "
        ).strip()
        if raw:
            chosen = Path(raw).expanduser().resolve(strict=False)
            completed_cli = True
        console.print(
            "2) Açılacak tarayıcı ekranında (http://127.0.0.1:8765) istediğiniz zaman\n"
            "   [bold]OpenAI OAuth 2.0[/bold], [bold]Google Gemini OAuth 2.0[/bold], API Anahtarı veya Ollama ile giriş yapabilirsiniz.\n"
        )
    # Keep onboarding_completed=False so the Web GUI also presents the OAuth & secure-folder welcome wizard
    rt = init_workspace(chosen, onboarding_completed=False)
    db = StateDB(rt.guard)
    pm = ProfileManager(rt.guard)
    prof = pm.ensure_default_profile()
    db.seed_builtin_sites(prof.company_id)
    return rt.workspace_root


def _ensure_default_workspace_ready() -> None:
    from macro_agent.security.bootstrap import resolve_configured_workspace
    from macro_agent.security.sandbox import SecurityBoundaryError

    try:
        ws = resolve_configured_workspace(None)
        if ws.exists():
            return
    except SecurityBoundaryError:
        pass

    _interactive_first_run_setup()


def launcher_main(argv: list[str] | None = None) -> int:
    """Zero-argument launcher (`data_agent`): auto-inits if needed and starts GUI + auto-scanner."""
    args_list = list(sys.argv[1:] if argv is None else argv)
    known = {"init", "setup", "gui", "scan", "train", "company"}
    if args_list and (args_list[0] in known or args_list[0] in {"-h", "--help"}):
        return main(args_list)
    if "--workspace" not in args_list:
        _ensure_default_workspace_ready()
    return main(["gui", *args_list])


if __name__ == "__main__":
    sys.exit(main())
