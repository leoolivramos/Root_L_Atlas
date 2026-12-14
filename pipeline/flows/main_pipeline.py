"""
pipeline/flows/main_pipeline.py
==================================
Fluxo principal de orquestração — Prefect 3.

Orquestra o pipeline completo de Mato Grosso (MT) com governança ADR-006:
  1. Território & Setores (IBGE 2022)
  2. Educação (INEP Censo Escolar)
  3. Acessibilidade Educacional (Métricas Euclidianas)
  4. Saúde (DATASUS CNES)
  5. Infraestrutura & Mobilidade (OpenStreetMap / Geofabrik)
  6. Meio Ambiente — Focos de Calor (INPE BDQueimadas)
  7. Portal de Dados Abertos MT (SEPLAG PIB, INTERMAT, SEMA, SESP) & IBGE Downloads

Nota de governança (ADR-006): conectores sintéticos (SINESP/MapBiomas placeholder)
são ignorados no fluxo padrão e só executam mediante ALLOW_SYNTHETIC_SOURCES=true.
"""

from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

# Garante que a raiz do pipeline (/app) esteja no sys.path
PIPELINE_ROOT = Path(__file__).resolve().parent.parent
if str(PIPELINE_ROOT) not in sys.path:
    sys.path.insert(0, str(PIPELINE_ROOT))

import typer
from loguru import logger

import config as pipeline_config

pipeline_config.configure_pipeline_logging()

try:
    from prefect import flow, task
    from prefect.artifacts import create_markdown_artifact
    try:
        # Prefect 3
        from prefect.task_runners import ThreadPoolTaskRunner as _AtlasTaskRunner
    except ImportError:
        # Fallback compatível com Prefect 2
        from prefect.task_runners import ConcurrentTaskRunner as _AtlasTaskRunner
    PREFECT_AVAILABLE = True
except ImportError:
    PREFECT_AVAILABLE = False
    def flow(func=None, **kwargs):
        return func if func else lambda f: f
    def task(func=None, **kwargs):
        return func if func else lambda f: f
    class _AtlasTaskRunner:
        pass

# ─────────────────────────────────────────────────────────────────────────────
# Configuração de paths e ambiente (.env)
# ─────────────────────────────────────────────────────────────────────────────

LAKEHOUSE = pipeline_config.LAKEHOUSE_PATH
BRONZE = LAKEHOUSE / "bronze"
SILVER = LAKEHOUSE / "silver"
GOLD   = LAKEHOUSE / "gold"

DATABASE_URL = pipeline_config.DATABASE_URL
TERRITORY_STATE_IBGE_CODE = pipeline_config.TERRITORY_STATE_IBGE_CODE


def _minio_kwargs() -> dict[str, object]:
    """Argumentos de configuração do MinIO lidos do .env."""
    return {
        "minio_endpoint": pipeline_config.MINIO_ENDPOINT,
        "minio_access_key": pipeline_config.MINIO_ACCESS_KEY,
        "minio_secret_key": pipeline_config.MINIO_SECRET_KEY,
        "minio_bucket": pipeline_config.MINIO_BUCKET_BRONZE,
        "minio_secure": pipeline_config.MINIO_SECURE,
    }


# ─────────────────────────────────────────────────────────────────────────────
# Tasks de Ingestão Bronze
# ─────────────────────────────────────────────────────────────────────────────

@task(name="ingest-ibge-setores", retries=3, retry_delay_seconds=60)
def task_ingest_ibge() -> Path:
    """Download da Malha de Setores Censitários do IBGE."""
    from connectors.ibge_connector import IBGESetoresConnector

    connector = IBGESetoresConnector(
        bronze_base_path=str(BRONZE),
        **_minio_kwargs(),
    )
    local_path, manifest = connector.ingest()
    logger.info(f"IBGE Bronze: {local_path} | SHA256: {manifest.file_hash[:12]}...")
    return local_path


@task(name="ingest-inep-escolas", retries=3, retry_delay_seconds=60)
def task_ingest_inep(year: int = 2024) -> Path:
    """Download dos Microdados do Censo Escolar — INEP."""
    from connectors.inep_connector import INEPCensoEscolarConnector

    connector = INEPCensoEscolarConnector(
        year=year,
        bronze_base_path=str(BRONZE),
        **_minio_kwargs(),
    )
    local_path, manifest = connector.ingest()
    logger.info(f"INEP Bronze: {local_path} | SHA256: {manifest.file_hash[:12]}...")
    return local_path


@task(name="ingest-datasus-cnes", retries=3, retry_delay_seconds=60)
def task_ingest_cnes() -> Path:
    """Download dos Estabelecimentos de Saúde — DATASUS CNES."""
    from connectors.datasus_connector import DATASUSCNESConnector

    connector = DATASUSCNESConnector(
        bronze_base_path=str(BRONZE),
        **_minio_kwargs(),
    )
    local_path, manifest = connector.ingest()
    logger.info(f"DATASUS Bronze: {local_path} | Registros: {manifest.record_count}")
    return local_path


@task(name="ingest-osm-malha", retries=3, retry_delay_seconds=60)
def task_ingest_osm() -> Path:
    """Download do extrato OpenStreetMap (Geofabrik)."""
    from connectors.osm_connector import OSMConnector

    connector = OSMConnector(
        bronze_base_path=str(BRONZE),
        **_minio_kwargs(),
    )
    local_path, manifest = connector.ingest()
    logger.info(f"OSM Bronze: {local_path} | SHA256: {manifest.file_hash[:12]}...")
    return local_path


@task(name="ingest-inpe-queimadas", retries=3, retry_delay_seconds=60)
def task_ingest_inpe_queimadas(months: list[str] | None = None) -> list[Path]:
    """Baixa focos mensais do INPE já filtrados para Mato Grosso."""
    from connectors.inpe_connector import INPEQueimadasConnector

    connector = INPEQueimadasConnector(
        bronze_base_path=str(BRONZE),
        **_minio_kwargs(),
    )
    results = connector.ingest(months=months)
    paths = [path for path, _ in results]
    if not paths:
        raise RuntimeError("Nenhum arquivo mensal de queimadas do INPE foi ingerido.")
    logger.info(f"INPE Queimadas Bronze: {len(paths)} arquivo(s)")
    return paths


@task(name="ingest-sinesp-seguranca", retries=3, retry_delay_seconds=60)
def task_ingest_sinesp(municipios_parquet: Path | None = None) -> Path:
    """Ingestão de estatísticas municipais de segurança pública — SINESP."""
    from connectors.sinesp_connector import SINESPConnector

    connector = SINESPConnector(
        bronze_base_path=str(BRONZE),
        **_minio_kwargs(),
    )
    local_path, manifest = connector.ingest(municipios_parquet=municipios_parquet)
    logger.info(f"SINESP Bronze: {local_path} | Registros: {manifest.record_count}")
    return local_path


@task(name="ingest-mapbiomas-cobertura", retries=3, retry_delay_seconds=60)
def task_ingest_mapbiomas(municipios_parquet: Path | None = None) -> Path:
    """Ingestão de dados de cobertura do solo — MapBiomas Coleção 11."""
    from connectors.mapbiomas_connector import MapBiomasConnector

    connector = MapBiomasConnector(
        bronze_base_path=str(BRONZE),
        **_minio_kwargs(),
    )
    local_path, manifest = connector.ingest(municipios_parquet=municipios_parquet)
    logger.info(f"MapBiomas Bronze: {local_path} | Registros: {manifest.record_count}")
    return local_path


@task(name="ingest-sesp-violencia", retries=3, retry_delay_seconds=60)
def task_ingest_sesp_violencia() -> Path:
    """Ingestão de ocorrências de violência contra a mulher — SESP-MT (Dados Abertos MT)."""
    from connectors.dadosabertos_mt_connector import SESPViolenciaMulherConnector

    connector = SESPViolenciaMulherConnector(
        bronze_base_path=str(BRONZE),
        **_minio_kwargs(),
    )
    local_path, manifest = connector.ingest()
    logger.info(f"SESP-MT Bronze: {local_path} | Registros: {manifest.record_count}")
    return local_path


