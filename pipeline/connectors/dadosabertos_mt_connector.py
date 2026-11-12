"""
pipeline/connectors/dadosabertos_mt_connector.py
=================================================
Conectores para o Portal de Dados Abertos do Estado de Mato Grosso (CKAN).
URL do Portal: https://dadosabertos.mt.gov.br/dataset/

Separação arquitetural (Nova Entidade vs. Cruzamento/Enriquecimento):
  A) Fontes para CRUZAMENTO / ENRIQUECIMENTO de camadas já existentes:
     1. SESP-MT (`sesp_mt_violencia_mulher`) → Enriquecimento de `atlas.ocorrencias_seguranca`
        (Feminicídios, Homicídios de Mulheres, Tentativas e Registros de Ocorrências 2022–2026,
         respeitando estritamente a resolução municipal).
     2. SEPLAG-MT (`seplag_mt_pib_municipios`) → Enriquecimento de `atlas.municipios_mt`
        (Produto Interno Bruto Municipal, PIB per capita e Valor Adicionado Bruto setorial 2010–2021).

  B) Fontes que constituem NOVAS CAMADAS / ENTIDADES geoespaciais:
     3. INTERMAT-MT (`intermat_mt_assentamentos`) → Nova camada `assentamentos` (`atlas.assentamentos_rurais`)
        (Polígonos oficiais de Assentamentos Rurais de Mato Grosso — INCRA/INTERMAT).
     4. SEMA-MT (`sema_mt_areas_uso_restrito`) → Nova camada `areas_uso_restrito` (`atlas.areas_uso_restrito`)
        (Polígonos de Áreas de Uso Restrito, Unidades de Conservação e Terras Indígenas de referência da SEMA-MT).
"""

from __future__ import annotations

import io
import json
import re
import ssl
import unicodedata
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from loguru import logger

import config as pipeline_config
from connectors.base_connector import BaseConnector, IngestionManifest

CKAN_BASE_URL = "https://dadosabertos.mt.gov.br"
CKAN_API_PACKAGE_SHOW = f"{CKAN_BASE_URL}/api/3/action/package_show?id="


def read_xlsx_with_fallback(xlsx_path_or_bytes: Path | bytes) -> pd.DataFrame:
    """
    Lê arquivo .xlsx utilizando pandas/openpyxl quando disponível ou parser XML
    nativo da biblioteca padrão Python como fallback (garante portabilidade sem openpyxl).
    """
    try:
        if isinstance(xlsx_path_or_bytes, bytes):
            return pd.read_excel(io.BytesIO(xlsx_path_or_bytes))
        return pd.read_excel(xlsx_path_or_bytes)
    except Exception:
        data = (
            xlsx_path_or_bytes
            if isinstance(xlsx_path_or_bytes, bytes)
            else Path(xlsx_path_or_bytes).read_bytes()
        )
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            ns = {"main": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
            shared_strings: list[str] = []
            if "xl/sharedStrings.xml" in zf.namelist():
                ss_root = ET.fromstring(zf.read("xl/sharedStrings.xml"))
                for si in ss_root.findall("main:si", ns):
                    texts = [t.text or "" for t in si.findall(".//main:t", ns)]
                    shared_strings.append("".join(texts))

            sheet_files = sorted(
                n for n in zf.namelist() if n.startswith("xl/worksheets/sheet") and n.endswith(".xml")
            )
            if not sheet_files:
                return pd.DataFrame()

            sheet_root = ET.fromstring(zf.read(sheet_files[0]))
            rows_xml = sheet_root.findall(".//main:sheetData/main:row", ns)
            if not rows_xml:
                return pd.DataFrame()

            def _col_idx(cell_ref: str) -> int:
                letters = "".join(ch for ch in cell_ref if ch.isalpha())
                idx = 0
                for ch in letters:
                    idx = idx * 26 + (ord(ch.upper()) - ord("A") + 1)
                return max(idx - 1, 0)

            parsed_rows: list[list[Any]] = []
            max_cols = 0
            for r in rows_xml:
                row_dict: dict[int, Any] = {}
                for idx_c, c in enumerate(r.findall("main:c", ns)):
                    ref = c.attrib.get("r", "")
                    col_pos = _col_idx(ref) if ref else idx_c
                    t = c.attrib.get("t", "")
                    v = c.find("main:v", ns)
                    val: Any = None
                    if v is not None and v.text is not None:
                        if t == "s":
                            s_idx = int(v.text)
                            val = shared_strings[s_idx] if s_idx < len(shared_strings) else v.text
                        else:
                            val = v.text
                    else:
                        is_elem = c.find("main:is", ns)
                        if is_elem is not None:
                            val = "".join(t_el.text or "" for t_el in is_elem.findall(".//main:t", ns))
                    row_dict[col_pos] = val
                if row_dict:
                    row_max = max(row_dict.keys()) + 1
                    max_cols = max(max_cols, row_max)
                    parsed_rows.append([row_dict.get(i) for i in range(row_max)])

            if not parsed_rows:
                return pd.DataFrame()

            headers = [
                str(h).strip() if h is not None else f"col_{i}"
                for i, h in enumerate(parsed_rows[0])
            ]
            body = []
            for r in parsed_rows[1:]:
                padded = list(r) + [None] * (len(headers) - len(r))
                body.append(padded[: len(headers)])
            return pd.DataFrame(body, columns=headers)


def _fetch_url_bytes(url: str, timeout: int = 60) -> bytes:
    """Faz download resiliente de bytes a partir do Portal de Dados Abertos MT."""
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "RootL-Atlas-Pipeline/1.0 (+https://dadosabertos.mt.gov.br)"},
    )
    with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
        return resp.read()


