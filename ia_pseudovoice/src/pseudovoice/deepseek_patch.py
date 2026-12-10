"""
Parche de compatibilidad para modelos DeepSeek en modo Thinking / Reasoning (deepseek-flash, deepseek-reasoner).
Garantiza que el campo `reasoning_content` requerido por la API de DeepSeek se preserve
en los mensajes de asistente al interactuar con herramientas o en conversaciones multi-turno.
"""
import logging
import langchain_openai.chat_models.base as base_module
from langchain_core.messages import AIMessage

logger = logging.getLogger("pseudovoice.deepseek_patch")

_original_convert = base_module._convert_message_to_dict


def _deepseek_convert_message_to_dict(message):
    data = _original_convert(message)
    if isinstance(message, AIMessage):
        reasoning = message.additional_kwargs.get("reasoning_content")
        if reasoning:
            data["reasoning_content"] = reasoning
        elif "tool_calls" in data and data["tool_calls"]:
            # DeepSeek exige reasoning_content si hay tool_calls en modo thinking
            data["reasoning_content"] = "Ejecutando herramienta requerida."
    return data


def apply_deepseek_reasoning_patch():
    if base_module._convert_message_to_dict is not _deepseek_convert_message_to_dict:
        base_module._convert_message_to_dict = _deepseek_convert_message_to_dict
        logger.info("✓ DeepSeek reasoning_content patch aplicado exitosamente a langchain_openai.")


apply_deepseek_reasoning_patch()
