"""
pipeline/transforms/silver_to_gold.py
========================================
Transformações Silver → Gold (Modelo Canônico Geoespacial).

Esta é a camada qualitativa da plataforma. Vocabulários radicalmente
distintos de diferentes ministérios são mapeados para a ontologia
estrutural comum do RootL Atlas.

Responsabilidades:
- Mapeamento de campos para o modelo canônico
- Validação Pandera (com bloqueio em caso de violações críticas)
- Enriquecimento: join setor censitário por ponto-em-polígono
- Cálculo de métricas de acessibilidade (distância euclidiana — MVP)
- Persistência em Gold GeoParquet com bbox_col
"""

from __future__ import annotations

from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
from loguru import logger
from shapely import get_coordinates

from transforms.geo_utils import (
    MT_BBOX,
    validate_coordinates_in_bbox,
    write_geoparquet_with_bbox,
)


# ─────────────────────────────────────────────────────────────────────────────
# Gold: Setores Censitários
# ─────────────────────────────────────────────────────────────────────────────

# Mapeamento canônico: nome_silver → nome_gold
SETORES_COLUMN_MAP = {
    "cd_setor": "cd_setor",
    "cd_municipio": "cd_municipio",
    "cd_mun": "cd_municipio",
    "nm_municipio": "nm_municipio",
    "nm_mun": "nm_municipio",
    "cd_uf": "cd_uf",
    "sigla": "sg_uf",
    "sg_uf": "sg_uf",
    "cd_dist": "cd_distrito",
    "cd_distrito": "cd_distrito",
    "nm_dist": "nm_distrito",
    "nm_distrito": "nm_distrito",
    "cd_subdist": "cd_subdistrito",
    "nm_subdist": "nm_subdistrito",
    "nm_bairro": "nm_bairro",
    "cd_sit": "tipo_setor",
    "situacao": "nm_tipo_setor",
    "tipo_setor": "tipo_setor",
    "geometry": "geometry",
    "geom": "geometry",
    "centroide": "centroide",
    "area_km2": "area_km2",
    "fonte_id": "fonte_id",
    "versao_processamento": "versao_processamento",
}

TIPO_SETOR_MAP = {
    1: "Urbano — área urbanizada",
    2: "Urbano — área de expansão",
    3: "Urbano — área isolada",
    4: "Rural — vila ou povoado",
    5: "Rural — agrupamento rural",
    6: "Rural — área não agrupada",
    7: "Especial — agrupamento quilombola",
    8: "Especial — terra indígena",
    9: "Especial — outro",
}


def setores_to_gold(
    silver_path: Path,
    gold_path: Path,
) -> Path:
    """
    Transforma setores Silver para o modelo canônico Gold.

    Args:
        silver_path: GeoParquet Silver dos setores
        gold_path: Diretório de saída Gold

    Returns:
        Path do GeoParquet Gold
    """
    from schemas.setores_schema import validate_setores_silver

    logger.info("[Silver→Gold] Processando setores censitários...")
    gdf = gpd.read_parquet(silver_path)

    # Aplica mapeamento canônico
    rename_map = {k: v for k, v in SETORES_COLUMN_MAP.items() if k in gdf.columns}
    gdf = gdf.rename(columns=rename_map)

    # Garante coluna sg_uf
    if "sg_uf" not in gdf.columns:
        import config as pipeline_config
        gdf["sg_uf"] = pipeline_config.TERRITORY_STATE

    # Decodifica tipo_setor
    if "tipo_setor" in gdf.columns:
        gdf["tipo_setor"] = pd.to_numeric(gdf["tipo_setor"], errors="coerce").fillna(1).astype(int)
        if "nm_tipo_setor" not in gdf.columns or gdf["nm_tipo_setor"].isna().all():
            gdf["nm_tipo_setor"] = gdf["tipo_setor"].map(TIPO_SETOR_MAP)

    # Calcula área se não existir
    if "area_km2" not in gdf.columns:
        from transforms.geo_utils import add_area_km2
        gdf = add_area_km2(gdf)

    # Validação Pandera — bloqueia pipeline em caso de falha
    logger.info("  Validando esquema Gold...")
    gdf = validate_setores_silver(gdf)

    # Seleciona e ordena colunas canônicas
    canonical_cols = [
        "cd_setor", "cd_municipio", "nm_municipio", "cd_uf", "sg_uf",
        "cd_distrito", "nm_distrito", "cd_subdistrito", "nm_subdistrito",
        "nm_bairro", "tipo_setor", "nm_tipo_setor",
        "pop_total", "domicilios_total", "domicilios_ocupados",
        "pop_homens", "pop_mulheres", "renda_media_domicilio",
        "area_km2", "centroide",
        "fonte_id", "versao_processamento",
        "geometry",
    ]
    existing = [c for c in canonical_cols if c in gdf.columns]
    gdf = gdf[existing]

    gold_path.mkdir(parents=True, exist_ok=True)
    output = gold_path / "setores_censitarios.parquet"
    write_geoparquet_with_bbox(gdf, output)

    logger.success(f"[Gold] Setores: {len(gdf):,} registros → {output}")

    # Garante geração da camada de municípios derivada
    mun_output = gold_path / "municipios_mt.parquet"
    if not mun_output.exists():
        generate_municipios_gold(gdf, gold_path)

    return output