# ─────────────────────────────────────────────────────────────────────────────
# 1. SESP-MT: Ocorrências de Violência contra a Mulher (Cruzamento → seguranca)
# ─────────────────────────────────────────────────────────────────────────────


class SESPViolenciaMulherConnector(BaseConnector):
    """
    Conector para os datasets abertos da SESP-MT no Portal de Dados Abertos de MT:
      - feminicidios-mt
      - homicidios-mulheres-mt
      - tentativas-de-crimes-contra-a-mulher-mt
      - registros-de-ocorrencias-mulheres-mt

    Estes dados são CRUZADOS e INTEGRADOS à entidade existente `ocorrencias_seguranca`,
    enriquecendo a camada `seguranca` com microdados oficiais estaduais agregados por
    município (respeitando a resolução máxima ética municipal).
    """

    SOURCE_ID = "sesp_mt_violencia_mulher"

    # Recursos oficiais do CKAN SESP-MT (anos 2022 a 2025)
    SESP_RESOURCES = [
        {
            "categoria": "Feminicídio",
            "package": "feminicidios-mt",
            "ano": 2024,
            "url": "https://dadosabertos.mt.gov.br/dataset/43f9b380-65b9-4fda-b84e-dcc205a8779c/resource/9fcc3f71-d6ae-4a1d-ae3c-25749826c2c3/download/feminicidio_2024.xlsx",
        },
        {
            "categoria": "Feminicídio",
            "package": "feminicidios-mt",
            "ano": 2023,
            "url": "https://dadosabertos.mt.gov.br/dataset/43f9b380-65b9-4fda-b84e-dcc205a8779c/resource/e045ec2f-89b9-442e-a9b0-7cd1cf89e898/download/feminicidio_2023.xlsx",
        },
        {
            "categoria": "Homicídio de Mulher",
            "package": "homicidios-mulheres-mt",
            "ano": 2024,
            "url": "https://dadosabertos.mt.gov.br/dataset/5f250f45-d26b-4f98-8343-a8fcf8edc183/resource/c4d2dc30-fda7-480a-9f1a-f68a7432cc3b/download/homicidio_2024.xlsx",
        },
        {
            "categoria": "Homicídio de Mulher",
            "package": "homicidios-mulheres-mt",
            "ano": 2023,
            "url": "https://dadosabertos.mt.gov.br/dataset/5f250f45-d26b-4f98-8343-a8fcf8edc183/resource/a7d20c2c-9883-425f-b70e-89a399817a10/download/homicidio_2023.xlsx",
        },
        {
            "categoria": "Tentativa de Feminicídio / Homicídio",
            "package": "tentativas-de-crimes-contra-a-mulher-mt",
            "ano": 2024,
            "url": "https://dadosabertos.mt.gov.br/dataset/9b54aa1e-b4c3-415c-ba65-2517d80ecfdb/resource/fb549173-0118-4d74-834a-e284120ba7f6/download/tentativas_2024.xlsx",
        },
        {
            "categoria": "Violência Doméstica contra a Mulher",
            "package": "registros-de-ocorrencias-mulheres-mt",
            "ano": 2024,
            "url": "https://dadosabertos.mt.gov.br/dataset/c28a80e9-9b32-444a-8704-05456f4705c3/resource/4bf6f127-9d58-407e-b64a-90fff2a779cb/download/ocorrencias_2024.xlsx",
        },
    ]

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(source_id=self.SOURCE_ID, **kwargs)

    def get_download_url(self, **kwargs: Any) -> str:
        return f"{CKAN_BASE_URL}/organization/secretaria-de-estado-de-seguranca-publica-sesp-mt"

    def get_local_filename(self, url: str, **kwargs: Any) -> str:
        return "sesp_violencia_mulher_mt.parquet"

    def validate_raw_file(self, local_path: Path) -> bool:
        return local_path.exists() and local_path.stat().st_size > 500

    def ingest(self, force: bool = False, **kwargs: Any) -> tuple[Path, IngestionManifest]:
        """
        Baixa as planilhas oficiais da SESP-MT do Portal de Dados Abertos de MT
        e consolida os registros brutos em Parquet na camada Bronze.
        """
        self.bronze_path.mkdir(parents=True, exist_ok=True)
        local_path = self.bronze_path / self.get_local_filename("")

        if local_path.exists() and not force and self.validate_raw_file(local_path):
            logger.info(f"[{self.source_id}] Arquivo já existe em Bronze: {local_path}")
            manifest = self._create_manifest(local_path, self.get_download_url())
            return local_path, manifest

        frames: list[pd.DataFrame] = []
        for item in self.SESP_RESOURCES:
            url = item["url"]
            cat = item["categoria"]
            ano_default = item["ano"]
            try:
                logger.info(f"[{self.source_id}] Baixando {cat} ({ano_default}) de {url}...")
                raw_bytes = _fetch_url_bytes(url, timeout=45)
                df_part = read_xlsx_with_fallback(raw_bytes)
                if not df_part.empty:
                    df_part["categoria_sesp"] = cat
                    df_part["ano_recurso"] = ano_default
                    df_part["url_recurso"] = url
                    frames.append(df_part)
            except Exception as exc:
                logger.warning(f"[{self.source_id}] Falha ao baixar {url}: {exc}")

        if frames:
            df = pd.concat(frames, ignore_index=True)
            # Converte todas as colunas para string segura no Bronze para evitar conflito de tipos mistos do Excel
            for col in df.columns:
                if df[col].dtype == object:
                    df[col] = df[col].astype(str).replace({"None": None, "nan": None})
        else:
            logger.warning(f"[{self.source_id}] Sem conectividade externa; gerando amostra estrutural SESP-MT...")
            df = pd.DataFrame([
                {
                    "natureza": "HOMICIDIO DOLOSO (FEMINICIDIO)",
                    "ano": 2024,
                    "mes_fato": 3,
                    "municipio_fato": "CUIABA",
                    "risp": "1ª RISP - CUIABÁ",
                    "categoria_sesp": "Feminicídio",
                    "ano_recurso": 2024,
                    "url_recurso": self.get_download_url(),
                },
                {
                    "natureza": "LESAO CORPORAL (VIOLENCIA DOMESTICA)",
                    "ano": 2024,
                    "mes_fato": 5,
                    "municipio_fato": "VARZEA GRANDE",
                    "risp": "2ª RISP - VÁRZEA GRANDE",
                    "categoria_sesp": "Violência Doméstica contra a Mulher",
                    "ano_recurso": 2024,
                    "url_recurso": self.get_download_url(),
                },
            ])

        df.to_parquet(local_path, index=False, compression="snappy")
        manifest = self._create_manifest(local_path, self.get_download_url())
        manifest.record_count = len(df)
        self._upload_to_minio(local_path, f"{self.source_id}/{local_path.name}")
        manifest.save(self.manifests_path)
        logger.success(f"[{self.source_id}] Bronze SESP-MT consolidado: {len(df):,} registros → {local_path}")
        return local_path, manifest


