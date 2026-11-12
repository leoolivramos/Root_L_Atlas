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
import urllib.request
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from loguru import logger

import config as pipeline_config
from connectors.base_connector import BaseConnector, IngestionManifest

_DEFAULT_TIMEOUT = 90
_MT_UF_CODE = pipeline_config.TERRITORY_STATE_IBGE_CODE  # "51"


def _make_ssl_context() -> ssl.SSLContext:
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    return ctx


class IBGEFavelasConnector(BaseConnector):
    """
    Conector para polígonos de Favelas e Comunidades Urbanas (Censo 2022).
    Origem: ftp.ibge.gov.br/Censos/Censo_Demografico_2022/Favelas_e_comunidades_urbanas_Resultados_do_universo/arquivos_vetoriais/
    """

    def __init__(self) -> None:
        super().__init__(source_id="ibge_favelas_comunidades_urbanas")
        self.primary_url = (
            "https://ftp.ibge.gov.br/Censos/Censo_Demografico_2022/Favelas_e_comunidades_urbanas_Resultados_do_universo/arquivos_vetoriais/poligonos_FCUs_shp.zip"
        )

    def extract_sync(self) -> IngestionManifest:
        logger.info(f"[{self.source_id}] Baixando polígonos de Favelas e Comunidades Urbanas do Censo 2022...")
        dest_dir = self.bronze_dir / "ibge" / "favelas_comunidades_urbanas"
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest_zip = dest_dir / "poligonos_FCUs_shp.zip"

        req = urllib.request.Request(self.primary_url, headers={"User-Agent": "RootLAtlas/1.0"})
        ctx = _make_ssl_context()
        with urllib.request.urlopen(req, timeout=_DEFAULT_TIMEOUT, context=ctx) as resp:
            data = resp.read()

        dest_zip.write_bytes(data)
        file_hash = self.compute_sha256(dest_zip)
        file_size = len(data)

        # Upload Bronze
        self.upload_to_bronze(dest_zip, f"bronze/ibge/favelas_comunidades_urbanas/{dest_zip.name}")

        manifest = IngestionManifest(
            source_id=self.source_id,
            url=self.primary_url,
            local_path=dest_zip,
            file_hash=file_hash,
            extracted_at=datetime.now(timezone.utc),
            file_size_bytes=file_size,
        )
        self.save_manifest(manifest)
        logger.success(f"[{self.source_id}] Download concluído ({file_size / (1024*1024):.2f} MB, SHA-256: {file_hash[:12]})")
        return manifest


class IBGEQuilombolasConnector(BaseConnector):
    """
    Conector para polígonos de Territórios Quilombolas Delimitados (Censo 2022).
    Origem: ftp.ibge.gov.br/Censos/Censo_Demografico_2022/Quilombolas_Primeiros_resultados_do_universo/Arquivos_geoespaciais_vetoriais_2a_apuracao_20231222/
    """

    def __init__(self) -> None:
        super().__init__(source_id="ibge_territorios_quilombolas")
        self.primary_url = (
            "https://ftp.ibge.gov.br/Censos/Censo_Demografico_2022/Quilombolas_Primeiros_resultados_do_universo/Arquivos_geoespaciais_vetoriais_2a_apuracao_20231222/BR_TQ_2a_apuracao_20231222.zip"
        )

    def extract_sync(self) -> IngestionManifest:
        logger.info(f"[{self.source_id}] Baixando Territórios Quilombolas Delimitados do Censo 2022...")
        dest_dir = self.bronze_dir / "ibge" / "territorios_quilombolas"
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest_zip = dest_dir / "BR_TQ_2a_apuracao_20231222.zip"

        req = urllib.request.Request(self.primary_url, headers={"User-Agent": "RootLAtlas/1.0"})
        ctx = _make_ssl_context()
        with urllib.request.urlopen(req, timeout=_DEFAULT_TIMEOUT, context=ctx) as resp:
            data = resp.read()

        dest_zip.write_bytes(data)
        file_hash = self.compute_sha256(dest_zip)
        file_size = len(data)

        self.upload_to_bronze(dest_zip, f"bronze/ibge/territorios_quilombolas/{dest_zip.name}")

        manifest = IngestionManifest(
            source_id=self.source_id,
            url=self.primary_url,
            local_path=dest_zip,
            file_hash=file_hash,
            extracted_at=datetime.now(timezone.utc),
            file_size_bytes=file_size,
        )
        self.save_manifest(manifest)
        logger.success(f"[{self.source_id}] Download concluído ({file_size / (1024*1024):.2f} MB, SHA-256: {file_hash[:12]})")
        return manifest


