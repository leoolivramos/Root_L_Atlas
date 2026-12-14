"""
pipeline/lakehouse/storage.py
=============================
Camada unificada de armazenamento do Atlas Lakehouse (EP-05 / ADR-006).

Responsabilidades:
- Gerenciar as 4 camadas físicas: bronze, silver, gold e quarantine
- Padronizar particionamento canônico:
    bronze/<source>/<dataset>/<version>/<filename>
    silver/<source>/<dataset>/state=<uf>/year=<year>/<filename>
    gold/<domain>/<entity>/state=<uf>/year=<year>/<filename>
    quarantine/<dataset>/<run_id>/<filename>
- Persistir arquivos no espelho local E nos buckets MinIO correspondentes
  (`atlas-bronze`, `atlas-silver`, `atlas-gold`)
- Calcular SHA-256, tamanho e produzir `DataAssetRecord` pronto para `atlas_meta.data_assets`
"""
from __future__ import annotations

import hashlib
import os
import re
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

try:
    import boto3
    from botocore.exceptions import ClientError
except ImportError:  # pragma: no cover
    boto3 = None  # type: ignore[assignment]
    ClientError = Exception  # type: ignore[assignment,misc]

try:
    from loguru import logger
except ImportError:  # pragma: no cover
    import logging

    logger = logging.getLogger(__name__)

import config as pipeline_config

LakehouseLayer = Literal["bronze", "silver", "gold", "quarantine"]

_SAFE_SEGMENT = re.compile(r"[^a-zA-Z0-9._=-]+")


def _sanitize_segment(value: str) -> str:
    cleaned = _SAFE_SEGMENT.sub("_", str(value).strip()).strip("/")
    if not cleaned or cleaned in (".", ".."):
        raise ValueError(f"Segmento de path inválido no Lakehouse: {value!r}")
    return cleaned


def compute_file_sha256(file_path: Path, chunk_size: int = 8 * 1024 * 1024) -> str:
    """Calcula SHA-256 em streaming para suportar arquivos grandes."""
    h = hashlib.sha256()
    with open(file_path, "rb") as f:
        while chunk := f.read(chunk_size):
            h.update(chunk)
    return h.hexdigest()


@dataclass
class DataAssetRecord:
    """Representação canônica de um ativo gravado no Lakehouse (espelha atlas_meta.data_assets)."""

    asset_id: str
    run_id: str
    dataset_id: str
    layer: LakehouseLayer
    object_uri: str
    local_path: str
    file_format: str
    sha256: str
    size_bytes: int
    row_count: int | None = None
    schema_version: str = "1.0"
    crs: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


_UNSET = object()


