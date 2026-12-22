from __future__ import annotations

from fastapi import APIRouter, Request, Response
from sqlalchemy import select

from app.core.config import get_settings
from app.core.deps import CurrentPrincipal, CurrentUser, DbSession, client_ip
from app.core.mailer import password_reset_mail, send_in_background
from app.models import Organization, OrganizationMember
from app.modules.auth.schemas import (
    ChangePasswordRequest,
    ForgotPasswordOut,
    ForgotPasswordRequest,
    LoginRequest,
    MembershipOut,
    MeOut,
    RegisterRequest,
    ResetPasswordRequest,
    UpdateMeRequest,
    UserOut,
)
from app.modules.auth.service import AuthService

router = APIRouter(prefix="/auth", tags=["auth"])


def _set_session_cookies(response: Response, token: str, csrf: str) -> None:
    s = get_settings()
    max_age = s.session_ttl_hours * 3600
    response.set_cookie(
        s.session_cookie_name, token, max_age=max_age, httponly=True, secure=s.cookie_secure, samesite="lax", path="/"
    )
    # Readable by JS so the SPA can echo it in X-CSRF-Token (double-submit pattern).
    response.set_cookie(
        s.csrf_cookie_name, csrf, max_age=max_age, httponly=False, secure=s.cookie_secure, samesite="lax", path="/"
    )


def _clear_session_cookies(response: Response) -> None:
    s = get_settings()
    response.delete_cookie(s.session_cookie_name, path="/")
    response.delete_cookie(s.csrf_cookie_name, path="/")


async def _me(db: DbSession, user, csrf: str | None) -> MeOut:  # type: ignore[no-untyped-def]
    rows = (
        await db.execute(
            select(OrganizationMember, Organization)
            .join(Organization, Organization.id == OrganizationMember.organization_id)
            .where(OrganizationMember.user_id == user.id)
            .order_by(Organization.created_at)
        )
    ).all()
    return MeOut(
        user=UserOut.model_validate(user),
        memberships=[
            MembershipOut(organization_id=o.id, organization_name=o.name, organization_slug=o.slug, role=m.role) for m, o in rows
        ],
        csrf_token=csrf,
    )


@router.post("/register", response_model=MeOut, status_code=201)
async def register(body: RegisterRequest, request: Request, response: Response, db: DbSession) -> MeOut:
    svc = AuthService(db)
    user = await svc.register(body.email, body.password, body.full_name)
    token, session = await svc.create_session(user, client_ip(request), request.headers.get("user-agent"))
    _set_session_cookies(response, token, session.csrf_token)
    return await _me(db, user, session.csrf_token)


@router.post("/login", response_model=MeOut)
async def login(body: LoginRequest, request: Request, response: Response, db: DbSession) -> MeOut:
    svc = AuthService(db)
    user = await svc.authenticate(body.email, body.password)
    token, session = await svc.create_session(user, client_ip(request), request.headers.get("user-agent"))
    _set_session_cookies(response, token, session.csrf_token)
    return await _me(db, user, session.csrf_token)


@router.post("/logout", status_code=204)
async def logout(principal: CurrentPrincipal, response: Response, db: DbSession) -> Response:
    if principal.session is not None:
        await AuthService(db).revoke_session(principal.session)
    _clear_session_cookies(response)
    response.status_code = 204
    return response


@router.get("/me", response_model=MeOut)
async def me(principal: CurrentPrincipal, user: CurrentUser, db: DbSession) -> MeOut:
    return await _me(db, user, principal.session.csrf_token if principal.session else None)


@router.patch("/me", response_model=MeOut)
async def update_me(body: UpdateMeRequest, principal: CurrentPrincipal, user: CurrentUser, db: DbSession) -> MeOut:
    if body.full_name is not None:
        user.full_name = body.full_name.strip()
    if body.preferences is not None:
        prefs = dict(user.preferences or {})
        prefs.update({k: (str(v) if k == "default_project_id" and v else v) for k, v in body.preferences.model_dump(exclude_none=True).items()})
        user.preferences = prefs
    await db.commit()
    return await _me(db, user, principal.session.csrf_token if principal.session else None)


@router.post("/change-password", status_code=204)
async def change_password(body: ChangePasswordRequest, principal: CurrentPrincipal, user: CurrentUser, db: DbSession) -> Response:
    await AuthService(db).change_password(user, body.current_password, body.new_password, principal.session)
    return Response(status_code=204)


@router.post("/forgot-password", response_model=ForgotPasswordOut)
async def forgot_password(body: ForgotPasswordRequest, db: DbSession) -> ForgotPasswordOut:
    token = await AuthService(db).request_password_reset(body.email)
    if token is not None:
        # Sent in the background so the response time does not reveal whether the account exists.
        send_in_background(password_reset_mail(body.email.lower().strip(), token))
    expose = get_settings().expose_reset_tokens and not get_settings().is_production
    return ForgotPasswordOut(
        message="If an account exists for that email, a reset link has been issued.",
        dev_reset_token=token if expose else None,
    )


@router.post("/reset-password", status_code=204)
async def reset_password(body: ResetPasswordRequest, db: DbSession) -> Response:
    await AuthService(db).reset_password(body.token, body.password)
    return Response(status_code=204)
