"""
pipeline/connectors/datasus_connector.py
==========================================
Conector para o Cadastro Nacional de Estabelecimentos de Saúde (CNES).

Fonte: DATASUS / Ministério da Saúde
Formato: DBC (dBASE comprimido) / Parquet via pysus
Biblioteca obrigatória: pysus
Escopo: Estado de Mato Grosso (ST = STMT{AAMM}.dbc)
"""

from __future__ import annotations

import os
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd
from loguru import logger

import config as pipeline_config
from connectors.base_connector import BaseConnector, IngestionManifest

_MT_STATE_CODE = pipeline_config.TERRITORY_STATE


class DATASUSCNESConnector(BaseConnector):
    """
    Conector parametrizável por UF e competência para o CNES/DATASUS utilizando pysus.
    """

    SOURCE_ID = "datasus_cnes_estab"

    def __init__(
        self,
        competencia: date | None = None,
        state_code: str | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(source_id=self.SOURCE_ID, **kwargs)
        self.state_code = (state_code or _MT_STATE_CODE).strip().upper()
        if competencia is not None:
            self.competencia = competencia
        else:
            env_comp = os.getenv("DATASUS_CNES_COMPETENCIA", "").strip()
            if env_comp and "-" in env_comp:
                year_s, month_s = env_comp.split("-", 1)
                self.competencia = date(int(year_s), int(month_s), 1)
            else:
                self.competencia = date(2024, 1, 1)

    def get_download_url(self, **kwargs: Any) -> str:
        comp = kwargs.get("competencia", self.competencia)
        st = str(kwargs.get("state_code", self.state_code)).upper()
        aamm = comp.strftime("%y%m")
        return f"ftp://ftp.datasus.gov.br/dissemin/publicos/CNES/200508_/Dados/ST/ST{st}{aamm}.dbc"

    def get_local_filename(self, url: str, **kwargs: Any) -> str:
        comp = kwargs.get("competencia", self.competencia)
        st = str(kwargs.get("state_code", self.state_code)).lower()
        aamm = comp.strftime("%y%m")
        return f"cnes_{st}_{aamm}.parquet"

    def validate_raw_file(self, local_path: Path) -> bool:
        return local_path.exists() and local_path.stat().st_size > 10_000

    def ingest(self, **kwargs: Any) -> tuple[Path, IngestionManifest]:
        """
        Ingestão CNES via PySUS parametrizada por UF/competência, gravando no Bronze.
        """
        self.bronze_path.mkdir(parents=True, exist_ok=True)
        local_path = self.bronze_path / self.get_local_filename("")

        if not local_path.exists():
            logger.info(
                f"[{self.source_id}] Baixando CNES/{self.state_code} via PySUS "
                f"({self.competencia.year}/{self.competencia.month:02d})..."
            )
            import pysus
            if hasattr(pysus, "cnes"):
                df = pysus.cnes(self.state_code, self.competencia.year, self.competencia.month, group="ST", as_dataframe=True)
            elif hasattr(pysus, "ftp") and hasattr(pysus.ftp, "cnes"):
                df = pysus.ftp.cnes(self.state_code, self.competencia.year, self.competencia.month, group="ST", as_dataframe=True)
            else:
                from pysus.online_data.CNES import download
                df = download(state=self.state_code, year=self.competencia.year, month=self.competencia.month, group="ST")

            if df is None or df.empty:
                raise ValueError(
                    f"PySUS retornou vazio para CNES/{self.state_code} "
                    f"{self.competencia.year}/{self.competencia.month:02d}"
                )

            logger.info(f"[{self.source_id}] {len(df):,} estabelecimentos obtidos")
            df.to_parquet(local_path, index=False, engine="pyarrow", compression="snappy")
            logger.success(f"[{self.source_id}] Parquet gerado no Bronze: {local_path}")

        file_hash = self.compute_sha256(local_path)
        manifest = IngestionManifest(
            source_id=self.source_id,
            url=self.get_download_url(),
            local_path=local_path,
            file_hash=file_hash,
            extracted_at=datetime.now(timezone.utc),
            file_size_bytes=local_path.stat().st_size,
            record_count=len(df) if "df" in locals() else None,
        )
        self._upload_to_minio(local_path, f"{self.source_id}/{local_path.name}")
        manifest.save(self.manifest_dir)
        return local_path, manifest
