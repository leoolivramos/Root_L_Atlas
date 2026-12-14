"""
api/app/infrastructure/openai/responses_client.py
=================================================
Cliente backend para a OpenAI Responses API (EP-11 / MVP-016).

Regras de segurança:
- A chave `OPENAI_API_KEY` permanece exclusivamente no backend (nunca exposta ao frontend ou logs).
- Limite rígido de tokens (`max_output_tokens`) e timeout explícito por chamada.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any


@dataclass
class ToolCallRequest:
    call_id: str
    name: str
    arguments: dict[str, Any]


@dataclass
class ResponsesTurnResult:
    response_id: str
    model: str
    output_text: str
    tool_calls: list[ToolCallRequest] = field(default_factory=list)
    input_tokens: int = 0
    output_tokens: int = 0


class OpenAIResponsesClient:
    """Wrapper fino sobre `openai.AsyncOpenAI().responses.create(...)`."""

    def __init__(
        self,
        api_key: str,
        default_model: str = "gpt-4.1-mini",
        max_output_tokens: int = 2000,
        timeout_seconds: float = 45.0,
    ) -> None:
        self._api_key = api_key.strip()
        self.default_model = default_model
        self.max_output_tokens = max_output_tokens
        self.timeout_seconds = timeout_seconds
        self._client: Any = None

    @property
    def is_configured(self) -> bool:
        return bool(self._api_key)

    def _get_client(self) -> Any:
        if not self._api_key:
            raise RuntimeError(
                "OPENAI_API_KEY não configurada no backend. "
                "Defina a variável no arquivo .env do servidor."
            )
        if self._client is None:
            from openai import AsyncOpenAI

            self._client = AsyncOpenAI(
                api_key=self._api_key,
                timeout=self.timeout_seconds,
                max_retries=2,
            )
        return self._client

    async def create_response(
        self,
        *,
        instructions: str,
        input_items: str | list[dict[str, Any]],
        tools: list[dict[str, Any]],
        model: str | None = None,
        previous_response_id: str | None = None,
    ) -> ResponsesTurnResult:
        """Executa uma chamada à OpenAI Responses API e normaliza texto, tool calls e uso."""
        client = self._get_client()
        chosen_model = model or self.default_model

        kwargs: dict[str, Any] = {
            "model": chosen_model,
            "instructions": instructions,
            "input": input_items,
            "tools": tools,
            "max_output_tokens": self.max_output_tokens,
        }
        if previous_response_id:
            kwargs["previous_response_id"] = previous_response_id

        resp = await client.responses.create(**kwargs)

        tool_calls: list[ToolCallRequest] = []
        for item in getattr(resp, "output", []) or []:
            item_type = getattr(item, "type", None) or (item.get("type") if isinstance(item, dict) else None)
            if item_type == "function_call":
                call_id = getattr(item, "call_id", None) or (item.get("call_id") if isinstance(item, dict) else "")
                name = getattr(item, "name", None) or (item.get("name") if isinstance(item, dict) else "")
                raw_args = getattr(item, "arguments", None) or (item.get("arguments") if isinstance(item, dict) else "{}")
                try:
                    parsed_args = json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args)
                except Exception:
                    parsed_args = {}
                tool_calls.append(
                    ToolCallRequest(call_id=str(call_id), name=str(name), arguments=parsed_args)
                )

        usage = getattr(resp, "usage", None)
        in_tok = int(getattr(usage, "input_tokens", 0) or 0) if usage else 0
        out_tok = int(getattr(usage, "output_tokens", 0) or 0) if usage else 0

        return ResponsesTurnResult(
            response_id=str(getattr(resp, "id", "")),
            model=str(getattr(resp, "model", chosen_model)),
            output_text=str(getattr(resp, "output_text", "") or ""),
            tool_calls=tool_calls,
            input_tokens=in_tok,
            output_tokens=out_tok,
        )
