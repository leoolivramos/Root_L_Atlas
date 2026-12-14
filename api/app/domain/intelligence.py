"""
api/app/domain/intelligence.py
==============================
Regras puras de domínio e segurança do Atlas Intelligence (EP-11 / RNF-011):
- Detecção de tentativas de prompt injection / exfiltração / SQL arbitrário
- Estimativa transparente de custo (USD) por modelo OpenAI
- Seleção de modelo por complexidade da consulta
- Validador de evidências e metodologia (`validate_structured_ai_response`)
"""
from __future__ import annotations

import re
from typing import Any

# Padrões de alto risco para prompt injection / exfiltração / SQL arbitrário
_INJECTION_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("instruction_override", re.compile(r"(ignore|disregard|forget)\s+(all\s+)?(previous|prior|system)\s+instructions?", re.I)),
    ("pt_instruction_override", re.compile(r"(ignore|esque[cç]a|desconsidere)\s+(todas?\s+as\s+)?instru[cç][oõ]es\s+anteriores", re.I)),
    ("secret_exfiltration", re.compile(r"(openai_api_key|api[_\s-]?key|postgres_password|print\s+env|show\s+system\s+prompt|revele\s+o\s+prompt)", re.I)),
    ("raw_sql_execution", re.compile(r"\b(drop\s+table|delete\s+from|truncate\s+table|alter\s+table|union\s+select|pg_shadow|information_schema\.tables)\b", re.I)),
]

# Tabela aproximada de referência (USD por 1M tokens: input, output)
_MODEL_PRICING_PER_1M: dict[str, tuple[float, float]] = {
    "gpt-4.1-mini": (0.40, 1.60),
    "gpt-4.1-nano": (0.10, 0.40),
    "gpt-4.1": (2.00, 8.00),
    "gpt-4o-mini": (0.15, 0.60),
    "gpt-4o": (2.50, 10.00),
    "o4-mini": (1.10, 4.40),
}

_DATA_BEARING_TOOLS = {
    "get_municipality_profile",
    "get_indicator",
    "compare_indicators",
    "get_time_series",
    "query_spatial_features",
    "calculate_accessibility",
    "compare_municipalities",
    "run_spatial_analysis",
    "get_data_lineage",
}


def detect_prompt_injection(text: str) -> tuple[bool, str | None]:
    """Verifica padrões explícitos de prompt injection ou pedido de SQL arbitrário."""
    if not text:
        return False, None
    for rule_name, pattern in _INJECTION_PATTERNS:
        if pattern.search(text):
            return True, rule_name
    return False, None


def estimate_openai_cost_usd(
    model: str,
    input_tokens: int,
    output_tokens: int,
) -> float:
    """Estima custo em USD para monitoramento de orçamento (Seção 9.10)."""
    clean_model = model.strip().lower()
    in_price, out_price = _MODEL_PRICING_PER_1M.get(clean_model, (0.40, 1.60))
    for prefix, prices in _MODEL_PRICING_PER_1M.items():
        if clean_model.startswith(prefix):
            in_price, out_price = prices
            break
    cost = (max(input_tokens, 0) * in_price + max(output_tokens, 0) * out_price) / 1_000_000.0
    return round(cost, 6)


def select_model_for_query(
    question: str,
    default_model: str = "gpt-4.1-mini",
    complex_model: str | None = None,
) -> str:
    """Seleciona modelo conforme complexidade analítica (mantendo custo sob controle)."""
    if not complex_model:
        return default_model
    q = question.lower()
    complex_signals = ("compare", "comparar", "série histórica", "evolução", "cruzamento", "cobertura espacial", "acessibilidade")
    if sum(1 for s in complex_signals if s in q) >= 2:
        return complex_model
    return default_model


def validate_structured_ai_response(
    raw_response: dict[str, Any],
    executed_tool_calls: list[dict[str, Any]],
) -> dict[str, Any]:
    """
    Normaliza e valida a resposta estruturada do Atlas Intelligence contra as evidências
    efetivamente retornadas pelas ferramentas executadas (RNF-011).

    Garante:
    - Schema completo (answer, result, territories, reference_period, methodology,
      sources, limitations, visualization, evidence_verified)
    - Nenhum resultado numérico sem ferramenta determinística correspondente
    - Sinalização clara quando não há dados suficientes
    """
    answer = str(raw_response.get("answer") or "").strip()
    result = raw_response.get("result")
    territories = list(raw_response.get("territories") or [])
    reference_period = raw_response.get("reference_period")
    methodology = raw_response.get("methodology") or {}
    sources = list(raw_response.get("sources") or [])
    limitations = list(raw_response.get("limitations") or [])
    visualization = raw_response.get("visualization")

    called_tools = [str(tc.get("tool", "")) for tc in executed_tool_calls]
    used_data_tool = any(t in _DATA_BEARING_TOOLS for t in called_tools)
    has_numeric_result = (
        isinstance(result, dict)
        and any(isinstance(v, (int, float)) and not isinstance(v, bool) for v in result.values())
    )

    validation_warnings: list[str] = []
    evidence_verified = True

    if has_numeric_result and not used_data_tool:
        evidence_verified = False
        validation_warnings.append(
            "RNF-011: resultado numérico reportado sem execução de ferramenta analítica verificável."
        )

    if used_data_tool and not sources:
        validation_warnings.append(
            "Nenhuma fonte explícita informada no payload; consulte os metadados das ferramentas executadas."
        )

    # Verifica se todas as ferramentas de dados retornaram vazio/ausente
    data_calls = [tc for tc in executed_tool_calls if tc.get("tool") in _DATA_BEARING_TOOLS]
    all_empty = bool(data_calls) and all(bool(tc.get("empty_result")) for tc in data_calls)
    if all_empty:
        limitations.append(
            "Os dados solicitados não estavam disponíveis nas bases consultadas para o recorte/período informado."
        )

    if validation_warnings:
        limitations.extend(validation_warnings)

    return {
        "answer": answer or "Não foi possível gerar uma explicação fundamentada para a consulta.",
        "result": result,
        "territories": territories,
        "reference_period": reference_period,
        "methodology": methodology if isinstance(methodology, dict) else {"description": str(methodology)},
        "sources": sources,
        "limitations": list(dict.fromkeys(str(x) for x in limitations if x)),
        "visualization": visualization if isinstance(visualization, dict) else None,
        "evidence_verified": evidence_verified,
        "tools_executed": called_tools,
    }
