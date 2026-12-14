"""Cliente backend exclusivo para a OpenAI Responses API."""
from app.infrastructure.openai.responses_client import OpenAIResponsesClient, ResponsesTurnResult

__all__ = ["OpenAIResponsesClient", "ResponsesTurnResult"]
