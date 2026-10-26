"""일정 DB 구조: 새 컬럼의 기본값, 부탁·받는 사람·추천 테이블."""

from datetime import UTC, datetime

from sqlalchemy import select

from app.features.family_group.models import User
from app.shared.db import SessionLocal

from ..constants import (
    KIND_APPOINTMENT,
)
from ..models import Event


def _users(db):
    return list(db.scalars(select(User).order_by(User.name)))


def test_event_new_columns_have_defaults(client, family):
    """새 컬럼을 모르는 기존 코드가 insert 해도 기본값이 채워진다."""
    _, _, group = family
    with SessionLocal() as db:
        db.add(
            Event(
                id="e1",
                group_id=group["id"],
                title="병원",
                starts_at=datetime.now(UTC),
                created_by=_users(db)[0].id,
            )
        )
        db.commit()
        event = db.get(Event, "e1")
        assert event.kind == KIND_APPOINTMENT
        assert event.who_ids == []
        assert event.place == ""
        assert event.memo == ""
        assert event.checked is False
        assert event.user_id is None
        assert event.start_date is None
        assert event.deleted_at is None
