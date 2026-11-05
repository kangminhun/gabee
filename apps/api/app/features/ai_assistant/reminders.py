"""먼저 챙겨주기: 올린 문서의 날짜에서 챙길 일을 뽑고, 앱을 열 때 먼저 말을 건다(docs/features/ai_assistant-reminders.md).

흐름
  ① 업로드가 저장되면 `plan` 이 문서에서 이미 찾은 날짜 중 챙길 일이 있는 것만 Claude 로 고른다(급함·며칠 전부터 포함).
     일정 표(events)는 건드리지 않고 `document_reminders` 에 "일정으로 잡을지 물을 대상"으로 둔다.
  ② 앱을 열 때 `due_nudges` 가 지금 말할 것을 돌려준다:
     - 일정으로 잡을까요?  (아직 일정에 없는 문서 날짜, 하루 한 번씩 최대 3번)
     - 급한 일 미리 알림   (일정 시각 기준 24시간 단위. 하루 전이면 24시간 전, 이틀 전이면 48시간 전·24시간 전)
     - 지난 일 확인        (일정 날짜가 지났는데 체크가 안 되어 있으면 한 번: 하셨나요? 오늘로 다시 잡아줄까요?)
  ③ 사용자의 답은 채팅에서 `resolve` 가 반영한다(일정으로 잡기·했어요·오늘로 다시 잡기·그만 알리기).
사람마다 스위치(`ReminderSetting`)로 끌 수 있고, 꺼져 있으면 아무것도 말하지 않고 새로 뽑지도 않는다.
문구는 고정 템플릿이며 일 이름(문서에서 이름·번호를 뺀 짧은 말)만 들어간다.
"""

import logging
import re
import uuid
from datetime import UTC, date, datetime, time, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.features.schedule import repository as schedule_repo
from app.features.schedule import service as schedule_service
from app.features.schedule.models import Event
from app.features.schedule.schemas import EventCreate
from app.shared.config import settings
from app.shared.errors import not_found
from app.shared.llm import doc_ai

from . import family_names
from .knowledge.repository import get_item
from .models import DocumentReminder, ReminderSetting

logger = logging.getLogger(__name__)

DATE_LINE = re.compile(r"^- 날짜: (.+)$", re.MULTILINE)
ISO_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
BRACKETS = re.compile(r"\[[^\]]*\]")
DEFAULT_TIME = time(9, 0)  # 시각이 없는 일정은 그날 아침 9시로 센다
MAX_PER_ITEM = 3
MAX_PROPOSAL_ASKS = 3
MAX_LEAD_DAYS = 3
BODY_LIMIT = 6000
ACTIONS = ("schedule", "done", "redo_today", "dismiss")
WEEKDAYS = "월화수목금토일"


def _tz() -> timezone:
    return timezone(timedelta(hours=settings.ai_day_utc_offset_hours))


def _local(now: datetime | None) -> datetime:
    return (now or datetime.now(UTC)).astimezone(_tz())


def _new_id() -> str:
    return uuid.uuid4().hex[:12]


# ---------- 스위치 ----------
def is_enabled(db: Session, user_id: str) -> bool:
    row = db.get(ReminderSetting, user_id)
    return row is None or row.enabled


def set_enabled(db: Session, user_id: str, enabled: bool) -> bool:
    row = db.get(ReminderSetting, user_id)
    if row is None:
        row = ReminderSetting(user_id=user_id)
        db.add(row)
    row.enabled = enabled
    row.updated_at = datetime.now(UTC)
    db.commit()
    return enabled


# ---------- ① 뽑기 ----------
def _clean_label(label: str) -> str:
    """일 이름에서 [..] 표시(가족·가린 값)를 빼고 120자로 줄인다."""
    return " ".join(BRACKETS.sub(" ", label).split())[:120]


def _parse_time(value: str) -> time | None:
    m = re.fullmatch(r"([01]?\d|2[0-3]):([0-5]\d)", value or "")
    return time(int(m.group(1)), int(m.group(2))) if m else None


def _candidate_dates(body: str, today: date) -> list[date]:
    out: list[date] = []
    for line in DATE_LINE.findall(body):
        for raw in ISO_DATE.findall(line):
            try:
                d = date.fromisoformat(raw)
            except ValueError:
                continue
            if d >= today and d not in out:
                out.append(d)
    return out