@task(name="ingest-seplag-pib", retries=3, retry_delay_seconds=60)
def task_ingest_seplag_pib() -> Path:
    """Ingestão do PIB dos Municípios de Mato Grosso — SEPLAG-MT (Dados Abertos MT)."""
    from connectors.dadosabertos_mt_connector import SEPLAGPibMunicipalConnector

    connector = SEPLAGPibMunicipalConnector(
        bronze_base_path=str(BRONZE),
        **_minio_kwargs(),
    )
    local_path, manifest = connector.ingest()
    logger.info(f"SEPLAG-MT PIB Bronze: {local_path} | SHA256: {manifest.file_hash[:12]}...")
    return local_path


@task(name="ingest-intermat-assentamentos", retries=3, retry_delay_seconds=60)
def task_ingest_intermat_assentamentos() -> Path:
    """Ingestão de Assentamentos Rurais — INTERMAT-MT (Dados Abertos MT)."""
    from connectors.dadosabertos_mt_connector import INTERMATAssentamentosConnector

    connector = INTERMATAssentamentosConnector(
        bronze_base_path=str(BRONZE),
        **_minio_kwargs(),
    )
    local_path, manifest = connector.ingest()
    logger.info(f"INTERMAT-MT Assentamentos Bronze: {local_path} | SHA256: {manifest.file_hash[:12]}...")
    return local_path


@task(name="ingest-sema-areas-restritas", retries=3, retry_delay_seconds=60)
def task_ingest_sema_areas_restritas() -> Path:
    """Ingestão de Áreas de Uso Restrito — SEMA-MT (Dados Abertos MT)."""
    from connectors.dadosabertos_mt_connector import SEMAAreasUsoRestritoConnector

    connector = SEMAAreasUsoRestritoConnector(
        bronze_base_path=str(BRONZE),
        **_minio_kwargs(),
    )
    local_path, manifest = connector.ingest()
    logger.info(f"SEMA-MT Áreas Restritas Bronze: {local_path} | SHA256: {manifest.file_hash[:12]}...")
    return local_path


@task(name="ingest-ibge-favelas", retries=3, retry_delay_seconds=60)
def task_ingest_ibge_favelas() -> Path:
    """Ingestão de Favelas e Comunidades Urbanas (Censo 2022) do IBGE."""
    from connectors.ibge_downloads_connector import IBGEFavelasConnector

    connector = IBGEFavelasConnector(bronze_base_path=str(BRONZE), **_minio_kwargs())
    manifest = connector.extract_sync()
    logger.info(f"IBGE Favelas Bronze: {manifest.local_path} | SHA256: {manifest.file_hash[:12]}...")
    return Path(manifest.local_path)


@task(name="ingest-ibge-quilombolas", retries=3, retry_delay_seconds=60)
def task_ingest_ibge_quilombolas() -> Path:
    """Ingestão de Territórios Quilombolas Delimitados (Censo 2022) do IBGE."""
    from connectors.ibge_downloads_connector import IBGEQuilombolasConnector

    connector = IBGEQuilombolasConnector(bronze_base_path=str(BRONZE), **_minio_kwargs())
    manifest = connector.extract_sync()
    logger.info(f"IBGE Quilombolas Bronze: {manifest.local_path} | SHA256: {manifest.file_hash[:12]}...")
    return Path(manifest.local_path)


@task(name="ingest-ibge-localidades", retries=3, retry_delay_seconds=60)
def task_ingest_ibge_localidades() -> Path:
    """Ingestão de Localidades e Sedes Municipais (2022) do IBGE."""
    from connectors.ibge_downloads_connector import IBGELocalidadesConnector

    connector = IBGELocalidadesConnector(bronze_base_path=str(BRONZE), **_minio_kwargs())
    manifest = connector.extract_sync()
    logger.info(f"IBGE Localidades Bronze: {manifest.local_path} | SHA256: {manifest.file_hash[:12]}...")
    return Path(manifest.local_path)


@task(name="ingest-ibge-rendimento", retries=3, retry_delay_seconds=60)
def task_ingest_ibge_rendimento() -> Path:
    """Ingestão de Rendimento do Responsável (Censo 2022) do IBGE."""
    from connectors.ibge_downloads_connector import IBGERendimentoConnector

    connector = IBGERendimentoConnector(bronze_base_path=str(BRONZE), **_minio_kwargs())
    manifest = connector.extract_sync()
    logger.info(f"IBGE Rendimento Bronze: {manifest.local_path} | SHA256: {manifest.file_hash[:12]}...")
    return Path(manifest.local_path)


@task(name="ingest-ibge-agropecuaria", retries=3, retry_delay_seconds=60)
def task_ingest_ibge_agropecuaria() -> Path:
    """Ingestão de Produção Agropecuária (PAM/PPM) do IBGE."""
    from connectors.ibge_downloads_connector import IBGEAgropecuariaConnector

    connector = IBGEAgropecuariaConnector(bronze_base_path=str(BRONZE), **_minio_kwargs())
    manifest = connector.extract_sync()
    logger.info(f"IBGE Agropecuária Bronze: {manifest.local_path} | SHA256: {manifest.file_hash[:12]}...")
    return Path(manifest.local_path)


# ─────────────────────────────────────────────────────────────────────────────
# Tasks de Transformação Silver
# ─────────────────────────────────────────────────────────────────────────────

@task(name="ibge-bronze-to-silver")
def task_ibge_to_silver(zip_path: Path) -> Path:
    """Extrai e transforma dados IBGE para Silver."""
    from connectors.ibge_connector import IBGESetoresConnector
    from transforms.bronze_to_silver import ibge_setores_to_silver

    connector = IBGESetoresConnector(bronze_base_path=str(BRONZE))
    extracted = connector.extract_to_silver(
        zip_path=zip_path,
        silver_path=SILVER / "ibge" / "raw",
    )
    return ibge_setores_to_silver(
        raw_path=extracted,
        silver_path=SILVER / "setores_censitarios",
        uf_filter=TERRITORY_STATE_IBGE_CODE,
    )


@task(name="inep-bronze-to-silver")
def task_inep_to_silver(zip_path: Path) -> Path:
    """Extrai e transforma dados INEP para Silver."""
    from connectors.inep_connector import INEPCensoEscolarConnector
    from transforms.bronze_to_silver import inep_escolas_to_silver

    connector = INEPCensoEscolarConnector(bronze_base_path=str(BRONZE))
    csv_path = connector.extract_escola_csv(
        zip_path=zip_path,
        silver_path=SILVER / "inep" / "raw",
    )
    return inep_escolas_to_silver(
        csv_path=csv_path,
        silver_path=SILVER / "escolas",
    )


@task(name="cnes-bronze-to-silver")
def task_cnes_to_silver(parquet_path: Path, setores_silver: Path | None = None) -> Path:
    """Transforma dados CNES/DATASUS para Silver."""
    from transforms.bronze_to_silver import datasus_cnes_to_silver
    return datasus_cnes_to_silver(
        parquet_path=parquet_path,
        silver_path=SILVER / "saude",
        setores_path=setores_silver,
    )


@task(name="osm-bronze-to-silver")
def task_osm_to_silver(pbf_path: Path) -> Path:
    """Extrai e filtra a malha viária de MT do OSM."""
    from connectors.osm_connector import OSMConnector
    from transforms.bronze_to_silver import osm_highways_to_silver

    connector = OSMConnector(bronze_base_path=str(BRONZE))
    filtered_pbf = connector.extract_mt_roads(
        pbf_path=pbf_path,
        silver_path=SILVER / "osm",
    )
    geojson_path = SILVER / "osm" / "highways_mt.geojson"
    needs_conversion = not geojson_path.exists()
    if not needs_conversion:
        try:
            with geojson_path.open(encoding="utf-8") as geojson_file:
                needs_conversion = not bool(json.load(geojson_file).get("features"))
        except (OSError, ValueError, AttributeError):
            needs_conversion = True
    if needs_conversion:
        connector.convert_to_geojson(filtered_pbf, geojson_path)

    return osm_highways_to_silver(
        geojson_path=geojson_path,
        silver_path=SILVER / "osm",
    )


