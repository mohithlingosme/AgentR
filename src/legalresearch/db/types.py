"""Shared column types and mixins for the ORM models."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, String, TypeDecorator
from sqlalchemy.orm import Mapped, mapped_column

from legalresearch.db.base import Base
from legalresearch.domain.timeutils import utc_now


class EnumText(TypeDecorator):
    """Persist an enum as its string value and hydrate back to the member.

    Storing text (not integers) keeps historical rows meaningful when members are
    added, and keeps the schema readable for direct SQL auditing by a researcher.
    """

    impl = String(64)
    cache_ok = True

    def __init__(self, enum_cls, **kw):
        super().__init__(**kw)
        self.enum_cls = enum_cls

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        if isinstance(value, self.enum_cls):
            return value.value
        member = self.enum_cls.coerce(value, None)
        return member.value if member is not None else str(value).strip().upper()

    def process_result_value(self, value, dialect):
        if value is None:
            return None
        return self.enum_cls.coerce(value, None) or value


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utc_now, onupdate=utc_now, nullable=False
    )


__all__ = ["Base", "EnumText", "TimestampMixin"]
