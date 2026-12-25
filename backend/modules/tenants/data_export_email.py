"""The email that tells an administrator their organization's export is ready.

Sent by a sweep rather than by the worker, so an email provider outage never
fails an export: the sweep retries until the provider accepts the message.
The link opens the export section of the Admin settings page, where the
download itself is issued only to a signed-in administrator.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import datetime, timezone

from sqlmodel import Session, col, select

from backend.models.access.users import User
from backend.models.tenants.data_exports import (
    NOTIFICATION_PENDING,
    NOTIFICATION_SENT,
    NOTIFICATION_UNAVAILABLE,
    TenantDataExport,
)
from backend.models.tenants.tenants import Tenant
from backend.modules.tenants.locales import FALLBACK_LOCALE, SUPPORTED_LOCALES

logger = logging.getLogger(__name__)

#: Where the email's link lands: the export section of the Admin settings page.
EXPORT_PAGE_PATH = "/admin/billing-usage#data-export"


@dataclass(frozen=True)
class ExportReadyCopy:
    subject: str
    body: str


_COPY: dict[str, ExportReadyCopy] = {
    "en": ExportReadyCopy(
        subject="Your {organization} data export is ready",
        body=(
            "Hi {name},\n\n"
            "The export of {organization}'s data you requested is ready. Download it "
            "from the Admin settings page:\n\n{url}\n\n"
            "The download is available until {expires}. Only administrators of "
            "{organization} can download it."
        ),
    ),
    "es": ExportReadyCopy(
        subject="La exportación de datos de {organization} está lista",
        body=(
            "Hola {name}:\n\n"
            "La exportación de los datos de {organization} que solicitaste está lista. "
            "Descárgala desde la página de configuración de administración:\n\n{url}\n\n"
            "La descarga está disponible hasta {expires}. Solo los administradores de "
            "{organization} pueden descargarla."
        ),
    ),
    "fr": ExportReadyCopy(
        subject="L'exportation des données de {organization} est prête",
        body=(
            "Bonjour {name},\n\n"
            "L'exportation des données de {organization} que vous avez demandée est "
            "prête. Téléchargez-la depuis la page des paramètres d'administration :\n\n"
            "{url}\n\n"
            "Le téléchargement est disponible jusqu'au {expires}. Seuls les "
            "administrateurs de {organization} peuvent la télécharger."
        ),
    ),
    "pt-BR": ExportReadyCopy(
        subject="A exportação de dados de {organization} está pronta",
        body=(
            "Olá, {name},\n\n"
            "A exportação dos dados de {organization} que você solicitou está pronta. "
            "Baixe-a na página de configurações de administração:\n\n{url}\n\n"
            "O download fica disponível até {expires}. Somente administradores de "
            "{organization} podem baixá-la."
        ),
    ),
    "ru": ExportReadyCopy(
        subject="Экспорт данных {organization} готов",
        body=(
            "Здравствуйте, {name}!\n\n"
            "Запрошенный вами экспорт данных {organization} готов. Скачайте его на "
            "странице настроек администратора:\n\n{url}\n\n"
            "Скачивание доступно до {expires}. Скачать его могут только администраторы "
            "{organization}."
        ),
    ),
    "zh-CN": ExportReadyCopy(
        subject="{organization} 的数据导出已就绪",
        body=(
            "{name}，您好：\n\n"
            "您请求的 {organization} 数据导出已就绪。请在管理设置页面下载：\n\n{url}\n\n"
            "下载链接有效期至 {expires}。只有 {organization} 的管理员可以下载。"
        ),
    ),
    "zh-TW": ExportReadyCopy(
        subject="{organization} 的資料匯出已就緒",
        body=(
            "{name}，您好：\n\n"
            "您要求的 {organization} 資料匯出已就緒。請在管理設定頁面下載：\n\n{url}\n\n"
            "下載期限至 {expires}。只有 {organization} 的管理員可以下載。"
        ),
    ),
}

assert set(_COPY) == set(SUPPORTED_LOCALES), "every supported locale needs export email copy"


def export_ready_copy(locale: str | None) -> ExportReadyCopy:
    return _COPY[locale if locale in _COPY else FALLBACK_LOCALE]


def _plain(value: str) -> str:
    """One line of user-controlled text, safe inside a subject or greeting."""

    return re.sub(r"[\r\n\t]+", " ", value).strip()


def _send_ready_email(session: Session, run: TenantDataExport) -> str:
    """Send one ready email; return the notification state it ends in.

    Raises :class:`EmailDeliveryError` when the provider refuses, so the sweep
    retries the run next time.
    """

    from backend.core.enterprise_hooks import link_origin
    from backend.modules.communications.email_sender import send_resend_email
    from backend.modules.communications.onboarding_email import resolve_onboarding_sender
    from backend.modules.tenants.locales import get_effective_user_locale

    user = session.get(User, run.requested_by) if run.requested_by else None
    tenant = session.get(Tenant, run.tenant_id)
    if user is None or not user.is_active or tenant is None or run.expires_at is None:
        return NOTIFICATION_UNAVAILABLE
    sender = resolve_onboarding_sender(session, run.tenant_id)
    origin = link_origin(run.tenant_id)
    if sender is None or not origin:
        logger.info("Organization export %s is ready but email is not configured", run.id)
        return NOTIFICATION_UNAVAILABLE
    copy = export_ready_copy(get_effective_user_locale(session, user=user))
    organization = _plain(tenant.display_name or tenant.name)
    send_resend_email(
        api_key=sender.api_key,
        from_address=sender.from_address,
        to=user.email,
        subject=copy.subject.format(organization=organization),
        text=copy.body.format(
            name=_plain(user.display_name or "") or user.email,
            organization=organization,
            url=f"{origin}{EXPORT_PAGE_PATH}",
            expires=run.expires_at.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        ),
        reply_to=sender.reply_to,
    )
    return NOTIFICATION_SENT


def deliver_export_ready_emails(session: Session, *, limit: int = 50) -> int:
    """Email the administrator of every newly finished export once. Commits."""

    from backend.modules.communications.email_sender import EmailDeliveryError

    now = datetime.now(timezone.utc)
    runs = session.exec(
        select(TenantDataExport)
        .where(
            col(TenantDataExport.status) == "completed",
            col(TenantDataExport.notification) == NOTIFICATION_PENDING,
            col(TenantDataExport.archive_key).is_not(None),
            col(TenantDataExport.expires_at) > now,
        )
        .order_by(col(TenantDataExport.updated_at))
        .limit(limit)
        .with_for_update(skip_locked=True)
    ).all()
    sent = 0
    for run in runs:
        try:
            outcome = _send_ready_email(session, run)
        except EmailDeliveryError:
            logger.exception("Export ready email for %s failed; retried next sweep", run.id)
            # Rotate it behind the others, so a failing run never starves them.
            run.updated_at = now
            session.add(run)
            continue
        run.notification = outcome
        session.add(run)
        sent += outcome == NOTIFICATION_SENT
    session.commit()
    return sent


def run_scheduled_export_ready_emails(session: Session) -> dict[str, int]:
    return {"sent": deliver_export_ready_emails(session)}


__all__ = [
    "deliver_export_ready_emails",
    "export_ready_copy",
    "run_scheduled_export_ready_emails",
]