@task(name="sinesp-bronze-to-silver")
def task_sinesp_to_silver(csv_path: Path, sesp_silver_path: Path | None = None) -> Path:
    """Transforma dados SINESP para Silver e integra série oficial SESP-MT."""
    from transforms.bronze_to_silver import sinesp_to_silver
    return sinesp_to_silver(
        csv_path=csv_path,
        silver_path=SILVER / "seguranca",
        sesp_silver_path=sesp_silver_path,
    )


@task(name="sesp-violencia-bronze-to-silver")
def task_sesp_violencia_to_silver(raw_path: Path, municipios_parquet: Path | None = None) -> Path:
    """Transforma dados SESP-MT (Violência contra a Mulher) para Silver."""
    from transforms.bronze_to_silver import sesp_violencia_to_silver
    return sesp_violencia_to_silver(
        raw_path=raw_path,
        silver_path=SILVER / "seguranca",
        municipios_parquet=municipios_parquet,
    )


@task(name="seplag-pib-bronze-to-silver")
def task_seplag_pib_to_silver(xlsx_path: Path) -> Path:
    """Transforma dados de PIB Municipal da SEPLAG-MT para Silver."""
    from transforms.bronze_to_silver import seplag_pib_to_silver
    return seplag_pib_to_silver(
        xlsx_path=xlsx_path,
        silver_path=SILVER / "economia",
    )


@task(name="intermat-assentamentos-bronze-to-silver")
def task_intermat_assentamentos_to_silver(zip_path: Path) -> Path:
    """Extrai e transforma Shapefile de Assentamentos Rurais do INTERMAT-MT para Silver."""
    from connectors.dadosabertos_mt_connector import INTERMATAssentamentosConnector
    from transforms.bronze_to_silver import intermat_assentamentos_to_silver

    connector = INTERMATAssentamentosConnector(bronze_base_path=str(BRONZE))
    shp_path = connector.extract_to_silver(
        zip_path=zip_path,
        silver_raw_path=SILVER / "intermat" / "raw",
    )
    return intermat_assentamentos_to_silver(
        raw_path=shp_path,
        silver_path=SILVER / "territorio",
    )


@task(name="sema-areas-restritas-bronze-to-silver")
def task_sema_areas_restritas_to_silver(zip_path: Path) -> Path:
    """Extrai e transforma Shapefile de Áreas de Uso Restrito da SEMA-MT para Silver."""
    from connectors.dadosabertos_mt_connector import SEMAAreasUsoRestritoConnector
    from transforms.bronze_to_silver import sema_areas_restritas_to_silver

    connector = SEMAAreasUsoRestritoConnector(bronze_base_path=str(BRONZE))
    shp_path = connector.extract_to_silver(
        zip_path=zip_path,
        silver_raw_path=SILVER / "sema" / "raw",
    )
    return sema_areas_restritas_to_silver(
        raw_path=shp_path,
        silver_path=SILVER / "meio_ambiente",
    )


@task(name="mapbiomas-bronze-to-silver")
def task_mapbiomas_to_silver(parquet_path: Path) -> Path:
    """Transforma dados MapBiomas para Silver."""
    from transforms.bronze_to_silver import mapbiomas_to_silver
    return mapbiomas_to_silver(
        parquet_path=parquet_path,
        silver_path=SILVER / "meio_ambiente",
    )


@task(name="ibge-favelas-bronze-to-silver")
def task_ibge_favelas_to_silver(zip_path: Path) -> Path:
    """Transforma polígonos de Favelas e Comunidades Urbanas (Censo 2022) para Silver."""
    from transforms.bronze_to_silver import ibge_favelas_to_silver
    return ibge_favelas_to_silver(
        zip_path=zip_path,
        silver_path=SILVER / "sociedade",
    )


@task(name="ibge-quilombolas-bronze-to-silver")
def task_ibge_quilombolas_to_silver(zip_path: Path) -> Path:
    """Transforma Territórios Quilombolas Delimitados (Censo 2022) para Silver."""
    from transforms.bronze_to_silver import ibge_quilombolas_to_silver
    return ibge_quilombolas_to_silver(
        zip_path=zip_path,
        silver_path=SILVER / "sociedade",
    )


@task(name="ibge-localidades-bronze-to-silver")
def task_ibge_localidades_to_silver(zip_path: Path) -> Path:
    """Transforma Localidades e Sedes Municipais (IBGE 2022) para Silver."""
    from transforms.bronze_to_silver import ibge_localidades_to_silver
    return ibge_localidades_to_silver(
        zip_path=zip_path,
        silver_path=SILVER / "territorio",
    )


@task(name="ibge-rendimento-bronze-to-silver")
def task_ibge_rendimento_to_silver(zip_or_csv_path: Path) -> Path:
    """Transforma Agregados de Rendimento do Responsável (Censo 2022) para Silver."""
    from transforms.bronze_to_silver import ibge_rendimento_to_silver
    return ibge_rendimento_to_silver(
        zip_or_csv_path=zip_or_csv_path,
        silver_path=SILVER / "socioeconomia",
    )


@task(name="ibge-agropecuaria-bronze-to-silver")
def task_ibge_agropecuaria_to_silver(bronze_dir: Path) -> Path:
    """Transforma estatísticas da PAM e PPM (IBGE) para Silver."""
    from transforms.bronze_to_silver import ibge_agropecuaria_to_silver
    return ibge_agropecuaria_to_silver(
        bronze_dir=bronze_dir,
        silver_path=SILVER / "agropecuaria",
    )


# ─────────────────────────────────────────────────────────────────────────────
# Tasks de Transformação Gold
# ─────────────────────────────────────────────────────────────────────────────

@task(name="setores-silver-to-gold")
def task_setores_to_gold(silver_parquet: Path) -> Path:
    """Transforma setores Silver → Gold (e gera municípios)."""
    from transforms.silver_to_gold import setores_to_gold
    return setores_to_gold(
        silver_path=silver_parquet,
        gold_path=GOLD / "territorio",
    )


@task(name="enrich-municipios-pib-gold")
def task_enrich_municipios_pib(municipios_gold: Path, pib_silver: Path) -> Path:
    """Enriquece municípios Gold com PIB e VAB setorial da SEPLAG-MT."""
    from transforms.silver_to_gold import enrich_municipios_with_pib
    return enrich_municipios_with_pib(
        municipios_gold_path=municipios_gold,
        pib_silver_path=pib_silver,
    )


@task(name="assentamentos-silver-to-gold")
def task_assentamentos_to_gold(silver_parquet: Path, municipios_gold: Path) -> Path:
    """Transforma Assentamentos Rurais Silver → Gold."""
    from transforms.silver_to_gold import assentamentos_to_gold
    return assentamentos_to_gold(
        silver_path=silver_parquet,
        gold_path=GOLD / "territorio",
        municipios_gold_path=municipios_gold,
    )


@task(name="areas-restritas-silver-to-gold")
def task_areas_restritas_to_gold(silver_parquet: Path, municipios_gold: Path) -> Path:
    """Transforma Áreas de Uso Restrito Silver → Gold."""
    from transforms.silver_to_gold import areas_restritas_to_gold
    return areas_restritas_to_gold(
        silver_path=silver_parquet,
        gold_path=GOLD / "meio_ambiente",
        municipios_gold_path=municipios_gold,
    )


@task(name="escolas-silver-to-gold")
def task_escolas_to_gold(silver_parquet: Path, setores_gold: Path) -> Path:
    """Transforma escolas Silver → Gold (com spatial join setor)."""
    from transforms.silver_to_gold import escolas_to_gold
    return escolas_to_gold(
        silver_path=silver_parquet,
        gold_path=GOLD / "infraestrutura_educacional",
        setores_gold_path=setores_gold,
    )