def plan(
    db: Session, group_id: str, uploader_id: str, item_id: str, now: datetime | None = None
) -> int:
    """기록 하나에서 챙길 일을 뽑아 저장한다. 저장한 개수를 돌려준다. 호출이 실패하면 LLMUnavailable 이 올라간다."""
    item = get_item(db, group_id, item_id)
    if item is None:
        return 0
    today = _local(now).date()
    dates = _candidate_dates(item.body_md, today)
    if not dates:
        return 0
    tagged = family_names.extract_ids(item.body_md)
    owner = tagged[0] if len(tagged) == 1 else uploader_id
    if not is_enabled(db, owner):
        return 0
    found = doc_ai.plan_reminders(
        item.title,
        item.body_md[:BODY_LIMIT],
        [d.isoformat() for d in dates],
        today.isoformat(),
    )
    have = {
        (r.due_date, r.title)
        for r in db.scalars(
            select(DocumentReminder).where(
                DocumentReminder.item_id == item.id, DocumentReminder.user_id == owner
            )
        )
    }
    saved = 0
    for p in found:
        if saved >= MAX_PER_ITEM:
            break
        try:
            due = date.fromisoformat(p.date)
        except ValueError:
            continue
        label = _clean_label(p.label)
        if due not in dates or not label or (due, label) in have:
            continue  # 문서에서 찾지 않은 날짜는 믿지 않는다
        lead = min(max(p.lead_days, 1), MAX_LEAD_DAYS) if p.urgent else 0
        db.add(
            DocumentReminder(
                id=_new_id(),
                group_id=group_id,
                user_id=owner,
                item_id=item.id,
                title=label,
                due_date=due,
                due_time=_parse_time(p.time),
                urgent=p.urgent,
                lead_days=lead,
            )
        )
        have.add((due, label))
        saved += 1
    db.commit()
    return saved


# ---------- ② 앱을 열 때 말할 것 ----------
def _when_text(due: date, at: time | None) -> str:
    return f"{due.month}월 {due.day}일({WEEKDAYS[due.weekday()]})" + (
        f" {at.strftime('%H:%M')}" if at else ""
    )


def _start_of(row: DocumentReminder, event) -> datetime:
    day = event.start_date or row.due_date
    at = event.start_time or row.due_time or DEFAULT_TIME
    return datetime.combine(day, at, tzinfo=_tz())


def _already_scheduled(db: Session, r: DocumentReminder) -> Event | None:
    """문서를 올린 뒤 같은 날짜로 사용자가 직접(업로드 카드·채팅) 만든 내 일정."""
    return db.scalar(
        select(Event)
        .where(
            Event.user_id == r.user_id,
            Event.group_id == r.group_id,
            Event.start_date == r.due_date,
            Event.deleted_at.is_(None),
            Event.created_at >= r.created_at,
        )
        .order_by(Event.created_at)
        .limit(1)
    )


def due_nudges(db: Session, group_id: str, user_id: str, now: datetime | None = None) -> list[dict]:
    """지금 사용자에게 먼저 할 말. 한 번 돌려준 것은 다시 돌려주지 않도록 상태를 남긴다."""
    if not is_enabled(db, user_id):
        return []
    here = _local(now)
    today = here.date()
    rows = db.scalars(
        select(DocumentReminder)
        .where(
            DocumentReminder.group_id == group_id,
            DocumentReminder.user_id == user_id,
            DocumentReminder.status.in_(("proposed", "scheduled")),
        )
        .order_by(DocumentReminder.due_date, DocumentReminder.created_at)
    ).all()
    out: list[dict] = []
    for r in rows:
        if r.status == "proposed":
            ev = _already_scheduled(db, r)
            if (
                ev is not None
            ):  # 업로드 직후 카드로 이미 일정에 넣었다: 다시 묻지 않고 그 일정을 이어서 챙긴다
                r.event_id, r.status = ev.id, "scheduled"
        if r.status == "proposed":
            if r.due_date < today:
                r.status = "dismissed"  # 물어보지 못한 채 날짜가 지났다
            elif r.asked_count < MAX_PROPOSAL_ASKS and r.last_asked_on != today:
                r.asked_count += 1
                r.last_asked_on = today
                out.append(
                    {
                        "id": r.id,
                        "kind": "propose",
                        "text": f"올려 주신 문서에 {_when_text(r.due_date, r.due_time)} ‘{r.title}’이(가) 있어요. 일정으로 잡을까요?",
                    }
                )
            continue
        event = schedule_repo.get(db, group_id, r.event_id, user_id) if r.event_id else None
        if event is None:  # 일정을 지웠다
            r.status = "dismissed"
            continue
        if event.checked:
            r.status = "done"
            continue
        start = _start_of(r, event)
        if here < start:
            if not r.urgent:
                continue
            hours_left = (start - here).total_seconds() / 3600
            slots = [
                h
                for h in range(24 * r.lead_days, 0, -24)
                if hours_left <= h and (r.asked_hours is None or h < r.asked_hours)
            ]
            if slots:
                r.asked_hours = min(slots)
                out.append(
                    {
                        "id": r.id,
                        "kind": "urgent",
                        "text": f"{_when_text(start.date(), event.start_time)}에 ‘{r.title}’이(가) 있어요. 약 {max(1, round(hours_left))}시간 남았어요. 미리 챙겨 두세요.",
                    }
                )
        elif start.date() < today and r.followup_asked_on is None:
            r.followup_asked_on = today
            out.append(
                {
                    "id": r.id,
                    "kind": "followup",
                    "text": f"{start.month}월 {start.day}일 ‘{r.title}’은(는) 하셨나요? 아직이면 오늘 일정으로 다시 잡아 드릴까요?",
                }
            )
    db.commit()
    return out