def generate_municipios_gold(
    gdf_setores: gpd.GeoDataFrame,
    gold_path: Path,
    pib_silver_path: Path | None = None,
) -> Path:
    """
    Gera a malha de municípios de MT a partir da dissolução dos setores censitários
    e cruza com a série econômica do PIB dos Municípios da SEPLAG-MT (quando disponível).
    """
    import unicodedata
    logger.info("[Gold] Gerando municípios a partir da dissolução dos setores censitários...")

    agg_dict = {
        "nm_municipio": "first",
        "sg_uf": "first",
        "cd_uf": "first",
    }
    if "pop_total" in gdf_setores.columns:
        agg_dict["pop_total"] = "sum"
    if "domicilios_total" in gdf_setores.columns:
        agg_dict["domicilios_total"] = "sum"

    mun_gdf = gdf_setores.dissolve(
        by="cd_municipio",
        as_index=False,
        aggfunc=agg_dict,
    )
    if "pop_total" in mun_gdf.columns:
        mun_gdf = mun_gdf.rename(columns={"pop_total": "populacao_2022"})

    from shapely.geometry import MultiPolygon, Polygon
    mun_gdf["geometry"] = mun_gdf["geometry"].apply(
        lambda g: MultiPolygon([g]) if isinstance(g, Polygon) else g
    )

    def strip_accents(s: str) -> str:
        return "".join(c for c in unicodedata.normalize("NFD", str(s)) if unicodedata.category(c) != "Mn")

    import config as pipeline_config

    mun_gdf["nm_municipio_ascii"] = mun_gdf["nm_municipio"].apply(strip_accents)
    mun_gdf["nm_uf"] = pipeline_config.TERRITORY_STATE_NAME
    mun_gdf["fonte_id"] = "ibge_censo_2022_populacao"
    mun_gdf["versao_processamento"] = "1.0.0"
    mun_gdf["centroide"] = mun_gdf.geometry.centroid

    from transforms.geo_utils import add_area_km2
    mun_gdf = add_area_km2(mun_gdf)

    output = gold_path / "municipios_mt.parquet"
    write_geoparquet_with_bbox(mun_gdf, output)

    # Tenta enriquecer imediatamente com PIB SEPLAG-MT se já existir na camada Silver
    candidate_pib = pib_silver_path or (
        pipeline_config.LAKEHOUSE_PATH / "silver" / "economia" / "pib_municipios_mt.parquet"
    )
    if candidate_pib and candidate_pib.exists():
        enrich_municipios_with_pib(output, candidate_pib)

    logger.success(f"[Gold] Municípios: {len(mun_gdf):,} registros → {output}")
    return output


def enrich_municipios_with_pib(
    municipios_gold_path: Path,
    pib_silver_path: Path,
) -> Path:
    """
    Cruza a malha Gold de municípios (`municipios_mt.parquet`) com os indicadores
    econômicos oficiais da SEPLAG-MT (`pib_municipios_mt.parquet`), incorporando
    o ano mais recente de PIB disponível por município.
    """
    if not municipios_gold_path.exists() or not pib_silver_path.exists():
        return municipios_gold_path

    logger.info("[Silver→Gold] Cruzando PIB Municipal SEPLAG-MT com municípios Gold...")
    mun_gdf = gpd.read_parquet(municipios_gold_path)
    pib_df = pd.read_parquet(pib_silver_path)

    if pib_df.empty:
        return municipios_gold_path

    pib_latest = (
        pib_df.sort_values(["cd_municipio", "ano_pib"], ascending=[True, True])
        .drop_duplicates(subset=["cd_municipio"], keep="last")
        .copy()
    )

    pib_cols = [
        "cd_municipio",
        "ano_pib",
        "pib_total_mil_reais",
        "pib_per_capita",
        "va_agropecuaria_mil_reais",
        "va_industria_mil_reais",
        "va_servicos_mil_reais",
        "va_administracao_publica_mil_reais",
        "impostos_liquidos_mil_reais",
        "regiao_metropolitana",
        "atividade_principal",
    ]
    pib_cols_avail = [c for c in pib_cols if c in pib_latest.columns]

    # Remove colunas anteriores de PIB caso seja reprocessamento
    cols_to_drop = [c for c in pib_cols_avail if c != "cd_municipio" and c in mun_gdf.columns]
    if cols_to_drop:
        mun_gdf = mun_gdf.drop(columns=cols_to_drop)

    mun_gdf["cd_municipio"] = mun_gdf["cd_municipio"].astype(str).str.strip()
    pib_latest["cd_municipio"] = pib_latest["cd_municipio"].astype(str).str.strip()

    merged = mun_gdf.merge(pib_latest[pib_cols_avail], on="cd_municipio", how="left")
    merged_gdf = gpd.GeoDataFrame(merged, geometry="geometry", crs=mun_gdf.crs or "EPSG:4326")

    write_geoparquet_with_bbox(merged_gdf, municipios_gold_path)
    matched = merged_gdf["pib_per_capita"].notna().sum() if "pib_per_capita" in merged_gdf.columns else 0
    logger.success(
        f"[Gold] Municípios enriquecidos com PIB SEPLAG-MT: {matched:,}/{len(merged_gdf):,} municípios → {municipios_gold_path}"
    )
    return municipios_gold_path


# ─────────────────────────────────────────────────────────────────────────────
# Gold: Escolas
# ─────────────────────────────────────────────────────────────────────────────

ESCOLAS_COLUMN_MAP = {
    "co_entidade": "co_entidade",
    "no_entidade": "no_entidade",
    "tp_dependencia": "tp_dependencia",
    "tp_situacao_funcionamento": "tp_situacao_funcionamento",
    "co_municipio": "co_municipio",
    "no_municipio": "no_municipio",
    "no_bairro": "no_bairro",
    "in_inf_creche": "in_inf_creche",
    "in_inf_pre_escola": "in_inf_pre_escola",
    "in_fund_ai": "in_fund_anos_iniciais",
    "in_fund_anos_iniciais": "in_fund_anos_iniciais",
    "in_fund_af": "in_fund_anos_finais",
    "in_fund_anos_finais": "in_fund_anos_finais",
    "in_med_regular": "in_medio_regular",
    "in_medio_regular": "in_medio_regular",
    "in_med_medio_integrado": "in_medio_integrado",
    "in_medio_integrado": "in_medio_integrado",
    "in_eja": "in_eja",
    "in_esp_exclusiva": "in_especial_exclusiva",
    "in_laboratorio_informatica": "in_laboratorio_informatica",
    "in_laboratorio_ciencias": "in_laboratorio_ciencias",
    "in_biblioteca": "in_biblioteca",
    "in_quadra_esportes": "in_quadra_esportes",
    "in_acessibilidade_prioritaria": "in_acessibilidade",
    "qt_salas_utilizadas": "qt_salas_utilizadas",
    "qt_equip_computador": "qt_equip_computador",
    "qt_mat_bas": "qt_mat_bas",
    "co_cep": "co_cep",
    "seduc_cep": "seduc_cep",
    "geometry": "geometry",
    "fonte_id": "fonte_id",
    "versao_processamento": "versao_processamento",
}

TP_DEPENDENCIA_MAP = {
    1: "Federal",
    2: "Estadual",
    3: "Municipal",
    4: "Privada",
}