@task(name="calcular-acessibilidade")
def task_acessibilidade(setores_gold: Path, escolas_gold: Path) -> Path:
    """Calcula métricas de acessibilidade educacional."""
    from transforms.silver_to_gold import compute_accessibility_euclidean
    return compute_accessibility_euclidean(
        setores_gold_path=setores_gold,
        escolas_gold_path=escolas_gold,
        gold_path=GOLD / "acessibilidade",
    )


@task(name="cnes-silver-to-gold")
def task_cnes_to_gold(silver_parquet: Path, setores_gold: Path) -> Path:
    """Transforma CNES Silver → Gold."""
    from transforms.silver_to_gold import cnes_to_gold
    return cnes_to_gold(
        silver_path=silver_parquet,
        gold_path=GOLD / "saude",
        setores_gold_path=setores_gold,
    )


@task(name="osm-silver-to-gold")
def task_osm_to_gold(silver_parquet: Path) -> Path:
    """Transforma malha viária Silver → Gold."""
    from transforms.silver_to_gold import osm_to_gold
    return osm_to_gold(
        silver_path=silver_parquet,
        gold_path=GOLD / "infraestrutura",
    )


@task(name="sinesp-silver-to-gold")
def task_sinesp_to_gold(silver_parquet: Path, municipios_gold: Path) -> Path:
    """Transforma SINESP Silver → Gold (com polígono municipal)."""
    from transforms.silver_to_gold import sinesp_to_gold
    return sinesp_to_gold(
        silver_path=silver_parquet,
        gold_path=GOLD / "seguranca",
        municipios_gold_path=municipios_gold,
    )


@task(name="mapbiomas-silver-to-gold")
def task_mapbiomas_to_gold(silver_parquet: Path) -> Path:
    """Transforma MapBiomas Silver → Gold."""
    from transforms.silver_to_gold import mapbiomas_to_gold
    return mapbiomas_to_gold(
        silver_path=silver_parquet,
        gold_path=GOLD / "meio_ambiente",
    )


@task(name="inpe-queimadas-bronze-to-silver")
def task_inpe_queimadas_to_silver(csv_paths: list[Path]) -> Path:
    """Consolida os arquivos mensais de queimadas em Silver."""
    from transforms.bronze_to_silver import inpe_queimadas_to_silver
    return inpe_queimadas_to_silver(csv_paths, SILVER / "meio_ambiente")


@task(name="inpe-queimadas-silver-to-gold")
def task_inpe_queimadas_to_gold(silver_parquet: Path, municipios_gold: Path) -> tuple[Path, Path]:
    """Gera focos pontuais e resumo municipal Gold."""
    from transforms.silver_to_gold import inpe_queimadas_to_gold
    return inpe_queimadas_to_gold(
        silver_path=silver_parquet,
        gold_path=GOLD / "meio_ambiente",
        municipios_parquet=municipios_gold,
    )


# ─────────────────────────────────────────────────────────────────────────────
# Tasks de Carga PostGIS
# ─────────────────────────────────────────────────────────────────────────────

@task(name="load-setores-postgis")
def task_load_setores(gold_parquet: Path) -> int:
    """Carrega setores censitários e municípios no PostGIS."""
    from loaders.postgis_loader import load_geoparquet_to_postgis

    municipios_parquet = gold_parquet.parent / "municipios_mt.parquet"
    if municipios_parquet.exists():
        load_geoparquet_to_postgis(
            parquet_path=municipios_parquet,
            table_name="municipios_mt",
            pk_column="cd_municipio",
            database_url=DATABASE_URL,
            if_exists="upsert",
        )

    return load_geoparquet_to_postgis(
        parquet_path=gold_parquet,
        table_name="setores_censitarios",
        pk_column="cd_setor",
        database_url=DATABASE_URL,
        if_exists="upsert",
    )


@task(name="load-escolas-postgis")
def task_load_escolas(gold_parquet: Path) -> int:
    """Carrega escolas no PostGIS."""
    from loaders.postgis_loader import load_geoparquet_to_postgis
    return load_geoparquet_to_postgis(
        parquet_path=gold_parquet,
        table_name="escolas",
        pk_column="co_entidade",
        database_url=DATABASE_URL,
        if_exists="upsert",
    )


@task(name="load-acessibilidade-postgis")
def task_load_acessibilidade(parquet_path: Path) -> int:
    """Carrega métricas de acessibilidade no PostGIS."""
    from loaders.postgis_loader import load_accessibility_to_postgis
    return load_accessibility_to_postgis(
        parquet_path=parquet_path,
        database_url=DATABASE_URL,
    )


@task(name="load-cnes-postgis")
def task_load_cnes(gold_parquet: Path) -> int:
    """Carrega estabelecimentos de saúde no PostGIS."""
    from loaders.postgis_loader import load_geoparquet_to_postgis
    return load_geoparquet_to_postgis(
        parquet_path=gold_parquet,
        table_name="estabelecimentos_saude",
        pk_column="co_cnes",
        database_url=DATABASE_URL,
        if_exists="replace",
        chunksize=10_000,
    )


@task(name="load-osm-postgis")
def task_load_osm(gold_parquet: Path) -> int:
    """Carrega malha viária no PostGIS."""
    from loaders.postgis_loader import load_geoparquet_to_postgis
    return load_geoparquet_to_postgis(
        parquet_path=gold_parquet,
        table_name="malha_viaria_osm",
        pk_column="osm_id",
        database_url=DATABASE_URL,
        if_exists="replace",
        chunksize=10_000,
    )


@task(name="load-sinesp-postgis")
def task_load_sinesp(gold_parquet: Path) -> int:
    """Carrega ocorrências de segurança no PostGIS."""
    from loaders.postgis_loader import load_geoparquet_to_postgis
    return load_geoparquet_to_postgis(
        parquet_path=gold_parquet,
        table_name="ocorrencias_seguranca",
        pk_column="id",
        database_url=DATABASE_URL,
        if_exists="replace",
    )


@task(name="load-mapbiomas-postgis")
def task_load_mapbiomas(gold_parquet: Path) -> int:
    """Carrega cobertura do solo no PostGIS."""
    from loaders.postgis_loader import load_geoparquet_to_postgis
    return load_geoparquet_to_postgis(
        parquet_path=gold_parquet,
        table_name="cobertura_solo_mapbiomas",
        pk_column="id",
        database_url=DATABASE_URL,
        if_exists="replace",
    )


@task(name="load-inpe-queimadas-postgis")
def task_load_inpe_queimadas(focos_parquet: Path, resumo_parquet: Path) -> tuple[int, int]:
    """Carrega focos e resumo municipal de queimadas no PostGIS."""
    from loaders.postgis_loader import load_geoparquet_to_postgis
    focos = load_geoparquet_to_postgis(
        parquet_path=focos_parquet,
        table_name="focos_queimadas",
        pk_column="id",
        database_url=DATABASE_URL,
        if_exists="upsert",
        chunksize=25_000,
    )
    resumo = load_geoparquet_to_postgis(
        parquet_path=resumo_parquet,
        table_name="queimadas_municipais_resumo",
        pk_column="co_municipio",
        database_url=DATABASE_URL,
        if_exists="replace",
    )
    return focos, resumo


@task(name="load-assentamentos-postgis")
def task_load_assentamentos(gold_parquet: Path) -> int:
    """Carrega Assentamentos Rurais (INTERMAT-MT) no PostGIS."""
    from loaders.postgis_loader import load_geoparquet_to_postgis
    return load_geoparquet_to_postgis(
        parquet_path=gold_parquet,
        table_name="assentamentos_rurais",
        pk_column="cd_sipra",
        database_url=DATABASE_URL,
        if_exists="upsert",
    )


@task(name="load-areas-restritas-postgis")
def task_load_areas_restritas(gold_parquet: Path) -> int:
    """Carrega Áreas de Uso Restrito (SEMA-MT) no PostGIS."""
    from loaders.postgis_loader import load_geoparquet_to_postgis
    return load_geoparquet_to_postgis(
        parquet_path=gold_parquet,
        table_name="areas_uso_restrito",
        pk_column="codigo_aru",
        database_url=DATABASE_URL,
        if_exists="upsert",
    )


