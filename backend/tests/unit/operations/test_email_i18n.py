from backend.modules.communications.email_i18n import email_copy
from backend.modules.notifications.email import _compose_digest, _format_row
from backend.modules.tenants.locales import SUPPORTED_LOCALES


def test_every_supported_locale_has_system_email_copy() -> None:
    for locale in SUPPORTED_LOCALES:
        copy = email_copy(locale)
        assert copy.digest_heading
        assert copy.setup_subject
        assert copy.setup_body
        assert copy.delivery_test_subject


def test_traditional_chinese_copy_is_traditional_and_interpolates() -> None:
    copy = email_copy("zh-TW")
    assert copy.digest_heading == "這是您的 Lodge 摘要："
    assert "設定您的 Lodge 密碼" == copy.setup_subject.format(app_name="Lodge")
    assert "設定" in copy.setup_body.format(
        name="王小明",
        app_name="Lodge",
        url="https://example.test/setup",
        expires="2026-08-25 12:00 UTC",
    )
    assert "设置" not in copy.setup_body
    assert copy.personal_test_subject == "Lodge 個人電子郵件測試"
    assert copy.personal_test_body == "您的 Lodge 個人電子郵件服務商已正確設定。"


def test_digest_helpers_accept_traditional_chinese() -> None:
    assert _format_row(None, "zh-TW") == "您關注的專案中發生了一個事件。"


def test_russian_copy_is_localized_and_interpolates() -> None:
    copy = email_copy("ru")
    assert copy.digest_heading == "Ваша сводка Lodge:"
    assert copy.setup_subject.format(app_name="Lodge") == "Установите пароль для Lodge"
    assert "{count}" in copy.digest_subject_many
    assert copy.personal_test_subject == "Проверка личной почты Lodge"
    assert copy.personal_test_body == "Ваш личный почтовый провайдер Lodge настроен правильно."


def test_digest_composition_keeps_english_default_contract() -> None:
    class UserStub:
        email = "reader@example.test"

    message = _compose_digest(UserStub(), [])  # type: ignore[arg-type]
    assert message.subject == "Lodge: 0 new updates"
    assert message.body.startswith("Here's your Lodge digest:")
