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

        return self

    @property
    def allowed_hosts_list(self) -> list[str]:
        return [host.strip() for host in self.allowed_hosts.split(",") if host.strip()]


settings = Settings()