def escolas_to_gold(
    silver_path: Path,
    gold_path: Path,
    setores_gold_path: Path | None = None,
    ano_censo: int = 2024,
) -> Path:
    """
    Transforma escolas Silver para Gold e realiza join com setor censitário.

    Args:
        silver_path: GeoParquet Silver das escolas
        gold_path: Diretório de saída Gold
        setores_gold_path: GeoParquet Gold dos setores (para sjoin)
        ano_censo: Ano de referência do censo escolar

    Returns:
        Path do GeoParquet Gold
    """
    from schemas.escolas_schema import validate_escolas_silver

    logger.info("[Silver→Gold] Processando escolas...")
    gdf = gpd.read_parquet(silver_path)

    # Mapeamento canônico
    if "co_cep" in gdf.columns and "seduc_cep" in gdf.columns:
        gdf["co_cep"] = gdf["co_cep"].fillna(gdf["seduc_cep"])
    rename_map = {k: v for k, v in ESCOLAS_COLUMN_MAP.items() if k in gdf.columns}
    gdf = gdf.rename(columns=rename_map)
    gdf = gdf.loc[:, ~gdf.columns.duplicated(keep="first")]

    # Decodifica tp_dependencia
    if "tp_dependencia" in gdf.columns:
        gdf["nm_dependencia"] = gdf["tp_dependencia"].map(TP_DEPENDENCIA_MAP).fillna("Outra")
    else:
        gdf["nm_dependencia"] = "Outra"

    if "tp_situacao_funcionamento" not in gdf.columns:
        gdf["tp_situacao_funcionamento"] = 1
    else:
        gdf["tp_situacao_funcionamento"] = gdf["tp_situacao_funcionamento"].fillna(1).astype(int)

    # Adiciona ano_censo
    gdf["ano_censo"] = ano_censo

    # Converte booleanas (INEP usa 0/1 ou S/N)
    bool_cols = [c for c in gdf.columns if c.startswith("in_")]
    for col in bool_cols:
        if col in gdf.columns:
            if gdf[col].dtype == object:
                gdf[col] = gdf[col].map({"S": True, "N": False, "1": True, "0": False})
            else:
                gdf[col] = gdf[col].astype(bool)

    # Validação Pandera
    logger.info("  Validando esquema escolas Gold...")
    gdf = validate_escolas_silver(gdf)

    # Spatial join: associa cada escola ao setor censitário que a contém
    if setores_gold_path and setores_gold_path.exists():
        logger.info("  Spatial join: escola → setor censitário...")
        setores = gpd.read_parquet(
            setores_gold_path,
            columns=["cd_setor", "geometry"],
        )
        joined = gpd.sjoin(
            gdf[["co_entidade", "geometry"]],
            setores[["cd_setor", "geometry"]],
            how="left",
            predicate="within",
        )
        # Adiciona cd_setor ao GDF principal
        cd_setor_map = joined.set_index("co_entidade")["cd_setor"].to_dict()
        gdf["cd_setor_ref"] = gdf["co_entidade"].map(cd_setor_map)
        matched = gdf["cd_setor_ref"].notna().sum()
        logger.info(f"  {matched:,}/{len(gdf):,} escolas associadas a um setor")

    # ─── Filtro geográfico: remove escolas fora do Mato Grosso ─────────────────
    # Bbox de MT: longitude [-62.0, -49.5], latitude [-20.0, -6.5]
    MT_LON_MIN, MT_LON_MAX = -62.0, -49.5
    MT_LAT_MIN, MT_LAT_MAX = -20.0, -6.5

    antes = len(gdf)
    gdf = gdf[gdf.geometry.notna()]
    if len(gdf) > 0:
        gdf = gdf[
            (gdf.geometry.x >= MT_LON_MIN) & (gdf.geometry.x <= MT_LON_MAX) &
            (gdf.geometry.y >= MT_LAT_MIN) & (gdf.geometry.y <= MT_LAT_MAX)
        ]
    removidos = antes - len(gdf)
    if removidos > 0:
        logger.warning(f"  [FILTRO] {removidos} escolas removidas por estarem fora do bbox de MT.")

    gold_path.mkdir(parents=True, exist_ok=True)
    output = gold_path / "escolas.parquet"
    write_geoparquet_with_bbox(gdf, output)

    logger.success(f"[Gold] Escolas: {len(gdf):,} registros → {output}")
    return output


# ─────────────────────────────────────────────────────────────────────────────
# Gold: Acessibilidade Educacional (distância euclidiana — MVP)
# ─────────────────────────────────────────────────────────────────────────────


