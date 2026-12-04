"""Sanitised files: a copy of the user's file with personal data removed, in the same format.

PDF only for now (needs the `sanitize` extra, PyMuPDF). Separate from the text flow
(`prepare_document` / `chat_with_document`), which is unchanged.
"""

from guard.sanitize.pdf import SanitizedPdf, SanitizeError, SanitizeOptions, sanitize_pdf

__all__ = ["SanitizeError", "SanitizeOptions", "SanitizedPdf", "sanitize_pdf"]
