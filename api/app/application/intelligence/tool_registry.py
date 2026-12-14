"""
api/app/application/intelligence/tool_registry.py
=================================================
Catálogo e executor controlado das 14 ferramentas do Atlas Intelligence (EP-11 / MVP-017).

Garantias de segurança:
- Lista fechada (allowlist) carregada diretamente de `contracts/ai-tools/catalog.yaml`
- Validação estrita de argumentos (`required`, `additionalProperties=false`, limites de linhas)
- Timeout rígido por ferramenta (`asyncio.wait_for`)
- Cache determinístico com TTL para consultas idênticas
- Zero execução de SQL livre: toda ferramenta invoca operações oficiais e parametrizadas
"""
from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path
from typing import Any, Awaitable, Callable

from app.infrastructure.contracts_loader import load_ai_tool_contracts, resolve_contracts_dir


class ToolValidationError(ValueError):
    """Levantada quando o modelo envia uma ferramenta não permitida ou argumentos inválidos."""


class ToolResultCache:
    """Cache determinístico em memória com TTL para chamadas read-only repetidas."""

    def __init__(self, ttl_seconds: int = 300, max_entries: int = 512) -> None:
        self.ttl_seconds = ttl_seconds
        self.max_entries = max_entries
        self._store: dict[str, tuple[float, dict[str, Any]]] = {}

    def _make_key(self, tool_name: str, args: dict[str, Any]) -> str:
        return f"{tool_name}:{json.dumps(args, sort_keys=True, ensure_ascii=False)}"

    def get(self, tool_name: str, args: dict[str, Any]) -> dict[str, Any] | None:
        key = self._make_key(tool_name, args)
        entry = self._store.get(key)
        if not entry:
            return None
        expires_at, payload = entry
        if time.monotonic() > expires_at:
            self._store.pop(key, None)
            return None
        return payload

    def set(self, tool_name: str, args: dict[str, Any], payload: dict[str, Any]) -> None:
        if len(self._store) >= self.max_entries:
            oldest_key = next(iter(self._store))
            self._store.pop(oldest_key, None)
        key = self._make_key(tool_name, args)
        self._store[key] = (time.monotonic() + self.ttl_seconds, payload)


ToolHandler = Callable[[dict[str, Any]], Awaitable[dict[str, Any]]]