class IBGELocalidadesConnector(BaseConnector):
    """
    Conector para Localidades do Brasil (Sedes Municipais, Distritos, Vilas, Povoados e Aldeias 2022).
    Origem: geoftp.ibge.gov.br/organizacao_do_territorio/estrutura_territorial/localidades/Localidades_do_Brasil/2022/
    """

    def __init__(self) -> None:
        super().__init__(source_id="ibge_localidades")
        self.primary_url = (
            "https://geoftp.ibge.gov.br/organizacao_do_territorio/estrutura_territorial/localidades/Localidades_do_Brasil/2022/Localidades_Brasil_shp.zip"
        )

    def extract_sync(self) -> IngestionManifest:
        logger.info(f"[{self.source_id}] Baixando Localidades e Sedes Municipais do IBGE...")
        dest_dir = self.bronze_dir / "ibge" / "localidades"
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest_zip = dest_dir / "Localidades_Brasil_shp.zip"

        req = urllib.request.Request(self.primary_url, headers={"User-Agent": "RootLAtlas/1.0"})
        ctx = _make_ssl_context()
        with urllib.request.urlopen(req, timeout=_DEFAULT_TIMEOUT, context=ctx) as resp:
            data = resp.read()

        dest_zip.write_bytes(data)
        file_hash = self.compute_sha256(dest_zip)
        file_size = len(data)

        self.upload_to_bronze(dest_zip, f"bronze/ibge/localidades/{dest_zip.name}")

        manifest = IngestionManifest(
            source_id=self.source_id,
            url=self.primary_url,
            local_path=dest_zip,
            file_hash=file_hash,
            extracted_at=datetime.now(timezone.utc),
            file_size_bytes=file_size,
        )
        self.save_manifest(manifest)
        logger.success(f"[{self.source_id}] Download concluído ({file_size / (1024*1024):.2f} MB, SHA-256: {file_hash[:12]})")
        return manifest


class IBGERendimentoConnector(BaseConnector):
    """
    Conector para Agregados por Setores e Municípios de Rendimento do Responsável (Censo 2022).
    Origem: ftp.ibge.gov.br/Censos/Censo_Demografico_2022/Agregados_por_Setores_Censitarios_Rendimento_do_Responsavel/
    """

    def __init__(self) -> None:
        super().__init__(source_id="ibge_censo_2022_rendimento")
        self.url_mun = (
            "https://ftp.ibge.gov.br/Censos/Censo_Demografico_2022/Agregados_por_Setores_Censitarios_Rendimento_do_Responsavel/Agregados_por_municipios_renda_responsavel_BR_20260508_csv.zip"
        )

    def extract_sync(self) -> IngestionManifest:
        logger.info(f"[{self.source_id}] Baixando Agregados de Rendimento Domiciliar do Censo 2022...")
        dest_dir = self.bronze_dir / "ibge" / "rendimento_responsavel"
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest_zip = dest_dir / "Agregados_por_municipios_renda_responsavel_BR_csv.zip"

        req = urllib.request.Request(self.url_mun, headers={"User-Agent": "RootLAtlas/1.0"})
        ctx = _make_ssl_context()
        with urllib.request.urlopen(req, timeout=_DEFAULT_TIMEOUT, context=ctx) as resp:
            data = resp.read()

        dest_zip.write_bytes(data)
        file_hash = self.compute_sha256(dest_zip)
        file_size = len(data)

        self.upload_to_bronze(dest_zip, f"bronze/ibge/rendimento_responsavel/{dest_zip.name}")

        manifest = IngestionManifest(
            source_id=self.source_id,
            url=self.url_mun,
            local_path=dest_zip,
            file_hash=file_hash,
            extracted_at=datetime.now(timezone.utc),
            file_size_bytes=file_size,
        )
        self.save_manifest(manifest)
        logger.success(f"[{self.source_id}] Download concluído ({file_size / 1024:.1f} KB, SHA-256: {file_hash[:12]})")
        return manifest