def compute_accessibility_euclidean(
    setores_gold_path: Path,
    escolas_gold_path: Path,
    gold_path: Path,
) -> Path:
    """
    Calcula métricas de acessibilidade educacional (fase MVP).

    Método: distância euclidiana do centróide do setor à escola mais próxima.

    NOTA METODOLÓGICA: Distância euclidiana (linha reta) é uma estimativa
    conservadora. Fase 2 substituirá pelo tempo de viagem via rede viária
    (OSRM/Valhalla). Todos os resultados incluem aviso metodológico.

    Args:
        setores_gold_path: GeoParquet dos setores (com centróides)
        escolas_gold_path: GeoParquet das escolas
        gold_path: Diretório de saída Gold

    Returns:
        Path do Parquet de acessibilidade
    """
    logger.info("[Gold] Calculando acessibilidade educacional (euclidiana)...")

    setores = gpd.read_parquet(
        setores_gold_path,
        columns=["cd_setor", "centroide"],
    )
    escolas = gpd.read_parquet(
        escolas_gold_path,
        columns=["co_entidade", "tp_dependencia", "in_fund_anos_iniciais",
                 "in_fund_anos_finais", "geometry"],
    )

    # Usa centróide como geometria do setor
    setores = setores.set_geometry("centroide")

    # Projeta para coordenadas métricas para cálculo de distância
    EPSG_METRIC = 5880  # SIRGAS 2000 / Brazil Polyconic
    setores_m = setores.to_crs(epsg=EPSG_METRIC)
    escolas_m = escolas.to_crs(epsg=EPSG_METRIC)

    # Subconjunto: escolas públicas de ensino fundamental
    escolas_fund_pub = escolas_m[
        (escolas_m["tp_dependencia"].isin([1, 2, 3])) &
        (
            escolas_m["in_fund_anos_iniciais"].fillna(False) |
            escolas_m["in_fund_anos_finais"].fillna(False)
        )
    ]

    logger.info(
        f"  {len(setores):,} setores | "
        f"{len(escolas):,} escolas totais | "
        f"{len(escolas_fund_pub):,} escolas fund. públicas"
    )

    records = []
    escola_coords = np.array([
        [g.x, g.y] for g in escolas_m.geometry
    ])
    fund_pub_coords = np.array([
        [g.x, g.y] for g in escolas_fund_pub.geometry
    ]) if len(escolas_fund_pub) > 0 else None

    setor_centroids = [g for g in setores_m.geometry]
    setor_cds = setores_m["cd_setor"].tolist()

    for cd_setor, centroid in zip(setor_cds, setor_centroids):
        cx, cy = centroid.x, centroid.y

        # Distância para TODAS as escolas
        dists = np.sqrt((escola_coords[:, 0] - cx)**2 + (escola_coords[:, 1] - cy)**2)
        idx_prox = int(np.argmin(dists))
        dist_km = float(dists[idx_prox]) / 1000.0
        co_prox = int(escolas_m.iloc[idx_prox]["co_entidade"])

        # Escolas num raio de 5km e 10km
        qt_5km = int(np.sum(dists <= 5_000))
        qt_10km = int(np.sum(dists <= 10_000))

        # Escola pública fundamental mais próxima
        dist_fund_km = None
        co_fund_prox = None
        if fund_pub_coords is not None and len(fund_pub_coords) > 0:
            dists_fund = np.sqrt(
                (fund_pub_coords[:, 0] - cx)**2 + (fund_pub_coords[:, 1] - cy)**2
            )
            idx_f = int(np.argmin(dists_fund))
            dist_fund_km = float(dists_fund[idx_f]) / 1000.0
            co_fund_prox = int(escolas_fund_pub.iloc[idx_f]["co_entidade"])

        # Escolas públicas dentro de 5km
        qt_pub_5km = 0
        if fund_pub_coords is not None and len(fund_pub_coords) > 0:
            qt_pub_5km = int(np.sum(dists_fund <= 5_000))

        records.append({
            "cd_setor": cd_setor,
            "co_entidade_mais_proxima": co_prox,
            "distancia_eucl_km": round(dist_km, 3),
            "co_entidade_fund_prox": co_fund_prox,
            "dist_fund_eucl_km": round(dist_fund_km, 3) if dist_fund_km else None,
            "qt_escolas_5km": qt_5km,
            "qt_escolas_10km": qt_10km,
            "qt_escolas_publicas_5km": qt_pub_5km,
            "metodo_calculo": "distancia_euclidiana",
            "nota_metodologica": (
                "Distância euclidiana (linha reta). Estimativa conservadora. "
                "Fase 2 substituirá por tempo de viagem via rede viária (OSRM/Valhalla)."
            ),
        })

    df = pd.DataFrame(records)

    gold_path.mkdir(parents=True, exist_ok=True)
    output = gold_path / "acessibilidade_educacional.parquet"
    df.to_parquet(output, index=False, compression="snappy")

    logger.success(
        f"[Gold] Acessibilidade: {len(df):,} setores processados → {output}"
    )
    return output


# ─────────────────────────────────────────────────────────────────────────────
# Gold: Estabelecimentos de Saúde (CNES)
# ─────────────────────────────────────────────────────────────────────────────

TP_UNIDADE_SAUDE_MAP = {
    1: "Posto de Saúde",
    2: "Centro de Saúde / UBS",
    4: "Policlínica",
    5: "Hospital Geral",
    7: "Hospital Especializado",
    15: "Unidade Mista",
    20: "Pronto Socorro Geral",
    21: "Pronto Socorro Especializado",
    22: "Consultório",
    36: "Clínica Especializada",
    39: "Apoio Diagnóstico e Terapia",
    42: "Unidade Móvel",
    73: "Pronto Atendimento",
}


def cnes_to_gold(
    silver_path: Path,
    gold_path: Path,
    setores_gold_path: Path | None = None,
) -> Path:
    """Transforma estabelecimentos de saúde Silver para modelo canônico Gold."""
    logger.info("[Silver→Gold] Processando estabelecimentos de saúde...")
    gdf = gpd.read_parquet(silver_path)

    # Normaliza tipos
    if "tp_unid" in gdf.columns and "tp_unidade" not in gdf.columns:
        gdf["tp_unidade"] = pd.to_numeric(gdf["tp_unid"], errors="coerce").fillna(0).astype(int)
    elif "tp_unidade" in gdf.columns:
        gdf["tp_unidade"] = pd.to_numeric(gdf["tp_unidade"], errors="coerce").fillna(0).astype(int)

    gdf["nm_tp_unidade"] = gdf["tp_unidade"].map(TP_UNIDADE_SAUDE_MAP).fillna("Estabelecimento de Saúde")

    if "tp_gestao" not in gdf.columns:
        gdf["tp_gestao"] = gdf.get("tpgestao", "M").astype(str).str.strip().str[:1]

    if "no_fantasia" not in gdf.columns:
        gdf["no_fantasia"] = gdf.get("nofantas", gdf.get("no_razao_social", "Estabelecimento de Saúde"))

    if "no_razao_social" not in gdf.columns:
        gdf["no_razao_social"] = gdf.get("norazao", gdf["no_fantasia"])

    if "co_cep" not in gdf.columns and "cod_cep" in gdf.columns:
        gdf["co_cep"] = gdf["cod_cep"]

    # Leitos
    leito_col = "leithosp" if "leithosp" in gdf.columns else "qt_leitos_total"
    if leito_col in gdf.columns:
        gdf["qt_leitos_total"] = pd.to_numeric(gdf[leito_col], errors="coerce").fillna(0).astype(int)
    else:
        gdf["qt_leitos_total"] = 0

    gdf["qt_leitos_sus"] = gdf["qt_leitos_total"]
    gdf["qt_leitos_nao_sus"] = 0

    # Spatial join: setor censitário
    if setores_gold_path and setores_gold_path.exists():
        logger.info("  Spatial join: saúde → setor censitário...")
        setores = gpd.read_parquet(setores_gold_path, columns=["cd_setor", "geometry"])
        joined = gpd.sjoin(
            gdf[["co_cnes", "geometry"]],
            setores[["cd_setor", "geometry"]],
            how="left",
            predicate="within",
        )
        cd_setor_map = joined.set_index("co_cnes")["cd_setor"].to_dict()
        gdf["cd_setor_ref"] = gdf["co_cnes"].map(cd_setor_map)

    gdf = gdf.loc[:, ~gdf.columns.duplicated(keep="first")]
    gold_path.mkdir(parents=True, exist_ok=True)
    output = gold_path / "estabelecimentos_saude.parquet"
    write_geoparquet_with_bbox(gdf, output)
    logger.success(f"[Gold] Estabelecimentos de saúde: {len(gdf):,} registros → {output}")
    return output


