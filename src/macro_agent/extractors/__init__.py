"""Document & web content extractors."""

from .parser import extract_text_from_html, extract_text_from_local_file, fetch_and_extract_url

__all__ = ["extract_text_from_html", "extract_text_from_local_file", "fetch_and_extract_url"]
