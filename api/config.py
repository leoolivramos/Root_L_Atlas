"""
api/config.py — Configuração centralizada via Pydantic Settings
"""
from __future__ import annotations

from pathlib import Path

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_ROOT_ENV = Path(__file__).resolve().parent.parent / ".env"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(str(_ROOT_ENV), ".env"),
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # Banco de dados (componentes individuais do .env + URL completa)
    postgres_host: str = "postgres"
    postgres_port: int = 5432
    postgres_db: str = "rootl_atlas"
    postgres_user: str = "atlas"
    postgres_password: str = "atlas_secret_change_in_prod"
    database_url: str = Field(default="")

    @model_validator(mode="after")
    def assemble_database_url(self) -> "Settings":
        if not self.database_url:
            self.database_url = (
                f"postgresql+asyncpg://{self.postgres_user}:{self.postgres_password}"
                f"@{self.postgres_host}:{self.postgres_port}/{self.postgres_db}"
            )
        return self

    # Pool de conexões
    db_pool_min_size: int = 5
    db_pool_max_size: int = 20
    db_pool_max_inactive_connection_lifetime: float = 300.0

    api_host: str = "0.0.0.0"
    api_port: int = 8000

    # CORS
    cors_origins: list[str] | str = Field(
        default=["http://localhost:5173", "http://localhost:3000"]
    )

    @field_validator("cors_origins")
    @classmethod
    def parse_cors(cls, v: str | list[str]) -> list[str]:
        if isinstance(v, str):
            try:
                import json
                parsed = json.loads(v)
                if isinstance(parsed, list):
                    return [str(item).strip() for item in parsed]
            except Exception:
                pass
            return [o.strip() for o in v.split(",") if o.strip()]
        return v

    # API
    api_title: str = "RootL Atlas API"
    api_version: str = "2.0.0-alpha.1"
    api_description: str = (
        "Plataforma modular de inteligência territorial, engenharia de dados e IA — "
        "arquitetura nacional com foco inicial em Mato Grosso"
    )
    log_level: str = "INFO"
    log_format: str = "text"  # text | json

    # Contratos compartilhados (ADR-006)
    contracts_dir: str = str(Path(__file__).resolve().parent.parent / "contracts")

    # Atlas Intelligence (OpenAI — somente backend)
    openai_api_key: str = ""
    openai_model: str = "gpt-4.1-mini"
    openai_max_tokens_per_request: int = 2000

    # Observabilidade & Segurança (EP-15 / EP-16)
    prometheus_enabled: bool = True
    rate_limit_enabled: bool = True
    rate_limit_per_minute: int = 240
    ai_rate_limit_per_minute: int = 30
    api_auth_enabled: bool = False
    api_admin_key: str = ""
    api_operator_key: str = ""
    api_analyst_key: str = ""

    # Limites de segurança
    max_features_geojson: int = 500   # Máximo de feições em resposta GeoJSON
    tile_cache_max_age: int = 3600    # Cache de tiles (segundos)

    # Escopo territorial (TERRITORY_STATE / TERRITORY_STATE_IBGE_CODE do .env)
    territory_state: str = "MT"
    territory_state_ibge_code: str = "51"

    # Zoom guards para MVT
    mvt_zoom_municipios_min: int = 5
    mvt_zoom_setores_min: int = 8
    mvt_zoom_pontos_min: int = 8     # Escolas, saúde (visíveis mais cedo)


settings = Settings()