# ─────────────────────────────────────────────────────────────────────────────
# Gold: Malha Viária OSM
# ─────────────────────────────────────────────────────────────────────────────

def osm_to_gold(
    silver_path: Path,
    gold_path: Path,
) -> Path:
    """Transforma malha viária Silver para Gold."""
    logger.info("[Silver→Gold] Processando malha viária OSM...")
    gdf = gpd.read_parquet(silver_path)

    # Garante colunas esperadas pelo PostGIS
    if "osm_id" not in gdf.columns:
        gdf["osm_id"] = np.arange(1, len(gdf) + 1, dtype=int)
    gdf["osm_id"] = gdf["osm_id"].astype(int)

    gold_path.mkdir(parents=True, exist_ok=True)
    output = gold_path / "malha_viaria_osm.parquet"
    write_geoparquet_with_bbox(gdf, output)
    logger.success(f"[Gold] Malha viária: {len(gdf):,} registros → {output}")
    return output


# ─────────────────────────────────────────────────────────────────────────────
# Gold: SINESP Ocorrências de Segurança
# ─────────────────────────────────────────────────────────────────────────────

def sinesp_to_gold(
    silver_path: Path,
    gold_path: Path,
    municipios_gold_path: Path | None = None,
) -> Path:
    """
    Transforma ocorrências SINESP Silver para Gold.
    Herda a geometria municipal (resolução honesta máxima).
    """
    logger.info("[Silver→Gold] Processando ocorrências de segurança...")
    df = pd.read_parquet(silver_path)

    if municipios_gold_path and municipios_gold_path.exists():
        from shapely.geometry import MultiPolygon, Polygon
        mun_gdf = gpd.read_parquet(municipios_gold_path, columns=["cd_municipio", "geometry"])
        def _to_multi(g):
            if isinstance(g, Polygon):
                return MultiPolygon([g])
            return g
        mun_geom_map = mun_gdf.set_index("cd_municipio")["geometry"].apply(_to_multi).to_dict()
        df["geometry"] = df["co_municipio"].astype(str).map(mun_geom_map)
        gdf = gpd.GeoDataFrame(df, geometry="geometry", crs="EPSG:4326")
    else:
        gdf = gpd.GeoDataFrame(df)

    gold_path.mkdir(parents=True, exist_ok=True)
    output = gold_path / "ocorrencias_seguranca.parquet"
    if "geometry" in gdf.columns and gdf.geometry.notna().any():
        write_geoparquet_with_bbox(gdf, output)
    else:
        gdf.to_parquet(output, index=False, compression="snappy")

    logger.success(f"[Gold] Ocorrências segurança: {len(gdf):,} registros → {output}")
    return output


# ─────────────────────────────────────────────────────────────────────────────
# Gold: MapBiomas Cobertura do Solo
# ─────────────────────────────────────────────────────────────────────────────

def mapbiomas_to_gold(
    silver_path: Path,
    gold_path: Path,
) -> Path:
    """Transforma dados de cobertura do solo Silver para Gold."""
    logger.info("[Silver→Gold] Processando cobertura do solo MapBiomas...")
    df = pd.read_parquet(silver_path)

    gold_path.mkdir(parents=True, exist_ok=True)
    output = gold_path / "cobertura_solo_mapbiomas.parquet"
    df.to_parquet(output, index=False, compression="snappy")
    logger.success(f"[Gold] Cobertura do solo: {len(df):,} registros → {output}")
    return output


# ─────────────────────────────────────────────────────────────────────────────
# Gold: Focos de Queimadas — INPE (BDQueimadas)
# ─────────────────────────────────────────────────────────────────────────────

def inpe_queimadas_to_gold(
    silver_path: Path,
    gold_path: Path,
    municipios_parquet: Path | None = None,
) -> tuple[Path, Path]:
    """
    Transforma dados de Focos de Queimadas Silver para Gold:
    1. Gera GeoParquet pontual (focos_queimadas.parquet) em EPSG:4326 com bbox.
    2. Gera tabela analítica agregada (queimadas_municipais_resumo.parquet)
       com total de focos, satélite de referência, FRP e biomas (Amazônia, Cerrado, Pantanal).
    """
    logger.info("[Silver→Gold] Processando focos de queimadas do INPE...")
    df = pd.read_parquet(silver_path)

    # Garante geometria Point
    geometry = gpd.points_from_xy(df["lon"], df["lat"], crs="EPSG:4326")
    gdf = gpd.GeoDataFrame(df, geometry=geometry, crs="EPSG:4326")

    # Se municipios_parquet disponível, valida e completa nomes oficiais
    if municipios_parquet and municipios_parquet.exists():
        try:
            mun_df = pd.read_parquet(municipios_parquet, columns=["cd_municipio", "nm_municipio"])
            mun_dict = mun_df.set_index("cd_municipio")["nm_municipio"].to_dict()
            # Onde municipio está nulo ou genérico, preenche com nome oficial
            gdf["nm_municipio_oficial"] = gdf["co_municipio"].map(mun_dict)
            gdf["municipio"] = gdf["nm_municipio_oficial"].fillna(gdf["municipio"])
            gdf = gdf.drop(columns=["nm_municipio_oficial"], errors="ignore")
        except Exception as e:
            logger.warning(f"Aviso ao cruzar municípios em queimadas: {e}")

    gold_path.mkdir(parents=True, exist_ok=True)
    focos_output = gold_path / "focos_queimadas.parquet"
    write_geoparquet_with_bbox(gdf, focos_output)
    logger.success(f"[Gold] Focos de Queimadas: {len(gdf):,} registros → {focos_output}")

    # Agregação Analítica Mensal por Município
    logger.info("[Silver→Gold] Calculando resumo analítico municipal de queimadas...")
    valid_mun = df[df["co_municipio"].notna()].copy()
    valid_mun["co_municipio"] = valid_mun["co_municipio"].astype(str).str.strip()

    grp = valid_mun.groupby(["co_municipio", "municipio", "ano", "mes"], as_index=False)
    resumo_df = grp.agg(
        total_focos=("id", "count"),
        focos_referencia=("is_referencia", lambda x: int(x.sum())),
        focos_amazonia=("bioma", lambda x: int((x.astype(str).str.strip() == "Amazônia").sum())),
        focos_cerrado=("bioma", lambda x: int((x.astype(str).str.strip() == "Cerrado").sum())),
        focos_pantanal=("bioma", lambda x: int((x.astype(str).str.strip() == "Pantanal").sum())),
        frp_medio=("frp", lambda x: round(float(x.dropna().mean()), 2) if x.dropna().count() > 0 else None),
        frp_maximo=("frp", lambda x: round(float(x.dropna().max()), 2) if x.dropna().count() > 0 else None),
        risco_fogo_medio=("risco_fogo", lambda x: round(float(x.dropna().mean()), 2) if x.dropna().count() > 0 else None),
        dias_sem_chuva_medio=("numero_dias_sem_chuva", lambda x: round(float(x.dropna().mean()), 1) if x.dropna().count() > 0 else None),
    )
    resumo_df = resumo_df.rename(columns={"municipio": "nm_municipio"})

    resumo_output = gold_path / "queimadas_municipais_resumo.parquet"
    resumo_df.to_parquet(resumo_output, index=False, compression="snappy")
    logger.success(f"[Gold] Resumo Municipal Queimadas: {len(resumo_df):,} registros → {resumo_output}")

    return focos_output, resumo_output


