from pathlib import Path

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "Přijímací řízení 2027"
    app_env: str = "development"
    secret_key: str
    database_url: str = "sqlite:///./storage/app.db"
    upload_dir: Path = Path("storage/uploads")
    max_upload_size_mb: int = Field(default=10, ge=1, le=50)
    max_files_per_user: int = Field(default=5, ge=1, le=20)
    allowed_hosts: str = "127.0.0.1,localhost,testserver"

    # Omezení proti brute force a zneužití
    login_max_attempts: int = Field(default=10, ge=3, le=100)
    login_window_minutes: int = Field(default=15, ge=1, le=120)
    login_lockout_minutes: int = Field(default=15, ge=1, le=240)
    uploads_per_hour: int = Field(default=20, ge=1, le=200)
    session_idle_minutes: int = Field(default=30, ge=5, le=480)
    trust_proxy_headers: bool = False
    password_min_length: int = Field(default=8, ge=8, le=64)
    password_require_digit: bool = True

    # Auditní stopa a čtení přes API
    audit_retention_days: int = Field(default=365, ge=30, le=3650)
    enable_api_tokens: bool = True

    @field_validator("secret_key")
    @classmethod
    def validate_secret_key(cls, value: str) -> str:
        if len(value.encode("utf-8")) < 32:
            raise ValueError("SECRET_KEY musí obsahovat alespoň 32 bajtů.")
        return value

    @model_validator(mode="after")
    def validate_production_configuration(self):
        if self.app_env == "production":
            local_hosts = {
                "127.0.0.1",
                "localhost",
                "testserver",
            }
            hosts = self.allowed_hosts_list

            if not hosts or "*" in hosts:
                raise ValueError("V produkci musí být nastaveny konkrétní ALLOWED_HOSTS.")

            if all(host in local_hosts for host in hosts):
                raise ValueError(
                    "V produkci musí ALLOWED_HOSTS obsahovat skutečnou doménu aplikace."
                )

            if not self.trust_proxy_headers:
                raise ValueError(
                    "V produkci musí být TRUST_PROXY_HEADERS=1, "
                    "aby se za ingress evidovala skutečná IP klienta."
                )

        return self

    @property
    def allowed_hosts_list(self) -> list[str]:
        return [host.strip() for host in self.allowed_hosts.split(",") if host.strip()]


settings = Settings()