@task(name="favelas-silver-to-gold")
def task_favelas_to_gold(silver_parquet: Path) -> Path:
    """Transforma Favelas e Comunidades Urbanas Silver → Gold."""
    from transforms.silver_to_gold import favelas_to_gold
    return favelas_to_gold(
        silver_path=silver_parquet,
        gold_path=GOLD / "sociedade",
    )


@task(name="quilombolas-silver-to-gold")
def task_quilombolas_to_gold(silver_parquet: Path, municipios_gold: Path) -> Path:
    """Transforma Territórios Quilombolas Silver → Gold."""
    from transforms.silver_to_gold import quilombolas_to_gold
    return quilombolas_to_gold(
        silver_path=silver_parquet,
        gold_path=GOLD / "sociedade",
        municipios_gold_path=municipios_gold,
    )


@task(name="localidades-silver-to-gold")
def task_localidades_to_gold(silver_parquet: Path) -> Path:
    """Transforma Localidades e Sedes Municipais Silver → Gold."""
    from transforms.silver_to_gold import localidades_to_gold
    return localidades_to_gold(
        silver_path=silver_parquet,
        gold_path=GOLD / "territorio",
    )


@task(name="enrich-municipios-ibge-stats")
def task_enrich_municipios_ibge(
    municipios_gold: Path,
    rendimento_silver: Path | None = None,
    agro_silver: Path | None = None,
) -> Path:
    """Enriquece municípios Gold com Rendimento e Produção Agropecuária do IBGE."""
    from transforms.silver_to_gold import enrich_municipios_with_ibge_stats
    return enrich_municipios_with_ibge_stats(
        municipios_gold_path=municipios_gold,
        rendimento_silver_path=rendimento_silver,
        agro_silver_path=agro_silver,
    )


@task(name="load-favelas-postgis")
def task_load_favelas(gold_parquet: Path) -> int:
    """Carrega Favelas e Comunidades Urbanas no PostGIS."""
    from loaders.postgis_loader import load_geoparquet_to_postgis
    return load_geoparquet_to_postgis(
        parquet_path=gold_parquet,
        table_name="favelas_comunidades_urbanas",
        pk_column="cd_fcu",
        database_url=DATABASE_URL,
        if_exists="upsert",
    )


@task(name="load-quilombolas-postgis")
def task_load_quilombolas(gold_parquet: Path) -> int:
    """Carrega Territórios Quilombolas no PostGIS."""
    from loaders.postgis_loader import load_geoparquet_to_postgis
    return load_geoparquet_to_postgis(
        parquet_path=gold_parquet,
        table_name="territorios_quilombolas",
        pk_column="cd_tq",
        database_url=DATABASE_URL,
        if_exists="upsert",
    )


@task(name="load-localidades-postgis")
def task_load_localidades(gold_parquet: Path) -> int:
    """Carrega Localidades e Sedes Municipais no PostGIS."""
    from loaders.postgis_loader import load_geoparquet_to_postgis
    return load_geoparquet_to_postgis(
        parquet_path=gold_parquet,
        table_name="localidades_ibge",
        pk_column="cd_localidade",
        database_url=DATABASE_URL,
        if_exists="upsert",
    )


# ─────────────────────────────────────────────────────────────────────────────
# Fluxo Principal
# ─────────────────────────────────────────────────────────────────────────────

