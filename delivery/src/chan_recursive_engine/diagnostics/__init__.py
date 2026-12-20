"""Explicit, read-only diagnostics outside the production rule fingerprint."""

from .endpoint_quality import diagnose_endpoint_quality

__all__ = ["diagnose_endpoint_quality"]
