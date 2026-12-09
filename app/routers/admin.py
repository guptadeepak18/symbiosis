from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import func
from sqlmodel import Session, select

from ..ai.base import AIError
from ..ai.service import ask, check_model_policy, get_provider, resolve_model
from ..config import get_settings
from ..db import get_session
from ..deps import require
from ..models import AIUsage, User
from ..security import hash_password
from .auth import user_out

router = APIRouter(prefix="/api/admin", tags=["admin"], dependencies=[Depends(require("admin"))])


class UserIn(BaseModel):
    email: EmailStr
    name: str = Field(min_length=2, max_length=100)
    password: str = Field(min_length=8, max_length=200)
    role: str = Field(pattern="^(student|faculty|admin)$")
    programme: str | None = Field(default=None, pattern="^(MBA|PGDM)$")
    year: int | None = Field(default=None, ge=1, le=2)


@router.get("/users")
def list_users(role: str | None = None, session: Session = Depends(get_session)):
    q = select(User).order_by(User.role, User.name)
    if role:
        q = q.where(User.role == role)
    return [{**user_out(u), "active": u.active} for u in session.exec(q).all()]


@router.post("/users")
def create_user(body: UserIn, session: Session = Depends(get_session)):
    email = body.email.lower()
    if session.exec(select(User).where(User.email == email)).first():
        raise HTTPException(409, "Email already registered")
    u = User(email=email, name=body.name.strip(), role=body.role, password_hash=hash_password(body.password),
             programme=body.programme, year=body.year)
    session.add(u)
    session.commit()
    session.refresh(u)
    return user_out(u)


class UserPatch(BaseModel):
    active: bool | None = None
    password: str | None = Field(default=None, min_length=8, max_length=200)


@router.patch("/users/{uid}")
def patch_user(uid: int, body: UserPatch, session: Session = Depends(get_session), admin: User = Depends(require("admin"))):
    u = session.get(User, uid)
    if not u:
        raise HTTPException(404, "User not found")
    if body.active is not None:
        if u.id == admin.id and not body.active:
            raise HTTPException(400, "You cannot deactivate yourself")
        u.active = body.active
    if body.password:
        u.password_hash = hash_password(body.password)
    session.add(u)
    session.commit()
    return {**user_out(u), "active": u.active}


@router.get("/ai-status")
def ai_status(session: Session = Depends(get_session)):
    s = get_settings()
    p = get_provider()
    usage = session.exec(select(AIUsage.provider, func.count(AIUsage.id), func.sum(AIUsage.input_tokens), func.sum(AIUsage.output_tokens),
                                func.sum(AIUsage.cost_usd)).group_by(AIUsage.provider)).all()
    return {
        "provider": p.status(), "fallback": s.ai_fallback_provider or None,
        "models": {k: resolve_model(p, k) for k in ("generate", "grade", "verify", "adjudicate", "fast")},
        "model_policy": {"minimum": "Claude Sonnet or higher for question generation and grading", "problems": check_model_policy(), "floor_enforced": not s.allow_low_tier_models},
        "usage": [{"provider": r[0], "calls": r[1], "input_tokens": r[2] or 0, "output_tokens": r[3] or 0, "notional_cost_usd": round(r[4] or 0, 4)} for r in usage],
    }


@router.post("/ai-test")
async def ai_test():
    try:
        r = await ask(task="test", system="You are a test endpoint.", prompt='Reply with exactly: {"ok": true}', purpose="fast", max_tokens=400)
    except AIError as e:
        return {"ok": False, "error": str(e)}
    return {"ok": True, "provider": r.provider, "model": r.model, "seconds": round(r.seconds, 1), "reply": r.text[:200]}
