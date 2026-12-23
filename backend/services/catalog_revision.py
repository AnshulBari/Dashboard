"""Carry a public source revision through async requests and sync workers."""
from contextvars import ContextVar

REQUEST_CATALOG_REVISION: ContextVar[str | None] = ContextVar("request_catalog_revision", default=None)
