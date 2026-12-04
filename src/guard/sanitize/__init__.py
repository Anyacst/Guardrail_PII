"""Sanitised files: a copy of the user's file with personal data removed, in the same format.

PDF (needs the `sanitize` extra, PyMuPDF) and JPG/PNG images (core install). Separate from the
text flow (`prepare_document` / `chat_with_document`), which is unchanged.
"""

from guard.sanitize.common import SanitizeError, SanitizeOptions
from guard.sanitize.image import SanitizedImage, sanitize_image
from guard.sanitize.pdf import SanitizedPdf, sanitize_pdf

__all__ = [
    "SanitizeError",
    "SanitizeOptions",
    "SanitizedImage",
    "SanitizedPdf",
    "sanitize_image",
    "sanitize_pdf",
]
