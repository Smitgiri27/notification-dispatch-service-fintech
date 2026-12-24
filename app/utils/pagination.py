"""Pagination helpers shared by all list endpoints."""

from __future__ import annotations

import math

from app.config import get_settings
from app.schemas.common import PaginationMeta


def resolve_pagination(
    *,
    page: int | None = None,
    limit: int | None = None,
    offset: int | None = None,
) -> tuple[int, int, int]:
    """Resolve ``(page, limit, offset)`` with enforced maximum page size."""
    settings = get_settings()
    resolved_limit = settings.default_page_size if limit is None else min(max(limit, 1), settings.max_page_size)

    if offset is not None:
        resolved_offset = max(offset, 0)
        resolved_page = (resolved_offset // resolved_limit) + 1
    else:
        resolved_page = 1 if page is None else max(page, 1)
        resolved_offset = (resolved_page - 1) * resolved_limit

    return resolved_page, resolved_limit, resolved_offset


def build_pagination_meta(*, page: int, limit: int, total: int) -> PaginationMeta:
    """Construct standard pagination metadata."""
    total_pages = math.ceil(total / limit) if total > 0 else 0
    return PaginationMeta(
        page=page,
        limit=limit,
        total=total,
        total_pages=total_pages,
    )
