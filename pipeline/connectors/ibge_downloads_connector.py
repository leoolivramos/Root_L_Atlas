"""
pipeline/connectors/ibge_downloads_connector.py
================================================
Conectores para o portal de downloads e repositórios de estatísticas e geociências do IBGE.
Página de Downloads: https://www.ibge.gov.br/estatisticas/downloads-estatisticas.html
Servidor FTP Público: https://ftp.ibge.gov.br/ e https://geoftp.ibge.gov.br/

Separação arquitetural (Nova Entidade vs. Cruzamento/Enriquecimento):
  A) Fontes que constituem NOVAS CAMADAS / ENTIDADES geoespaciais:
     1. Favelas e Comunidades Urbanas (`ibge_favelas_comunidades_urbanas`) → `atlas.favelas_comunidades_urbanas`
        (Polígonos oficiais do Censo 2022 de áreas de vulnerabilidade urbana, carência de serviços e domicílios).
     2. Territórios Quilombolas (`ibge_territorios_quilombolas`) → `atlas.territorios_quilombolas`
        (Polígonos oficiais delimitados do Censo 2022 de comunidades remanescentes de quilombos).
     3. Localidades e Sedes Municipais (`ibge_localidades`) → `atlas.localidades_ibge`
        (Pontos cartográficos oficiais do IBGE: sedes municipais, distritos, vilas, aglomerados e aldeias indígenas).

  B) Fontes para CRUZAMENTO / ENRIQUECIMENTO de camadas já existentes:
     4. Rendimento Domiciliar do Responsável (`ibge_censo_2022_rendimento`) → Enriquecimento de `atlas.municipios_mt` e `atlas.setores_censitarios`
        (Rendimento médio e mediano nominal mensal do responsável pelo domicílio - Censo 2022).
     5. Produção Agropecuária Municipal (`ibge_agropecuaria_mt`) → Enriquecimento de `atlas.municipios_mt`
        (Produção Agrícola Municipal - PAM: soja, milho, algodão; e Pesquisa da Pecuária Municipal - PPM: rebanho bovino).
"""

from __future__ import annotations

import io
import json
import os
import ssl
import urllib.parse
import urllib.request
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from loguru import logger

import config as pipeline_config
from connectors.base_connector import BaseConnector, IngestionManifest

_DEFAULT_TIMEOUT = 120
_MT_UF_CODE = pipeline_config.TERRITORY_STATE_IBGE_CODE  # "51"


def _make_ssl_context(verify_ssl: bool | None = None) -> ssl.SSLContext:
    should_verify = (
        verify_ssl if verify_ssl is not None else pipeline_config.PIPELINE_VERIFY_SSL
    )
    ctx = ssl.create_default_context()
    if not should_verify:
        logger.warning(
            "[IBGE Downloads] Verificação TLS/SSL desabilitada explicitamente (PIPELINE_VERIFY_SSL=false)."
        )
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        try:
            ctx.set_ciphers("DEFAULT@SECLEVEL=1")
        except Exception:
            pass
    return ctx


def _download_stream_resilient(
    url: str,
    dest_path: Path,
    timeout: int = _DEFAULT_TIMEOUT,
    verify_ssl: bool | None = None,
) -> int:
    """Download de arquivo via urllib com stream de chunks para poupar memória."""
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/124.0.0.0 Safari/537.36 RootLAtlas/1.0"
            )
        },
    )
    ctx = _make_ssl_context(verify_ssl=verify_ssl)
    total_bytes = 0
    with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
        with open(dest_path, "wb") as f:
            while chunk := resp.read(1024 * 1024):  # 1MB chunks
                f.write(chunk)
                total_bytes += len(chunk)
    return total_bytes


class _IBGEDownloadsBase(BaseConnector):
    """Base comum dos conectores IBGE Downloads expondo `ingest()` padronizado (EP-03)."""

    def extract_sync(self, force: bool = False) -> IngestionManifest:
        raise NotImplementedError

    def ingest(self, force: bool = False, **kwargs: Any) -> tuple[Path, IngestionManifest]:
        manifest = self.extract_sync(force=force)
        return Path(manifest.local_path), manifest


