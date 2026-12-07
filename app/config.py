"""Configuración centralizada y constantes globales del agente.

Todas las credenciales y parámetros sensibles se leen desde variables de entorno
(o desde `.env` mediante python-dotenv), nunca en texto plano en el código.
"""

from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

# Raíz del repositorio (agente-triaje-solicitudes/)
BASE_DIR = Path(__file__).resolve().parent.parent

# Carga .env si existe en la raíz del proyecto (no sobrescribe env del sistema/Railway)
load_dotenv(BASE_DIR / ".env", override=False)

# Rutas principales
DATA_DIR = BASE_DIR / "data"
PROMPTS_DIR = BASE_DIR / "prompts"
LOGS_DIR = BASE_DIR / "logs"

DATA_CSV_PATH = Path(os.getenv("DATA_CSV_PATH", str(DATA_DIR / "solicitudes_demo.csv")))
if not DATA_CSV_PATH.is_absolute():
    DATA_CSV_PATH = BASE_DIR / DATA_CSV_PATH

PROMPT_CONSULTA_PATH = PROMPTS_DIR / "sistema_consulta.md"
PROMPT_TRIAJE_PATH = PROMPTS_DIR / "sistema_triaje.md"

# Presupuesto del ciclo agéntico (no negociable)
MAX_TURNOS = 5
MAX_HERRAMIENTAS = 6

# Modelo Gemini
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-2.5-flash").strip() or "gemini-2.5-flash"

# Telegram
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
TELEGRAM_USUARIOS_PERMITIDOS_RAW = os.getenv("TELEGRAM_USUARIOS_PERMITIDOS", "").strip()

# Google Sheets
GOOGLE_TOKEN_JSON = os.getenv("GOOGLE_TOKEN_JSON", "").strip()
GOOGLE_SHEETS_ID = os.getenv("GOOGLE_SHEETS_ID", "").strip()
GOOGLE_SHEETS_HOJA = os.getenv("GOOGLE_SHEETS_HOJA", "Solicitudes").strip() or "Solicitudes"
CLIENT_SECRETS_PATH = BASE_DIR / "client_secrets.json"

# Worker
try:
    INTERVALO_MINUTOS = max(1, int(os.getenv("INTERVALO_MINUTOS", "5")))
except ValueError:
    INTERVALO_MINUTOS = 5

USAR_SIMULADO_DEFAULT = os.getenv("USAR_SIMULADO", "false").strip().lower() in {
    "1",
    "true",
    "si",
    "sí",
    "yes",
}

# Catálogos cerrados de dominio
AREAS_VALIDAS = [
    "Infraestructura",
    "Servicios Escolares",
    "Atencion Ciudadana",
    "Sistemas",
]

URGENCIAS_VALIDAS = [
    "Alta",
    "Media",
    "Baja",
]

ESTATUS_VALIDOS = [
    "Pendiente",
    "En proceso",
    "Resuelta",
]

SENTIMIENTOS_VALIDOS = [
    "Positivo",
    "Neutro",
    "Negativo",
]

PRIORIDAD_URGENCIA = {
    "alta": 0,
    "media": 1,
    "baja": 2,
}

COLUMNAS_SOLICITUDES = [
    "id",
    "fecha",
    "solicitante",
    "sede_colonia",
    "descripcion",
    "area_responsable",
    "urgencia",
    "estatus",
    "procesado",
]
