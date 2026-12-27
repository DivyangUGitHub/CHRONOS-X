from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import Field
from sqlalchemy.orm import Session

from chronos_x.api.dependencies import COOKIE, RequestBody, db, principal
from chronos_x.auth import oidc, sessions
from chronos_x.core.config import limit, limiter
from chronos_x.core.errors import ApiError
from chronos_x.core.settings import get_settings
from chronos_x.db.models import Membership, Tenant
from chronos_x.db.models import Session as DbSession
from chronos_x.db.repositories import workspace_cutoff
from chronos_x.db.session import transaction
from chronos_x.observability.audit import audit

router = APIRouter(tags=["sessions"])
FLOW_COOKIE, FLOW_PATH = "chronos_flow", "/api/v1/sessions/oidc"


class Login(RequestBody):
    email: str = Field(max_length=254)
    password: str = Field(min_length=1, max_length=256)


def _cookie(response: Response, token: str) -> None:
    # Secure=False only on the documented loopback-only demo profile.
    st = get_settings()
    response.set_cookie(COOKIE, token, httponly=True, samesite="strict", path="/",
                        secure=st.env != "local", max_age=st.session_absolute_hours * 3600)  # fmt: skip


def _limit_sign_in(request: Request) -> None:
    client = request.client.host if request.client else "unknown"
    limiter.check(f"sign_in:{client}", limit({}, "sign_ins_per_minute"))


@router.post("/sessions")
def login(
    body: Login, request: Request, response: Response, s: Session = Depends(db, scope="function")
) -> dict[str, Any]:
    if not get_settings().demo_auth:
        raise ApiError(404, "not_found", "local sign-in is disabled")
    _limit_sign_in(request)
    identity_id = sessions.authenticate(s, body.email, body.password)
    if identity_id is None:
        with transaction() as s2:
            audit(s2, "sign_in", "denied", reason="bad credentials")
        raise ApiError(401, "invalid_credentials", "email or password is incorrect")
    token, row = sessions.open_session(s, identity_id)
    audit(s, "sign_in", "success", tenant_id=row.tenant_id, actor_id=identity_id)
    _cookie(response, token)
    return {"csrf_token": row.csrf_token}


class Confirm(RequestBody):
    password: str = Field(min_length=1, max_length=256)


@router.post("/sessions/confirm", status_code=204)
def confirm(body: Confirm, request: Request, p: sessions.Principal = Depends(principal),
            s: Session = Depends(db, scope="function")) -> None:  # fmt: skip
    """Local identities repeat the password. Organization identities sign in again instead."""
    if not get_settings().demo_auth:
        raise ApiError(404, "not_found", "sign in again with your organization")
    _limit_sign_in(request)
    ok = sessions.authenticate(s, p.email, body.password) == p.identity_id
    with transaction(p.tenant_id) as s2:  # kept even when the request is refused
        audit(s2, "identity_confirm", "success" if ok else "denied", tenant_id=p.tenant_id, actor_id=p.identity_id)  # fmt: skip
    if not ok:
        raise ApiError(403, "invalid_credentials", "password is incorrect")
    row = s.get(DbSession, p.session_id)
    assert row
    row.confirmed_at = datetime.now(UTC)


@router.get("/sessions/options")
def options() -> dict[str, bool]:
    return {"local": get_settings().demo_auth, "organization": oidc.configured()}


@router.get("/sessions/oidc/start")
def oidc_start(request: Request) -> Response:
    _limit_sign_in(request)
    url, flow = oidc.begin()
    r = RedirectResponse(url, 303)
    # Lax, because the provider's redirect back is a cross-site navigation. It only carries the flow.
    r.set_cookie(FLOW_COOKIE, flow, httponly=True, samesite="lax", path=FLOW_PATH,
                 secure=get_settings().env != "local", max_age=oidc.FLOW_SECONDS)  # fmt: skip
    return r


@router.get("/sessions/oidc/callback")
def oidc_callback(request: Request, code: str = "", state: str = "",
                  s: Session = Depends(db, scope="function")) -> Response:  # fmt: skip
    _limit_sign_in(request)
    try:
        claims = oidc.finish(code, state, request.cookies.get(FLOW_COOKIE))
        identity_id = sessions.find_identity(s, claims["email"])
        if identity_id is None:
            raise oidc.SignInRefused("no workspace knows this address")
        token, row = sessions.open_session(s, identity_id)
        s.flush()
        member = s.get(Membership, (row.tenant_id, identity_id))
        assert member
        if member.role in oidc.PRIVILEGED and not oidc.second_factor(claims):
            raise oidc.SignInRefused(f"role {member.role} needs a second factor at the provider")
    except (oidc.SignInRefused, PermissionError) as e:
        with transaction() as s2:
            audit(s2, "sign_in", "denied", reason=str(e), method="oidc")
        raise ApiError(403, "sign_in_refused", str(e)) from None
    audit(s, "sign_in", "success", tenant_id=row.tenant_id, actor_id=identity_id, method="oidc")
    # A same-site page load follows, so the browser will send the SameSite=Strict session cookie.
    r = HTMLResponse('<!doctype html><title>Signed in</title><meta http-equiv="refresh" content="0;url=/">'
                     '<p>Signed in. <a href="/">Continue</a></p>')  # fmt: skip
    _cookie(r, token)
    r.delete_cookie(FLOW_COOKIE, path=FLOW_PATH)
    return r


@router.post("/sessions/logout", status_code=204)
def logout(
    response: Response,
    p: sessions.Principal = Depends(principal),
    s: Session = Depends(db, scope="function"),
) -> None:
    sessions.revoke(s, p.session_id)
    audit(s, "sign_out", "success", tenant_id=p.tenant_id, actor_id=p.identity_id)
    response.delete_cookie(COOKIE, path="/")


@router.get("/me")
def me(
    p: sessions.Principal = Depends(principal), s: Session = Depends(db, scope="function")
) -> dict[str, Any]:
    tenant = s.get(Tenant, p.tenant_id)
    assert tenant
    return {
        "email": p.email, "display_name": p.display_name, "role": p.role,
        "permissions": sorted(p.permissions), "csrf_token": p.csrf_token,
        "workspace": {"slug": p.tenant_slug, "name": p.tenant_name, "simulation": tenant.simulation,
                      "sim_date": tenant.sim_date,
                      "cutoff": workspace_cutoff(tenant) if tenant.sim_date else None},
    }  # fmt: skip