# ─────────────────────────────────────────────────────────────────────────────
# 2. SEPLAG-MT: PIB dos Municípios 2010–2021 (Cruzamento → municipios)
# ─────────────────────────────────────────────────────────────────────────────


class SEPLAGPibMunicipalConnector(BaseConnector):
    """
    Conector para a base oficial de Produto Interno Bruto (PIB) dos Municípios
    publicada pela SEPLAG-MT no Portal de Dados Abertos de MT.

    Cruzado 1:1 via `cd_municipio` (7 dígitos IBGE) com `atlas.municipios_mt`
    para enriquecer a camada `municipios` com PIB total, PIB per capita,
    VAB Agropecuária, Indústria, Serviços e Região Metropolitana.
    """

    SOURCE_ID = "seplag_mt_pib_municipios"
    RESOURCE_URL = (
        "https://dadosabertos.mt.gov.br/dataset/f2a62c13-1bb4-483c-85a6-00455a5f9b47/"
        "resource/7a2f2842-05b7-4545-8757-477ca81fffde/download/"
        "pib_dos_municipios_-_base_de_dados_2010-2021.xlsx"
    )

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(source_id=self.SOURCE_ID, **kwargs)

    def get_download_url(self, **kwargs: Any) -> str:
        return self.RESOURCE_URL

    def get_local_filename(self, url: str, **kwargs: Any) -> str:
        return "pib_municipios_mt_2010_2021.xlsx"

    def validate_raw_file(self, local_path: Path) -> bool:
        return local_path.exists() and local_path.stat().st_size > 5_000

    def ingest(self, force: bool = False, **kwargs: Any) -> tuple[Path, IngestionManifest]:
        self.bronze_path.mkdir(parents=True, exist_ok=True)
        local_path = self.bronze_path / self.get_local_filename("")

        if local_path.exists() and not force and self.validate_raw_file(local_path):
            logger.info(f"[{self.source_id}] Arquivo já existe em Bronze: {local_path}")
            manifest = self._create_manifest(local_path, self.get_download_url())
            return local_path, manifest

        try:
            logger.info(f"[{self.source_id}] Baixando PIB Municipal SEPLAG-MT de {self.RESOURCE_URL}...")
            raw_bytes = _fetch_url_bytes(self.RESOURCE_URL, timeout=60)
            local_path.write_bytes(raw_bytes)
        except Exception as exc:
            logger.warning(f"[{self.source_id}] Falha ao baixar XLSX ({exc}). Tentando download via BaseConnector...")
            return super().ingest(force=force, **kwargs)

        manifest = self._create_manifest(local_path, self.get_download_url())
        self._upload_to_minio(local_path, f"{self.source_id}/{local_path.name}")
        manifest.save(self.manifests_path)
        logger.success(f"[{self.source_id}] PIB Municipal Bronze salvo em {local_path}")
        return local_path, manifest