class IBGEFavelasConnector(_IBGEDownloadsBase):
    """
    Conector para polígonos de Favelas e Comunidades Urbanas (Censo 2022).
    Origem: ftp.ibge.gov.br/Censos/Censo_Demografico_2022/Favelas_e_comunidades_urbanas_Resultados_do_universo/arquivos_vetoriais/
    """

    SOURCE_ID = "ibge_favelas_comunidades_urbanas"

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(source_id=self.SOURCE_ID, **kwargs)
        self.primary_url = (
            "https://ftp.ibge.gov.br/Censos/Censo_Demografico_2022/Favelas_e_comunidades_urbanas_Resultados_do_universo/arquivos_vetoriais/poligonos_FCUs_shp.zip"
        )

    def get_download_url(self, **kwargs: Any) -> str:
        return self.primary_url

    def get_local_filename(self, url: str, **kwargs: Any) -> str:
        return "poligonos_FCUs_shp.zip"

    def validate_raw_file(self, local_path: Path) -> bool:
        return local_path.exists() and local_path.stat().st_size > 1024

    def extract_sync(self, force: bool = False) -> IngestionManifest:
        logger.info(f"[{self.source_id}] Baixando polígonos de Favelas e Comunidades Urbanas do Censo 2022...")
        self.bronze_path.mkdir(parents=True, exist_ok=True)
        dest_zip = self.bronze_path / self.get_local_filename("")

        if dest_zip.exists() and not force and self.validate_raw_file(dest_zip):
            logger.info(f"[{self.source_id}] Arquivo já existe em Bronze: {dest_zip}")
            file_hash = self.compute_sha256(dest_zip)
            file_size = dest_zip.stat().st_size
        else:
            file_size = _download_stream_resilient(self.primary_url, dest_zip)
            file_hash = self.compute_sha256(dest_zip)
            self._upload_to_minio(dest_zip, f"{self.source_id}/{dest_zip.name}")

        manifest = IngestionManifest(
            source_id=self.source_id,
            url=self.primary_url,
            local_path=dest_zip,
            file_hash=file_hash,
            extracted_at=datetime.now(timezone.utc),
            file_size_bytes=file_size,
        )
        manifest.save(self.manifest_dir)
        logger.success(f"[{self.source_id}] Download concluído ({file_size / (1024*1024):.2f} MB, SHA-256: {file_hash[:12]})")
        return manifest

    def ingest(self, force: bool = False, **kwargs: Any) -> tuple[Path, IngestionManifest]:
        manifest = self.extract_sync(force=force)
        return Path(manifest.local_path), manifest


class IBGEQuilombolasConnector(_IBGEDownloadsBase):
    """
    Conector para polígonos de Territórios Quilombolas Delimitados (Censo 2022).
    Origem: ftp.ibge.gov.br/Censos/Censo_Demografico_2022/Quilombolas_Primeiros_resultados_do_universo/Arquivos_geoespaciais_vetoriais_2a_apuracao_20231222/
    """

    SOURCE_ID = "ibge_territorios_quilombolas"

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(source_id=self.SOURCE_ID, **kwargs)
        self.primary_url = (
            "https://ftp.ibge.gov.br/Censos/Censo_Demografico_2022/Quilombolas_Primeiros_resultados_do_universo/Arquivos_geoespaciais_vetoriais_2a_apuracao_20231222/BR_TQ_2a_apuracao_20231222.zip"
        )

    def get_download_url(self, **kwargs: Any) -> str:
        return self.primary_url

    def get_local_filename(self, url: str, **kwargs: Any) -> str:
        return "BR_TQ_2a_apuracao_20231222.zip"

    def validate_raw_file(self, local_path: Path) -> bool:
        return local_path.exists() and local_path.stat().st_size > 1024

    def extract_sync(self, force: bool = False) -> IngestionManifest:
        logger.info(f"[{self.source_id}] Baixando Territórios Quilombolas Delimitados do Censo 2022...")
        self.bronze_path.mkdir(parents=True, exist_ok=True)
        dest_zip = self.bronze_path / self.get_local_filename("")

        if dest_zip.exists() and not force and self.validate_raw_file(dest_zip):
            logger.info(f"[{self.source_id}] Arquivo já existe em Bronze: {dest_zip}")
            file_hash = self.compute_sha256(dest_zip)
            file_size = dest_zip.stat().st_size
        else:
            file_size = _download_stream_resilient(self.primary_url, dest_zip)
            file_hash = self.compute_sha256(dest_zip)
            self._upload_to_minio(dest_zip, f"{self.source_id}/{dest_zip.name}")

        manifest = IngestionManifest(
            source_id=self.source_id,
            url=self.primary_url,
            local_path=dest_zip,
            file_hash=file_hash,
            extracted_at=datetime.now(timezone.utc),
            file_size_bytes=file_size,
        )
        manifest.save(self.manifest_dir)
        logger.success(f"[{self.source_id}] Download concluído ({file_size / (1024*1024):.2f} MB, SHA-256: {file_hash[:12]})")
        return manifest

    def ingest(self, force: bool = False, **kwargs: Any) -> tuple[Path, IngestionManifest]:
        manifest = self.extract_sync(force=force)
        return Path(manifest.local_path), manifest