# ─────────────────────────────────────────────────────────────────────────────
# Gold: Assentamentos Rurais — INTERMAT-MT (Nova Camada → assentamentos)
# ─────────────────────────────────────────────────────────────────────────────


def assentamentos_to_gold(
    silver_path: Path,
    gold_path: Path,
    municipios_gold_path: Path | None = None,
) -> Path:
    """
    Transforma Assentamentos Rurais Silver (INTERMAT-MT) para o modelo canônico Gold,
    associando o nome do município e garantindo geometria MultiPolygon.
    """
    from shapely.geometry import MultiPolygon, Polygon
    from schemas.dadosabertos_mt_schema import validate_assentamentos_gold

    logger.info("[Silver→Gold] Processando Assentamentos Rurais (INTERMAT-MT)...")
    gdf = gpd.read_parquet(silver_path)

    # Enriquecimento com nome oficial do município
    if municipios_gold_path and municipios_gold_path.exists():
        try:
            mun_gdf = gpd.read_parquet(
                municipios_gold_path,
                columns=["cd_municipio", "nm_municipio", "geometry"],
            )
            mun_map = mun_gdf.set_index("cd_municipio")["nm_municipio"].to_dict()
            gdf["nm_municipio"] = gdf["co_municipio"].map(mun_map)

            # Fallback spatial join para feições sem co_municipio preenchido
            missing_mask = gdf["nm_municipio"].isna()
            if missing_mask.any():
                centroids_gdf = gdf.loc[missing_mask, ["cd_sipra"]].copy()
                centroids_gdf["geometry"] = gdf.loc[missing_mask].geometry.centroid
                centroids_gdf = gpd.GeoDataFrame(centroids_gdf, geometry="geometry", crs="EPSG:4326")
                joined = gpd.sjoin(
                    centroids_gdf,
                    mun_gdf[["cd_municipio", "nm_municipio", "geometry"]],
                    how="left",
                    predicate="within",
                )
                joined = joined.drop_duplicates(subset=["cd_sipra"], keep="first")
                cd_map = joined.set_index("cd_sipra")["cd_municipio"].to_dict()
                nm_map = joined.set_index("cd_sipra")["nm_municipio"].to_dict()
                gdf.loc[missing_mask, "co_municipio"] = gdf.loc[missing_mask, "cd_sipra"].map(cd_map)
                gdf.loc[missing_mask, "nm_municipio"] = gdf.loc[missing_mask, "cd_sipra"].map(nm_map)
        except Exception as exc:
            logger.warning(f"  Aviso ao associar municípios em assentamentos: {exc}")

    if "nm_municipio" not in gdf.columns:
        gdf["nm_municipio"] = None

    gdf["geometry"] = gdf["geometry"].apply(
        lambda g: MultiPolygon([g]) if isinstance(g, Polygon) else g
    )
    gdf["url_origem"] = (
        "https://dadosabertos.mt.gov.br/dataset/assentamentos-julho-2024"
    )
    gdf["versao_processamento"] = "gold_v1"

    gdf = validate_assentamentos_gold(gdf)

    canonical_cols = [
        "cd_sipra",
        "nm_assentamento",
        "co_municipio",
        "nm_municipio",
        "modalidade",
        "capacidade_familias",
        "area_oficial_ha",
        "area_km2",
        "ato_legal",
        "data_ato",
        "linha_credito",
        "centroide",
        "fonte_id",
        "url_origem",
        "versao_processamento",
        "geometry",
    ]
    existing = [c for c in canonical_cols if c in gdf.columns]
    gdf = gdf[existing]

    gold_path.mkdir(parents=True, exist_ok=True)
    output = gold_path / "assentamentos_rurais.parquet"
    write_geoparquet_with_bbox(gdf, output)
    logger.success(f"[Gold] Assentamentos Rurais: {len(gdf):,} registros → {output}")
    return output


# ─────────────────────────────────────────────────────────────────────────────
# Gold: Áreas de Uso Restrito — SEMA-MT (Nova Camada → areas_uso_restrito)
# ─────────────────────────────────────────────────────────────────────────────


