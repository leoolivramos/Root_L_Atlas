"""
pipeline/config.py — Carregamento centralizado de variáveis de ambiente (.env) para o Pipeline.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

try:
    from dotenv import load_dotenv
except ImportError:
    def load_dotenv(dotenv_path: Path | str | None = None, override: bool = False) -> bool:
        path = Path(dotenv_path) if dotenv_path else Path(".env")
        if not path.exists():
            return False
        for line in path.read_text(encoding="utf-8").splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith("#") or "=" not in stripped:
                continue
            k, v = stripped.split("=", 1)
            k, v = k.strip(), v.strip().strip("'").strip('"')
            if override or k not in os.environ:
                os.environ[k] = v
        return True

_PIPELINE_DIR = Path(__file__).resolve().parent
_ROOT_DIR = _PIPELINE_DIR.parent

# Carrega .env da raiz do repositório e do diretório atual (sem sobrescrever variáveis já definidas no ambiente)
for _env_candidate in (_ROOT_DIR / ".env", _PIPELINE_DIR / ".env", Path(".env")):
    if _env_candidate.exists():
        load_dotenv(_env_candidate, override=False)

# PostgreSQL / PostGIS
POSTGRES_HOST: str = os.getenv("POSTGRES_HOST", "postgres")
POSTGRES_PORT: int = int(os.getenv("POSTGRES_PORT", "5432"))
POSTGRES_DB: str = os.getenv("POSTGRES_DB", "rootl_atlas")
POSTGRES_USER: str = os.getenv("POSTGRES_USER", "atlas")
POSTGRES_PASSWORD: str = os.getenv("POSTGRES_PASSWORD", "atlas_secret_change_in_prod")

DATABASE_URL: str = os.getenv("DATABASE_URL") or (
    f"postgresql+asyncpg://{POSTGRES_USER}:{POSTGRES_PASSWORD}"
    f"@{POSTGRES_HOST}:{POSTGRES_PORT}/{POSTGRES_DB}"
)

# MinIO (S3-compatible Object Storage)
MINIO_ENDPOINT: str | None = os.getenv("MINIO_ENDPOINT")
MINIO_ROOT_USER: str | None = os.getenv("MINIO_ROOT_USER") or os.getenv("MINIO_ACCESS_KEY")
MINIO_ROOT_PASSWORD: str | None = os.getenv("MINIO_ROOT_PASSWORD") or os.getenv("MINIO_SECRET_KEY")
MINIO_ACCESS_KEY: str | None = os.getenv("MINIO_ACCESS_KEY") or MINIO_ROOT_USER
MINIO_SECRET_KEY: str | None = os.getenv("MINIO_SECRET_KEY") or MINIO_ROOT_PASSWORD
MINIO_BUCKET_BRONZE: str = os.getenv("MINIO_BUCKET_BRONZE", "atlas-bronze")
MINIO_BUCKET_SILVER: str = os.getenv("MINIO_BUCKET_SILVER", "atlas-silver")
MINIO_BUCKET_GOLD: str = os.getenv("MINIO_BUCKET_GOLD", "atlas-gold")
MINIO_SECURE: bool = os.getenv("MINIO_SECURE", "false").strip().lower() in ("true", "1", "yes")

# Lakehouse local
LAKEHOUSE_PATH: Path = Path(os.getenv("LAKEHOUSE_PATH", "/data"))

# Prefect
PREFECT_API_URL: str = os.getenv("PREFECT_API_URL", "http://prefect:4200/api")
os.environ.setdefault("PREFECT_API_URL", PREFECT_API_URL)

# Logging
LOG_LEVEL: str = os.getenv("LOG_LEVEL", "INFO").upper()

# Escopo territorial
TERRITORY_STATE: str = os.getenv("TERRITORY_STATE", "MT").strip().upper()
TERRITORY_STATE_IBGE_CODE: str = os.getenv("TERRITORY_STATE_IBGE_CODE", "51").strip()

# Governança e Segurança do Pipeline (ADR-006)
ALLOW_SYNTHETIC_SOURCES: bool = (
    os.getenv("ALLOW_SYNTHETIC_SOURCES", "false").strip().lower() in ("true", "1", "yes")
)
PIPELINE_VERIFY_SSL: bool = (
    os.getenv("PIPELINE_VERIFY_SSL", "true").strip().lower() in ("true", "1", "yes")
)

UF_NAMES: dict[str, str] = {
    "AC": "Acre", "AL": "Alagoas", "AP": "Amapá", "AM": "Amazonas",
    "BA": "Bahia", "CE": "Ceará", "DF": "Distrito Federal", "ES": "Espírito Santo",
    "GO": "Goiás", "MA": "Maranhão", "MT": "Mato Grosso", "MS": "Mato Grosso do Sul",
    "MG": "Minas Gerais", "PA": "Pará", "PB": "Paraíba", "PR": "Paraná",
    "PE": "Pernambuco", "PI": "Piauí", "RJ": "Rio de Janeiro", "RN": "Rio Grande do Norte",
    "RS": "Rio Grande do Sul", "RO": "Rondônia", "RR": "Roraima", "SC": "Santa Catarina",
    "SP": "São Paulo", "SE": "Sergipe", "TO": "Tocantins",
}
TERRITORY_STATE_NAME: str = UF_NAMES.get(TERRITORY_STATE, TERRITORY_STATE)


def configure_pipeline_logging() -> None:
    """Configura o nível de log do loguru a partir de LOG_LEVEL do .env."""
    try:
        from loguru import logger
        logger.remove()
        logger.add(sys.stderr, level=LOG_LEVEL)
    except ImportError:
        pass
