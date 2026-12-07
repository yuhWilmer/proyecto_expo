"""Capa de datos, normalización y herramientas deterministas de consulta.

Reglas de diseño:
- Carga con `dtype=str` y `keep_default_na=False` para evitar conversiones implícitas.
- Normalización Unicode NFKD (minúsculas, sin acentos, espacios colapsados).
- Exactamente 4 métodos fijos en `Herramientas` y sus esquemas JSON en `DECLARACIONES`.
- Nunca lanza excepciones hacia el modelo: todo error de argumento devuelve
  `{"ok": False, "error": "...", "valores_validos": [...]}`.
- Nunca ejecuta código generado por el LLM.
"""

from __future__ import annotations

import difflib
import json
import re
import unicodedata
from pathlib import Path
from typing import Any

import pandas as pd

from app.config import (
    AREAS_VALIDAS,
    CLIENT_SECRETS_PATH,
    COLUMNAS_SOLICITUDES,
    DATA_CSV_PATH,
    ESTATUS_VALIDOS,
    GOOGLE_SHEETS_HOJA,
    GOOGLE_SHEETS_ID,
    GOOGLE_TOKEN_JSON,
    PRIORIDAD_URGENCIA,
    URGENCIAS_VALIDAS,
)

CAMPOS_RANKING_VALIDOS = [
    "area_responsable",
    "urgencia",
    "estatus",
    "sede_colonia",
]