@flow(
    name="rootl-atlas-pipeline-mt",
    description="Pipeline Completo RootL Atlas: Território, Educação, Saúde, Mobilidade, Meio Ambiente e Dados Abertos MT",
    task_runner=_AtlasTaskRunner() if PREFECT_AVAILABLE else None,
)
def main_pipeline(
    ano_censo: int = 2024,
    skip_ingest: bool = False,
    dry_run: bool = False,
    include_synthetic: bool | None = None,
) -> dict:
    """Fluxo unificado do RootL Atlas (ADR-006: fontes sintéticas bloqueadas por padrão)."""
    allow_synthetic = (
        include_synthetic
        if include_synthetic is not None
        else pipeline_config.ALLOW_SYNTHETIC_SOURCES
    )
    start = datetime.now(timezone.utc)
    logger.info(
        f"{'='*60}\n"
        f"  RootL Atlas Pipeline Completo — Mato Grosso\n"
        f"  Início: {start.isoformat()}\n"
        f"  ano_censo={ano_censo}, skip_ingest={skip_ingest}, dry_run={dry_run}\n"
        f"{'='*60}"
    )

    if dry_run:
        _validate_catalog_and_schemas()
        return {"status": "dry_run_ok"}

    # ── 1. Ingestão Bronze ─────────────────────────────────────
    if not skip_ingest:
        ibge_zip = task_ingest_ibge()
        inep_zip = task_ingest_inep(year=ano_censo)
        cnes_parquet = task_ingest_cnes()
        osm_pbf = task_ingest_osm()
        inpe_queimadas_csvs = task_ingest_inpe_queimadas(
            months=[m.strip() for m in os.getenv("INPE_QUEIMADAS_MESES", "202507,202508,202509").split(",") if m.strip()]
        )
        # Portal de Dados Abertos MT (dadosabertos.mt.gov.br)
        sesp_violencia_pq = task_ingest_sesp_violencia()
        seplag_pib_xlsx = task_ingest_seplag_pib()
        intermat_assent_zip = task_ingest_intermat_assentamentos()
        sema_areas_zip = task_ingest_sema_areas_restritas()
        # Portal IBGE Downloads (ftp.ibge.gov.br & geoftp.ibge.gov.br)
        ibge_favelas_zip = task_ingest_ibge_favelas()
        ibge_quilombolas_zip = task_ingest_ibge_quilombolas()
        ibge_localidades_zip = task_ingest_ibge_localidades()
        ibge_rendimento_zip = task_ingest_ibge_rendimento()
        ibge_agro_dir = task_ingest_ibge_agropecuaria()
    else:
        ibge_zip = next(BRONZE.glob("**/*setores*.*"), None)
        inep_zip = next(BRONZE.glob("**/microdados_*.zip"), None)
        cnes_parquet = next(BRONZE.glob("**/cnes_mt_*.parquet"), None)
        osm_pbf = next(BRONZE.glob("**/*.osm.pbf"), None)
        inpe_queimadas_csvs = sorted((BRONZE / "inpe_bdqueimadas_mensal").glob("focos_queimadas_mt_*.csv"))
        sesp_violencia_pq = next(BRONZE.glob("**/sesp_violencia_mulher_mt.*"), None)
        seplag_pib_xlsx = next(BRONZE.glob("**/pib_municipios_mt_*.xlsx"), None)
        intermat_assent_zip = next(BRONZE.glob("**/assentamentos_*.zip"), None)
        sema_areas_zip = next(BRONZE.glob("**/areas_de_uso_restrito_*.zip"), None)
        # Portal IBGE Downloads
        ibge_favelas_zip = next(BRONZE.glob("**/poligonos_FCUs_*.zip"), None)
        ibge_quilombolas_zip = next(BRONZE.glob("**/BR_TQ_*.zip"), None)
        ibge_localidades_zip = next(BRONZE.glob("**/Localidades_Brasil_*.zip"), None)
        ibge_rendimento_zip = next(BRONZE.glob("**/Agregados_por_municipios_renda_*.zip"), None)
        ibge_agro_dir = next(BRONZE.glob("**/ibge_agropecuaria"), None)

        if not ibge_favelas_zip:
            try:
                ibge_favelas_zip = task_ingest_ibge_favelas()
            except Exception as e:
                logger.warning(f"Fallback download Favelas IBGE: {e}")
        if not ibge_quilombolas_zip:
            try:
                ibge_quilombolas_zip = task_ingest_ibge_quilombolas()
            except Exception as e:
                logger.warning(f"Fallback download Quilombolas IBGE: {e}")
        if not ibge_localidades_zip:
            try:
                ibge_localidades_zip = task_ingest_ibge_localidades()
            except Exception as e:
                logger.warning(f"Fallback download Localidades IBGE: {e}")
        if not ibge_rendimento_zip:
            try:
                ibge_rendimento_zip = task_ingest_ibge_rendimento()
            except Exception as e:
                logger.warning(f"Fallback download Rendimento IBGE: {e}")
        if not ibge_agro_dir:
            try:
                ibge_agro_dir = task_ingest_ibge_agropecuaria()
            except Exception as e:
                logger.warning(f"Fallback download Agropecuária IBGE: {e}")

        if not ibge_zip or not inep_zip or not inpe_queimadas_csvs:
            raise FileNotFoundError("skip_ingest=True mas arquivos Bronze essenciais não encontrados.")

    # ── 2. Silver & Gold: Território (Setores & Municípios + PIB SEPLAG-MT) ────
    setores_silver = task_ibge_to_silver(ibge_zip)
    setores_gold = task_setores_to_gold(setores_silver)
    municipios_gold = setores_gold.parent / "municipios_mt.parquet"

    if seplag_pib_xlsx and seplag_pib_xlsx.exists():
        pib_silver = task_seplag_pib_to_silver(seplag_pib_xlsx)
        municipios_gold = task_enrich_municipios_pib(municipios_gold, pib_silver)

    # Novas Camadas Territoriais & Ambientais (INTERMAT-MT & SEMA-MT)
    assentamentos_gold = None
    if intermat_assent_zip and intermat_assent_zip.exists():
        assentamentos_silver = task_intermat_assentamentos_to_silver(intermat_assent_zip)
        assentamentos_gold = task_assentamentos_to_gold(assentamentos_silver, municipios_gold)

    areas_restritas_gold = None
    if sema_areas_zip and sema_areas_zip.exists():
        areas_restritas_silver = task_sema_areas_restritas_to_silver(sema_areas_zip)
        areas_restritas_gold = task_areas_restritas_to_gold(areas_restritas_silver, municipios_gold)

    # ── 2.1. Silver & Gold: Favelas, Quilombolas & Localidades (IBGE Downloads) ──
    favelas_gold = None
    if ibge_favelas_zip and ibge_favelas_zip.exists():
        favelas_silver = task_ibge_favelas_to_silver(ibge_favelas_zip)
        favelas_gold = task_favelas_to_gold(favelas_silver)

    quilombolas_gold = None
    if ibge_quilombolas_zip and ibge_quilombolas_zip.exists():
        quilombolas_silver = task_ibge_quilombolas_to_silver(ibge_quilombolas_zip)
        quilombolas_gold = task_quilombolas_to_gold(quilombolas_silver, municipios_gold=municipios_gold)

    localidades_gold = None
    if ibge_localidades_zip and ibge_localidades_zip.exists():
        localidades_silver = task_ibge_localidades_to_silver(ibge_localidades_zip)
        localidades_gold = task_localidades_to_gold(localidades_silver)

    # Enriquecimento IBGE Rendimento e Agropecuária nos Municípios
    rendimento_silver = None
    if ibge_rendimento_zip and ibge_rendimento_zip.exists():
        rendimento_silver = task_ibge_rendimento_to_silver(ibge_rendimento_zip)

    agro_silver = None
    if ibge_agro_dir and ibge_agro_dir.exists():
        agro_silver = task_ibge_agropecuaria_to_silver(ibge_agro_dir)

    if rendimento_silver or agro_silver:
        municipios_gold = task_enrich_municipios_ibge(
            municipios_gold=municipios_gold,
            rendimento_silver=rendimento_silver,
            agro_silver=agro_silver,
        )

    # Ingestão Bronze contextual — ADR-006: conectores sintéticos bloqueados por padrão
    sinesp_csv = None
    mapbiomas_pq = None
    if allow_synthetic:
        logger.warning(
            "ALLOW_SYNTHETIC_SOURCES ativo: executando conectores placeholder (SINESP / MapBiomas). "
            "Não utilize estes dados como estatísticas oficiais."
        )
        sinesp_csv = task_ingest_sinesp(municipios_parquet=municipios_gold)
        mapbiomas_pq = task_ingest_mapbiomas(municipios_parquet=municipios_gold)
    else:
        logger.info(
            "[Governança ADR-006] Conectores sintéticos (SINESP/MapBiomas) ignorados no fluxo padrão."
        )

    # ── 3. Silver & Gold: Educação & Acessibilidade ────────────
    escolas_silver = task_inep_to_silver(inep_zip)
    escolas_gold = task_escolas_to_gold(escolas_silver, setores_gold)
    acessib_gold = task_acessibilidade(setores_gold, escolas_gold)

    # ── 4. Silver & Gold: Saúde (CNES) ─────────────────────────
    cnes_silver = task_cnes_to_silver(cnes_parquet, setores_silver=setores_silver)
    cnes_gold = task_cnes_to_gold(cnes_silver, setores_gold=setores_gold)

    # ── 5. Silver & Gold: Infraestrutura Viária (OSM) ──────────
    osm_silver = task_osm_to_silver(osm_pbf)
    osm_gold = task_osm_to_gold(osm_silver)

    # ── 6. Silver & Gold: Segurança (somente se fonte habilitada) ──
    sinesp_gold = None
    if sinesp_csv and sinesp_csv.exists():
        sesp_silver = None
        if sesp_violencia_pq and sesp_violencia_pq.exists():
            sesp_silver = task_sesp_violencia_to_silver(sesp_violencia_pq, municipios_parquet=municipios_gold)
        sinesp_silver = task_sinesp_to_silver(sinesp_csv, sesp_silver_path=sesp_silver)
        sinesp_gold = task_sinesp_to_gold(sinesp_silver, municipios_gold=municipios_gold)

    # ── 7. Silver & Gold: Meio Ambiente (INPE real + MapBiomas somente se habilitado) ──
    mapbiomas_gold = None
    if mapbiomas_pq and mapbiomas_pq.exists():
        mapbiomas_silver = task_mapbiomas_to_silver(mapbiomas_pq)
        mapbiomas_gold = task_mapbiomas_to_gold(mapbiomas_silver)
    queimadas_silver = task_inpe_queimadas_to_silver(inpe_queimadas_csvs)
    queimadas_gold, queimadas_resumo_gold = task_inpe_queimadas_to_gold(
        queimadas_silver,
        municipios_gold,
    )

    # ── 8. Cargas PostGIS ──────────────────────────────────────
    n_setores = task_load_setores(setores_gold)
    n_escolas = task_load_escolas(escolas_gold)
    n_acessib = task_load_acessibilidade(acessib_gold)
    n_cnes = task_load_cnes(cnes_gold)
    n_osm = task_load_osm(osm_gold)
    n_sinesp = task_load_sinesp(sinesp_gold) if sinesp_gold else 0
    n_mapbiomas = task_load_mapbiomas(mapbiomas_gold) if mapbiomas_gold else 0
    n_queimadas, n_queimadas_resumo = task_load_inpe_queimadas(
        queimadas_gold,
        queimadas_resumo_gold,
    )
    n_assentamentos = task_load_assentamentos(assentamentos_gold) if assentamentos_gold else 0
    n_areas_restritas = task_load_areas_restritas(areas_restritas_gold) if areas_restritas_gold else 0
    n_favelas = task_load_favelas(favelas_gold) if favelas_gold else 0
    n_quilombolas = task_load_quilombolas(quilombolas_gold) if quilombolas_gold else 0
    n_localidades = task_load_localidades(localidades_gold) if localidades_gold else 0

    end = datetime.now(timezone.utc)
    duration = (end - start).total_seconds()

    result = {
        "status": "success",
        "duration_s": round(duration, 1),
        "setores_censitarios": n_setores,
        "escolas": n_escolas,
        "acessibilidade_educacional": n_acessib,
        "estabelecimentos_saude": n_cnes,
        "malha_viaria_osm": n_osm,
        "ocorrencias_seguranca": n_sinesp,
        "cobertura_solo_mapbiomas": n_mapbiomas,
        "focos_queimadas": n_queimadas,
        "queimadas_municipais_resumo": n_queimadas_resumo,
        "assentamentos_rurais": n_assentamentos,
        "areas_uso_restrito": n_areas_restritas,
        "favelas_comunidades": n_favelas,
        "territorios_quilombolas": n_quilombolas,
        "localidades_ibge": n_localidades,
    }

    logger.success(
        f"\n{'='*60}\n"
        f"  Pipeline Completo Concluído em {duration:.1f}s!\n"
        f"  - Setores Censitários:        {n_setores:,}\n"
        f"  - Escolas:                    {n_escolas:,}\n"
        f"  - Acessibilidade Educacional: {n_acessib:,}\n"
        f"  - Estabelecimentos de Saúde:  {n_cnes:,}\n"
        f"  - Malha Viária (OSM):         {n_osm:,}\n"
        f"  - Ocorrências Segurança:      {n_sinesp:,}\n"
        f"  - Cobertura Solo (MapBiomas): {n_mapbiomas:,}\n"
        f"  - Assentamentos Rurais:       {n_assentamentos:,}\n"
        f"  - Áreas de Uso Restrito:      {n_areas_restritas:,}\n"
        f"  - Favelas e Comunidades:      {n_favelas:,}\n"
        f"  - Territórios Quilombolas:    {n_quilombolas:,}\n"
        f"  - Localidades e Sedes (IBGE): {n_localidades:,}\n"
        f"{'='*60}"
    )

    if PREFECT_AVAILABLE:
        create_markdown_artifact(
            key="pipeline-summary-complete",
            markdown=f"""
## RootL Atlas Pipeline — Resumo Completo

| Entidade | Total Carregado |
|:---|:---|
| Setores Censitários | {n_setores:,} |
| Escolas | {n_escolas:,} |
| Acessibilidade Educacional | {n_acessib:,} |
| Estabelecimentos de Saúde (CNES) | {n_cnes:,} |
| Malha Viária (OSM) | {n_osm:,} |
| Ocorrências de Segurança (SINESP + SESP-MT) | {n_sinesp:,} |
| Cobertura do Solo (MapBiomas) | {n_mapbiomas:,} |
| Assentamentos Rurais (INTERMAT-MT) | {n_assentamentos:,} |
| Áreas de Uso Restrito (SEMA-MT) | {n_areas_restritas:,} |
| Favelas e Comunidades Urbanas (IBGE) | {n_favelas:,} |
| Territórios Quilombolas (IBGE) | {n_quilombolas:,} |
| Localidades e Sedes Municipais (IBGE) | {n_localidades:,} |

**Duração total:** {duration:.1f}s | **Concluído em:** {end.isoformat()}
""",
            description="Métricas de execução do pipeline completo",
        )

    return result


