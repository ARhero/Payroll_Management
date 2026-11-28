"""Per-request / per-task context: current tenant, company and request metadata.

Tenant context has three states:
- UNSET  -> system context (management commands, migrations, shell): queries are not filtered.
- None   -> anonymous request: tenant-scoped queries return nothing.
- int    -> that tenant: tenant-scoped queries are filtered to it.

Every HTTP request starts as None (RequestContextMiddleware) and authentication narrows it.
Celery tasks must enter `tenant_context(tenant_id)` explicitly.
"""

from __future__ import annotations

import contextlib
from collections.abc import Iterator
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Final


class _Unset:
    _instance: _Unset | None = None

    def __new__(cls) -> _Unset:
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def __repr__(self) -> str:
        return "UNSET"


UNSET: Final = _Unset()

TenantValue = int | None | _Unset


@dataclass(frozen=True)
class RequestMeta:
    request_id: str = ""
    ip: str | None = None
    user_agent: str = ""
    user_id: int | None = None


_tenant: ContextVar[TenantValue] = ContextVar("tenant", default=UNSET)
_company: ContextVar[int | None] = ContextVar("company", default=None)
_meta: ContextVar[RequestMeta] = ContextVar("request_meta", default=RequestMeta())  # noqa: B039


def get_tenant() -> TenantValue:
    return _tenant.get()


def set_tenant(value: TenantValue) -> None:
    _tenant.set(value)


def get_company() -> int | None:
    return _company.get()


def set_company(company_id: int | None) -> None:
    _company.set(company_id)


def get_meta() -> RequestMeta:
    return _meta.get()


def set_meta(meta: RequestMeta) -> None:
    _meta.set(meta)


@contextlib.contextmanager
def tenant_context(tenant_id: TenantValue, company_id: int | None = None) -> Iterator[None]:
    """Run a block (e.g. a Celery task body) as a given tenant."""
    t_token = _tenant.set(tenant_id)
    c_token = _company.set(company_id)
    try:
        yield
    finally:
        _tenant.reset(t_token)
        _company.reset(c_token)
