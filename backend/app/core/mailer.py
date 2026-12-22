"""Outbound email.

Backends (MAIL_BACKEND):
  * ``disabled`` - nothing is sent; deliveries report ``skipped``.
  * ``console``  - messages are written to the log (development default). Never use in production:
                   password-reset links would land in log storage.
  * ``smtp``     - stdlib ``smtplib`` (STARTTLS or implicit TLS), run in a worker thread so the event loop
                   never blocks on the network.
  * ``memory``   - kept in ``MemoryMailer.outbox`` (tests).

Sending must never fail the request that triggered it: callers use ``send_in_background`` (fire and forget,
errors logged) or await ``send`` and inspect the returned ``MailResult``.
"""

from __future__ import annotations

import abc
import asyncio
import html
import logging
import smtplib
import ssl
from dataclasses import dataclass, field
from email.message import EmailMessage
from email.utils import make_msgid
from typing import Any

from app.core.config import Settings, get_settings

logger = logging.getLogger("llminsight.mail")


@dataclass
class Mail:
    to: list[str]
    subject: str
    text: str
    html: str | None = None
    tags: dict[str, str] = field(default_factory=dict)


@dataclass
class MailResult:
    backend: str
    sent: int = 0
    skipped: str | None = None
    error: str | None = None

    def as_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"backend": self.backend, "sent": self.sent}
        if self.skipped:
            out["skipped"] = self.skipped
        if self.error:
            out["error"] = self.error
        return out


class Mailer(abc.ABC):
    backend = "base"

    @abc.abstractmethod
    async def send(self, mail: Mail) -> MailResult: ...


class DisabledMailer(Mailer):
    backend = "disabled"

    async def send(self, mail: Mail) -> MailResult:
        return MailResult(self.backend, skipped="MAIL_BACKEND=disabled")


class ConsoleMailer(Mailer):
    backend = "console"

    async def send(self, mail: Mail) -> MailResult:
        logger.info("email (console backend)", extra={"to": mail.to, "subject": mail.subject, "body": mail.text, **mail.tags})
        return MailResult(self.backend, sent=len(mail.to))


class MemoryMailer(Mailer):
    backend = "memory"

    def __init__(self) -> None:
        self.outbox: list[Mail] = []

    async def send(self, mail: Mail) -> MailResult:
        self.outbox.append(mail)
        return MailResult(self.backend, sent=len(mail.to))


class SmtpMailer(Mailer):
    backend = "smtp"

    def __init__(self, settings: Settings) -> None:
        self.s = settings

    def _build(self, mail: Mail) -> EmailMessage:
        msg = EmailMessage()
        msg["From"] = self.s.mail_from
        msg["To"] = ", ".join(mail.to)
        msg["Subject"] = mail.subject
        msg["Message-ID"] = make_msgid(domain=self.s.mail_from.rsplit("@", 1)[-1].strip("> ") or None)
        msg.set_content(mail.text)
        if mail.html:
            msg.add_alternative(mail.html, subtype="html")
        return msg

    def _send_sync(self, msg: EmailMessage) -> None:
        s = self.s
        assert s.smtp_host
        ctx = ssl.create_default_context()
        if s.smtp_ssl:
            server: smtplib.SMTP = smtplib.SMTP_SSL(s.smtp_host, s.smtp_port, timeout=s.smtp_timeout_seconds, context=ctx)
        else:
            server = smtplib.SMTP(s.smtp_host, s.smtp_port, timeout=s.smtp_timeout_seconds)
        with server:
            if s.smtp_starttls and not s.smtp_ssl:
                server.starttls(context=ctx)
            if s.smtp_username:
                server.login(s.smtp_username, s.smtp_password or "")
            server.send_message(msg)

    async def send(self, mail: Mail) -> MailResult:
        if not self.s.smtp_host:
            return MailResult(self.backend, skipped="SMTP_HOST is not set")
        try:
            await asyncio.to_thread(self._send_sync, self._build(mail))
        except (smtplib.SMTPException, OSError) as exc:
            logger.warning("smtp delivery failed", extra={"error": exc.__class__.__name__, **mail.tags})
            return MailResult(self.backend, error=exc.__class__.__name__)
        return MailResult(self.backend, sent=len(mail.to))


_mailer: Mailer | None = None
_pending: set[asyncio.Task[MailResult]] = set()


def build_mailer(settings: Settings | None = None) -> Mailer:
    s = settings or get_settings()
    if s.mail_backend == "smtp":
        return SmtpMailer(s)
    if s.mail_backend == "memory":
        return MemoryMailer()
    if s.mail_backend == "disabled":
        return DisabledMailer()
    return ConsoleMailer()