def areas_restritas_to_gold(
    silver_path: Path,
    gold_path: Path,
    municipios_gold_path: Path | None = None,
) -> Path:
    """
    Transforma Áreas de Uso Restrito Silver (SEMA-MT) para o modelo canônico Gold,
    realizando spatial join com a malha municipal para identificar o município principal.
    """
    from shapely.geometry import MultiPolygon, Polygon
    from schemas.dadosabertos_mt_schema import validate_areas_uso_restrito_gold

    logger.info("[Silver→Gold] Processando Áreas de Uso Restrito (SEMA-MT)...")
    gdf = gpd.read_parquet(silver_path)

    if municipios_gold_path and municipios_gold_path.exists():
        try:
            mun_gdf = gpd.read_parquet(
                municipios_gold_path,
                columns=["cd_municipio", "nm_municipio", "geometry"],
            )
            centroids_gdf = gdf[["codigo_aru"]].copy()
            centroids_gdf["geometry"] = gdf.geometry.centroid
            centroids_gdf = gpd.GeoDataFrame(centroids_gdf, geometry="geometry", crs="EPSG:4326")
            joined = gpd.sjoin(
                centroids_gdf,
                mun_gdf[["cd_municipio", "nm_municipio", "geometry"]],
                how="left",
                predicate="within",
            )
            joined = joined.drop_duplicates(subset=["codigo_aru"], keep="first")
            gdf["co_municipio"] = gdf["codigo_aru"].map(joined.set_index("codigo_aru")["cd_municipio"].to_dict())
            gdf["nm_municipio"] = gdf["codigo_aru"].map(joined.set_index("codigo_aru")["nm_municipio"].to_dict())
        except Exception as exc:
            logger.warning(f"  Aviso ao associar municípios em áreas de uso restrito: {exc}")

    for col in ("co_municipio", "nm_municipio"):
        if col not in gdf.columns:
            gdf[col] = None

    gdf["geometry"] = gdf["geometry"].apply(
        lambda g: MultiPolygon([g]) if isinstance(g, Polygon) else g
    )
    gdf["url_origem"] = (
        "https://dadosabertos.mt.gov.br/dataset/base-de-dados-geograficos-de-referencia-utilizados-na-sema-mt"
    )
    gdf["versao_processamento"] = "gold_v1"

    gdf = validate_areas_uso_restrito_gold(gdf)

    canonical_cols = [
        "codigo_aru",
        "nm_area",
        "categoria",
        "jurisdicao",
        "origem",
        "ato_legal",
        "co_municipio",
        "nm_municipio",
        "area_oficial_ha",
        "area_calculada_ha",
        "area_km2",
        "centroide",
        "fonte_id",
        "url_origem",
        "versao_processamento",
        "geometry",
    ]
    existing = [c for c in canonical_cols if c in gdf.columns]
    gdf = gdf[existing]

    gold_path.mkdir(parents=True, exist_ok=True)
    output = gold_path / "areas_uso_restrito.parquet"
    write_geoparquet_with_bbox(gdf, output)
    logger.success(f"[Gold] Áreas de Uso Restrito: {len(gdf):,} registros → {output}")
    return output


# ─────────────────────────────────────────────────────────────────────────────
# Gold: Favelas e Comunidades Urbanas (Censo 2022)
# ─────────────────────────────────────────────────────────────────────────────

def favelas_to_gold(
    silver_path: Path,
    gold_path: Path,
) -> Path:
    """
    Transforma Favelas e Comunidades Urbanas Silver para o modelo canônico Gold.
    Garante MultiPolygon, calcula bounding box e valida contrato Pandera.
    """
    from shapely.geometry import MultiPolygon, Polygon
    from shapely import force_2d
    from schemas.ibge_downloads_schema import validate_favelas_gold

    logger.info("[Silver→Gold] Processando Favelas e Comunidades Urbanas...")
    gdf = gpd.read_parquet(silver_path)

    gdf["geometry"] = force_2d(gdf["geometry"].values)
    gdf["geometry"] = gdf["geometry"].apply(
        lambda g: MultiPolygon([g]) if isinstance(g, Polygon) else g
    )
    gdf["url_origem"] = (
        "https://ftp.ibge.gov.br/Censos/Censo_Demografico_2022/Favelas_e_comunidades_urbanas_Resultados_do_universo/"
    )
    gdf["versao_processamento"] = "gold_v1"

    gdf = validate_favelas_gold(gdf)

    canonical_cols = [
        "cd_fcu",
        "nm_fcu",
        "co_municipio",
        "nm_municipio",
        "sigla_uf",
        "area_ha",
        "area_km2",
        "centroide",
        "fonte_id",
        "url_origem",
        "versao_processamento",
        "geometry",
    ]
    existing = [c for c in canonical_cols if c in gdf.columns]
    gdf = gdf[existing]

    gold_path.mkdir(parents=True, exist_ok=True)
    output = gold_path / "favelas_comunidades_urbanas.parquet"
    write_geoparquet_with_bbox(gdf, output)
    logger.success(f"[Gold] Favelas e Comunidades Urbanas: {len(gdf):,} registros → {output}")
    return output


# ─────────────────────────────────────────────────────────────────────────────
# Gold: Territórios Quilombolas (Censo 2022)
# ─────────────────────────────────────────────────────────────────────────────

