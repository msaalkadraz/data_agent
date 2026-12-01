"""Company-branded Word (.docx) generator using docxtpl + WorkspaceGuard."""

from .builder import WordRenderer, build_default_template_docx

__all__ = ["WordRenderer", "build_default_template_docx"]