def _validate_catalog_and_schemas() -> None:
    """Valida o catálogo e imports de schemas sem executar o pipeline."""
    import yaml
    catalog_path = Path(__file__).parent.parent / "catalog.yaml"
    if not catalog_path.exists():
        raise FileNotFoundError(f"catalog.yaml não encontrado: {catalog_path}")
    with open(catalog_path, encoding="utf-8") as f:
        catalog = yaml.safe_load(f)
    sources = catalog.get("sources", [])
    logger.info(f"  catalog.yaml: {len(sources)} fontes registradas ✓")
    for s in sources:
        logger.info(f"    - {s['id']}: {s['name']}")

    from schemas.setores_schema import SETORES_SILVER_SCHEMA
    from schemas.escolas_schema import ESCOLAS_GOLD_SCHEMA
    from schemas.dadosabertos_mt_schema import (
        ASSENTAMENTOS_GOLD_SCHEMA,
        AREAS_USO_RESTRITO_GOLD_SCHEMA,
        PIB_MUNICIPAL_SILVER_SCHEMA,
    )
    from schemas.ibge_downloads_schema import (
        FAVELAS_GOLD_SCHEMA,
        QUILOMBOLAS_GOLD_SCHEMA,
        LOCALIDADES_GOLD_SCHEMA,
        RENDIMENTO_SILVER_SCHEMA,
        AGROPECUARIA_SILVER_SCHEMA,
    )
    logger.info("  Schemas Pandera (IBGE Downloads & Dados Abertos MT): importados com sucesso ✓")
    logger.success("dry_run OK — catálogo e schemas válidos")


# ─────────────────────────────────────────────────────────────────────────────
# CLI
# ─────────────────────────────────────────────────────────────────────────────

app = typer.Typer(name="rootl-atlas-pipeline")


@app.command()
def run(
    ano_censo: int = typer.Option(2024, help="Ano do Censo Escolar INEP"),
    skip_ingest: bool = typer.Option(False, help="Pular download Bronze"),
    dry_run: bool = typer.Option(False, help="Apenas validar sem executar"),
    register_only: bool = typer.Option(False, help="Validar e registrar metadados de flows no Prefect 3 sem executar"),
    include_synthetic: bool = typer.Option(False, help="Incluir conectores sintéticos (somente dev/testes)"),
) -> None:
    """Executa o pipeline do RootL Atlas."""
    if register_only:
        _validate_catalog_and_schemas()
        logger.info(
            "Prefect 3 worker ativo — flows disponíveis para deploy/execução: "
            "['rootl-atlas-pipeline-mt', 'ibge-downloads-flow']"
        )
        return

    result = main_pipeline(
        ano_censo=ano_censo,
        skip_ingest=skip_ingest,
        dry_run=dry_run,
        include_synthetic=include_synthetic or pipeline_config.ALLOW_SYNTHETIC_SOURCES,
    )
    if result.get("status") == "success":
        logger.success("Pipeline executado com sucesso!")
    else:
        logger.info(f"Pipeline finalizado: {result}")


@flow(name="ibge-downloads-flow", log_prints=True)
def ibge_downloads_flow(skip_ingest: bool = False, dry_run: bool = False) -> dict[str, Any]:
    """
    Subfluxo dedicado para ingestão, transformação e carga das bases do IBGE Downloads:
      1. Favelas e Comunidades Urbanas (Censo 2022) → atlas.favelas_comunidades_urbanas
      2. Territórios Quilombolas (Censo 2022) → atlas.territorios_quilombolas
      3. Localidades e Sedes Municipais (2022) → atlas.localidades_ibge
      4. Rendimento Domiciliar e PAM/PPM → Enriquecimento de municípios_mt
    """
    start = datetime.now(timezone.utc)
    logger.info("Iniciando Subfluxo IBGE Downloads (Favelas, Quilombolas, Localidades, Rendimento, Agro)...")

    if dry_run:
        _validate_catalog_and_schemas()
        return {"status": "dry_run_ok"}

    # Ingestão
    if not skip_ingest:
        favelas_zip = task_ingest_ibge_favelas()
        quilombolas_zip = task_ingest_ibge_quilombolas()
        localidades_zip = task_ingest_ibge_localidades()
        rendimento_zip = task_ingest_ibge_rendimento()
        agro_dir = task_ingest_ibge_agropecuaria()
    else:
        favelas_zip = next(BRONZE.glob("**/poligonos_FCUs_*.zip"), None) or task_ingest_ibge_favelas()
        quilombolas_zip = next(BRONZE.glob("**/BR_TQ_*.zip"), None) or task_ingest_ibge_quilombolas()
        localidades_zip = next(BRONZE.glob("**/Localidades_Brasil_*.zip"), None) or task_ingest_ibge_localidades()
        rendimento_zip = next(BRONZE.glob("**/Agregados_por_municipios_renda_*.zip"), None) or task_ingest_ibge_rendimento()
        agro_dir = next(BRONZE.glob("**/ibge_agropecuaria"), None) or task_ingest_ibge_agropecuaria()

    # Silver
    favelas_silver = task_ibge_favelas_to_silver(favelas_zip)
    quilombolas_silver = task_ibge_quilombolas_to_silver(quilombolas_zip)
    localidades_silver = task_ibge_localidades_to_silver(localidades_zip)
    rendimento_silver = task_ibge_rendimento_to_silver(rendimento_zip)
    agro_silver = task_ibge_agropecuaria_to_silver(agro_dir)

    # Gold
    municipios_gold = GOLD / "territorio" / "municipios_mt.parquet"
    favelas_gold = task_favelas_to_gold(favelas_silver)
    quilombolas_gold = task_quilombolas_to_gold(
        quilombolas_silver,
        municipios_gold=municipios_gold if municipios_gold.exists() else None,
    )
    localidades_gold = task_localidades_to_gold(localidades_silver)

    if municipios_gold.exists():
        task_enrich_municipios_ibge(
            municipios_gold=municipios_gold,
            rendimento_silver=rendimento_silver,
            agro_silver=agro_silver,
        )

    # Load PostGIS
    n_favelas = task_load_favelas(favelas_gold)
    n_quilombolas = task_load_quilombolas(quilombolas_gold)
    n_localidades = task_load_localidades(localidades_gold)

    duration = (datetime.now(timezone.utc) - start).total_seconds()
    logger.success(
        f"Subfluxo IBGE Downloads Concluído em {duration:.1f}s!\n"
        f"  - Favelas e Comunidades:   {n_favelas:,}\n"
        f"  - Territórios Quilombolas: {n_quilombolas:,}\n"
        f"  - Localidades e Sedes:     {n_localidades:,}"
    )

    return {
        "status": "success",
        "duration_s": round(duration, 1),
        "favelas_comunidades": n_favelas,
        "territorios_quilombolas": n_quilombolas,
        "localidades_ibge": n_localidades,
    }