class IBGELocalidadesConnector(_IBGEDownloadsBase):
    """
    Conector para Localidades do Brasil (Sedes Municipais, Distritos, Vilas, Povoados e Aldeias 2022).
    Origem: geoftp.ibge.gov.br/organizacao_do_territorio/estrutura_territorial/localidades/Localidades_do_Brasil/2022/
    """

    SOURCE_ID = "ibge_localidades"

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(source_id=self.SOURCE_ID, **kwargs)
        self.primary_url = (
            "https://geoftp.ibge.gov.br/organizacao_do_territorio/estrutura_territorial/localidades/Localidades_do_Brasil/2022/Localidades_Brasil_shp.zip"
        )

    def get_download_url(self, **kwargs: Any) -> str:
        return self.primary_url

    def get_local_filename(self, url: str, **kwargs: Any) -> str:
        return "Localidades_Brasil_shp.zip"

    def validate_raw_file(self, local_path: Path) -> bool:
        return local_path.exists() and local_path.stat().st_size > 1024

    def extract_sync(self, force: bool = False) -> IngestionManifest:
        logger.info(f"[{self.source_id}] Baixando Localidades e Sedes Municipais do IBGE...")
        self.bronze_path.mkdir(parents=True, exist_ok=True)
        dest_zip = self.bronze_path / self.get_local_filename("")

        if dest_zip.exists() and not force and self.validate_raw_file(dest_zip):
            logger.info(f"[{self.source_id}] Arquivo já existe em Bronze: {dest_zip}")
            file_hash = self.compute_sha256(dest_zip)
            file_size = dest_zip.stat().st_size
        else:
            file_size = _download_stream_resilient(self.primary_url, dest_zip)
            file_hash = self.compute_sha256(dest_zip)
            self._upload_to_minio(dest_zip, f"{self.source_id}/{dest_zip.name}")

        manifest = IngestionManifest(
            source_id=self.source_id,
            url=self.primary_url,
            local_path=dest_zip,
            file_hash=file_hash,
            extracted_at=datetime.now(timezone.utc),
            file_size_bytes=file_size,
        )
        manifest.save(self.manifest_dir)
        logger.success(f"[{self.source_id}] Download concluído ({file_size / (1024*1024):.2f} MB, SHA-256: {file_hash[:12]})")
        return manifest

    def ingest(self, force: bool = False, **kwargs: Any) -> tuple[Path, IngestionManifest]:
        manifest = self.extract_sync(force=force)
        return Path(manifest.local_path), manifest


class IBGERendimentoConnector(_IBGEDownloadsBase):
    """
    Conector para Agregados por Setores e Municípios de Rendimento do Responsável (Censo 2022).
    Origem: ftp.ibge.gov.br/Censos/Censo_Demografico_2022/Agregados_por_Setores_Censitarios_Rendimento_do_Responsavel/
    """

    SOURCE_ID = "ibge_censo_2022_rendimento"

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(source_id=self.SOURCE_ID, **kwargs)
        self.url_mun = (
            "https://ftp.ibge.gov.br/Censos/Censo_Demografico_2022/Agregados_por_Setores_Censitarios_Rendimento_do_Responsavel/Agregados_por_municipios_renda_responsavel_BR_20260508_csv.zip"
        )

    def get_download_url(self, **kwargs: Any) -> str:
        return self.url_mun

    def get_local_filename(self, url: str, **kwargs: Any) -> str:
        return "Agregados_por_municipios_renda_responsavel_BR_csv.zip"

    def validate_raw_file(self, local_path: Path) -> bool:
        return local_path.exists() and local_path.stat().st_size > 500

    def extract_sync(self, force: bool = False) -> IngestionManifest:
        logger.info(f"[{self.source_id}] Baixando Agregados de Rendimento Domiciliar do Censo 2022...")
        self.bronze_path.mkdir(parents=True, exist_ok=True)
        dest_zip = self.bronze_path / self.get_local_filename("")

        if dest_zip.exists() and not force and self.validate_raw_file(dest_zip):
            logger.info(f"[{self.source_id}] Arquivo já existe em Bronze: {dest_zip}")
            file_hash = self.compute_sha256(dest_zip)
            file_size = dest_zip.stat().st_size
        else:
            file_size = _download_stream_resilient(self.url_mun, dest_zip)
            file_hash = self.compute_sha256(dest_zip)
            self._upload_to_minio(dest_zip, f"{self.source_id}/{dest_zip.name}")

        manifest = IngestionManifest(
            source_id=self.source_id,
            url=self.url_mun,
            local_path=dest_zip,
            file_hash=file_hash,
            extracted_at=datetime.now(timezone.utc),
            file_size_bytes=file_size,
        )
        manifest.save(self.manifest_dir)
        logger.success(f"[{self.source_id}] Download concluído ({file_size / 1024:.1f} KB, SHA-256: {file_hash[:12]})")
        return manifest

    def ingest(self, force: bool = False, **kwargs: Any) -> tuple[Path, IngestionManifest]:
        manifest = self.extract_sync(force=force)
        return Path(manifest.local_path), manifest