class IBGEAgropecuariaConnector(BaseConnector):
    """
    Conector para Produção Agrícola Municipal (PAM - Lavouras) e Pesquisa da Pecuária Municipal (PPM).
    Origem: API SIDRA / Estatísticas Agropecuárias IBGE
    - Tabela 5457: PAM Lavouras temporárias (soja, milho, algodão em caroço)
    - Tabela 3939: PPM Rebanho Bovino
    """

    def __init__(self) -> None:
        super().__init__(source_id="ibge_agropecuaria_mt")
        # SIDRA Tabela 5457: variável 214 (quantidade produzida em toneladas) e 215 (valor da produção em mil reais)
        # Produtos em MT: 40095 (soja), 40096 (milho), 40097 (algodão herbáceo em caroço)
        self.url_pam = f"https://apisidra.ibge.gov.br/values/t/5457/n6/in%20n3%{_MT_UF_CODE}/v/214,215/p/last%201/c782/40095,40096,40097"
        # SIDRA Tabela 3939: variável 105 (efetivo do rebanho bovino)
        self.url_ppm = f"https://apisidra.ibge.gov.br/values/t/3939/n6/in%20n3%{_MT_UF_CODE}/v/105/p/last%201/c79/2670"

    def extract_sync(self) -> IngestionManifest:
        logger.info(f"[{self.source_id}] Baixando indicadores da PAM e PPM (Agropecuária IBGE) via SIDRA...")
        dest_dir = self.bronze_dir / "ibge" / "agropecuaria"
        dest_dir.mkdir(parents=True, exist_ok=True)
        pam_json_path = dest_dir / "pam_lavouras_mt.json"
        ppm_json_path = dest_dir / "ppm_bovinos_mt.json"

        ctx = _make_ssl_context()

        # Baixa PAM
        req_pam = urllib.request.Request(self.url_pam, headers={"User-Agent": "RootLAtlas/1.0"})
        with urllib.request.urlopen(req_pam, timeout=_DEFAULT_TIMEOUT, context=ctx) as resp:
            data_pam = resp.read()
        pam_json_path.write_bytes(data_pam)

        # Baixa PPM
        req_ppm = urllib.request.Request(self.url_ppm, headers={"User-Agent": "RootLAtlas/1.0"})
        with urllib.request.urlopen(req_ppm, timeout=_DEFAULT_TIMEOUT, context=ctx) as resp:
            data_ppm = resp.read()
        ppm_json_path.write_bytes(data_ppm)

        file_hash = self.compute_sha256(pam_json_path)
        file_size = len(data_pam) + len(data_ppm)

        self.upload_to_bronze(pam_json_path, f"bronze/ibge/agropecuaria/{pam_json_path.name}")
        self.upload_to_bronze(ppm_json_path, f"bronze/ibge/agropecuaria/{ppm_json_path.name}")

        manifest = IngestionManifest(
            source_id=self.source_id,
            url=self.url_pam,
            local_path=pam_json_path,
            file_hash=file_hash,
            extracted_at=datetime.now(timezone.utc),
            file_size_bytes=file_size,
        )
        self.save_manifest(manifest)
        logger.success(f"[{self.source_id}] Indicadores agropecuários baixados com sucesso ({file_size / 1024:.1f} KB)")
        return manifest
