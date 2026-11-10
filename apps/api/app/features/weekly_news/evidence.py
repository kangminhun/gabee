"""주간 가족 뉴스의 근거 목록 만들기와 문장 검증기(외부 의존 없는 순수 함수).

흐름: 재료 기록(`SourceRecord`) → `build_sources` 가 불투명한 짧은 id(e1·t1·d1)를 붙여 `Source` 목록을 만든다 →
(나중에 LLM 이) `{"title", "items": [{"text", "source_ids"}]}` 형태의 JSON 후보를 주면 → `validate` 가
엄격하게 걸러 `Validated` 또는 `Failed` 를 돌려준다. 이 모듈은 LLM·DB·네트워크를 부르지 않는다.

`Source` 에는 id·종류·원본 참조·제목(label)·날짜·시각만 담는다. 메모·장소·본문·담당자는 담지 않는다.
`Failed.reason` 은 짧은 고정 코드 문자열이고 후보 문장 원문을 담지 않는다(로그에 남겨도 안전).

검증 규칙(문장 단위, 하나라도 어기면 그 문장을 버린다):
1. 인용한 `source_ids` 가 비었거나 문자열 목록이 아니면 버린다.
2. 근거 목록에 없는 id 가 하나라도 있으면 버린다.
3. 문장 속 숫자가 "인용한 근거의 날짜·시각·제목에 들어 있는 숫자"나 "허용 집계 숫자"에 없으면 버린다.
4. `member_names` 에 있는 이름이 문장에 나오는데 인용한 근거의 label 에 없으면 버린다.
5. 비었거나(공백만 포함) `MAX_TEXT` 자를 넘거나 앞서 남은 문장과 같으면 버린다. 남은 문장은 `MAX_ITEMS` 개까지만 쓴다.
제목은 근거를 직접 인용하지 않으므로 "실제로 남은 문장들이 인용한 근거"를 기준으로 3·4 를 적용하고, 실패하면
`FALLBACK_TITLE` 로 바꾼다. 남은 문장이 0개이면 `Failed` 다.

한계(단순하고 설명 가능한 규칙을 고른 대가):
- 숫자는 NFKC 정규화 뒤 `[0-9]+` 토큰의 값만 비교한다. 단위·문맥은 보지 않는다: "11월"의 11 과 "11명"의 11 은 구분하지
  못하고, 근거의 날짜·시각·제목 숫자와 우연히 같은 숫자는 통과한다. "세 명"·"이틀"처럼 한글로 쓴 수와 요일·"내일"
  같은 상대 표현, "1,000" 의 쉼표(1 과 000 으로 갈린다)는 검증하지 못한다.
- 시각은 "14:30" 의 시·분과 12시간제 시(2시)를 허용한다. 오전/오후가 맞는지는 보지 않는다.
- 허용 집계는 기본적으로 재료 전체의 종류별 건수와 전체 건수다. 문장이 정말 그 집계를 뜻하는지는 확인하지 못한다.
- 이름은 부분 문자열 포함으로 비교한다. 이름이 다른 단어 안에 들어 있으면(예: 구성원 "하나" ↔ "하나로마트") 멀쩡한 문장이
  버려질 수 있고(오탐), 별명·호칭·성 없이 부르는 이름, 구성원 목록에 없는 외부 사람 이름은 막지 못한다.
- 문장이 근거의 내용을 정말 말하는지(의미)는 검증하지 않는다. 존재하는 근거를 인용한 거짓 문장은 통과할 수 있다.
  의미 일치는 평가(Faithfulness)에서 따로 본다.
"""

import re
import unicodedata
from collections.abc import Collection, Iterable
from dataclasses import dataclass
from datetime import date

MAX_TEXT = 120
MAX_ITEMS = 6
FALLBACK_TITLE = "이번 주 우리 가족"

KINDS = ("event", "todo", "document")
_ID_PREFIX = {"event": "e", "todo": "t", "document": "d"}

# Failed.reason 으로 쓰는 고정 코드
REASON_BAD_SHAPE = "bad_shape"
REASON_NO_ITEMS = "no_items"
REASON_NO_VALID_ITEMS = "no_valid_items"

_DIGITS = re.compile(r"[0-9]+")


@dataclass(frozen=True)
class SourceRecord:
    """근거 목록의 재료 한 건. 제목·날짜·시각 말고는 받지 않는다."""

    kind: str  # "event" | "todo" | "document"
    ref: str  # 원본 기록 id(일정·문서). 화면 이동에 쓴다
    title: str
    day: date
    start_time: str | None = None  # "HH:MM"


@dataclass(frozen=True)
class Source:
    """LLM 에 보여 주고 문장이 인용하는 근거. id 는 불투명한 짧은 문자열이다."""

    id: str
    kind: str
    ref: str
    label: str
    date: date
    time: str | None


@dataclass(frozen=True)
class ValidatedItem:
    text: str
    source_ids: tuple[str, ...]


@dataclass(frozen=True)
class Validated:
    title: str
    items: tuple[ValidatedItem, ...]
    used_sources: tuple[Source, ...]  # 남은 문장이 실제로 인용한 근거만(근거 목록 순서)


@dataclass(frozen=True)
class Failed:
    reason: str  # 짧은 고정 코드. 후보 문장·사용자 문장 원문을 담지 않는다


def _norm(text: str) -> str:
    return " ".join(text.split())


def _numbers(text: str) -> set[str]:
    """문장 속 숫자 토큰(NFKC 정규화, 앞의 0 제거)."""
    return {tok.lstrip("0") or "0" for tok in _DIGITS.findall(unicodedata.normalize("NFKC", text))}


