from fastapi import Depends, HTTPException, Request
from sqlmodel import Session

from .db import get_session
from .models import User
from .security import read_token

COOKIE = "symbiosis_session"


def current_user(request: Request, session: Session = Depends(get_session)) -> User:
    token = request.cookies.get(COOKIE)
    if not token:
        auth = request.headers.get("authorization", "")
        if auth.lower().startswith("bearer "):
            token = auth[7:]
    uid = read_token(token) if token else None
    user = session.get(User, uid) if uid else None
    if not user or not user.active:
        raise HTTPException(401, "Not signed in")
    return user


def require(*roles: str):
    def dep(user: User = Depends(current_user)) -> User:
        if user.role not in roles:
            raise HTTPException(403, "You do not have permission to do that")
        return user

    return dep
