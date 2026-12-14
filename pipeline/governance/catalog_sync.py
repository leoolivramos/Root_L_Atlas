"""
pipeline/governance/catalog_sync.py
===================================
Sincronizador idempotente do catálogo de fontes e datasets (`contracts/datasets/*.yaml`
+ `pipeline/catalog.yaml`) para as tabelas `atlas_meta.sources` e `atlas_meta.datasets`
(EP-02 / MVP-001 / MVP-002).
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import yaml

try:
    from loguru import logger
except ImportError:  # pragma: no cover
    import logging

    logger = logging.getLogger(__name__)

import config as pipeline_config

# Metadados institucionais canônicos das fontes primárias do catálogo
DEFAULT_SOURCES_REGISTRY: dict[str, dict[str, Any]] = {
    "ibge": {
        "name": "IBGE — Instituto Brasileiro de Geografia e Estatística",
        "institution": "IBGE",
        "description": "Malhas territoriais, setores censitários, Censo Demográfico e pesquisas estatísticas oficiais.",
        "access_url": "https://www.ibge.gov.br/",
        "documentation_url": "https://www.ibge.gov.br/estatisticas/downloads-estatisticas.html",
        "available_formats": ["GeoPackage", "Shapefile", "CSV", "JSON"],
        "update_frequency": "decennial_and_annual",
        "geographic_coverage": "BR",
        "temporal_coverage": "2010-2025",
        "license": "Dados Abertos Governamentais (CC-BY 4.0 / Domínio Público)",
        "usage_restrictions": "Citar fonte oficial IBGE e ano de referência.",
        "technical_owner": "Atlas Core / Data Engineering",
        "connector_name": "IBGESetoresConnector",
        "operational_status": "active",
    },
    "inep": {
        "name": "INEP — Instituto Nacional de Estudos e Pesquisas Educacionais",
        "institution": "INEP / MEC",
        "description": "Censo da Educação Básica: estabelecimentos escolares, matrículas e infraestrutura.",
        "access_url": "https://www.gov.br/inep/pt-br",
        "documentation_url": "https://www.gov.br/inep/pt-br/acesso-a-informacao/dados-abertos/microdados/censo-escolar",
        "available_formats": ["CSV", "ZIP"],
        "update_frequency": "annual",
        "geographic_coverage": "BR",
        "temporal_coverage": "2015-2025",
        "license": "Dados Abertos Governamentais (LAI / Domínio Público)",
        "usage_restrictions": "Manter anonimização e citar edição do Censo Escolar.",
        "technical_owner": "Atlas Education",
        "connector_name": "INEPCensoEscolarConnector",
        "operational_status": "active",
    },
    "datasus": {
        "name": "DATASUS — Departamento de Informação e Informática do SUS",
        "institution": "Ministério da Saúde / DATASUS",
        "description": "Cadastro Nacional de Estabelecimentos de Saúde (CNES), capacidade instalada e leitos.",
        "access_url": "https://datasus.saude.gov.br/",
        "documentation_url": "http://cnes.datasus.gov.br/",
        "available_formats": ["DBC", "Parquet", "CSV"],
        "update_frequency": "monthly",
        "geographic_coverage": "BR",
        "temporal_coverage": "2005-present",
        "license": "Dados Abertos Governamentais (Domínio Público)",
        "usage_restrictions": "Uso exclusivo de dados públicos agregados e cadastrais (sem prontuários/PII).",
        "technical_owner": "Atlas Health",
        "connector_name": "DATASUSCNESConnector",
        "operational_status": "active",
    },
    "openstreetmap": {
        "name": "OpenStreetMap — Base Cartográfica Colaborativa (Geofabrik)",
        "institution": "OpenStreetMap Contributors",
        "description": "Rede viária, equipamentos e infraestrutura geográfica colaborativa.",
        "access_url": "https://www.openstreetmap.org/",
        "documentation_url": "https://download.geofabrik.de/south-america/brazil.html",
        "available_formats": ["PBF", "GeoJSON", "GeoParquet"],
        "update_frequency": "weekly",
        "geographic_coverage": "BR",
        "temporal_coverage": "continuous",
        "license": "Open Database License (ODbL 1.0)",
        "usage_restrictions": "Atribuição obrigatória: © OpenStreetMap contributors (ODbL 1.0).",
        "technical_owner": "Atlas Geo",
        "connector_name": "OSMConnector",
        "operational_status": "active",
    },
}


def resolve_contracts_dir(contracts_dir: str | Path | None = None) -> Path:
    if contracts_dir:
        return Path(contracts_dir)
    candidates = [
        Path("/app/contracts"),
        Path(__file__).resolve().parents[2] / "contracts",
        Path.cwd() / "contracts",
    ]
    for path in candidates:
        if path.exists() and path.is_dir():
            return path
    return Path("contracts")


def build_catalog_records(
    contracts_dir: str | Path | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """
    Lê `contracts/datasets/*.yaml` e monta listas normalizadas de `(sources, datasets)`
    prontas para upsert em `atlas_meta.sources` e `atlas_meta.datasets`.
    """
    cdir = resolve_contracts_dir(contracts_dir)
    datasets_dir = cdir / "datasets"
    if not datasets_dir.exists():
        raise FileNotFoundError(f"Diretório de contratos não encontrado: {datasets_dir}")

    sources_map: dict[str, dict[str, Any]] = {}
    datasets: list[dict[str, Any]] = []

    for yaml_file in sorted(datasets_dir.glob("*.yaml")):
        raw = yaml.safe_load(yaml_file.read_text(encoding="utf-8"))
        if not isinstance(raw, dict) or "dataset" not in raw:
            continue
        ds = raw["dataset"]
        source_id = ds["source_id"]

        if source_id not in sources_map:
            base_src = DEFAULT_SOURCES_REGISTRY.get(source_id, {})
            sources_map[source_id] = {
                "source_id": source_id,
                "name": base_src.get("name", ds.get("institution", source_id)),
                "institution": base_src.get("institution", ds.get("institution", source_id)),
                "description": base_src.get("description", ""),
                "access_url": base_src.get("access_url", "https://dados.gov.br/"),
                "documentation_url": base_src.get("documentation_url"),
                "available_formats": base_src.get("available_formats", []),
                "update_frequency": base_src.get(
                    "update_frequency",
                    ds.get("temporal", {}).get("update_frequency"),
                ),
                "geographic_coverage": base_src.get("geographic_coverage", "BR"),
                "temporal_coverage": base_src.get("temporal_coverage"),
                "license": base_src.get("license", ds["license"]),
                "usage_restrictions": base_src.get("usage_restrictions", ds.get("attribution")),
                "technical_owner": base_src.get("technical_owner", "RootL Atlas"),
                "connector_name": base_src.get("connector_name"),
                "operational_status": base_src.get("operational_status", ds.get("operational_status", "active")),
            }

        geo = ds.get("geography", {})
        datasets.append(
            {
                "dataset_id": ds["id"],
                "source_id": source_id,
                "name": ds.get("name", ds["id"]),
                "domain": ds["domain"],
                "description": ds.get("name", ""),
                "spatial_resolution": geo.get("spatial_resolution"),
                "geometry_type": geo.get("type"),
                "crs": geo.get("crs", "EPSG:4326"),
                "schema_version": str(ds.get("version", "1.0")),
                "contract_path": f"contracts/datasets/{yaml_file.name}",
                "incremental_strategy": ds.get("incremental_strategy", "checksum"),
                "operational_status": ds.get("operational_status", "active"),
                "limitations": ds.get("limitations", []),
            }
        )

    return list(sources_map.values()), datasets


def sync_catalog_to_db(
    contracts_dir: str | Path | None = None,
    database_url: str | None = None,
) -> dict[str, int]:
    """Faz upsert idempotente dos contratos de fontes e datasets em `atlas_meta`."""
    from sqlalchemy import create_engine, text

    sources, datasets = build_catalog_records(contracts_dir)
    url = (database_url or pipeline_config.DATABASE_URL).replace(
        "postgresql+asyncpg://", "postgresql+psycopg2://"
    )
    engine = create_engine(url, pool_pre_ping=True)

    source_sql = text(
        """
        INSERT INTO atlas_meta.sources (
            source_id, name, institution, description, access_url, documentation_url,
            available_formats, update_frequency, geographic_coverage, temporal_coverage,
            license, usage_restrictions, technical_owner, connector_name, operational_status,
            updated_at
        ) VALUES (
            :source_id, :name, :institution, :description, :access_url, :documentation_url,
            :available_formats, :update_frequency, :geographic_coverage, :temporal_coverage,
            :license, :usage_restrictions, :technical_owner, :connector_name, :operational_status,
            NOW()
        )
        ON CONFLICT (source_id) DO UPDATE SET
            name = EXCLUDED.name,
            institution = EXCLUDED.institution,
            description = EXCLUDED.description,
            access_url = EXCLUDED.access_url,
            documentation_url = EXCLUDED.documentation_url,
            available_formats = EXCLUDED.available_formats,
            update_frequency = EXCLUDED.update_frequency,
            geographic_coverage = EXCLUDED.geographic_coverage,
            temporal_coverage = EXCLUDED.temporal_coverage,
            license = EXCLUDED.license,
            usage_restrictions = EXCLUDED.usage_restrictions,
            technical_owner = EXCLUDED.technical_owner,
            connector_name = EXCLUDED.connector_name,
            operational_status = EXCLUDED.operational_status,
            updated_at = NOW()
        """
    )

    dataset_sql = text(
        """
        INSERT INTO atlas_meta.datasets (
            dataset_id, source_id, name, domain, description, spatial_resolution,
            geometry_type, crs, schema_version, contract_path, incremental_strategy,
            operational_status, limitations, updated_at
        ) VALUES (
            :dataset_id, :source_id, :name, :domain, :description, :spatial_resolution,
            :geometry_type, :crs, :schema_version, :contract_path, :incremental_strategy,
            :operational_status, CAST(:limitations AS jsonb), NOW()
        )
        ON CONFLICT (dataset_id) DO UPDATE SET
            source_id = EXCLUDED.source_id,
            name = EXCLUDED.name,
            domain = EXCLUDED.domain,
            description = EXCLUDED.description,
            spatial_resolution = EXCLUDED.spatial_resolution,
            geometry_type = EXCLUDED.geometry_type,
            crs = EXCLUDED.crs,
            schema_version = EXCLUDED.schema_version,
            contract_path = EXCLUDED.contract_path,
            incremental_strategy = EXCLUDED.incremental_strategy,
            operational_status = EXCLUDED.operational_status,
            limitations = EXCLUDED.limitations,
            updated_at = NOW()
        """
    )

    with engine.begin() as conn:
        for src in sources:
            conn.execute(source_sql, src)
        for ds in datasets:
            payload = dict(ds)
            payload["limitations"] = json.dumps(ds.get("limitations", []), ensure_ascii=False)
            conn.execute(dataset_sql, payload)

    logger.success(
        f"[CatalogSync] Sincronizados {len(sources)} fontes e {len(datasets)} datasets em atlas_meta."
    )
    return {"sources_synced": len(sources), "datasets_synced": len(datasets)}
