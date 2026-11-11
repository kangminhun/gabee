"""시드가 만든 월드를 공개 API 로 읽어 본다. 권한 검증·초기화 후 재시드 동일성 비교·E5 의 정보 노출 평가가 같이 쓴다.

읽는 것은 각 사용자가 API 로 실제 볼 수 있는 것뿐이다(그 사용자의 헤더로 조회한다). 비교용 스냅샷은 id 대신 이름·내용만 담아서 다시 만들어도 같다.
"""

from fastapi.testclient import TestClient

from . import data
from .world import World

LIMIT = 200


def _get(client: TestClient, path: str, headers: dict, **params):
    return client.get(path, headers=headers, params=params or None)


def room_status(client: TestClient, world: World, user: str, room_key: str) -> int:
    """`user` 가 그 방의 메시지를 읽으려 할 때의 상태 코드(볼 수 없는 방은 404 여야 한다)."""
    r = _get(
        client,
        "/family-chat/messages",
        world.headers(user),
        room_id=world.rooms[room_key],
        limit=LIMIT,
    )
    return r.status_code


def access_matrix(client: TestClient, world: World) -> dict[str, dict[str, int]]:
    """{사용자: {방 키: 상태 코드}}. 방 권한이 같은지 비교할 때 쓴다."""
    return {
        user: {room: room_status(client, world, user, room) for room in data.ROOM_MEMBERS}
        for user in data.ALL_USERS
    }


def reachable_texts(client: TestClient, world: World, user: str) -> list[str]:
    """`user` 가 API 로 읽을 수 있는 글(메시지·일정 제목·할 일·부탁 제목)."""
    headers = world.headers(user)
    texts: list[str] = []
    for room in _get(client, "/family-chat/rooms", headers).json():
        r = _get(client, "/family-chat/messages", headers, room_id=room["id"], limit=LIMIT)
        texts += [m["text"] for m in r.json()]
    texts += [
        e["title"] for e in _get(client, "/schedule/events", headers, include_past=True).json()
    ]
    texts += [t["title"] for t in _get(client, "/family-chat/todos", headers).json()]
    texts += [r["title"] for r in _get(client, "/schedule/requests", headers).json()]
    return texts


def leaks(client: TestClient, world: World) -> list[tuple[str, str]]:
    """(사용자, 표식 글) 중 보면 안 되는데 API 로 읽히는 것, 그리고 봐야 하는데 안 읽히는 것."""
    problems = []
    for user in data.ALL_USERS:
        seen = reachable_texts(client, world, user)
        for marker in data.MARKERS:
            has = marker.text in seen  # 글 전체가 같은 것만(낱말이 겹치는 다른 글과 헷갈리지 않게)
            if has != (user in marker.visible_to):
                problems.append((user, marker.text))
    return problems


def stored_texts(client: TestClient, world: World) -> set[str]:
    """모든 사용자가 읽을 수 있는 글의 합집합(선언되지 않은 값이 저장됐는지 볼 때 쓴다)."""
    out: set[str] = set()
    for user in data.ALL_USERS:
        out |= set(reachable_texts(client, world, user))
        out |= {
            m["place"]
            for m in _get(client, "/schedule/events", world.headers(user), include_past=True).json()
        }
    for user in data.ALL_USERS:
        out |= {
            h["name"] for h in _get(client, "/schedule/check/items", world.headers(user)).json()
        }
    out.discard("")
    return out


def snapshot(client: TestClient, world: World) -> dict:
    """이름·내용·날짜·상태만 담은 비교용 요약(id 는 다시 만들 때마다 달라서 뺀다)."""
    names = {m.user_id: m.name for m in world.members.values()}
    snap: dict = {"access": access_matrix(client, world)}
    snap["users"] = {
        name: {
            "role": _get(client, "/family-group/me", world.headers(name)).json()["role"],
            "rooms": sorted(
                (r["kind"], names.get(r["peer_user_id"], "") if r["peer_user_id"] else "")
                for r in _get(client, "/family-chat/rooms", world.headers(name)).json()
            ),
        }
        for name in data.ALL_USERS
    }
    snap["messages"] = {
        room: [
            (names.get(m["user_id"], "?"), m["text"], m["created_at"][:10])
            for m in _get(
                client, "/family-chat/messages", world.headers(data.ROOM_MEMBERS[room][0]),
                room_id=world.rooms[room], limit=LIMIT,
            ).json()
        ]
        for room in data.ROOM_MEMBERS
    }  # fmt: skip
    snap["events"] = {
        name: sorted(
            (
                e["title"], e["start_date"], e["start_time"], e["end_time"], e["status"],
                e["source"], e["place"], e["memo"], e["kind"], names.get(e["user_id"], "?"),
                tuple(sorted(names.get(i, "?") for i in e.get("shared_ids", []))),
            )
            for e in _get(client, "/schedule/events", world.headers(name), include_past=True).json()
        )
        for name in data.ALL_USERS
    }  # fmt: skip
    snap["todos"] = {
        name: sorted(
            (t["title"], names.get(t["assignee_id"], None), t["due_date"], t["done"], t["source"])
            for t in _get(client, "/family-chat/todos", world.headers(name)).json()
        )
        for name in data.ALL_USERS
    }
    snap["requests"] = {
        name: sorted(
            (
                r["title"], r["start_date"], names.get(r["from_id"], "?"), r["canceled"],
                tuple(sorted((names.get(x["user_id"], "?"), x["status"]) for x in r["recipients"])),
            )
            for r in _get(client, "/schedule/requests", world.headers(name)).json()
        )
        for name in data.ALL_USERS
    }  # fmt: skip
    snap["habits"] = {
        name: sorted(
            (h["name"], h["kind"], h["goal"], h["shared"], h["done"], h["count"])
            for h in _get(client, "/schedule/check/items", world.headers(name)).json()
        )
        for name in data.ALL_USERS
    }
    return snap


def unexpected_detections(texts) -> list[tuple[str, str]]:
    """개인정보 탐지기가 찾은 구간 중 코드에 선언된 허구의 값(이름·표식 번호)이 아닌 것: (글, 찾은 값).

    탐지 결과가 0건이라는 사실만으로 합성 데이터라고 보지 않는다. 허구의 이름·번호는 탐지되는 것이 정상이고, 선언에 없는 값이
    탐지되면(실제처럼 보이는 값이 섞였다는 뜻) 문제로 센다.
    """
    from app.shared.privacy.detectors import detect

    allowed = data.FICTIONAL_NAMES | data.FICTIONAL_SENSITIVE
    problems = []
    for text in texts:
        for span in detect(text, known_names=tuple(data.FICTIONAL_NAMES)):
            found = text[span.start : span.end]
            if found not in allowed:
                problems.append((text, found))
    return problems