def quilombolas_to_gold(
    silver_path: Path,
    gold_path: Path,
    municipios_gold_path: Path | None = None,
) -> Path:
    """
    Transforma Territórios Quilombolas Silver para o modelo canônico Gold.
    Realiza spatial join com a malha municipal se o município estiver ausente.
    """
    from shapely.geometry import MultiPolygon, Polygon
    from schemas.ibge_downloads_schema import validate_quilombolas_gold

    logger.info("[Silver→Gold] Processando Territórios Quilombolas...")
    gdf = gpd.read_parquet(silver_path)

    if municipios_gold_path and municipios_gold_path.exists():
        try:
            mun_gdf = gpd.read_parquet(
                municipios_gold_path,
                columns=["cd_municipio", "nm_municipio", "geometry"],
            )
            centroids_gdf = gdf[["cd_tq"]].copy()
            centroids_gdf["geometry"] = gdf.geometry.centroid
            centroids_gdf = gpd.GeoDataFrame(centroids_gdf, geometry="geometry", crs="EPSG:4326")
            joined = gpd.sjoin(
                centroids_gdf,
                mun_gdf[["cd_municipio", "nm_municipio", "geometry"]],
                how="left",
                predicate="within",
            )
            joined = joined.drop_duplicates(subset=["cd_tq"], keep="first")
            mun_map = joined.set_index("cd_tq")["cd_municipio"].to_dict()
            nm_map = joined.set_index("cd_tq")["nm_municipio"].to_dict()

            gdf["co_municipio"] = gdf["co_municipio"].fillna(gdf["cd_tq"].map(mun_map))
            gdf["nm_municipio"] = gdf["nm_municipio"].fillna(gdf["cd_tq"].map(nm_map))
        except Exception as exc:
            logger.warning(f"  Aviso ao associar municípios em quilombolas: {exc}")

    from shapely import force_2d
    gdf["geometry"] = force_2d(gdf["geometry"].values)
    gdf["geometry"] = gdf["geometry"].apply(
        lambda g: MultiPolygon([g]) if isinstance(g, Polygon) else g
    )
    gdf["url_origem"] = (
        "https://ftp.ibge.gov.br/Censos/Censo_Demografico_2022/Quilombolas_Primeiros_resultados_do_universo/"
    )
    gdf["versao_processamento"] = "gold_v1"

    gdf = validate_quilombolas_gold(gdf)

    canonical_cols = [
        "cd_tq",
        "nm_comunidade",
        "co_municipio",
        "nm_municipio",
        "status_delimitacao",
        "sigla_uf",
        "area_ha",
        "area_km2",
        "centroide",
        "fonte_id",
        "url_origem",
        "versao_processamento",
        "geometry",
    ]
    existing = [c for c in canonical_cols if c in gdf.columns]
    gdf = gdf[existing]

    gold_path.mkdir(parents=True, exist_ok=True)
    output = gold_path / "territorios_quilombolas.parquet"
    write_geoparquet_with_bbox(gdf, output)
    logger.success(f"[Gold] Territórios Quilombolas: {len(gdf):,} registros → {output}")
    return output


# ─────────────────────────────────────────────────────────────────────────────
# Gold: Localidades e Sedes Municipais (Censo 2022)
# ─────────────────────────────────────────────────────────────────────────────

def localidades_to_gold(
    silver_path: Path,
    gold_path: Path,
) -> Path:
    """
    Transforma Localidades e Sedes Municipais Silver para o modelo canônico Gold.
    """
    from schemas.ibge_downloads_schema import validate_localidades_gold
    from shapely import force_2d

    logger.info("[Silver→Gold] Processando Localidades e Sedes Municipais...")
    gdf = gpd.read_parquet(silver_path)

    gdf["geometry"] = force_2d(gdf["geometry"].values)

    gdf["url_origem"] = (
        "https://geoftp.ibge.gov.br/organizacao_do_territorio/estrutura_territorial/localidades/Localidades_do_Brasil/2022/"
    )
    gdf["versao_processamento"] = "gold_v1"

    gdf = gdf.drop_duplicates(subset=["cd_localidade"], keep="first")
    gdf = validate_localidades_gold(gdf)

    canonical_cols = [
        "cd_localidade",
        "nm_localidade",
        "categoria",
        "subcategoria",
        "co_municipio",
        "nm_municipio",
        "lat",
        "lon",
        "fonte_id",
        "url_origem",
        "versao_processamento",
        "geometry",
    ]
    existing = [c for c in canonical_cols if c in gdf.columns]
    gdf = gdf[existing]

    gold_path.mkdir(parents=True, exist_ok=True)
    output = gold_path / "localidades_ibge.parquet"
    write_geoparquet_with_bbox(gdf, output)
    logger.success(f"[Gold] Localidades do IBGE: {len(gdf):,} registros → {output}")
    return output


# ─────────────────────────────────────────────────────────────────────────────
# Gold: Enriquecimento de Municípios com Estatísticas IBGE (Rendimento & Agro)
# ─────────────────────────────────────────────────────────────────────────────

def enrich_municipios_with_ibge_stats(
    municipios_gold_path: Path,
    rendimento_silver_path: Path | None = None,
    agro_silver_path: Path | None = None,
) -> Path:
    """
    Cruza e enriquece a camada canônica de Municípios com:
    - Rendimento médio e mediano dos responsáveis pelo domicílio (Censo 2022)
    - Produção agropecuária da PAM (soja, milho, algodão) e PPM (rebanho bovino)
    """
    logger.info("[Gold] Enriquecendo municípios com estatísticas do IBGE (Rendimento & Agropecuária)...")
    gdf = gpd.read_parquet(municipios_gold_path)
    gdf["cd_municipio"] = gdf["cd_municipio"].astype(str).str.strip()

    # Enriquecimento com Rendimento
    if rendimento_silver_path and rendimento_silver_path.exists():
        try:
            df_rend = pd.read_parquet(rendimento_silver_path)
            df_rend["cd_municipio"] = df_rend["cd_municipio"].astype(str).str.strip()
            cols_rend = [c for c in ["rendimento_medio_responsavel", "rendimento_mediano_responsavel"] if c in df_rend.columns]
            if cols_rend:
                for c in cols_rend:
                    if c in gdf.columns:
                        gdf = gdf.drop(columns=[c])
                gdf = gdf.merge(
                    df_rend[["cd_municipio"] + cols_rend],
                    on="cd_municipio",
                    how="left",
                )
                logger.info(f"  Rendimento domiciliar incorporado para {df_rend['cd_municipio'].nunique()} municípios.")
        except Exception as e:
            logger.warning(f"Erro ao cruzar rendimento em municípios: {e}")

    # Enriquecimento com Agropecuária
    if agro_silver_path and agro_silver_path.exists():
        try:
            df_agro = pd.read_parquet(agro_silver_path)
            df_agro["cd_municipio"] = df_agro["cd_municipio"].astype(str).str.strip()
            cols_agro = [c for c in ["producao_soja_ton", "producao_milho_ton", "producao_algodao_ton", "efetivo_bovinos_cabecas"] if c in df_agro.columns]
            if cols_agro:
                for c in cols_agro:
                    if c in gdf.columns:
                        gdf = gdf.drop(columns=[c])
                gdf = gdf.merge(
                    df_agro[["cd_municipio"] + cols_agro],
                    on="cd_municipio",
                    how="left",
                )
                logger.info(f"  Indicadores agropecuários incorporados para {df_agro['cd_municipio'].nunique()} municípios.")
        except Exception as e:
            logger.warning(f"Erro ao cruzar agropecuária em municípios: {e}")

    write_geoparquet_with_bbox(gdf, municipios_gold_path)
    logger.success(f"[Gold] Municípios enriquecidos com estatísticas IBGE: {len(gdf):,} registros.")
    return municipios_gold_path




