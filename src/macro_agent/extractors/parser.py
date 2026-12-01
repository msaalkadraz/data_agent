"""Pure-Python document and web content extractors strictly bound to WORKSPACE_ROOT/.cache/."""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlparse

import defusedxml.ElementTree as DET
import httpx
import pdfplumber
from bs4 import BeautifulSoup, NavigableString
from docx import Document
from pypdf import PdfReader

from macro_agent.security.sandbox import SecurityBoundaryError, WorkspaceGuard, validate_public_url

MAX_DOWNLOAD_BYTES = 35 * 1024 * 1024
MAX_REDIRECTS = 5
USER_AGENT = "MacroReportAgent/0.1 (+local-financial-intelligence)"


def extract_text_from_local_file(guard: WorkspaceGuard, path: str | Path, max_chars: int = 80000) -> str:
    """Extract clean text (and basic table rows for PDF/DOCX) from a file inside WORKSPACE_ROOT."""
    resolved = guard.resolve_inside(path)
    ext = resolved.suffix.lower()

    if ext in {".txt", ".md", ".yaml", ".yml", ".json"}:
        return resolved.read_text(encoding="utf-8", errors="replace")[:max_chars]

    if ext == ".docx":
        doc = Document(str(resolved))
        parts: list[str] = []
        for p in doc.paragraphs:
            txt = p.text.strip()
            if txt:
                parts.append(txt)
        for tbl in doc.tables:
            for row in tbl.rows:
                cells = [c.text.strip() for c in row.cells if c.text.strip()]
                if cells:
                    parts.append(" | ".join(cells))
        return "\n".join(parts)[:max_chars]

    if ext == ".pdf":
        chunks: list[str] = []
        try:
            reader = PdfReader(str(resolved))
            for page in reader.pages[:40]:
                t = (page.extract_text() or "").strip()
                if t:
                    chunks.append(t)
        except Exception:
            pass

        # Supplement with pdfplumber table extraction on first pages
        try:
            with pdfplumber.open(str(resolved)) as pdf:
                for idx, page in enumerate(pdf.pages[:15]):
                    if not chunks:
                        t = (page.extract_text() or "").strip()
                        if t:
                            chunks.append(t)
                    tables = page.extract_tables() or []
                    for tbl in tables[:3]:
                        rows_txt = [" | ".join((cell or "").strip() for cell in r) for r in tbl if any(r)]
                        if rows_txt:
                            chunks.append(f"[Tablo S.{idx + 1}]\n" + "\n".join(rows_txt[:15]))
        except Exception:
            pass

        return "\n\n".join(chunks)[:max_chars]

    if ext in {".html", ".htm"}:
        return extract_text_from_html(resolved.read_text(encoding="utf-8", errors="replace"), max_chars=max_chars)

    if ext == ".xml":
        raw = resolved.read_text(encoding="utf-8", errors="replace")
        try:
            root = DET.fromstring(raw)
            return " ".join(root.itertext())[:max_chars]
        except Exception:
            return raw[:max_chars]

    raise ValueError(f"Unsupported document extension: {ext}")


def _extract_clean_node_text(node: Any) -> str:
    lines = [line.strip() for line in node.get_text(separator="\n").splitlines()]
    return "\n".join(line for line in lines if len(line) > 1)


def extract_text_from_html(html_text: str, max_chars: int = 80000) -> str:
    soup = BeautifulSoup(html_text, "lxml")
    for tag in soup(["script", "style", "nav", "footer", "header", "noscript", "aside"]):
        tag.decompose()

    # Convert leaf data HTML tables into readable pipe-delimited rows while preserving
    # any outer layout tables that wrap <main>/<article> or nested tables.
    for tbl in list(soup.find_all("table")):
        if tbl.find(["table", "main", "article"]) is not None:
            continue
        rows_out: list[str] = []
        for tr in tbl.find_all("tr"):
            cells = [
                " ".join(td.get_text(" ", strip=True).split())
                for td in tr.find_all(["th", "td"])
            ]
            cells = [c for c in cells if c]
            if cells:
                rows_out.append("| " + " | ".join(cells) + " |")
        replacement = "\n" + "\n".join(rows_out) + "\n" if rows_out else "\n"
        tbl.replace_with(NavigableString(replacement))

    # Prioritize primary article/main content when substantial (> 400 chars)
    selected_text = ""
    for candidate in (
        soup.find("main"),
        soup.find("article"),
        soup.find(attrs={"role": "main"}),
    ):
        if candidate is not None:
            cand_txt = _extract_clean_node_text(candidate)
            if len(cand_txt.strip()) > 400:
                selected_text = cand_txt
                break

    if not selected_text:
        selected_text = _extract_clean_node_text(soup.body or soup)

    return selected_text[:max_chars]