class LakehouseStorage:
    """Gerenciador unificado das camadas Bronze, Silver, Gold e Quarentena."""

    def __init__(
        self,
        base_path: str | Path | None = None,
        minio_endpoint: str | None = None,
        minio_access_key: str | None = None,
        minio_secret_key: str | None = None,
        minio_secure: bool | None = None,
        bucket_bronze: str | None = None,
        bucket_silver: str | None = None,
        bucket_gold: str | None = None,
        s3_client: Any = _UNSET,
    ) -> None:
        self.base_path = Path(
            base_path or os.getenv("LAKEHOUSE_PATH", str(pipeline_config.LAKEHOUSE_PATH))
        )
        self.buckets: dict[LakehouseLayer, str] = {
            "bronze": bucket_bronze or os.getenv("MINIO_BUCKET_BRONZE", pipeline_config.MINIO_BUCKET_BRONZE),
            "silver": bucket_silver or os.getenv("MINIO_BUCKET_SILVER", pipeline_config.MINIO_BUCKET_SILVER),
            "gold": bucket_gold or os.getenv("MINIO_BUCKET_GOLD", pipeline_config.MINIO_BUCKET_GOLD),
            # Quarentena gravada sob prefixo quarantine/ no bucket bronze (imutável/auditável)
            "quarantine": bucket_bronze or os.getenv("MINIO_BUCKET_BRONZE", pipeline_config.MINIO_BUCKET_BRONZE),
        }

        if s3_client is not _UNSET:
            self._s3_client = s3_client
        else:
            endpoint = minio_endpoint or os.getenv("MINIO_ENDPOINT") or pipeline_config.MINIO_ENDPOINT
            access_key = minio_access_key or os.getenv("MINIO_ACCESS_KEY") or pipeline_config.MINIO_ACCESS_KEY
            secret_key = minio_secret_key or os.getenv("MINIO_SECRET_KEY") or pipeline_config.MINIO_SECRET_KEY
            secure = (
                minio_secure
                if minio_secure is not None
                else pipeline_config.MINIO_SECURE
            )
            self._s3_client = None
            if boto3 is not None and endpoint and access_key and secret_key:
                protocol = "https" if secure else "http"
                self._s3_client = boto3.client(
                    "s3",
                    endpoint_url=f"{protocol}://{endpoint}",
                    aws_access_key_id=access_key,
                    aws_secret_access_key=secret_key,
                )

    @classmethod
    def from_env(cls) -> "LakehouseStorage":
        return cls()

    def build_object_key(
        self,
        layer: LakehouseLayer,
        *,
        source: str | None = None,
        dataset: str,
        filename: str,
        domain: str | None = None,
        entity: str | None = None,
        version: str | None = None,
        state: str | None = None,
        year: int | str | None = None,
        run_id: str | None = None,
    ) -> str:
        """
        Constrói a chave canônica particionada dentro da camada.

        Exemplos:
        - bronze/ibge/ibge_censo_2022/2022/BR_Setores.zip
        - silver/ibge/ibge_censo_2022/state=51/year=2022/setores.parquet
        - gold/education/escolas/state=51/year=2024/escolas.parquet
        - quarantine/inep_censo_escolar/<run_id>/rejected.parquet
        """
        safe_dataset = _sanitize_segment(dataset)
        safe_file = _sanitize_segment(filename)

        if layer == "bronze":
            safe_source = _sanitize_segment(source or safe_dataset.split("_")[0])
            safe_ver = _sanitize_segment(version or str(year or "latest"))
            return f"bronze/{safe_source}/{safe_dataset}/{safe_ver}/{safe_file}"

        if layer == "silver":
            safe_source = _sanitize_segment(source or safe_dataset.split("_")[0])
            parts = ["silver", safe_source, safe_dataset]
            if state is not None:
                parts.append(f"state={_sanitize_segment(str(state))}")
            if year is not None:
                parts.append(f"year={_sanitize_segment(str(year))}")
            parts.append(safe_file)
            return "/".join(parts)

        if layer == "gold":
            safe_domain = _sanitize_segment(domain or "territorial")
            safe_entity = _sanitize_segment(entity or safe_dataset)
            parts = ["gold", safe_domain, safe_entity]
            if state is not None:
                parts.append(f"state={_sanitize_segment(str(state))}")
            if year is not None:
                parts.append(f"year={_sanitize_segment(str(year))}")
            parts.append(safe_file)
            return "/".join(parts)

        if layer == "quarantine":
            safe_run = _sanitize_segment(run_id or "manual")
            return f"quarantine/{safe_dataset}/{safe_run}/{safe_file}"

        raise ValueError(f"Camada Lakehouse desconhecida: {layer!r}")

    def resolve_local_path(self, object_key: str) -> Path:
        """Resolve o caminho local correspondente a uma chave do Lakehouse."""
        return self.base_path / object_key

    def publish_file(
        self,
        local_path: Path,
        layer: LakehouseLayer,
        object_key: str,
        *,
        dataset_id: str,
        run_id: str,
        row_count: int | None = None,
        schema_version: str = "1.0",
        crs: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> DataAssetRecord:
        """
        Publica um arquivo local na camada/bucket apropriado do MinIO (se configurado)
        e retorna um `DataAssetRecord` com SHA-256 e metadados de linhagem.
        """
        path = Path(local_path)
        if not path.exists():
            raise FileNotFoundError(f"Arquivo inexistente para publicação no Lakehouse: {path}")

        sha256 = compute_file_sha256(path)
        size_bytes = path.stat().st_size
        bucket = self.buckets[layer]
        file_format = path.suffix.lstrip(".").lower() or "bin"

        if self._s3_client is not None:
            try:
                self._s3_client.upload_file(str(path), bucket, object_key)
                object_uri = f"s3://{bucket}/{object_key}"
                logger.info(
                    f"[Lakehouse:{layer}] Publicado {object_uri} "
                    f"({size_bytes:,} bytes | sha256={sha256[:12]}...)"
                )
            except ClientError as exc:
                logger.error(f"[Lakehouse:{layer}] Erro no upload s3://{bucket}/{object_key}: {exc}")
                raise
        else:
            object_uri = f"file://{path.resolve()}"
            logger.debug(
                f"[Lakehouse:{layer}] MinIO ausente — ativo registrado localmente: {object_uri}"
            )

        return DataAssetRecord(
            asset_id=str(uuid.uuid4()),
            run_id=run_id,
            dataset_id=dataset_id,
            layer=layer,
            object_uri=object_uri,
            local_path=str(path),
            file_format=file_format,
            sha256=sha256,
            size_bytes=size_bytes,
            row_count=row_count,
            schema_version=schema_version,
            crs=crs,
            metadata=metadata or {},
        )
