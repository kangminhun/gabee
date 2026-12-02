"""가입 남용 방어: IP별 가입 제한, 익명 가입 끄기, 프록시 뒤 클라이언트 IP 읽기."""

from app.shared.config import settings

ANON = "/family-group/users"
ACCOUNT = "/family-group/auth/signup"


def _anon(client, **kw):
    return client.post(ANON, json={"name": "지민", "role": "child"}, **kw)


def _account(client, n: int):
    body = {
        "login_id": f"limit_user{n}",
        "password": "Sunny-day-2026",
        "email": f"limit{n}@example.com",
        "name": "김지민",
    }
    return client.post(ACCOUNT, json=body)


def test_anonymous_signup_is_limited_per_ip(client, monkeypatch):
    monkeypatch.setattr(settings, "signup_max_per_ip_per_hour", 3)
    for _ in range(3):
        assert _anon(client).status_code == 201
    r = _anon(client)
    assert r.status_code == 429 and r.json()["code"] == "too_many_requests"
    assert int(r.headers["Retry-After"]) >= 1


def test_account_and_anonymous_signups_share_one_limit(client, monkeypatch):
    monkeypatch.setattr(settings, "signup_max_per_ip_per_hour", 2)
    assert _anon(client).status_code == 201
    assert _account(client, 1).status_code == 201
    assert _account(client, 2).status_code == 429
    assert _anon(client).status_code == 429


def test_failed_signups_also_count(client, monkeypatch):
    """실패한 가입 요청(409)도 센다 — 이메일 중복 여부를 가입 요청으로 대량 확인하지 못하게."""
    monkeypatch.setattr(settings, "signup_max_per_ip_per_hour", 2)
    assert _account(client, 1).status_code == 201
    assert _account(client, 1).status_code == 409
    assert _account(client, 3).status_code == 429


def test_limit_zero_turns_it_off(client, monkeypatch):
    monkeypatch.setattr(settings, "signup_max_per_ip_per_hour", 0)
    for _ in range(15):
        assert _anon(client).status_code == 201


def test_anonymous_signup_can_be_disabled(client, monkeypatch):
    monkeypatch.setattr(settings, "allow_anonymous_signup", False)
    r = _anon(client)
    assert r.status_code == 403 and r.json()["code"] == "anonymous_signup_disabled"
    assert _account(client, 1).status_code == 201  # 아이디 가입은 그대로


def test_limit_uses_forwarded_ip_only_when_hops_configured(client, monkeypatch):
    monkeypatch.setattr(settings, "signup_max_per_ip_per_hour", 1)
    # 기본(hops=0): X-Forwarded-For 를 믿지 않는다 — 헤더를 바꿔도 같은 주소로 센다
    assert _anon(client, headers={"X-Forwarded-For": "203.0.113.1"}).status_code == 201
    assert _anon(client, headers={"X-Forwarded-For": "203.0.113.2"}).status_code == 429
    # hops=1: 프록시가 붙인 맨 오른쪽 값이 클라이언트 주소. 클라이언트가 앞에 넣은 값은 무시한다
    monkeypatch.setattr(settings, "forwarded_ip_hops", 1)
    assert _anon(client, headers={"X-Forwarded-For": "1.1.1.1, 203.0.113.9"}).status_code == 201
    assert _anon(client, headers={"X-Forwarded-For": "2.2.2.2, 203.0.113.9"}).status_code == 429
    assert _anon(client, headers={"X-Forwarded-For": "2.2.2.2, 203.0.113.10"}).status_code == 201
