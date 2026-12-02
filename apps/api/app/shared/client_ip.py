"""요청을 보낸 클라이언트의 IP. IP별 제한(가입 등)에 쓴다.

프록시 뒤에서는 소켓 주소가 프록시 주소라서 `FORWARDED_IP_HOPS`(서버 앞의 신뢰할 수 있는 프록시 수)를 설정해야 실제 주소를 읽는다.
X-Forwarded-For 는 클라이언트가 앞쪽에 아무 값이나 넣을 수 있으므로 오른쪽(프록시가 붙인 쪽)에서 센 값만 쓴다.
"""

from fastapi import Request

from app.shared.config import settings


def client_ip(request: Request) -> str:
    hops = settings.forwarded_ip_hops
    if hops > 0:
        parts = [p.strip() for p in request.headers.get("x-forwarded-for", "").split(",")]
        parts = [p for p in parts if p]
        if len(parts) >= hops:
            return parts[-hops]
    return request.client.host if request.client else "unknown"