def _find_embedded_pdf_url(html_text: str, page_url: str) -> str | None:
    """Find a direct same-domain or citation PDF link embedded inside an institutional landing page."""
    soup = BeautifulSoup(html_text, "lxml")
    meta_pdf = soup.find("meta", attrs={"name": "citation_pdf_url"})
    if meta_pdf and meta_pdf.get("content"):
        candidate = urljoin(page_url, str(meta_pdf["content"]).strip())
        try:
            return validate_public_url(candidate)
        except Exception:
            pass

    base_host = (urlparse(page_url).hostname or "").lower().removeprefix("www.")
    for anchor in soup.find_all("a", href=True):
        href = str(anchor.get("href") or "").strip()
        if not href:
            continue
        abs_url = urljoin(page_url, href)
        parsed = urlparse(abs_url)
        if parsed.scheme not in {"http", "https"}:
            continue
        if not parsed.path.lower().endswith(".pdf"):
            continue
        link_host = (parsed.hostname or "").lower().removeprefix("www.")
        same_or_related = bool(
            base_host
            and (
                link_host == base_host
                or link_host.endswith("." + base_host)
                or ("." in link_host and base_host.endswith("." + link_host))
            )
        )
        if same_or_related:
            try:
                return validate_public_url(abs_url)
            except Exception:
                continue
    return None


def _stream_download_to_cache(
    guard: WorkspaceGuard,
    url: str,
    *,
    temp_stem: str,
    timeout_seconds: float,
    max_bytes: int = MAX_DOWNLOAD_BYTES,
) -> tuple[Path, str, str]:
    """Stream-download a URL directly into WORKSPACE_ROOT/.cache/ with hop-by-hop SSRF validation."""
    current_url = validate_public_url(url)
    headers = {"User-Agent": USER_AGENT}
    dest_path: Path | None = None

    with httpx.Client(timeout=timeout_seconds, follow_redirects=False, headers=headers) as client:
        for _ in range(MAX_REDIRECTS + 1):
            with client.stream("GET", current_url) as resp:
                if resp.status_code in {301, 302, 303, 307, 308}:
                    loc = resp.headers.get("location")
                    if not loc:
                        break
                    current_url = validate_public_url(urljoin(str(resp.url), loc))
                    continue
                resp.raise_for_status()
                content_type = (resp.headers.get("content-type") or "").lower()
                final_url = str(resp.url)
                is_pdf = "application/pdf" in content_type or final_url.lower().split("?")[0].endswith(".pdf")
                ext = ".pdf" if is_pdf else ".html"
                dest_path = guard.resolve_inside(f"{temp_stem}{ext}")
                dest_path.parent.mkdir(parents=True, exist_ok=True)
                total = 0
                try:
                    with open(dest_path, "wb") as fh:
                        for chunk in resp.iter_bytes(65536):
                            total += len(chunk)
                            if total > max_bytes:
                                raise SecurityBoundaryError(
                                    f"Downloaded file exceeded maximum allowed size ({max_bytes} bytes)."
                                )
                            fh.write(chunk)
                except Exception:
                    try:
                        if dest_path.exists():
                            dest_path.unlink()
                    except OSError:
                        pass
                    raise
                return dest_path, content_type, final_url

    raise SecurityBoundaryError("Too many HTTP redirects.")


def fetch_and_extract_url(
    guard: WorkspaceGuard,
    url: str,
    *,
    pdf_url: str = "",
    timeout_seconds: float = 30.0,
    max_chars: int = 80000,
    follow_embedded_pdf: bool = True,
) -> dict[str, Any]:
    """Download an article or PDF safely into WORKSPACE_ROOT/.cache/, extract text, and clean up."""
    target_url = validate_public_url(pdf_url or url)
    temp_rel = f".cache/dl_{uuid.uuid4().hex}"
    temp_pdf_rel = f".cache/dl_{uuid.uuid4().hex}_embedded"

    try:
        cached_path, content_type, final_url = _stream_download_to_cache(
            guard,
            target_url,
            temp_stem=temp_rel,
            timeout_seconds=timeout_seconds,
        )
        if cached_path.suffix.lower() == ".pdf":
            extracted = extract_text_from_local_file(guard, cached_path, max_chars=max_chars)
            return {"text": extracted, "content_type": "pdf", "fetched_url": final_url}

        html = cached_path.read_text(encoding="utf-8", errors="replace")
        extracted_html = extract_text_from_html(html, max_chars=max_chars)

        # Follow direct PDF link embedded in institutional landing pages (e.g., BIS papers)
        if follow_embedded_pdf and not pdf_url:
            embedded_pdf = _find_embedded_pdf_url(html, final_url)
            if embedded_pdf:
                try:
                    pdf_path, _, pdf_final_url = _stream_download_to_cache(
                        guard,
                        embedded_pdf,
                        temp_stem=temp_pdf_rel,
                        timeout_seconds=timeout_seconds,
                    )
                    if pdf_path.suffix.lower() == ".pdf":
                        pdf_text = extract_text_from_local_file(guard, pdf_path, max_chars=max_chars)
                        if len(pdf_text.strip()) > len(extracted_html.strip()):
                            return {"text": pdf_text, "content_type": "pdf", "fetched_url": pdf_final_url}
                except Exception:
                    pass

        return {"text": extracted_html, "content_type": "html", "fetched_url": final_url}
    finally:
        guard.remove_file(f"{temp_rel}.pdf")
        guard.remove_file(f"{temp_rel}.html")
        guard.remove_file(f"{temp_pdf_rel}.pdf")
        guard.remove_file(f"{temp_pdf_rel}.html")
