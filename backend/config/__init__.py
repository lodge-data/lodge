from pydantic_settings import BaseSettings, PydanticBaseSettingsSource, SettingsConfigDict

from backend.config.analytics import AnalyticsSettings
from backend.config.auth import CoreSettings
from backend.config.catalog import CatalogSettings
from backend.config.connectors import ConnectorSettings
from backend.config.directory_listings import DirectoryListingSettings
from backend.config.enterprise import EnterpriseSettings
from backend.config.external_tasks import ExternalTaskSettings
from backend.config.platform import PlatformSettings
from backend.config.public_apps import PublicAppSettings
from backend.config.read_cache import ReadCacheSettings
from backend.config.routing import RoutingSettings
from backend.config.scheduler import SchedulerSettings
from backend.config.workers import WorkerSettings
from backend.core.settings.config_secrets import (
    SecretReferenceDotEnvSettingsSource,
    SecretReferenceSettingsSource,
)


class Settings(
    WorkerSettings,
    ConnectorSettings,
    EnterpriseSettings,
    SchedulerSettings,
    CatalogSettings,
    RoutingSettings,
    ExternalTaskSettings,
    PlatformSettings,
    PublicAppSettings,
    ReadCacheSettings,
    AnalyticsSettings,
    DirectoryListingSettings,
    CoreSettings,
    BaseSettings,
):
    model_config = SettingsConfigDict(
        env_prefix="LODGE_",
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        hide_input_in_errors=True,
        extra="ignore",
    )

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        return (
            init_settings,
            SecretReferenceSettingsSource(
                settings_cls,
                env_settings=env_settings,
                dotenv_settings=dotenv_settings,
            ),
            env_settings,
            SecretReferenceDotEnvSettingsSource(
                settings_cls,
                dotenv_settings=dotenv_settings,
            ),
            file_secret_settings,
        )


settings = Settings()
