"""
api/app/domain/analytics.py
===========================
Regras puras de domínio do motor analítico (EP-09 / EP-10 / RNF-014):
- Validação de compatibilidade metodológica entre indicadores
- Estatísticas de séries históricas (variação absoluta, relativa, CAGR, consistência)
- Matriz de comparação entre municípios preservando NULL != 0
- Exportação aberta em CSV e relatório estruturado em Markdown
"""
from __future__ import annotations

import csv
import io
from typing import Any


def check_methodology_compatible(
    indicator_a: dict[str, Any],
    indicator_b: dict[str, Any],
) -> tuple[bool, str]:
    """
    Garante que a plataforma nunca misture indicadores com unidades ou metodologias
    incompatíveis em comparações diretas.
    """
    unit_a = indicator_a.get("unit")
    unit_b = indicator_b.get("unit")
    if unit_a != unit_b:
        return False, f"Unidades incompatíveis: '{unit_a}' vs '{unit_b}'."

    meth_a = str(indicator_a.get("methodology_version", ""))
    meth_b = str(indicator_b.get("methodology_version", ""))
    if indicator_a.get("id") == indicator_b.get("id") and meth_a != meth_b:
        return (
            False,
            f"Versões metodológicas incompatíveis para '{indicator_a.get('id')}': "
            f"v{meth_a} vs v{meth_b}.",
        )
    return True, "Compatível"


def compute_time_series_summary(points: list[dict[str, Any]]) -> dict[str, Any]:
    """
    Analisa uma série temporal de pontos `{reference_period, value, methodology_version}`.
    Preserva valores nulos e sinaliza explicitamente quebra metodológica entre períodos.
    """
    ordered = sorted(points, key=lambda p: str(p.get("reference_period", "")))
    methodologies = {str(p.get("methodology_version", "1.0")) for p in ordered}
    methodology_consistent = len(methodologies) <= 1

    valid_points = [p for p in ordered if p.get("value") is not None]
    null_count = len(ordered) - len(valid_points)

    abs_change: float | None = None
    pct_change: float | None = None
    cagr: float | None = None

    if len(valid_points) >= 2 and methodology_consistent:
        first_val = float(valid_points[0]["value"])
        last_val = float(valid_points[-1]["value"])
        abs_change = round(last_val - first_val, 4)
        if first_val != 0:
            pct_change = round(((last_val - first_val) / abs(first_val)) * 100.0, 2)
            # CAGR se períodos forem anos numéricos positivos e valores > 0
            p0 = str(valid_points[0].get("reference_period", ""))
            p1 = str(valid_points[-1].get("reference_period", ""))
            if p0.isdigit() and p1.isdigit() and first_val > 0 and last_val > 0:
                years = int(p1) - int(p0)
                if years > 0:
                    cagr = round((((last_val / first_val) ** (1.0 / years)) - 1.0) * 100.0, 2)

    warnings: list[str] = []
    if not methodology_consistent:
        warnings.append(
            "Quebra metodológica detectada na série histórica "
            f"(versões presentes: {sorted(methodologies)}). Variações diretas foram omitidas."
        )
    if null_count > 0:
        warnings.append(
            f"{null_count} período(s) possuem dado ausente (NULL) e não foram tratados como zero."
        )

    return {
        "points": ordered,
        "periods_count": len(ordered),
        "valid_points_count": len(valid_points),
        "null_points_count": null_count,
        "methodology_consistent": methodology_consistent,
        "methodology_versions": sorted(methodologies),
        "abs_change": abs_change,
        "pct_change": pct_change,
        "cagr_pct": cagr,
        "warnings": warnings,
    }


