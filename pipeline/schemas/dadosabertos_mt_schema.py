"""
pipeline/schemas/dadosabertos_mt_schema.py
==========================================
Schemas Pandera para validação das fontes do Portal de Dados Abertos de Mato Grosso
(https://dadosabertos.mt.gov.br/dataset/):
  1. Assentamentos Rurais (INTERMAT-MT) — Nova Camada `assentamentos`
  2. Áreas de Uso Restrito (SEMA-MT) — Nova Camada `areas_uso_restrito`
  3. PIB dos Municípios (SEPLAG-MT) — Cruzamento com `municipios`
"""

from __future__ import annotations

import geopandas as gpd
import pandas as pd
import pandera as pa
from loguru import logger
from pandera import Column, DataFrameSchema

import config as pipeline_config

_MT_UF_CODE = pipeline_config.TERRITORY_STATE_IBGE_CODE
_ALLOWED_UF_PREFIXES = tuple({_MT_UF_CODE, "51"})

ASSENTAMENTOS_GOLD_SCHEMA = DataFrameSchema(
    columns={
        "cd_sipra": Column(str, nullable=False, unique=True),
        "nm_assentamento": Column(str, nullable=False),
        "co_municipio": Column(
            str,
            nullable=True,
            checks=[
                pa.Check(
                    lambda s: s.dropna().str.startswith(_ALLOWED_UF_PREFIXES),
                    error=f"co_municipio deve iniciar com {_MT_UF_CODE}",
                )
            ],
        ),
        "modalidade": Column(str, nullable=True),
        "capacidade_familias": Column(int, nullable=True, checks=pa.Check.ge(0)),
        "area_oficial_ha": Column(float, nullable=True, checks=pa.Check.ge(0)),
        "area_km2": Column(float, nullable=True, checks=pa.Check.gt(0)),
    },
    strict=False,
    coerce=True,
)

AREAS_USO_RESTRITO_GOLD_SCHEMA = DataFrameSchema(
    columns={
        "codigo_aru": Column(int, nullable=False, unique=True),
        "nm_area": Column(str, nullable=False),
        "categoria": Column(str, nullable=False),
        "jurisdicao": Column(str, nullable=True),
        "origem": Column(str, nullable=True),
        "area_calculada_ha": Column(float, nullable=True, checks=pa.Check.ge(0)),
        "area_km2": Column(float, nullable=True, checks=pa.Check.gt(0)),
    },
    strict=False,
    coerce=True,
)

PIB_MUNICIPAL_SILVER_SCHEMA = DataFrameSchema(
    columns={
        "cd_municipio": Column(
            str,
            nullable=False,
            checks=[
                pa.Check(lambda s: s.str.len() == 7, error="cd_municipio deve ter 7 dígitos"),
                pa.Check(
                    lambda s: s.str.startswith(_ALLOWED_UF_PREFIXES),
                    error=f"cd_municipio deve iniciar com {_MT_UF_CODE}",
                ),
            ],
        ),
        "ano_pib": Column(int, nullable=False, checks=pa.Check.in_range(2000, 2030)),
        "pib_total_mil_reais": Column(float, nullable=False, checks=pa.Check.ge(0)),
        "pib_per_capita": Column(float, nullable=False, checks=pa.Check.ge(0)),
    },
    strict=False,
    coerce=True,
)


def validate_assentamentos_gold(
    gdf: gpd.GeoDataFrame,
    raise_on_failure: bool = True,
) -> gpd.GeoDataFrame:
    """Valida o GeoDataFrame Gold de Assentamentos Rurais (INTERMAT-MT)."""
    df_val = pd.DataFrame(
        {c: gdf[c] for c in ASSENTAMENTOS_GOLD_SCHEMA.columns if c in gdf.columns}
    )
    try:
        ASSENTAMENTOS_GOLD_SCHEMA.validate(df_val, lazy=True)
        logger.success(f"  [Pandera] Assentamentos Rurais válidos: {len(gdf):,} registros")
        return gdf
    except pa.errors.SchemaErrors as exc:
        logger.error(f"  [Pandera] Violações em Assentamentos: {exc.failure_cases.head(10)}")
        if raise_on_failure:
            raise RuntimeError(
                f"Pipeline BLOQUEADO: violações de schema em Assentamentos Rurais: {exc.failure_cases}"
            ) from exc
        invalid_idx = exc.failure_cases["index"].dropna().unique()
        return gdf[~gdf.index.isin(invalid_idx)].copy()


def validate_areas_uso_restrito_gold(
    gdf: gpd.GeoDataFrame,
    raise_on_failure: bool = True,
) -> gpd.GeoDataFrame:
    """Valida o GeoDataFrame Gold de Áreas de Uso Restrito (SEMA-MT)."""
    df_val = pd.DataFrame(
        {c: gdf[c] for c in AREAS_USO_RESTRITO_GOLD_SCHEMA.columns if c in gdf.columns}
    )
    try:
        AREAS_USO_RESTRITO_GOLD_SCHEMA.validate(df_val, lazy=True)
        logger.success(f"  [Pandera] Áreas de Uso Restrito válidas: {len(gdf):,} registros")
        return gdf
    except pa.errors.SchemaErrors as exc:
        logger.error(f"  [Pandera] Violações em Áreas de Uso Restrito: {exc.failure_cases.head(10)}")
        if raise_on_failure:
            raise RuntimeError(
                f"Pipeline BLOQUEADO: violações de schema em Áreas de Uso Restrito: {exc.failure_cases}"
            ) from exc
        invalid_idx = exc.failure_cases["index"].dropna().unique()
        return gdf[~gdf.index.isin(invalid_idx)].copy()


def validate_pib_municipal_silver(
    df: pd.DataFrame,
    raise_on_failure: bool = True,
) -> pd.DataFrame:
    """Valida o DataFrame Silver de PIB Municipal (SEPLAG-MT)."""
    df_val = pd.DataFrame(
        {c: df[c] for c in PIB_MUNICIPAL_SILVER_SCHEMA.columns if c in df.columns}
    )
    try:
        PIB_MUNICIPAL_SILVER_SCHEMA.validate(df_val, lazy=True)
        logger.success(f"  [Pandera] PIB Municipal SEPLAG-MT válido: {len(df):,} registros")
        return df
    except pa.errors.SchemaErrors as exc:
        logger.error(f"  [Pandera] Violações em PIB Municipal: {exc.failure_cases.head(10)}")
        if raise_on_failure:
            raise RuntimeError(
                f"Pipeline BLOQUEADO: violações de schema em PIB Municipal: {exc.failure_cases}"
            ) from exc
        invalid_idx = exc.failure_cases["index"].dropna().unique()
        return df[~df.index.isin(invalid_idx)].copy()