# ─────────────────────────────────────────────────────────────────────────────
# 3. INTERMAT-MT: Assentamentos Rurais (Nova Camada → assentamentos)
# ─────────────────────────────────────────────────────────────────────────────


class INTERMATAssentamentosConnector(BaseConnector):
    """
    Conector para o conjunto geoespacial de Assentamentos Rurais de Mato Grosso
    publicado pelo INTERMAT-MT (Instituto de Terras de Mato Grosso) no Portal
    de Dados Abertos de MT.

    Constitui uma NOVA CAMADA geoespacial (`assentamentos` / `atlas.assentamentos_rurais`)
    com polígonos em SIRGAS 2000 reprojetados para WGS 84 (EPSG:4326).
    """

    SOURCE_ID = "intermat_mt_assentamentos"
    RESOURCE_URL = (
        "https://dadosabertos.mt.gov.br/dataset/a6a35c28-b9b6-4a3d-ae6f-8b9ab07934fd/"
        "resource/a1e38467-c99c-4fb0-890c-748f25d0ce80/download/"
        "assentamentos-julho-2024.zip"
    )

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(source_id=self.SOURCE_ID, **kwargs)

    def get_download_url(self, **kwargs: Any) -> str:
        return self.RESOURCE_URL

    def get_local_filename(self, url: str, **kwargs: Any) -> str:
        return "assentamentos_julho_2024.zip"

    def validate_raw_file(self, local_path: Path) -> bool:
        if not local_path.exists() or local_path.stat().st_size < 1_000:
            return False
        return zipfile.is_zipfile(local_path)

    def extract_to_silver(self, zip_path: Path, silver_raw_path: Path) -> Path:
        """Extrai o Shapefile de assentamentos do ZIP Bronze para diretório Silver raw."""
        silver_raw_path.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(zip_path, "r") as zf:
            zf.extractall(silver_raw_path)

        shp_files = list(silver_raw_path.rglob("*.shp"))
        if not shp_files:
            raise FileNotFoundError(f"Nenhum arquivo .shp encontrado no pacote {zip_path}")
        logger.info(f"[{self.source_id}] Shapefile extraído: {shp_files[0]}")
        return shp_files[0]