COLUMNAS_PUBLICAS = [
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


def normalizar(texto: Any) -> str:
    """Convierte a minúsculas, elimina acentos (NFKD) y colapsa espacios múltiples."""
    if texto is None:
        return ""
    s = str(texto).strip().lower()
    s = unicodedata.normalize("NFKD", s)
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    s = re.sub(r"\s+", " ", s)
    return s.strip()


def _variantes_palabra(palabra: str) -> set[str]:
    """Genera variantes simples singular/plural para búsqueda en español."""
    variantes = {palabra}
    if len(palabra) > 3:
        if palabra.endswith("es"):
            variantes.add(palabra[:-2])
            variantes.add(palabra[:-1])
        elif palabra.endswith("s"):
            variantes.add(palabra[:-1])
        else:
            variantes.add(palabra + "s")
            variantes.add(palabra + "es")
    return variantes


def _preparar_dataframe(df: pd.DataFrame) -> pd.DataFrame:
    """Asegura columnas esperadas, tipo string y columnas normalizadas."""
    df = df.copy()
    for col in COLUMNAS_SOLICITUDES:
        if col not in df.columns:
            df[col] = ""
        df[col] = df[col].fillna("").astype(str).str.strip()

    df["sede_norm"] = df["sede_colonia"].map(normalizar)
    df["descripcion_norm"] = df["descripcion"].map(normalizar)
    df["area_norm"] = df["area_responsable"].map(normalizar)
    df["urgencia_norm"] = df["urgencia"].map(normalizar)
    df["estatus_norm"] = df["estatus"].map(normalizar)
    return df


def cargar_csv(ruta: Path | str | None = None) -> pd.DataFrame:
    """Carga el CSV local con dtype=str y keep_default_na=False."""
    path = Path(ruta) if ruta is not None else DATA_CSV_PATH
    df = pd.read_csv(path, dtype=str, keep_default_na=False)
    return _preparar_dataframe(df)


def guardar_csv(df: pd.DataFrame, ruta: Path | str | None = None) -> None:
    """Guarda únicamente las columnas de negocio en el CSV local."""
    path = Path(ruta) if ruta is not None else DATA_CSV_PATH
    columnas_existentes = [c for c in df.columns if not c.endswith("_norm")]
    # Preserva orden estándar primero y luego cualquier columna extra (ej. sentimiento, accion_sugerida)
    ordenadas = [c for c in COLUMNAS_SOLICITUDES if c in columnas_existentes]
    extras = [c for c in columnas_existentes if c not in ordenadas]
    df[ordenadas + extras].to_csv(path, index=False, encoding="utf-8")


class ClienteGoogleSheets:
    """Interfaz limpia para leer y actualizar Google Sheets vía gspread.

    Usa `GOOGLE_TOKEN_JSON` (variable de entorno con JSON de service account o
    token OAuth autorizado) con fallback local a `client_secrets.json`.
    """

    SCOPES = [
        "https://www.googleapis.com/auth/spreadsheets",
        "https://www.googleapis.com/auth/drive",
    ]

    def __init__(
        self,
        spreadsheet_id: str | None = None,
        nombre_hoja: str | None = None,
        token_json: str | None = None,
        client_secrets_path: Path | None = None,
    ) -> None:
        self.spreadsheet_id = (spreadsheet_id or GOOGLE_SHEETS_ID).strip()
        self.nombre_hoja = (nombre_hoja or GOOGLE_SHEETS_HOJA).strip()
        self.token_json = (token_json if token_json is not None else GOOGLE_TOKEN_JSON).strip()
        self.client_secrets_path = client_secrets_path or CLIENT_SECRETS_PATH
        self._worksheet = None

    @property
    def disponible(self) -> bool:
        return bool(self.spreadsheet_id) and (
            bool(self.token_json) or self.client_secrets_path.exists()
        )

    def _conectar(self):
        if self._worksheet is not None:
            return self._worksheet

        import gspread
        from google.oauth2.credentials import Credentials as OAuthCredentials
        from google.oauth2.service_account import Credentials as ServiceCredentials

        creds = None
        if self.token_json:
            info = json.loads(self.token_json)
            if info.get("type") == "service_account":
                creds = ServiceCredentials.from_service_account_info(info, scopes=self.SCOPES)
            else:
                creds = OAuthCredentials.from_authorized_user_info(info, scopes=self.SCOPES)
        elif self.client_secrets_path.exists():
            info = json.loads(self.client_secrets_path.read_text(encoding="utf-8"))
            if info.get("type") == "service_account":
                creds = ServiceCredentials.from_service_account_file(
                    str(self.client_secrets_path), scopes=self.SCOPES
                )
            else:
                # Flujo OAuth local para desarrollo interactivo
                from google_auth_oauthlib.flow import InstalledAppFlow

                flow = InstalledAppFlow.from_client_secrets_file(
                    str(self.client_secrets_path), self.SCOPES
                )
                creds = flow.run_local_server(port=0)
        else:
            raise RuntimeError(
                "No se encontró GOOGLE_TOKEN_JSON ni client_secrets.json para Google Sheets."
            )

        cliente = gspread.authorize(creds)
        libro = cliente.open_by_key(self.spreadsheet_id)
        self._worksheet = libro.worksheet(self.nombre_hoja)
        return self._worksheet

    def leer_dataframe(self) -> pd.DataFrame:
        ws = self._conectar()
        valores = ws.get_all_values()
        if not valores:
            return _preparar_dataframe(pd.DataFrame(columns=COLUMNAS_SOLICITUDES))
        encabezados = [h.strip() for h in valores[0]]
        filas = valores[1:]
        df = pd.DataFrame(filas, columns=encabezados, dtype=str)
        return _preparar_dataframe(df)

    def actualizar_fila(self, indice_cero: int, actualizaciones: dict[str, str]) -> None:
        """Actualiza celdas específicas de una fila (indice_cero=0 es la primera fila de datos)."""
        ws = self._conectar()
        encabezados = [h.strip() for h in ws.row_values(1)]
        fila_hoja = indice_cero + 2  # fila 1 son encabezados

        for columna, valor in actualizaciones.items():
            if columna not in encabezados:
                encabezados.append(columna)
                ws.update_cell(1, len(encabezados), columna)
            col_idx = encabezados.index(columna) + 1
            ws.update_cell(fila_hoja, col_idx, str(valor))


def cargar_datos(ruta_csv: Path | str | None = None, usar_sheets: bool = False) -> pd.DataFrame:
    """Carga el dataset desde Google Sheets (si está configurado y activo) o desde CSV local."""
    if usar_sheets:
        sheets = ClienteGoogleSheets()
        if sheets.disponible:
            return sheets.leer_dataframe()
    return cargar_csv(ruta_csv)


class Herramientas:
    """Conjunto cerrado de 4 herramientas deterministas sobre solicitudes."""

    def __init__(self, df: pd.DataFrame) -> None:
        self.df = _preparar_dataframe(df)
        self._mapa_areas = {normalizar(v): v for v in AREAS_VALIDAS}
        self._mapa_urgencias = {normalizar(v): v for v in URGENCIAS_VALIDAS}
        self._mapa_estatus = {normalizar(v): v for v in ESTATUS_VALIDOS}
        self._sedes_unicas = sorted(
            {s for s in self.df["sede_colonia"].tolist() if s}
        )
        self._mapa_sedes = {normalizar(s): s for s in self._sedes_unicas}

    @classmethod
    def desde_csv(cls, ruta: Path | str | None = None) -> "Herramientas":
        return cls(cargar_csv(ruta))

    @classmethod
    def desde_fuente(
        cls, ruta_csv: Path | str | None = None, usar_sheets: bool = False
    ) -> "Herramientas":
        return cls(cargar_datos(ruta_csv=ruta_csv, usar_sheets=usar_sheets))

    def _validar_catalogo(
        self, valor: str | None, mapa: dict[str, str], validos: list[str], etiqueta: str
    ) -> tuple[str | None, dict[str, Any] | None]:
        if valor is None or str(valor).strip() == "":
            return None, None
        norm = normalizar(valor)
        if norm not in mapa:
            return None, {
                "ok": False,
                "error": f"{etiqueta} inválida: '{valor}'",
                "valores_validos": list(validos),
            }
        return norm, None

    def _validar_sede(self, sede_colonia: str | None) -> tuple[str | None, dict[str, Any] | None]:
        if sede_colonia is None or str(sede_colonia).strip() == "":
            return None, None
        norm = normalizar(sede_colonia)
        if norm in self._mapa_sedes:
            return norm, None

        # Sugerir hasta 5 sedes parecidas
        claves_norm = list(self._mapa_sedes.keys())
        cercanas = difflib.get_close_matches(norm, claves_norm, n=5, cutoff=0.35)
        # Fallback por subcadena si difflib devolvió pocas
        for clave in claves_norm:
            if len(cercanas) >= 5:
                break
            if (norm in clave or clave in norm) and clave not in cercanas:
                cercanas.append(clave)
        sugerencias = [self._mapa_sedes[c] for c in cercanas[:5]]
        if not sugerencias:
            sugerencias = self._sedes_unicas[:5]

        return None, {
            "ok": False,
            "error": f"Sede/colonia sin coincidencias exactas: '{sede_colonia}'",
            "valores_validos": sugerencias,
        }

    def _filtrar(
        self,
        area: str | None = None,
        urgencia: str | None = None,
        estatus: str | None = None,
        sede_colonia: str | None = None,
    ) -> tuple[pd.DataFrame | None, dict[str, Any] | None]:
        area_norm, err = self._validar_catalogo(area, self._mapa_areas, AREAS_VALIDAS, "Área")
        if err:
            return None, err

        urg_norm, err = self._validar_catalogo(
            urgencia, self._mapa_urgencias, URGENCIAS_VALIDAS, "Urgencia"
        )
        if err:
            return None, err

        est_norm, err = self._validar_catalogo(
            estatus, self._mapa_estatus, ESTATUS_VALIDOS, "Estatus"
        )
        if err:
            return None, err

        sede_norm, err = self._validar_sede(sede_colonia)
        if err:
            return None, err

        sub = self.df
        if area_norm is not None:
            sub = sub[sub["area_norm"] == area_norm]
        if urg_norm is not None:
            sub = sub[sub["urgencia_norm"] == urg_norm]
        if est_norm is not None:
            sub = sub[sub["estatus_norm"] == est_norm]
        if sede_norm is not None:
            sub = sub[sub["sede_norm"] == sede_norm]

        return sub, None

    @staticmethod
    def _serializar_filas(df: pd.DataFrame) -> list[dict[str, str]]:
        cols = [c for c in COLUMNAS_PUBLICAS if c in df.columns]
        return df[cols].to_dict(orient="records")

    # ------------------------------------------------------------------
    # 1. buscar_solicitudes
    # ------------------------------------------------------------------
    def buscar_solicitudes(self, texto: str) -> dict[str, Any]:
        """Busca coincidencias por palabras clave normalizadas (hasta 15 registros)."""
        texto_norm = normalizar(texto)
        if not texto_norm:
            return {
                "ok": False,
                "error": "El parámetro 'texto' no puede estar vacío.",
                "valores_validos": [],
            }

        tokens = [t for t in re.findall(r"[a-z0-9]+", texto_norm) if len(t) >= 2]
        if not tokens:
            return {
                "ok": False,
                "error": "Proporciona al menos una palabra clave de búsqueda válida.",
                "valores_validos": [],
            }

        variantes_por_token = [_variantes_palabra(tok) for tok in tokens]

        def _coincide(fila: pd.Series) -> bool:
            campo = " ".join(
                [
                    fila["descripcion_norm"],
                    fila["sede_norm"],
                    fila["area_norm"],
                    normalizar(fila["solicitante"]),
                    normalizar(fila["id"]),
                ]
            )
            palabras_campo = set(re.findall(r"[a-z0-9]+", campo))
            for variantes in variantes_por_token:
                if any(v in palabras_campo or v in campo for v in variantes):
                    continue
                return False
            return True

        mascara = self.df.apply(_coincide, axis=1)
        coincidencias = self.df[mascara]
        total = int(len(coincidencias))
        muestra = coincidencias.head(15)

        return {
            "ok": True,
            "consulta": texto,
            "total_encontradas": total,
            "mostradas": int(len(muestra)),
            "solicitudes": self._serializar_filas(muestra),
        }

    # ------------------------------------------------------------------
    # 2. contar_solicitudes
    # ------------------------------------------------------------------
    def contar_solicitudes(
        self,
        area: str | None = None,
        urgencia: str | None = None,
        estatus: str | None = None,
        sede_colonia: str | None = None,
    ) -> dict[str, Any]:
        """Cuenta registros que cumplan todos los filtros activos."""
        sub, err = self._filtrar(
            area=area, urgencia=urgencia, estatus=estatus, sede_colonia=sede_colonia
        )
        if err:
            return err

        filtros_activos = {
            k: v
            for k, v in {
                "area": area,
                "urgencia": urgencia,
                "estatus": estatus,
                "sede_colonia": sede_colonia,
            }.items()
            if v is not None and str(v).strip() != ""
        }

        return {
            "ok": True,
            "total": int(len(sub)),
            "filtros": filtros_activos,
        }

    # ------------------------------------------------------------------
    # 3. ranking_solicitudes
    # ------------------------------------------------------------------
    def ranking_solicitudes(
        self,
        por: str,
        top: int = 5,
        urgencia: str | None = None,
        estatus: str | None = None,
    ) -> dict[str, Any]:
        """Agrupa de mayor a menor por area_responsable, urgencia, estatus o sede_colonia."""
        por_limpio = str(por).strip() if por is not None else ""
        if por_limpio not in CAMPOS_RANKING_VALIDOS:
            return {
                "ok": False,
                "error": f"Campo de agrupación inválido: '{por}'",
                "valores_validos": list(CAMPOS_RANKING_VALIDOS),
            }

        try:
            top_int = int(top)
        except (TypeError, ValueError):
            return {
                "ok": False,
                "error": f"El parámetro 'top' debe ser un entero positivo, recibido: '{top}'",
                "valores_validos": [1, 3, 5, 10],
            }
        if top_int < 1 or top_int > 50:
            return {
                "ok": False,
                "error": "El parámetro 'top' debe estar entre 1 y 50.",
                "valores_validos": [1, 3, 5, 10],
            }

        sub, err = self._filtrar(urgencia=urgencia, estatus=estatus)
        if err:
            return err

        serie = sub[por_limpio].replace("", "(Sin asignar)")
        conteos = serie.value_counts().head(top_int)
        ranking = [
            {"categoria": str(cat), "total": int(cnt)}
            for cat, cnt in conteos.items()
        ]

        return {
            "ok": True,
            "agrupado_por": por_limpio,
            "total_registros_evaluados": int(len(sub)),
            "ranking": ranking,
        }

    # ------------------------------------------------------------------
    # 4. listar_solicitudes
    # ------------------------------------------------------------------
    def listar_solicitudes(
        self,
        limite: int = 10,
        area: str | None = None,
        urgencia: str | None = None,
        estatus: str | None = None,
    ) -> dict[str, Any]:
        """Requiere al menos un filtro y ordena por urgencia (Alta > Media > Baja)."""
        tiene_filtro = any(
            v is not None and str(v).strip() != "" for v in (area, urgencia, estatus)
        )
        if not tiene_filtro:
            return {
                "ok": False,
                "error": "Debes especificar al menos un filtro (area, urgencia o estatus).",
                "valores_validos": ["area", "urgencia", "estatus"],
            }

        try:
            limite_int = int(limite)
        except (TypeError, ValueError):
            return {
                "ok": False,
                "error": f"El parámetro 'limite' debe ser un entero positivo, recibido: '{limite}'",
                "valores_validos": [5, 10, 20],
            }
        if limite_int < 1 or limite_int > 50:
            return {
                "ok": False,
                "error": "El parámetro 'limite' debe estar entre 1 y 50.",
                "valores_validos": [5, 10, 20],
            }

        sub, err = self._filtrar(area=area, urgencia=urgencia, estatus=estatus)
        if err:
            return err

        sub = sub.copy()
        sub["_prio"] = sub["urgencia_norm"].map(lambda u: PRIORIDAD_URGENCIA.get(u, 99))
        sub = sub.sort_values(by=["_prio", "fecha", "id"], ascending=[True, True, True])
        muestra = sub.head(limite_int)

        return {
            "ok": True,
            "total_coincidencias": int(len(sub)),
            "mostradas": int(len(muestra)),
            "solicitudes": self._serializar_filas(muestra),
        }


# Esquemas JSON oficiales de las 4 herramientas para Gemini Function Calling
DECLARACIONES: list[dict[str, Any]] = [
    {
        "name": "buscar_solicitudes",
        "description": (
            "Busca solicitudes por palabras clave en la descripción, sede/colonia, "
            "área, solicitante o ID (normalizando acentos y plurales simples). "
            "Devuelve hasta 15 registros."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "texto": {
                    "type": "STRING",
                    "description": "Palabra o frase clave a buscar en las solicitudes.",
                }
            },
            "required": ["texto"],
        },
    },
    {
        "name": "contar_solicitudes",
        "description": (
            "Cuenta el total de solicitudes que cumplen los filtros opcionales "
            "(área, urgencia, estatus y/o sede_colonia). Sin filtros devuelve el total global."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "area": {
                    "type": "STRING",
                    "description": "Área responsable: Infraestructura, Servicios Escolares, Atencion Ciudadana o Sistemas.",
                },
                "urgencia": {
                    "type": "STRING",
                    "description": "Nivel de urgencia: Alta, Media o Baja.",
                },
                "estatus": {
                    "type": "STRING",
                    "description": "Estatus de atención: Pendiente, En proceso o Resuelta.",
                },
                "sede_colonia": {
                    "type": "STRING",
                    "description": "Nombre exacto de la sede o colonia.",
                },
            },
        },
    },
    {
        "name": "ranking_solicitudes",
        "description": (
            "Genera un ranking ordenado de mayor a menor agrupando solicitudes por "
            "'area_responsable', 'urgencia', 'estatus' o 'sede_colonia'."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "por": {
                    "type": "STRING",
                    "description": "Campo por el cual agrupar: area_responsable, urgencia, estatus o sede_colonia.",
                },
                "top": {
                    "type": "INTEGER",
                    "description": "Cantidad máxima de categorías a devolver (por defecto 5).",
                },
                "urgencia": {
                    "type": "STRING",
                    "description": "Filtro opcional de urgencia: Alta, Media o Baja.",
                },
                "estatus": {
                    "type": "STRING",
                    "description": "Filtro opcional de estatus: Pendiente, En proceso o Resuelta.",
                },
            },
            "required": ["por"],
        },
    },
    {
        "name": "listar_solicitudes",
        "description": (
            "Lista solicitudes filtradas por al menos un criterio (area, urgencia o estatus), "
            "ordenadas por prioridad de urgencia (Alta > Media > Baja)."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "limite": {
                    "type": "INTEGER",
                    "description": "Número máximo de registros a devolver (por defecto 10).",
                },
                "area": {
                    "type": "STRING",
                    "description": "Área responsable: Infraestructura, Servicios Escolares, Atencion Ciudadana o Sistemas.",
                },
                "urgencia": {
                    "type": "STRING",
                    "description": "Nivel de urgencia: Alta, Media o Baja.",
                },
                "estatus": {
                    "type": "STRING",
                    "description": "Estatus de atención: Pendiente, En proceso o Resuelta.",
                },
            },
        },
    },
]
