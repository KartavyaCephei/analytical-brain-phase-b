"""Loader errors. Every refusal carries a stable code and a detail (spec 4.4, 4.5)."""
from __future__ import annotations


class LoaderRefusal(Exception):
    """The loader refuses the model. `code` is stable; `detail` is a dict naming the field
    and, for checks that measure something, the value (keys: `duplicates`, `overlap`, ...)."""

    def __init__(self, code: str, detail: dict | str | None = None):
        self.code = code
        self.detail = detail if detail is not None else {}
        super().__init__(f"{code}: {self.detail}")


class ReadOnlyViolation(LoaderRefusal):
    """The runner refused a statement. Codes: not_read_only, sql_parse_failed, forbidden_function,
    statement_timeout, read_only_violation (the server stopped a write)."""

    def __init__(self, code: str = "not_read_only", detail: dict | str | None = None):
        super().__init__(code, detail)