class IBGEAgropecuariaConnector(_IBGEDownloadsBase):
    """
    Conector para Produção Agrícola Municipal (PAM - Lavouras) e Pesquisa da Pecuária Municipal (PPM).
    Origem: API SIDRA / Estatísticas Agropecuárias IBGE
    - Tabela 5457: PAM Lavouras temporárias (soja, milho, algodão em caroço)
    - Tabela 3939: PPM Rebanho Bovino
    """

    SOURCE_ID = "ibge_agropecuaria_mt"

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(source_id=self.SOURCE_ID, **kwargs)
        # SIDRA Tabela 5457: variável 214 (quantidade produzida em toneladas) e 215 (valor da produção em mil reais)
        # Produtos em MT: 40095 (soja), 40096 (milho), 40097 (algodão herbáceo em caroço)
        self.url_pam = f"https://apisidra.ibge.gov.br/values/t/5457/n6/in%20n3%20{_MT_UF_CODE}/v/214,215/p/last%201/c782/40095,40096,40097"
        # SIDRA Tabela 3939: variável 105 (efetivo do rebanho bovino)
        self.url_ppm = f"https://apisidra.ibge.gov.br/values/t/3939/n6/in%20n3%20{_MT_UF_CODE}/v/105/p/last%201/c79/2670"

    def get_download_url(self, **kwargs: Any) -> str:
        return self.url_pam

    def get_local_filename(self, url: str, **kwargs: Any) -> str:
        return "pam_lavouras_mt.json"

    def validate_raw_file(self, local_path: Path) -> bool:
        return local_path.exists() and local_path.stat().st_size > 100

    def extract_sync(self, force: bool = False) -> IngestionManifest:
        logger.info(f"[{self.source_id}] Baixando indicadores da PAM e PPM (Agropecuária IBGE) via SIDRA...")
        self.bronze_path.mkdir(parents=True, exist_ok=True)
        pam_json_path = self.bronze_path / "pam_lavouras_mt.json"
        ppm_json_path = self.bronze_path / "ppm_bovinos_mt.json"

        if pam_json_path.exists() and ppm_json_path.exists() and not force and self.validate_raw_file(pam_json_path):
            logger.info(f"[{self.source_id}] Arquivos PAM e PPM já existem em Bronze")
            file_hash = self.compute_sha256(pam_json_path)
            file_size = pam_json_path.stat().st_size + ppm_json_path.stat().st_size
        else:
            size_pam = _download_stream_resilient(self.url_pam, pam_json_path)
            size_ppm = _download_stream_resilient(self.url_ppm, ppm_json_path)
            file_hash = self.compute_sha256(pam_json_path)
            file_size = size_pam + size_ppm
            self._upload_to_minio(pam_json_path, f"{self.source_id}/{pam_json_path.name}")
            self._upload_to_minio(ppm_json_path, f"{self.source_id}/{ppm_json_path.name}")

        manifest = IngestionManifest(
            source_id=self.source_id,
            url=self.url_pam,
            local_path=pam_json_path,
            file_hash=file_hash,
            extracted_at=datetime.now(timezone.utc),
            file_size_bytes=file_size,
        )
        manifest.save(self.manifest_dir)
        logger.success(f"[{self.source_id}] Indicadores agropecuários baixados com sucesso ({file_size / 1024:.1f} KB)")
        return manifest

    def ingest(self, force: bool = False, **kwargs: Any) -> tuple[Path, IngestionManifest]:
        manifest = self.extract_sync(force=force)
        return Path(manifest.local_path).parent, manifest
