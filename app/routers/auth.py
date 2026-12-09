import time
from collections import defaultdict

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, EmailStr, Field
from sqlmodel import Session, select

from ..config import get_settings
from ..db import get_session
from ..deps import COOKIE, current_user
from ..models import User
from ..security import hash_password, make_token, verify_password

router = APIRouter(prefix="/api/auth", tags=["auth"])
_FAILS: dict[str, list[float]] = defaultdict(list)
MAX_FAILS, WINDOW = 6, 600


def user_out(u: User) -> dict:
    return {"id": u.id, "email": u.email, "name": u.name, "role": u.role, "programme": u.programme, "year": u.year}


class RegisterIn(BaseModel):
    email: EmailStr
    name: str = Field(min_length=2, max_length=100)
    password: str = Field(min_length=8, max_length=200)
    programme: str = Field(pattern="^(MBA|PGDM)$")
    year: int = Field(ge=1, le=2)


class LoginIn(BaseModel):
    email: str
    password: str


def _set_cookie(resp: Response, u: User):
    s = get_settings()
    resp.set_cookie(COOKIE, make_token(u.id, u.role), httponly=True, samesite="lax", secure=s.cookie_secure,
                    max_age=s.session_hours * 3600, path="/")


@router.post("/register")
def register(body: RegisterIn, resp: Response, session: Session = Depends(get_session)):
    email = body.email.lower()
    if session.exec(select(User).where(User.email == email)).first():
        raise HTTPException(409, "An account with this email already exists")
    u = User(email=email, name=body.name.strip(), role="student", password_hash=hash_password(body.password),
             programme=body.programme, year=body.year)
    session.add(u)
    session.commit()
    session.refresh(u)
    _set_cookie(resp, u)
    return user_out(u)


@router.post("/login")
def login(body: LoginIn, request: Request, resp: Response, session: Session = Depends(get_session)):
    email = body.email.strip().lower()
    key = f"{request.client.host if request.client else '?'}|{email}"
    now = time.time()
    _FAILS[key] = [t for t in _FAILS[key] if now - t < WINDOW]
    if len(_FAILS[key]) >= MAX_FAILS:
        raise HTTPException(429, "Too many failed attempts. Try again in a few minutes.")
    u = session.exec(select(User).where(User.email == email)).first()
    if not u or not u.active or not verify_password(body.password, u.password_hash):
        _FAILS[key].append(now)
        raise HTTPException(401, "Incorrect email or password")
    _FAILS.pop(key, None)
    _set_cookie(resp, u)
    return user_out(u)


@router.post("/logout")
def logout(resp: Response):
    resp.delete_cookie(COOKIE, path="/")
    return {"ok": True}


@router.get("/me")
def me(user: User = Depends(current_user)):
    return user_out(user)
