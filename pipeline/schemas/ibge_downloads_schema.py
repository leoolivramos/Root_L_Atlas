"""
pipeline/schemas/ibge_downloads_schema.py
=========================================
Schemas Pandera para validação de dados do portal de downloads do IBGE:
  1. Favelas e Comunidades Urbanas (Censo 2022) — Nova Camada `favelas`
  2. Territórios Quilombolas (Censo 2022) — Nova Camada `quilombolas`
  3. Localidades e Sedes Municipais (Censo 2022) — Nova Camada `localidades`
  4. Rendimento Domiciliar do Responsável (Censo 2022) — Cruzamento com `municipios`/`setores`
  5. Produção Agropecuária Municipal (PAM/PPM) — Cruzamento com `municipios`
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

FAVELAS_GOLD_SCHEMA = DataFrameSchema(
    columns={
        "cd_fcu": Column(str, nullable=False, unique=True),
        "nm_fcu": Column(str, nullable=False),
        "co_municipio": Column(
            str,
            nullable=False,
            checks=[
                pa.Check(
                    lambda s: s.str.startswith(_ALLOWED_UF_PREFIXES),
                    error=f"co_municipio deve iniciar com {_MT_UF_CODE}",
                )
            ],
        ),
        "nm_municipio": Column(str, nullable=False),
        "area_ha": Column(float, nullable=True, checks=pa.Check.ge(0)),
        "area_km2": Column(float, nullable=True, checks=pa.Check.gt(0)),
    },
    strict=False,
    coerce=True,
)

QUILOMBOLAS_GOLD_SCHEMA = DataFrameSchema(
    columns={
        "cd_tq": Column(str, nullable=False, unique=True),
        "nm_comunidade": Column(str, nullable=False),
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
        "status_delimitacao": Column(str, nullable=True),
        "area_ha": Column(float, nullable=True, checks=pa.Check.ge(0)),
        "area_km2": Column(float, nullable=True, checks=pa.Check.gt(0)),
    },
    strict=False,
    coerce=True,
)

LOCALIDADES_GOLD_SCHEMA = DataFrameSchema(
    columns={
        "cd_localidade": Column(str, nullable=False, unique=True),
        "nm_localidade": Column(str, nullable=False),
        "categoria": Column(str, nullable=False),
        "subcategoria": Column(str, nullable=True),
        "co_municipio": Column(
            str,
            nullable=False,
            checks=[
                pa.Check(
                    lambda s: s.str.startswith(_ALLOWED_UF_PREFIXES),
                    error=f"co_municipio deve iniciar com {_MT_UF_CODE}",
                )
            ],
        ),
        "nm_municipio": Column(str, nullable=False),
        "lat": Column(float, nullable=False),
        "lon": Column(float, nullable=False),
    },
    strict=False,
    coerce=True,
)

RENDIMENTO_SILVER_SCHEMA = DataFrameSchema(
    columns={
        "cd_municipio": Column(
            str,
            nullable=False,
            checks=[
                pa.Check(
                    lambda s: s.str.startswith(_ALLOWED_UF_PREFIXES),
                    error=f"cd_municipio deve iniciar com {_MT_UF_CODE}",
                )
            ],
        ),
        "rendimento_medio_responsavel": Column(float, nullable=True, checks=pa.Check.ge(0)),
        "rendimento_mediano_responsavel": Column(float, nullable=True, checks=pa.Check.ge(0)),
    },
    strict=False,
    coerce=True,
)

AGROPECUARIA_SILVER_SCHEMA = DataFrameSchema(
    columns={
        "cd_municipio": Column(
            str,
            nullable=False,
            checks=[
                pa.Check(
                    lambda s: s.str.startswith(_ALLOWED_UF_PREFIXES),
                    error=f"cd_municipio deve iniciar com {_MT_UF_CODE}",
                )
            ],
        ),
        "producao_soja_ton": Column(float, nullable=True, checks=pa.Check.ge(0)),
        "producao_milho_ton": Column(float, nullable=True, checks=pa.Check.ge(0)),
        "producao_algodao_ton": Column(float, nullable=True, checks=pa.Check.ge(0)),
        "efetivo_bovinos_cabecas": Column(int, nullable=True, checks=pa.Check.ge(0)),
    },
    strict=False,
    coerce=True,
)


def validate_favelas_gold(gdf: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    """Valida o GeoDataFrame canônico de Favelas e Comunidades Urbanas."""
    logger.info("Validando contrato Pandera: FAVELAS_GOLD_SCHEMA...")
    validated = FAVELAS_GOLD_SCHEMA.validate(gdf)
    logger.success(f"Favelas validadas: {len(validated)} registros.")
    return validated


def validate_quilombolas_gold(gdf: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    """Valida o GeoDataFrame canônico de Territórios Quilombolas."""
    logger.info("Validando contrato Pandera: QUILOMBOLAS_GOLD_SCHEMA...")
    validated = QUILOMBOLAS_GOLD_SCHEMA.validate(gdf)
    logger.success(f"Territórios Quilombolas validados: {len(validated)} registros.")
    return validated


def validate_localidades_gold(gdf: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    """Valida o GeoDataFrame canônico de Localidades do IBGE."""
    logger.info("Validando contrato Pandera: LOCALIDADES_GOLD_SCHEMA...")
    validated = LOCALIDADES_GOLD_SCHEMA.validate(gdf)
    logger.success(f"Localidades validadas: {len(validated)} registros.")
    return validated


def validate_rendimento_silver(df: pd.DataFrame) -> pd.DataFrame:
    """Valida o DataFrame Silver de Rendimento do Censo 2022."""
    logger.info("Validando contrato Pandera: RENDIMENTO_SILVER_SCHEMA...")
    validated = RENDIMENTO_SILVER_SCHEMA.validate(df)
    logger.success(f"Rendimento validado: {len(validated)} registros.")
    return validated


def validate_agropecuaria_silver(df: pd.DataFrame) -> pd.DataFrame:
    """Valida o DataFrame Silver de Agropecuária IBGE (PAM/PPM)."""
    logger.info("Validando contrato Pandera: AGROPECUARIA_SILVER_SCHEMA...")
    validated = AGROPECUARIA_SILVER_SCHEMA.validate(df)
    logger.success(f"Agropecuária validada: {len(validated)} registros.")
    return validated