def pending_for_chat(
    db: Session, group_id: str, user_id: str, now: datetime | None = None
) -> list[DocumentReminder]:
    """사용자가 채팅에서 답할 수 있는, 최근에 물어본 챙길 일(모델이 resolve_reminder 로 처리한다)."""
    if not is_enabled(db, user_id):
        return []
    today = _local(now).date()
    since = today - timedelta(days=3)
    rows = db.scalars(
        select(DocumentReminder).where(
            DocumentReminder.group_id == group_id,
            DocumentReminder.user_id == user_id,
            DocumentReminder.status.in_(("proposed", "scheduled")),
        )
    ).all()
    return [
        r
        for r in rows
        if (r.status == "proposed" and r.last_asked_on and r.last_asked_on >= since)
        or (r.status == "scheduled" and r.followup_asked_on and r.followup_asked_on >= since)
        or (r.status == "scheduled" and r.asked_hours is not None and r.due_date >= since)
    ]


def note_lines(rows: list[DocumentReminder]) -> str:
    """시스템 안내에 붙일 줄: id | 일 이름 | 날짜 | 지금 묻는 내용."""
    ask = {
        "proposed": "일정으로 잡을지 물어봄",
        "scheduled": "미리 알림/했는지 물어봄",
    }
    return "\n".join(
        f"- {r.id} | {r.title} | {r.due_date.isoformat()} | {ask[r.status]}" for r in rows
    )


# ---------- ③ 답 반영 ----------
def resolve(
    db: Session,
    group_id: str,
    user_id: str,
    reminder_id: str,
    action: str,
    now: datetime | None = None,
) -> dict:
    """사용자의 답을 반영한다. action: schedule(일정으로 잡기) · done(했어요) · redo_today(오늘 일정으로 다시 잡기) · dismiss(그만 알리기)."""
    if action not in ACTIONS:
        raise ValueError(f"action 은 {', '.join(ACTIONS)} 중 하나여야 해요")
    r = db.scalar(
        select(DocumentReminder).where(
            DocumentReminder.id == reminder_id,
            DocumentReminder.group_id == group_id,
            DocumentReminder.user_id == user_id,
        )
    )
    if r is None:
        raise not_found("챙길 일")
    if r.status in ("done", "dismissed"):
        return {"ok": True, "status": r.status, "message": "이미 정리된 일이에요"}
    today = _local(now).date()
    if action == "schedule":
        if r.status != "proposed":
            return {"ok": True, "status": r.status, "message": "이미 일정에 있어요"}
        r.event_id = _create_event(db, group_id, user_id, r.title, r.due_date, r.due_time).id
        r.status = "scheduled"
    elif action == "done":
        if r.event_id:
            schedule_service.set_checked(db, group_id, user_id, r.event_id, True)
        r.status = "done"
    elif action == "redo_today":
        r.event_id = _create_event(db, group_id, user_id, r.title, today, None).id
        r.due_date, r.due_time = today, None
        r.urgent, r.lead_days, r.asked_hours, r.followup_asked_on = False, 0, None, None
        r.status = "scheduled"
    else:
        r.status = "dismissed"
    db.commit()
    return {"ok": True, "status": r.status, "title": r.title, "date": r.due_date.isoformat()}


def _create_event(db: Session, group_id: str, user_id: str, title: str, day: date, at: time | None):
    return schedule_service.create(
        db,
        group_id,
        user_id,
        EventCreate(
            title=title,
            start_date=day,
            start_time=at,
            kind=1 if at else 2,  # 시각이 있으면 약속, 없으면 할 일
            source="photo",
            memo="올려 주신 문서에서 가져왔어요",
        ),
    )