def get_mailer() -> Mailer:
    global _mailer
    if _mailer is None:
        _mailer = build_mailer()
    return _mailer


def set_mailer(mailer: Mailer | None) -> None:
    global _mailer
    _mailer = mailer


async def _safe_send(mail: Mail) -> MailResult:
    try:
        return await get_mailer().send(mail)
    except Exception as exc:  # noqa: BLE001  (a mail failure must never surface to the caller)
        logger.exception("email send failed", extra=mail.tags)
        return MailResult(get_mailer().backend, error=exc.__class__.__name__)


def send_in_background(mail: Mail) -> None:
    """Fire and forget. Also keeps response timing independent of whether a message was sent."""
    t = asyncio.create_task(_safe_send(mail))
    _pending.add(t)
    t.add_done_callback(_pending.discard)


async def drain_mail(timeout: float = 10) -> None:
    """Wait for background sends (tests, shutdown)."""
    if _pending:
        await asyncio.wait(set(_pending), timeout=timeout)


# ---------------------------------------------------------------- templates


def _layout(title: str, paragraphs: list[str], action: tuple[str, str] | None = None) -> str:
    body = "".join(f'<p style="margin:0 0 14px;line-height:1.5">{p}</p>' for p in paragraphs)
    if action:
        label, url = action
        body += (
            f'<p style="margin:22px 0"><a href="{html.escape(url, quote=True)}" '
            'style="background:#7c3aed;color:#fff;padding:10px 18px;border-radius:6px;text-decoration:none;'
            f'font-weight:600">{html.escape(label)}</a></p>'
            f'<p style="margin:0;color:#6b7280;font-size:12px">Or paste this link into your browser:<br>{html.escape(url)}</p>'
        )
    return (
        '<!doctype html><html><body style="font-family:system-ui,-apple-system,Segoe UI,sans-serif;'
        'background:#f6f6f8;padding:24px;color:#111827"><div style="max-width:520px;margin:0 auto;background:#fff;'
        f'border-radius:10px;padding:28px;border:1px solid #e5e7eb"><h1 style="font-size:18px;margin:0 0 18px">{html.escape(title)}</h1>'
        f'{body}<p style="margin:26px 0 0;color:#9ca3af;font-size:12px">Sent by LLMInsight</p></div></body></html>'
    )


def app_url(path: str) -> str:
    return get_settings().public_app_url.rstrip("/") + path


def password_reset_mail(email: str, token: str) -> Mail:
    from urllib.parse import quote

    minutes = get_settings().password_reset_ttl_minutes
    url = app_url(f"/reset-password?token={quote(token)}")
    text = (
        "Someone asked to reset the password for your LLMInsight account.\n\n"
        f"Reset it here (the link works once and expires in {minutes} minutes):\n{url}\n\n"
        "If this wasn't you, ignore this email. Your password has not changed."
    )
    return Mail(
        to=[email], subject="Reset your LLMInsight password", text=text,
        html=_layout("Reset your password", [
            "Someone asked to reset the password for your LLMInsight account.",
            f"The link works once and expires in {minutes} minutes. Resetting signs out every existing session.",
            "If this wasn't you, ignore this email. Your password has not changed.",
        ], ("Reset password", url)),
        tags={"template": "password_reset"},
    )


def invitation_mail(email: str, org_name: str, inviter: str, role: str, existing_user: bool) -> Mail:
    from urllib.parse import quote

    url = app_url("/login") if existing_user else app_url(f"/register?email={quote(email)}")
    action = "Open LLMInsight" if existing_user else "Create your account"
    lead = (
        f"{inviter} added you to the {org_name} organization on LLMInsight as {role}."
        if existing_user
        else f"{inviter} invited you to join the {org_name} organization on LLMInsight as {role}."
    )
    follow = (
        "Sign in to see it in your organization list."
        if existing_user
        else f"Sign up with this email address ({email}) and the invitation is accepted automatically."
    )
    return Mail(
        to=[email], subject=f"You've been invited to {org_name} on LLMInsight", text=f"{lead}\n\n{follow}\n\n{url}",
        html=_layout(f"Join {org_name}", [html.escape(lead), html.escape(follow)], (action, url)),
        tags={"template": "invitation"},
    )


def alert_mail(recipients: list[str], project_name: str, rule_name: str, severity: str, message: str, link: str) -> Mail:
    url = app_url(link)
    subject = f"[{severity.upper()}] {rule_name} · {project_name}"
    return Mail(
        to=recipients, subject=subject, text=f"{message}\n\nProject: {project_name}\nRule: {rule_name}\n\n{url}",
        html=_layout(subject, [html.escape(message), f"Project: <b>{html.escape(project_name)}</b>"], ("View alert", url)),
        tags={"template": "alert"},
    )