def _source_numbers(src: Source) -> set[str]:
    """근거 하나가 뒷받침하는 숫자: 날짜(연·월·일)·시각(시·분, 12시간제 시)·제목 속 숫자."""
    nums = {str(src.date.year), str(src.date.month), str(src.date.day)}
    nums |= _numbers(src.label)
    if src.time:
        nums |= _numbers(src.time)
        hour = _DIGITS.search(unicodedata.normalize("NFKC", src.time))
        if hour and int(hour.group()) <= 23:
            nums.add(str(int(hour.group()) % 12 or 12))
    return nums


def _count_numbers(sources: Iterable[Source]) -> set[str]:
    """재료 전체의 종류별 건수와 전체 건수(0 포함)."""
    sources = list(sources)
    nums = {str(sum(1 for s in sources if s.kind == kind)) for kind in KINDS}
    nums.add(str(len(sources)))
    return nums


def build_sources(records: Iterable[SourceRecord]) -> list[Source]:
    """재료 기록에 id 를 붙여 근거 목록을 만든다.

    정렬은 날짜 → 시간(시간 없는 기록이 먼저) → ref 순이라 입력 순서와 상관없이 같은 입력이면 같은 id·순서다.
    id 는 종류별로 순서대로 붙는다: 약속 e1.., 할 일 t1.., 문서 d1... 같은 (종류, ref) 는 하나만 남긴다.

    Raises:
        ValueError: 알 수 없는 종류.
    """
    items = list(records)
    for r in items:
        if r.kind not in _ID_PREFIX:
            raise ValueError(f"알 수 없는 근거 종류: {r.kind}")
    items.sort(key=lambda r: (r.day, r.start_time or "", r.ref, r.kind, r.title))
    seen: set[tuple[str, str]] = set()
    counters = dict.fromkeys(KINDS, 0)
    out: list[Source] = []
    for r in items:
        if (r.kind, r.ref) in seen:
            continue
        seen.add((r.kind, r.ref))
        counters[r.kind] += 1
        out.append(
            Source(
                id=f"{_ID_PREFIX[r.kind]}{counters[r.kind]}",
                kind=r.kind,
                ref=r.ref,
                label=_norm(r.title),
                date=r.day,
                time=r.start_time,
            )
        )
    return out


def _supported(text: str, cited: list[Source], names: list[str], counts: set[str]) -> bool:
    """규칙 3·4: 문장 속 숫자·이름이 인용 근거로 뒷받침되는가."""
    allowed = set(counts)
    for src in cited:
        allowed |= _source_numbers(src)
    if not _numbers(text) <= allowed:
        return False
    return all(name not in text or any(name in src.label for src in cited) for name in names)


def _check_item(
    raw: object,
    by_id: dict[str, Source],
    names: list[str],
    counts: set[str],
) -> ValidatedItem | None:
    if not isinstance(raw, dict):
        return None
    text, ids = raw.get("text"), raw.get("source_ids")
    if not isinstance(text, str) or not isinstance(ids, (list, tuple)) or not ids:
        return None
    if not all(isinstance(i, str) and i in by_id for i in ids):
        return None
    text = _norm(text)
    if not text or len(text) > MAX_TEXT:
        return None
    unique_ids = tuple(dict.fromkeys(ids))
    if not _supported(text, [by_id[i] for i in unique_ids], names, counts):
        return None
    return ValidatedItem(text=text, source_ids=unique_ids)


def _check_title(raw: object, used: list[Source], names: list[str], counts: set[str]) -> str:
    if not isinstance(raw, str):
        return FALLBACK_TITLE
    title = _norm(raw)
    if not title or len(title) > MAX_TEXT or not _supported(title, used, names, counts):
        return FALLBACK_TITLE
    return title


def validate(
    candidate: object,
    sources: list[Source],
    member_names: Collection[str],
    counts: Collection[int] | None = None,
) -> Validated | Failed:
    """LLM 후보 JSON 을 근거 목록에 맞춰 검증한다.

    Args:
        candidate: `{"title": str, "items": [{"text": str, "source_ids": [str]}]}`. 모양이 다르면 `Failed`.
        sources: `build_sources` 가 만든 근거 목록.
        member_names: 가족 구성원 이름(가명 처리 전 원래 이름이든 가명이든 문장에 나오는 형태와 같아야 한다).
        counts: 추가로 허용할 집계 숫자. 기본 허용은 재료 전체의 종류별 건수와 전체 건수다.

    Returns:
        남은 문장이 있으면 `Validated`, 없으면 `Failed(reason)`. 예외로 알리지 않는다.
    """
    if not isinstance(candidate, dict) or not isinstance(candidate.get("items"), list):
        return Failed(REASON_BAD_SHAPE)
    raw_items = candidate["items"]
    if not raw_items:
        return Failed(REASON_NO_ITEMS)

    by_id = {s.id: s for s in sources}
    names = [n for n in (_norm(n) for n in member_names) if n]
    allowed_counts = _count_numbers(sources) | {str(int(c)) for c in counts or ()}

    kept: list[ValidatedItem] = []
    seen_texts: set[str] = set()
    for raw in raw_items:
        item = _check_item(raw, by_id, names, allowed_counts)
        if item is None or item.text in seen_texts:
            continue
        seen_texts.add(item.text)
        kept.append(item)
        if len(kept) == MAX_ITEMS:
            break
    if not kept:
        return Failed(REASON_NO_VALID_ITEMS)

    cited_ids = {i for item in kept for i in item.source_ids}
    used = [s for s in sources if s.id in cited_ids]
    title = _check_title(candidate.get("title"), used, names, allowed_counts)
    return Validated(title=title, items=tuple(kept), used_sources=tuple(used))
