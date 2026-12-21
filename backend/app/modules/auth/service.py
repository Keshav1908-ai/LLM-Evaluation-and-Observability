from __future__ import annotations

from datetime import timedelta

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import record_audit
from app.core.config import get_settings
from app.core.database import utcnow
from app.core.errors import AuthenticationError, ConflictError, ValidationAppError
from app.core.security import (
    dummy_verify,
    generate_token,
    hash_password,
    hash_token,
    needs_rehash,
    verify_password,
)
from app.models import (
    OrganizationInvitation,
    OrganizationMember,
    PasswordResetToken,
    ProjectMember,
    User,
    UserSession,
)


class AuthService:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db
        self.settings = get_settings()

    async def register(self, email: str, password: str, full_name: str) -> User:
        email = email.lower().strip()
        if await self.db.scalar(select(User.id).where(User.email == email)):
            raise ConflictError("An account with this email already exists", code="email_taken")
        user = User(email=email, password_hash=hash_password(password), full_name=full_name.strip())
        self.db.add(user)
        await self.db.flush()
        await self._accept_invitations(user)
        record_audit(self.db, action="user.register", resource_type="user", resource_id=user.id, actor_id=user.id)
        await self.db.commit()
        return user

    async def _accept_invitations(self, user: User) -> None:
        invites = (
            await self.db.scalars(
                select(OrganizationInvitation).where(
                    OrganizationInvitation.email == user.email, OrganizationInvitation.accepted_at.is_(None)
                )
            )
        ).all()
        for inv in invites:
            self.db.add(OrganizationMember(organization_id=inv.organization_id, user_id=user.id, role=inv.role))
            if inv.project_id and inv.project_role:
                self.db.add(ProjectMember(project_id=inv.project_id, user_id=user.id, role=inv.project_role))
            inv.accepted_at = utcnow()

    async def authenticate(self, email: str, password: str) -> User:
        user = await self.db.scalar(select(User).where(User.email == email.lower().strip()))
        if user is None:
            dummy_verify()  # equalize timing to avoid account enumeration
            raise AuthenticationError("Invalid email or password", code="invalid_credentials")
        if not verify_password(password, user.password_hash):
            raise AuthenticationError("Invalid email or password", code="invalid_credentials")
        if not user.is_active:
            raise AuthenticationError("Account disabled", code="account_disabled")
        if needs_rehash(user.password_hash):
            user.password_hash = hash_password(password)
        user.last_login_at = utcnow()
        return user

    async def create_session(self, user: User, ip: str | None, user_agent: str | None) -> tuple[str, UserSession]:
        token = generate_token(32)
        session = UserSession(
            user_id=user.id,
            token_hash=hash_token(token),
            csrf_token=generate_token(24),
            expires_at=utcnow() + timedelta(hours=self.settings.session_ttl_hours),
            ip_address=ip,
            user_agent=(user_agent or "")[:400],
        )
        self.db.add(session)
        record_audit(self.db, action="user.login", resource_type="session", actor_id=user.id, ip_address=ip)
        await self.db.commit()
        return token, session

    async def revoke_session(self, session: UserSession) -> None:
        session.revoked_at = utcnow()
        await self.db.commit()

    async def request_password_reset(self, email: str) -> str | None:
        """Always succeeds from the caller's perspective; returns the token only for dev exposure."""
        user = await self.db.scalar(select(User).where(User.email == email.lower().strip()))
        if user is None or not user.is_active:
            return None
        await self.db.execute(
            update(PasswordResetToken)
            .where(PasswordResetToken.user_id == user.id, PasswordResetToken.used_at.is_(None))
            .values(used_at=utcnow())
        )
        token = generate_token(32)
        self.db.add(
            PasswordResetToken(
                user_id=user.id,
                token_hash=hash_token(token),
                expires_at=utcnow() + timedelta(minutes=self.settings.password_reset_ttl_minutes),
            )
        )
        record_audit(self.db, action="user.password_reset_requested", resource_type="user", resource_id=user.id, actor_id=user.id)
        await self.db.commit()
        return token

    async def reset_password(self, token: str, new_password: str) -> None:
        row = await self.db.scalar(select(PasswordResetToken).where(PasswordResetToken.token_hash == hash_token(token)))
        if row is None or row.used_at is not None or row.expires_at < utcnow():
            raise ValidationAppError("Reset link is invalid or has expired", code="invalid_reset_token")
        user = await self.db.get(User, row.user_id)
        if user is None:
            raise ValidationAppError("Reset link is invalid or has expired", code="invalid_reset_token")
        user.password_hash = hash_password(new_password)
        row.used_at = utcnow()
        # Invalidate every existing session after a password reset.
        await self.db.execute(
            update(UserSession).where(UserSession.user_id == user.id, UserSession.revoked_at.is_(None)).values(revoked_at=utcnow())
        )
        record_audit(self.db, action="user.password_reset", resource_type="user", resource_id=user.id, actor_id=user.id)
        await self.db.commit()

    async def change_password(self, user: User, current: str, new: str, keep_session: UserSession | None) -> None:
        if not verify_password(current, user.password_hash):
            # 422 with a field error, not 401: the caller is authenticated and must stay signed in.
            raise ValidationAppError(
                "Current password is incorrect", code="invalid_current_password",
                details=[{"loc": ["body", "current_password"], "msg": "Current password is incorrect", "type": "value_error"}],
            )
        user.password_hash = hash_password(new)
        q = update(UserSession).where(UserSession.user_id == user.id, UserSession.revoked_at.is_(None))
        if keep_session is not None:
            q = q.where(UserSession.id != keep_session.id)
        await self.db.execute(q.values(revoked_at=utcnow()))
        record_audit(self.db, action="user.password_changed", resource_type="user", resource_id=user.id, actor_id=user.id)
        await self.db.commit()
