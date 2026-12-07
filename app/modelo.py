"""ÚNICO módulo del proyecto que importa `google.genai`.

Encapsula la inicialización del cliente oficial de Gemini con reintentos HTTP
para tolerar errores 503 UNAVAILABLE y 429, desactiva el `automatic_function_calling`
y soporta `forzar_texto=True` mediante `FunctionCallingConfig(mode="NONE")`.
"""

from __future__ import annotations

from typing import Any

from google import genai
from google.genai import types

from app.config import GEMINI_API_KEY, GEMINI_MODEL

_CLIENTE: genai.Client | None = None


def obtener_cliente() -> genai.Client:
    """Inicializa (de forma perezosa) `genai.Client` con HttpRetryOptions."""
    global _CLIENTE
    if _CLIENTE is None:
        if not GEMINI_API_KEY:
            raise RuntimeError(
                "GEMINI_API_KEY no está configurada. Defínela en .env o usa --simulado."
            )
        http_options = types.HttpOptions(
            retry_options=types.HttpRetryOptions(
                attempts=5,
                initial_delay=2.0,
                max_delay=30.0,
            )
        )
        _CLIENTE = genai.Client(api_key=GEMINI_API_KEY, http_options=http_options)
    return _CLIENTE


def _convertir_mensaje(item: Any) -> types.Content:
    """Preserva objetos `types.Content` exactos del modelo y convierte dicts de usuario."""
    if isinstance(item, types.Content):
        return item

    role = item.get("role", "user")
    partes_raw = item.get("parts", [])
    partes: list[types.Part] = []

    for parte in partes_raw:
        if isinstance(parte, types.Part):
            partes.append(parte)
        elif isinstance(parte, str):
            partes.append(types.Part.from_text(text=parte))
        elif isinstance(parte, dict):
            if "text" in parte:
                partes.append(types.Part.from_text(text=str(parte["text"])))
            elif "function_response" in parte:
                fr = parte["function_response"]
                partes.append(
                    types.Part(
                        function_response=types.FunctionResponse(
                            id=fr.get("id"),
                            name=fr["name"],
                            response=fr["response"],
                        )
                    )
                )

    return types.Content(role=role, parts=partes)


def _construir_herramientas(declaraciones: list[dict[str, Any]] | None) -> list[types.Tool] | None:
    if not declaraciones:
        return None
    fns = [
        types.FunctionDeclaration(
            name=d["name"],
            description=d.get("description", ""),
            parameters_json_schema=d.get("parameters"),
        )
        for d in declaraciones
    ]
    return [types.Tool(function_declarations=fns)]


def llamar_modelo(
    historial: list[Any],
    sistema: str,
    declaraciones: list[dict[str, Any]] | None = None,
    forzar_texto: bool = False,
) -> dict[str, Any]:
    """Invoca a Gemini con `automatic_function_calling` desactivado.

    Devuelve un diccionario uniforme:
    {
        "texto": str,
        "llamadas": [{"id": str, "name": str, "args": dict}, ...],
        "contenido": types.Content | None,
    }
    """
    cliente = obtener_cliente()
    contenidos = [_convertir_mensaje(m) for m in historial]

    config_kwargs: dict[str, Any] = {
        "system_instruction": sistema,
        "automatic_function_calling": types.AutomaticFunctionCallingConfig(disable=True),
    }

    tools = _construir_herramientas(declaraciones)
    if tools:
        config_kwargs["tools"] = tools

    if forzar_texto:
        config_kwargs["tool_config"] = types.ToolConfig(
            function_calling_config=types.FunctionCallingConfig(mode="NONE")
        )

    config = types.GenerateContentConfig(**config_kwargs)
    respuesta = cliente.models.generate_content(
        model=GEMINI_MODEL,
        contents=contenidos,
        config=config,
    )

    contenido_modelo = None
    if respuesta.candidates:
        contenido_modelo = respuesta.candidates[0].content

    llamadas: list[dict[str, Any]] = []
    textos: list[str] = []

    if contenido_modelo and contenido_modelo.parts:
        for idx, part in enumerate(contenido_modelo.parts):
            fc = getattr(part, "function_call", None)
            if fc is not None:
                call_id = getattr(fc, "id", None) or f"call_{idx + 1}"
                args = dict(fc.args) if getattr(fc, "args", None) else {}
                llamadas.append(
                    {
                        "id": call_id,
                        "name": fc.name,
                        "args": args,
                    }
                )
            txt = getattr(part, "text", None)
            if txt:
                textos.append(txt)

    texto_final = "\n".join(textos).strip()
    if not texto_final and not llamadas and getattr(respuesta, "text", None):
        texto_final = str(respuesta.text).strip()

    return {
        "texto": texto_final,
        "llamadas": llamadas,
        "contenido": contenido_modelo,
    }