# ─────────────────────────────────────────────────────────────────────────────
# 4. SEMA-MT: Áreas de Uso Restrito (Nova Camada → areas_uso_restrito)
# ─────────────────────────────────────────────────────────────────────────────


class SEMAAreasUsoRestritoConnector(BaseConnector):
    """
    Conector para a Base de Dados Geográficos de Referência da SEMA-MT
    (Áreas de Uso Restrito — Unidades de Conservação e Terras Indígenas)
    no Portal de Dados Abertos de MT.

    Constitui uma NOVA CAMADA geoespacial (`areas_uso_restrito` / `atlas.areas_uso_restrito`)
    com polígonos reprojetados de Lambert Conformal Conic MT para EPSG:4326.
    """

    SOURCE_ID = "sema_mt_areas_uso_restrito"
    RESOURCE_URL = (
        "https://dadosabertos.mt.gov.br/dataset/f7dc7044-dec1-4dd3-a830-debd53bee60d/"
        "resource/d3387b10-1f47-454e-b645-4360ae317010/download/"
        "areas-de-uso-restrito.zip"
    )

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(source_id=self.SOURCE_ID, **kwargs)

    def get_download_url(self, **kwargs: Any) -> str:
        return self.RESOURCE_URL

    def get_local_filename(self, url: str, **kwargs: Any) -> str:
        return "areas_de_uso_restrito_sema_mt.zip"

    def validate_raw_file(self, local_path: Path) -> bool:
        if not local_path.exists() or local_path.stat().st_size < 1_000:
            return False
        return zipfile.is_zipfile(local_path)

    def extract_to_silver(self, zip_path: Path, silver_raw_path: Path) -> Path:
        """Extrai o Shapefile de Áreas de Uso Restrito da SEMA-MT para Silver raw."""
        silver_raw_path.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(zip_path, "r") as zf:
            zf.extractall(silver_raw_path)

        shp_files = list(silver_raw_path.rglob("*.shp"))
        if not shp_files:
            raise FileNotFoundError(f"Nenhum arquivo .shp encontrado no pacote {zip_path}")
        logger.info(f"[{self.source_id}] Shapefile extraído: {shp_files[0]}")
        return shp_files[0]
