"""Email for a login email change: the link to the new address, the notices.

Three messages, each sent through the same sender as every other auth email
(``resolve_onboarding_sender``: the organization's Resend integration, else the
platform sender), never a hardcoded address:

* the single-use confirmation link, to the new address;
* a notice to the new address when it already belongs to another account,
  sent instead of the link, so the requester learns nothing about it;
* a notice to the old address after the change, with no link, so nothing in
  the old mailbox can quietly reverse it.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import datetime
from urllib.parse import quote

from sqlmodel import Session

from backend.core.enterprise_hooks import link_origin
from backend.models.access.email_change_requests import EmailChangeRequest
from backend.models.access.users import User
from backend.modules.communications.email_sender import ResendSender, send_resend_email
from backend.modules.communications.onboarding_email import resolve_onboarding_sender
from backend.modules.tenants.locales import (
    FALLBACK_LOCALE,
    SUPPORTED_LOCALES,
    get_effective_user_locale,
)

logger = logging.getLogger(__name__)


class EmailChangeDeliveryUnavailable(RuntimeError):
    """No sender or public link origin is configured, so no link can go out."""


@dataclass(frozen=True)
class _EmailChangeCopy:
    link_subject: str
    link_body_self: str
    link_body_admin: str
    taken_subject: str
    taken_body: str
    notice_subject: str
    notice_body: str


_COPY: dict[str, _EmailChangeCopy] = {
    "en": _EmailChangeCopy(
        link_subject="Confirm your new Lodge login email",
        link_body_self=(
            "Use this link once to make this address the login email for your "
            "Lodge account.\n\n{url}\n\nThe link expires at {expires}. If you did "
            "not ask for this, ignore this email and nothing changes."
        ),
        link_body_admin=(
            "An administrator of your organization asked to make this address the "
            "login email for your Lodge account. Use this link once to confirm.\n\n"
            "{url}\n\nThe link expires at {expires}. If you did not expect this, "
            "ignore this email and nothing changes."
        ),
        taken_subject="This address already has a Lodge account",
        taken_body=(
            "Someone asked to make this address the login email for another Lodge "
            "account. This address already has its own Lodge account, so nothing "
            "changed. You do not need to do anything."
        ),
        notice_subject="Your Lodge login email was changed",
        notice_body=(
            "The login email for your Lodge account changed from {old_email} to "
            "{new_email} at {when}. Sign in with {new_email} from now on.\n\n"
            "If you did not make this change, contact your organization's "
            "administrator or Lodge support right away."
        ),
    ),
    "es": _EmailChangeCopy(
        link_subject="Confirma tu nuevo correo de inicio de sesión de Lodge",
        link_body_self=(
            "Usa este enlace una vez para que esta dirección sea el correo de inicio "
            "de sesión de tu cuenta de Lodge.\n\n{url}\n\nEl enlace vence el "
            "{expires}. Si no lo solicitaste, ignora este correo y no cambiará nada."
        ),
        link_body_admin=(
            "Un administrador de tu organización pidió que esta dirección sea el "
            "correo de inicio de sesión de tu cuenta de Lodge. Usa este enlace una "
            "vez para confirmarlo.\n\n{url}\n\nEl enlace vence el {expires}. Si no "
            "lo esperabas, ignora este correo y no cambiará nada."
        ),
        taken_subject="Esta dirección ya tiene una cuenta de Lodge",
        taken_body=(
            "Alguien pidió usar esta dirección como correo de inicio de sesión de "
            "otra cuenta de Lodge. Esta dirección ya tiene su propia cuenta de "
            "Lodge, así que no cambió nada. No tienes que hacer nada."
        ),
        notice_subject="Se cambió tu correo de inicio de sesión de Lodge",
        notice_body=(
            "El correo de inicio de sesión de tu cuenta de Lodge cambió de "
            "{old_email} a {new_email} el {when}. A partir de ahora, inicia sesión "
            "con {new_email}.\n\nSi no hiciste este cambio, contacta de inmediato "
            "al administrador de tu organización o al soporte de Lodge."
        ),
    ),
    "pt-BR": _EmailChangeCopy(
        link_subject="Confirme seu novo e-mail de login do Lodge",
        link_body_self=(
            "Use este link uma vez para tornar este endereço o e-mail de login da "
            "sua conta do Lodge.\n\n{url}\n\nO link expira em {expires}. Se você não "
            "pediu isso, ignore este e-mail e nada vai mudar."
        ),
        link_body_admin=(
            "Um administrador da sua organização pediu para tornar este endereço o "
            "e-mail de login da sua conta do Lodge. Use este link uma vez para "
            "confirmar.\n\n{url}\n\nO link expira em {expires}. Se você não esperava "
            "isso, ignore este e-mail e nada vai mudar."
        ),
        taken_subject="Este endereço já tem uma conta do Lodge",
        taken_body=(
            "Alguém pediu para usar este endereço como e-mail de login de outra "
            "conta do Lodge. Este endereço já tem a própria conta do Lodge, então "
            "nada mudou. Você não precisa fazer nada."
        ),
        notice_subject="Seu e-mail de login do Lodge foi alterado",
        notice_body=(
            "O e-mail de login da sua conta do Lodge mudou de {old_email} para "
            "{new_email} em {when}. A partir de agora, entre com {new_email}.\n\n"
            "Se você não fez essa alteração, fale imediatamente com o administrador "
            "da sua organização ou com o suporte do Lodge."
        ),
    ),
    "fr": _EmailChangeCopy(
        link_subject="Confirmez votre nouvelle adresse de connexion Lodge",
        link_body_self=(
            "Utilisez ce lien une fois pour faire de cette adresse l'adresse de "
            "connexion de votre compte Lodge.\n\n{url}\n\nLe lien expire le "
            "{expires}. Si vous n'avez rien demandé, ignorez cet e-mail et rien ne "
            "changera."
        ),
        link_body_admin=(
            "Un administrateur de votre organisation a demandé que cette adresse "
            "devienne l'adresse de connexion de votre compte Lodge. Utilisez ce lien "
            "une fois pour confirmer.\n\n{url}\n\nLe lien expire le {expires}. Si "
            "vous ne vous y attendiez pas, ignorez cet e-mail et rien ne changera."
        ),
        taken_subject="Cette adresse a déjà un compte Lodge",
        taken_body=(
            "Quelqu'un a demandé d'utiliser cette adresse comme adresse de connexion "
            "d'un autre compte Lodge. Cette adresse a déjà son propre compte Lodge, "
            "donc rien n'a changé. Vous n'avez rien à faire."
        ),
        notice_subject="Votre adresse de connexion Lodge a été modifiée",
        notice_body=(
            "L'adresse de connexion de votre compte Lodge est passée de {old_email} "
            "à {new_email} le {when}. Connectez-vous désormais avec {new_email}.\n\n"
            "Si vous n'êtes pas à l'origine de ce changement, contactez sans attendre "
            "l'administrateur de votre organisation ou le support Lodge."
        ),
    ),
    "ru": _EmailChangeCopy(
        link_subject="Подтвердите новый адрес для входа в Lodge",
        link_body_self=(
            "Перейдите по этой ссылке один раз, чтобы сделать этот адрес адресом для "
            "входа в ваш аккаунт Lodge.\n\n{url}\n\nСсылка действует до {expires}. "
            "Если вы этого не запрашивали, просто проигнорируйте письмо, и ничего не "
            "изменится."
        ),
        link_body_admin=(
            "Администратор вашей организации попросил сделать этот адрес адресом для "
            "входа в ваш аккаунт Lodge. Перейдите по ссылке один раз, чтобы "
            "подтвердить.\n\n{url}\n\nСсылка действует до {expires}. Если вы этого не "
            "ожидали, проигнорируйте письмо, и ничего не изменится."
        ),
        taken_subject="У этого адреса уже есть аккаунт Lodge",
        taken_body=(
            "Кто-то попросил использовать этот адрес для входа в другой аккаунт "
            "Lodge. У этого адреса уже есть свой аккаунт Lodge, поэтому ничего не "
            "изменилось. Делать ничего не нужно."
        ),
        notice_subject="Адрес для входа в Lodge изменен",
        notice_body=(
            "Адрес для входа в ваш аккаунт Lodge изменен с {old_email} на "
            "{new_email} ({when}). Теперь входите с адресом {new_email}.\n\n"
            "Если это сделали не вы, немедленно свяжитесь с администратором вашей "
            "организации или со службой поддержки Lodge."
        ),
    ),
    "zh-CN": _EmailChangeCopy(
        link_subject="确认您的新 Lodge 登录邮箱",
        link_body_self=(
            "请使用此链接一次，将此地址设为您 Lodge 账户的登录邮箱。\n\n{url}\n\n"
            "链接将于 {expires} 过期。如果这不是您的请求，请忽略此邮件，不会有任何更改。"
        ),
        link_body_admin=(
            "您所在组织的管理员请求将此地址设为您 Lodge 账户的登录邮箱。"
            "请使用此链接一次进行确认。\n\n"
            "{url}\n\n链接将于 {expires} 过期。"
            "如果您没有预料到此请求，请忽略此邮件，不会有任何更改。"
        ),
        taken_subject="此地址已有 Lodge 账户",
        taken_body=(
            "有人请求将此地址用作另一个 Lodge 账户的登录邮箱。此地址已有自己的 Lodge 账户，"
            "因此没有任何更改。您无需执行任何操作。"
        ),
        notice_subject="您的 Lodge 登录邮箱已更改",
        notice_body=(
            "您 Lodge 账户的登录邮箱已于 {when} 从 {old_email} 更改为 {new_email}。"
            "今后请使用 {new_email} 登录。\n\n"
            "如果这不是您本人所做的更改，请立即联系您所在组织的管理员或 Lodge 支持团队。"
        ),
    ),
    "zh-TW": _EmailChangeCopy(
        link_subject="確認您的新 Lodge 登入電子郵件",
        link_body_self=(
            "請使用此連結一次，將此地址設為您 Lodge 帳戶的登入電子郵件。\n\n{url}\n\n"
            "連結將於 {expires} 過期。如果這不是您的要求，請忽略此郵件，不會有任何變更。"
        ),
        link_body_admin=(
            "您所屬組織的管理員要求將此地址設為您 Lodge 帳戶的登入電子郵件。"
            "請使用此連結一次進行確認。\n\n"
            "{url}\n\n連結將於 {expires} 過期。如果您沒有預期此要求，請忽略此郵件，不會有任何變更。"
        ),
        taken_subject="此地址已有 Lodge 帳戶",
        taken_body=(
            "有人要求將此地址用作另一個 Lodge 帳戶的登入電子郵件。此地址已有自己的 Lodge 帳戶，"
            "因此沒有任何變更。您無需採取任何行動。"
        ),
        notice_subject="您的 Lodge 登入電子郵件已變更",
        notice_body=(
            "您 Lodge 帳戶的登入電子郵件已於 {when} 從 {old_email} 變更為 {new_email}。"
            "今後請使用 {new_email} 登入。\n\n"
            "如果這不是您本人所做的變更，請立即聯絡您所屬組織的管理員或 Lodge 支援團隊。"
        ),
    ),
}


def _copy(session: Session, user: User) -> _EmailChangeCopy:
    locale = get_effective_user_locale(session, user=user)
    return _COPY.get(locale if locale in SUPPORTED_LOCALES else FALLBACK_LOCALE, _COPY["en"])


def _timestamp(value: datetime) -> str:
    return value.strftime("%Y-%m-%d %H:%M UTC")


def _one_line(value: str) -> str:
    """Addresses are validated, but collapse control characters before they reach a body."""
    return re.sub(r"[\r\n\t]+", " ", value).strip()


def _send(sender: ResendSender, *, to: str, subject: str, text: str) -> None:
    send_resend_email(
        api_key=sender.api_key,
        from_address=sender.from_address,
        to=to,
        subject=subject,
        text=text,
        reply_to=sender.reply_to,
    )


def send_email_change_link(
    session: Session, *, user: User, request: EmailChangeRequest, token: str, address_taken: bool
) -> None:
    """Email the new address its confirmation link, or the taken-address notice.

    Both outcomes need the same sender and link origin, so the requester gets
    the same answer either way. Raises :class:`EmailChangeDeliveryUnavailable`
    when either is missing. Unlike an invite, there is no copy-the-link
    fallback: showing the link to the requester would let them confirm an
    address without owning it. Raises ``EmailDeliveryError`` when the
    provider refuses the message.
    """
    sender = resolve_onboarding_sender(session, user.tenant_id)
    origin = link_origin(user.tenant_id)
    if sender is None or not origin:
        raise EmailChangeDeliveryUnavailable("Email delivery is not configured.")
    copy = _copy(session, user)
    if address_taken:
        _send(sender, to=request.new_email, subject=copy.taken_subject, text=copy.taken_body)
        return
    url = f"{origin}/confirm-email#token={quote(token, safe='')}"
    body = copy.link_body_admin if request.by_administrator else copy.link_body_self
    _send(
        sender,
        to=request.new_email,
        subject=copy.link_subject,
        text=body.format(url=url, expires=_timestamp(request.expires_at)),
    )


def send_email_changed_notice(
    session: Session, *, user: User, old_email: str, new_email: str, changed_at: datetime
) -> None:
    """Tell the old address the change happened. No link: nothing here can undo it.

    The change is already made, so a missing sender is logged, not raised.
    Raises ``EmailDeliveryError`` when the provider refuses the message.
    """
    sender = resolve_onboarding_sender(session, user.tenant_id)
    if sender is None:
        logger.error("No sender for the login email change notice to the old address")
        return
    copy = _copy(session, user)
    _send(
        sender,
        to=old_email,
        subject=copy.notice_subject,
        text=copy.notice_body.format(
            old_email=_one_line(old_email),
            new_email=_one_line(new_email),
            when=_timestamp(changed_at),
        ),
    )


__all__ = [
    "EmailChangeDeliveryUnavailable",
    "send_email_change_link",
    "send_email_changed_notice",
]
