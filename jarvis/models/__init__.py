"""Провайдеры нейросетей."""

from .base import (
    ChatMessage,
    ModelBadResponse,
    ModelError,
    ModelProvider,
    ModelReply,
    ModelUnavailable,
    ProviderStatus,
)
from .ollama import OllamaProvider

__all__ = [
    "ChatMessage",
    "ModelBadResponse",
    "ModelError",
    "ModelProvider",
    "ModelReply",
    "ModelUnavailable",
    "OllamaProvider",
    "ProviderStatus",
]