@app.command(name="sync-catalog")
def run_sync_catalog() -> None:
    """Sincroniza contratos em `contracts/datasets/` para `atlas_meta.sources` e `atlas_meta.datasets`."""
    from governance.catalog_sync import sync_catalog_to_db

    res = sync_catalog_to_db(database_url=DATABASE_URL)
    logger.success(f"Catálogo sincronizado: {res}")


@app.command(name="run-dataset")
def run_single_dataset(
    dataset: str = typer.Option(
        ...,
        help="ID do dataset MVP: ibge_censo_2022_territorio | inep_censo_escolar | datasus_cnes | osm_malha_viaria",
    ),
    ano_censo: int = typer.Option(2024, help="Ano de referência (INEP)"),
    skip_ingest: bool = typer.Option(False, help="Reutilizar arquivo Bronze local existente"),
) -> None:
    """Executa um único dataset MVP com governança completa (Lakehouse 3 camadas + Pandera + atlas_meta)."""
    from governance.dataset_runner import run_governed_dataset_pipeline

    if dataset == "ibge_censo_2022_territorio":
        from schemas.setores_schema import SETORES_SILVER_SCHEMA

        result = run_governed_dataset_pipeline(
            dataset_id=dataset,
            source="ibge",
            domain="territory_demography",
            entity="setores_censitarios",
            reference_period="2022",
            source_version="censo_2022",
            ingest_fn=(lambda: next(BRONZE.glob("**/*setores*.*"))) if skip_ingest else task_ingest_ibge,
            silver_fn=task_ibge_to_silver,
            gold_fn=task_setores_to_gold,
            load_fn=task_load_setores,
            silver_schema=SETORES_SILVER_SCHEMA,
            pk_columns=["cd_setor"],
        )
    elif dataset == "inep_censo_escolar":
        from schemas.escolas_schema import ESCOLAS_GOLD_SCHEMA

        setores_gold = GOLD / "territorio" / "setores_censitarios.parquet"
        result = run_governed_dataset_pipeline(
            dataset_id=dataset,
            source="inep",
            domain="education",
            entity="escolas",
            reference_period=str(ano_censo),
            source_version=f"censo_escolar_{ano_censo}",
            ingest_fn=(lambda: next(BRONZE.glob("**/microdados_*.zip")))
            if skip_ingest
            else (lambda: task_ingest_inep(year=ano_censo)),
            silver_fn=task_inep_to_silver,
            gold_fn=lambda sp: task_escolas_to_gold(sp, setores_gold),
            load_fn=task_load_escolas,
            gold_schema=ESCOLAS_GOLD_SCHEMA,
            pk_columns=["co_entidade"],
        )
    elif dataset == "datasus_cnes":
        setores_silver = SILVER / "setores_censitarios" / "setores_censitarios_silver.parquet"
        setores_gold = GOLD / "territorio" / "setores_censitarios.parquet"
        result = run_governed_dataset_pipeline(
            dataset_id=dataset,
            source="datasus",
            domain="health",
            entity="estabelecimentos_saude",
            reference_period="2024-01",
            source_version="cnes_2024_01",
            ingest_fn=(lambda: next(BRONZE.glob("**/cnes_mt_*.parquet"))) if skip_ingest else task_ingest_cnes,
            silver_fn=lambda bp: task_cnes_to_silver(bp, setores_silver=setores_silver if setores_silver.exists() else None),
            gold_fn=lambda sp: task_cnes_to_gold(sp, setores_gold=setores_gold),
            load_fn=task_load_cnes,
            pk_columns=["co_cnes"],
        )
    elif dataset == "osm_malha_viaria":
        result = run_governed_dataset_pipeline(
            dataset_id=dataset,
            source="openstreetmap",
            domain="infrastructure",
            entity="malha_viaria_osm",
            reference_period="latest",
            source_version="geofabrik_latest",
            ingest_fn=(lambda: next(BRONZE.glob("**/*.osm.pbf"))) if skip_ingest else task_ingest_osm,
            silver_fn=task_osm_to_silver,
            gold_fn=task_osm_to_gold,
            load_fn=task_load_osm,
            pk_columns=["osm_id"],
        )
    else:
        raise typer.BadParameter(
            f"Dataset desconhecido: '{dataset}'. "
            "Suportados: ibge_censo_2022_territorio, inep_censo_escolar, datasus_cnes, osm_malha_viaria"
        )

    logger.success(f"Execução governada concluída: {result}")


@app.command(name="compute-indicators")
def run_compute_indicators(
    ano_censo: int = typer.Option(2024, help="Ano de referência do Censo Escolar INEP"),
) -> None:
    """Sincroniza o catálogo de indicadores e calcula valores Gold via DuckDB (ADR-001)."""
    from analytics.duckdb_engine import (
        DuckDBAnalyticsEngine,
        persist_indicator_values,
        sync_indicators_to_db,
    )

    sync_indicators_to_db(database_url=DATABASE_URL)
    engine = DuckDBAnalyticsEngine(gold_base_path=GOLD)
    mun_pq = GOLD / "territorio" / "municipios_mt.parquet"
    if not mun_pq.exists():
        raise FileNotFoundError(f"Arquivo Gold municipal não encontrado: {mun_pq}")

    records = engine.compute_mvp_indicators(
        municipios_parquet=mun_pq,
        escolas_parquet=GOLD / "infraestrutura_educacional" / "escolas.parquet",
        saude_parquet=GOLD / "saude" / "estabelecimentos_saude.parquet",
        road_metrics_parquet=GOLD / "infraestrutura" / "metricas_viarias_municipais.parquet",
        edu_period=str(ano_censo),
    )
    n = persist_indicator_values(records, database_url=DATABASE_URL)
    logger.success(f"Indicadores computados e persistidos: {n:,}")


@app.command(name="ibge-downloads")
def run_ibge_downloads(
    skip_ingest: bool = typer.Option(False, help="Pular download Bronze"),
    dry_run: bool = typer.Option(False, help="Apenas validar sem executar"),
) -> None:
    """Executa o subfluxo de Favelas, Quilombolas e Localidades do IBGE."""
    result = ibge_downloads_flow(skip_ingest=skip_ingest, dry_run=dry_run)
    logger.info(f"Subfluxo IBGE finalizado: {result}")


if __name__ == "__main__":
    known_cmds = {
        "run",
        "ibge-downloads",
        "sync-catalog",
        "run-dataset",
        "compute-indicators",
        "--help",
        "-h",
    }
    if len(sys.argv) > 1 and sys.argv[1] not in known_cmds:
        sys.argv.insert(1, "run")
    elif len(sys.argv) == 1:
        sys.argv.append("run")
    app()