class AtlasToolRegistry:
    """Registra, valida e executa as 14 ferramentas permitidas ao agente OpenAI."""

    def __init__(
        self,
        contracts_dir: Path | None = None,
        handlers: dict[str, ToolHandler] | None = None,
        cache: ToolResultCache | None = None,
    ) -> None:
        cdir = contracts_dir or resolve_contracts_dir(None)
        specs = load_ai_tool_contracts(cdir)
        self.specs: dict[str, dict[str, Any]] = {s["name"]: s for s in specs}
        self.cache = cache or ToolResultCache()
        self._handlers: dict[str, ToolHandler] = handlers if handlers is not None else self._build_default_handlers()

    def list_tool_names(self) -> list[str]:
        return list(self.specs.keys())

    def get_openai_function_tools(self) -> list[dict[str, Any]]:
        """Converte o catálogo YAML no formato Function Calling da OpenAI Responses API."""
        return [
            {
                "type": "function",
                "name": spec["name"],
                "description": spec["description"],
                "parameters": spec["parameters"],
            }
            for spec in self.specs.values()
        ]

    def validate_call(self, tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        """Valida se a ferramenta está na allowlist e se os argumentos obedecem ao contrato."""
        if tool_name not in self.specs:
            raise ToolValidationError(
                f"Ferramenta '{tool_name}' não permitida. "
                f"Permitidas: {sorted(self.specs.keys())}"
            )
        if not isinstance(arguments, dict):
            raise ToolValidationError("Argumentos da ferramenta devem ser um objeto JSON.")

        spec = self.specs[tool_name]
        params_schema = spec.get("parameters", {})
        props = params_schema.get("properties", {})
        required = params_schema.get("required", [])

        for req_field in required:
            if req_field not in arguments or arguments[req_field] is None:
                raise ToolValidationError(
                    f"Argumento obrigatório ausente em '{tool_name}': '{req_field}'."
                )

        if params_schema.get("additionalProperties") is False:
            extra_keys = set(arguments.keys()) - set(props.keys())
            if extra_keys:
                raise ToolValidationError(
                    f"Argumentos não permitidos em '{tool_name}': {sorted(extra_keys)}."
                )

        sanitized = dict(arguments)
        # Aplica limite máximo de linhas definido no contrato
        max_rows = int(spec.get("max_rows", 100))
        if "limit" in sanitized and isinstance(sanitized["limit"], int):
            sanitized["limit"] = max(1, min(sanitized["limit"], max_rows))
        return sanitized

    async def execute(
        self,
        tool_name: str,
        arguments: dict[str, Any],
    ) -> dict[str, Any]:
        """Valida, consulta cache, executa com timeout e classifica se resultado veio vazio."""
        clean_args = self.validate_call(tool_name, arguments)

        cached = self.cache.get(tool_name, clean_args)
        if cached is not None:
            return {
                "tool": tool_name,
                "arguments": clean_args,
                "cached": True,
                "empty_result": self._is_empty_payload(cached),
                "output": cached,
            }

        handler = self._handlers.get(tool_name)
        if handler is None:
            raise ToolValidationError(f"Handler não implementado para '{tool_name}'.")

        timeout_s = float(self.specs[tool_name].get("timeout_seconds", 10))
        result = await asyncio.wait_for(handler(clean_args), timeout=timeout_s)
        self.cache.set(tool_name, clean_args, result)

        return {
            "tool": tool_name,
            "arguments": clean_args,
            "cached": False,
            "empty_result": self._is_empty_payload(result),
            "output": result,
        }

    @staticmethod
    def _is_empty_payload(payload: dict[str, Any]) -> bool:
        if not payload:
            return True
        for key in ("count", "total", "valid_points_count"):
            if key in payload and payload[key] == 0:
                return True
        for key in ("values", "results", "territories", "datasets", "features"):
            if key in payload and isinstance(payload[key], list) and len(payload[key]) == 0:
                return True
        return False

    def _build_default_handlers(self) -> dict[str, ToolHandler]:
        """Conecta as 14 ferramentas aos serviços oficiais determinísticos da API v1."""

        async def _search_datasets(args: dict[str, Any]) -> dict[str, Any]:
            from app.interfaces.http.catalog_router import list_datasets

            res = await list_datasets(domain=args.get("domain"), source_id=None)
            q = (args.get("query") or "").strip().lower()
            if q:
                res["datasets"] = [
                    d
                    for d in res["datasets"]
                    if q in json.dumps(d, ensure_ascii=False, default=str).lower()
                ]
                res["count"] = len(res["datasets"])
            return res

        async def _get_dataset_metadata(args: dict[str, Any]) -> dict[str, Any]:
            from app.interfaces.http.catalog_router import get_dataset_metadata

            return await get_dataset_metadata(args["dataset_id"])

        async def _get_data_lineage(args: dict[str, Any]) -> dict[str, Any]:
            etype = args["entity_type"]
            eid = args["entity_id"]
            if etype == "dataset":
                from app.interfaces.http.governance_router import get_dataset_lineage

                return await get_dataset_lineage(eid)
            if etype == "asset":
                from app.interfaces.http.governance_router import get_asset_lineage

                return await get_asset_lineage(eid)
            if etype == "run":
                from app.interfaces.http.governance_router import get_run_lineage

                return await get_run_lineage(eid)
            from app.interfaces.http.indicators_router import get_indicator_lineage

            return await get_indicator_lineage(eid)

        async def _search_territories(args: dict[str, Any]) -> dict[str, Any]:
            from app.interfaces.http.territories_router import list_territories

            return await list_territories(
                type=args.get("territory_type"),
                state_code=None,
                parent_id=None,
                q=args["query"],
                limit=25,
                offset=0,
            )

        async def _get_municipality_profile(args: dict[str, Any]) -> dict[str, Any]:
            from app.interfaces.http.territories_router import get_municipality_profile

            return await get_municipality_profile(args["municipality_code"])

        async def _get_indicator(args: dict[str, Any]) -> dict[str, Any]:
            from app.interfaces.http.indicators_router import get_indicator_values

            resp = await get_indicator_values(
                indicator_id=args["indicator_id"],
                reference_period=args.get("reference_period"),
                ibge_code=args.get("municipality_code"),
                sort="desc",
                limit=50,
                format="json",
            )
            return json.loads(resp.body)

        async def _compare_indicators(args: dict[str, Any]) -> dict[str, Any]:
            from app.interfaces.http.indicators_router import (
                CompareIndicatorsRequest,
                compare_indicators,
            )

            req = CompareIndicatorsRequest(
                territory_codes=args["territory_ids"],
                indicator_ids=args["indicator_ids"],
                reference_period=args.get("reference_period"),
            )
            return await compare_indicators(req)

        async def _get_time_series(args: dict[str, Any]) -> dict[str, Any]:
            from app.interfaces.http.indicators_router import get_indicator_series

            res = await get_indicator_series(
                indicator_id=args["indicator_id"],
                territory_id=args["territory_id"],
            )
            start_p = args.get("start_period")
            end_p = args.get("end_period")
            if start_p or end_p:
                pts = [
                    p
                    for p in res.get("points", [])
                    if (not start_p or str(p.get("reference_period", "")) >= str(start_p))
                    and (not end_p or str(p.get("reference_period", "")) <= str(end_p))
                ]
                res["points"] = pts
                res["periods_count"] = len(pts)
            return res

        async def _query_spatial_features(args: dict[str, Any]) -> dict[str, Any]:
            from app.interfaces.http.geo_router import SpatialQueryRequest, run_spatial_query

            req = SpatialQueryRequest(
                layer=args["layer"],
                operation=args["operation"],
                municipality_code=args.get("municipality_code"),
                radius_km=float(args.get("radius_km", 5.0)),
                limit=int(args.get("limit", 50)),
            )
            return await run_spatial_query(req)

        async def _calculate_accessibility(args: dict[str, Any]) -> dict[str, Any]:
            from app.interfaces.http.geo_router import (
                AccessibilityQueryRequest,
                run_accessibility_analysis,
            )

            tid = str(args["territory_id"])
            ibge = tid.split(":", 1)[1] if ":" in tid else tid
            req = AccessibilityQueryRequest(
                domain=args["domain"],
                municipality_code=ibge,
                threshold_km=float(args.get("threshold_km", 5.0)),
            )
            return await run_accessibility_analysis(req)

        async def _compare_municipalities(args: dict[str, Any]) -> dict[str, Any]:
            from app.interfaces.http.indicators_router import (
                CompareIndicatorsRequest,
                compare_indicators,
            )

            req = CompareIndicatorsRequest(
                territory_codes=args["municipality_codes"],
                indicator_ids=args["indicator_ids"],
            )
            return await compare_indicators(req)

        async def _run_spatial_analysis(args: dict[str, Any]) -> dict[str, Any]:
            from app.interfaces.http.analytics_router import (
                CrossAnalysisRequest,
                run_cross_analysis,
            )

            domain = args["domain"]
            atype = "population_vs_schools"
            if domain == "health":
                atype = "population_vs_health"
            elif domain == "infrastructure":
                atype = "roads_vs_schools"

            req = CrossAnalysisRequest(
                analysis_type=atype,
                state_code=args.get("state_code"),
                limit=int(args.get("limit", 20)),
            )
            return await run_cross_analysis(req)

        async def _generate_chart_spec(args: dict[str, Any]) -> dict[str, Any]:
            return {
                "type": "chart",
                "specification": {
                    "chart_type": args["chart_type"],
                    "title": args["title"],
                    "x_label": args.get("x_label", ""),
                    "y_label": args.get("y_label", ""),
                    "series": args["series"],
                },
            }

        async def _generate_map_spec(args: dict[str, Any]) -> dict[str, Any]:
            return {
                "type": "map",
                "specification": {
                    "layer": args["layer"],
                    "title": args["title"],
                    "metric": args.get("metric"),
                    "territory_codes": args.get("territory_codes", []),
                },
            }

        return {
            "search_datasets": _search_datasets,
            "get_dataset_metadata": _get_dataset_metadata,
            "get_data_lineage": _get_data_lineage,
            "search_territories": _search_territories,
            "get_municipality_profile": _get_municipality_profile,
            "get_indicator": _get_indicator,
            "compare_indicators": _compare_indicators,
            "get_time_series": _get_time_series,
            "query_spatial_features": _query_spatial_features,
            "calculate_accessibility": _calculate_accessibility,
            "compare_municipalities": _compare_municipalities,
            "run_spatial_analysis": _run_spatial_analysis,
            "generate_chart_spec": _generate_chart_spec,
            "generate_map_spec": _generate_map_spec,
        }
