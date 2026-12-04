"""Role-based access control. Demo users send the X-User header (the UI dropdown)."""
import json
from dataclasses import dataclass
from pathlib import Path

from fastapi import Header, Request
from fastapi.responses import JSONResponse

PERMISSIONS: dict[str, list[str]] = json.loads(
    (Path(__file__).parent / "permissions.json").read_text(encoding="utf-8")
)

USERS: dict[str, str] = {
    "sre-demo": "sre",
    "platform-demo": "platform_engineer",
    "owner-demo": "service_owner",
    "manager-demo": "manager",
    "auto-agent": "agent",
}


@dataclass
class User:
    name: str
    role: str


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str, detail: str):
        self.status, self.code, self.message, self.detail = status, code, message, detail


async def api_error_handler(_: Request, exc: ApiError):
    return JSONResponse(
        status_code=exc.status,
        content={"error": exc.code, "message": exc.message, "detail": exc.detail},
    )


def current_user(x_user: str = Header(...)) -> User:
    role = USERS.get(x_user)
    if role is None:
        raise ApiError(401, "UNKNOWN_USER", f"Unknown user '{x_user}'",
                       f"Use one of: {', '.join(USERS)}")
    return User(x_user, role)


def can(role: str, action: str) -> bool:
    return role in PERMISSIONS.get(action, [])


def check(user: User, action: str) -> None:
    if not can(user.role, action):
        raise ApiError(
            403, "FORBIDDEN",
            f"Role '{user.role}' cannot {action}",
            f"Needs one of: {', '.join(PERMISSIONS.get(action, []))}",
        )
