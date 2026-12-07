# Agente de Triaje y Seguimiento de Solicitudes

Sistema agéntico en **Python puro** con el SDK oficial `google-genai` (sin frameworks opacos como LangChain, LlamaIndex, Make.com ni n8n) para clasificar automáticamente solicitudes ciudadanas/escolares y responder consultas estadísticas verificables por CLI, Telegram y Worker continuo en Docker/Railway.

## Principios de arquitectura

- **Aislamiento del SDK**: `app/modelo.py` es el único módulo que importa `google.genai`, con `automatic_function_calling` desactivado (`disable=True`) y reintentos HTTP (`HttpRetryOptions`) ante errores `503`/`429`.
- **Ciclo agéntico bajo presupuesto**: `app/agente.py` controla `MAX_TURNOS = 5` y `MAX_HERRAMIENTAS = 6`, preserva los objetos `Content` exactos del modelo y envía todas las `function_response` de un turno en un solo mensaje de usuario con su `id`.
- **Herramientas deterministas sin excepciones**: `app/herramientas.py` carga datos con `dtype=str`, normaliza con `NFKD` y ante cualquier error devuelve `{"ok": false, "error": "...", "valores_validos": [...]}`.
- **Guardia numérica determinista**: `app/guardia.py` valida que cada cifra emitida en la respuesta exista en la pregunta o en los resultados de las herramientas (1 turno de autocorrección y `[Aviso]` visible si persiste).
- **Triaje idempotente**: `app/triaje.py` solo procesa filas con `procesado != "SI"` y persiste inmediatamente cada fila exitosa.
- **Canales desacoplados**: `app/cli.py`, `app/bot.py` y `app/worker.py` comparten el mismo núcleo sin duplicar prompts ni importar `google.genai`.

## Instalación local

```bash
python -m venv .venv
# Windows PowerShell:
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
cp .env.example .env
```

## Pruebas sin red ni consumo de cuota

```bash
# Batería unitaria completa (imprime OK al final)
python -m pruebas.test_agente

# Consulta en modo simulado
python -m app.cli --consulta "¿Cuántas solicitudes urgentes hay?" --simulado

# Triaje de una sola pasada en modo simulado
python -m app.cli --triaje --una-vez --simulado

# Worker en modo una sola pasada (simulado)
python -m app.worker --una-vez --simulado
```

## Uso con Gemini y Telegram (producción)

Configura las variables de entorno en `.env` (local) o en el panel de **Railway**:
- `GEMINI_API_KEY`
- `GEMINI_MODEL` (por defecto `gemini-2.5-flash`)
- `TELEGRAM_BOT_TOKEN`
- `TELEGRAM_USUARIOS_PERMITIDOS` (IDs numéricos separados por coma; si está vacío, el bot no atiende a nadie)
- `GOOGLE_TOKEN_JSON`, `GOOGLE_SHEETS_ID`, `GOOGLE_SHEETS_HOJA` (opcionales para Google Sheets)
- `INTERVALO_MINUTOS` (por defecto `5`)

## Docker y Railway

```bash
docker build -t agente-triaje-solicitudes .

# Verificar que ningún secreto se incluyó en la imagen
docker run --rm --entrypoint ls agente-triaje-solicitudes -A /app

# Ejecutar una sola pasada en modo simulado
docker run --rm agente-triaje-solicitudes --una-vez --simulado
```

En **Railway**, despliega directamente desde el `Dockerfile`: sin argumentos ejecuta `python -m app.worker` en modo continuo (triaje periódico + bot de Telegram en paralelo).
