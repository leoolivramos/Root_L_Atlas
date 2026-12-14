"""Atlas Core — Identidade territorial e resolução explícita de entidades."""
from core.entity_resolver import (
    EntityResolutionResult,
    EntityResolver,
    ResolutionMethod,
    canonical_territory_id,
)

__all__ = [
    "EntityResolutionResult",
    "EntityResolver",
    "ResolutionMethod",
    "canonical_territory_id",
]