def build_territory_comparison(
    rows: list[dict[str, Any]],
    territory_codes: list[str],
    indicator_ids: list[str],
) -> dict[str, Any]:
    """
    Constrói tabela comparativa entre municípios/territórios e estatísticas por indicador,
    sinalizando lacunas de dados e divergências de período de referência.
    """
    matrix: dict[str, dict[str, dict[str, Any] | None]] = {
        code: {ind: None for ind in indicator_ids} for code in territory_codes
    }
    by_indicator: dict[str, list[float]] = {ind: [] for ind in indicator_ids}
    periods_by_indicator: dict[str, set[str]] = {ind: set() for ind in indicator_ids}

    for r in rows:
        code = str(r["ibge_code"])
        ind = str(r["indicator_id"])
        if code in matrix and ind in matrix[code]:
            matrix[code][ind] = {
                "value": r.get("value"),
                "unit": r.get("unit"),
                "reference_period": r.get("reference_period"),
                "methodology_version": r.get("methodology_version"),
                "rank_in_state": r.get("rank_in_state"),
                "percentile_in_state": float(r["percentile_in_state"])
                if r.get("percentile_in_state") is not None
                else None,
            }
            if r.get("reference_period"):
                periods_by_indicator[ind].add(str(r["reference_period"]))
            if r.get("value") is not None:
                by_indicator[ind].append(float(r["value"]))

    indicator_stats: dict[str, dict[str, Any]] = {}
    warnings: list[str] = []
    missing_pairs: list[dict[str, str]] = []

    for code in territory_codes:
        for ind in indicator_ids:
            cell = matrix[code][ind]
            if cell is None or cell.get("value") is None:
                missing_pairs.append({"ibge_code": code, "indicator_id": ind})

    for ind in indicator_ids:
        vals = by_indicator[ind]
        periods = sorted(periods_by_indicator[ind])
        if len(periods) > 1:
            warnings.append(
                f"Indicador '{ind}' possui períodos de referência distintos entre os territórios comparados: {periods}."
            )
        indicator_stats[ind] = {
            "count_available": len(vals),
            "min": round(min(vals), 4) if vals else None,
            "max": round(max(vals), 4) if vals else None,
            "mean": round(sum(vals) / len(vals), 4) if vals else None,
            "reference_periods": periods,
        }

    return {
        "territories": territory_codes,
        "indicators": indicator_ids,
        "matrix": matrix,
        "indicator_stats": indicator_stats,
        "missing_pairs": missing_pairs,
        "warnings": warnings,
    }


def rows_to_csv(rows: list[dict[str, Any]]) -> str:
    """Serializa uma lista de dicts em CSV UTF-8 (interoperabilidade RNF-014)."""
    if not rows:
        return ""
    fieldnames = list(rows[0].keys())
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=fieldnames)
    writer.writeheader()
    for row in rows:
        writer.writerow(row)
    return buf.getvalue()


def municipality_report_to_markdown(report: dict[str, Any]) -> str:
    """Renderiza um relatório analítico municipal estruturado em Markdown legível."""
    name = report.get("name", report.get("ibge_code", ""))
    ibge = report.get("ibge_code", "")
    state = report.get("state", {})
    demo = report.get("demography", {})
    edu = report.get("education", {})
    health = report.get("health", {})
    infra = report.get("infrastructure", {})

    lines = [
        f"# Diagnóstico Territorial — {name} ({state.get('abbr', '')})",
        "",
        f"**Código IBGE:** `{ibge}` · **Gerado por:** RootL Atlas v2.0",
        "",
        "## 1. Demografia e Território",
        f"- População (Censo 2022): **{demo.get('population_2022')}**",
        f"- Área territorial (km²): **{demo.get('area_km2')}**",
        f"- Densidade demográfica (hab/km²): **{demo.get('population_density_per_km2')}**",
        f"- Setores censitários: **{demo.get('census_sectors')}**",
        "",
        "## 2. Educação (INEP)",
        f"- Escolas ativas: **{edu.get('schools_active_total')}** (Públicas: {edu.get('schools_public')})",
        f"- Matrículas educação básica: **{edu.get('enrollments_basic')}**",
        f"- Escolas por 10 mil hab.: **{edu.get('schools_per_10k_inhabitants')}**",
        f"- Distância euclidiana média até escola (km): **{edu.get('avg_euclidean_dist_school_km')}**",
        "",
        "## 3. Saúde (DATASUS / CNES)",
        f"- Estabelecimentos cadastrados: **{health.get('facilities_total')}** (Hospitais com leitos: {health.get('hospitals_with_beds')})",
        f"- Leitos SUS: **{health.get('beds_sus')}** (Total: {health.get('beds_total')})",
        f"- Leitos SUS por 10 mil hab.: **{health.get('sus_beds_per_10k_inhabitants')}**",
        f"- Distância euclidiana média até unidade de saúde (km): **{health.get('avg_euclidean_dist_facility_km')}**",
        "",
        "## 4. Infraestrutura Viária (OpenStreetMap)",
        f"- Extensão viária mapeada (km): **{infra.get('road_network_km')}**",
        f"- Densidade viária (km/km²): **{infra.get('road_density_km_per_km2')}**",
        "",
        "## 5. Fontes e Limitações Metodológicas",
    ]
    for src in report.get("sources", []):
        lines.append(f"- **Fonte:** {src}")
    for lim in report.get("limitations", []):
        lines.append(f"- **Limitação:** {lim}")

    return "\n".join(lines) + "\n"
