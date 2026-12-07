"""Batería de pruebas unitarias sin red ni consumo de cuota Gemini.

Ejecutar desde la raíz del repositorio:
    python -m pruebas.test_agente
"""

from __future__ import annotations

import shutil
import tempfile
from pathlib import Path

from app.agente import cargar_prompt_consulta, ejecutar_herramienta, responder
from app.bitacora import Bitacora
from app.bot import leer_permitidos, partir_mensaje, usuario_anonimo
from app.config import BASE_DIR, DATA_CSV_PATH
from app.guardia import cifras_sin_respaldo, numeros, numeros_en
from app.herramientas import Herramientas, normalizar
from app.modelo_simulado import ModeloSimulado, llamar_modelo, reiniciar_simulador
from app.triaje import ejecutar_triaje, limpiar_json_markdown, parsear_y_validar_triaje


def probar_normalizacion() -> None:
    assert normalizar("  Preparatoria   Juárez  ") == "preparatoria juarez"
    assert normalizar("Atención   CIUDADANA\t\nNorte") == "atencion ciudadana norte"
    assert normalizar("Colonia San José") == "colonia san jose"
    assert normalizar(None) == ""


def probar_herramientas_y_errores() -> None:
    h = Herramientas.desde_csv(DATA_CSV_PATH)

    # 1. contar_solicitudes (global y filtrado)
    total = h.contar_solicitudes()
    assert total["ok"] is True
    assert total["total"] == 25

    altas = h.contar_solicitudes(urgencia="Alta")
    assert altas["ok"] is True
    assert altas["total"] == 10

    sede_exacta = h.contar_solicitudes(sede_colonia="Colonia San José")
    assert sede_exacta["ok"] is True
    assert sede_exacta["total"] == 3

    # 2. buscar_solicitudes (acentos y plurales simples)
    busq = h.buscar_solicitudes("fugas agua")
    assert busq["ok"] is True
    assert busq["total_encontradas"] >= 2
    assert busq["mostradas"] <= 15

    # 3. ranking_solicitudes
    rank = h.ranking_solicitudes(por="area_responsable", top=4)
    assert rank["ok"] is True
    assert len(rank["ranking"]) <= 4
    totales_rank = [r["total"] for r in rank["ranking"]]
    assert totales_rank == sorted(totales_rank, reverse=True)

    # 4. listar_solicitudes ordenado por urgencia Alta > Media > Baja
    lista = h.listar_solicitudes(limite=10, estatus="Pendiente")
    assert lista["ok"] is True
    assert lista["mostradas"] <= 10
    prioridades = {"Alta": 0, "Media": 1, "Baja": 2, "": 99}
    ordenes = [prioridades[s["urgencia"]] for s in lista["solicitudes"]]
    assert ordenes == sorted(ordenes)

    # Errores estructurados (sin excepciones)
    err_urg = h.contar_solicitudes(urgencia="Critica")
    assert err_urg["ok"] is False
    assert err_urg["valores_validos"] == ["Alta", "Media", "Baja"]

    err_sede = h.contar_solicitudes(sede_colonia="Campus Nort")
    assert err_sede["ok"] is False
    assert "Campus Norte" in err_sede["valores_validos"]
    assert len(err_sede["valores_validos"]) <= 5

    err_sin_filtros = h.listar_solicitudes()
    assert err_sin_filtros["ok"] is False
    assert "valores_validos" in err_sin_filtros

    err_rank = h.ranking_solicitudes(por="columna_inexistente")
    assert err_rank["ok"] is False
    assert "area_responsable" in err_rank["valores_validos"]

    # ejecutar_herramienta: herramienta inexistente y argumento desconocido
    err_inexistente = ejecutar_herramienta(h, "borrar_todo", {})
    assert err_inexistente["ok"] is False
    assert "valores_validos" in err_inexistente

    err_arg = ejecutar_herramienta(h, "contar_solicitudes", {"filtro_falso": "x"})
    assert err_arg["ok"] is False
    assert "area" in err_arg["valores_validos"]


def probar_guardia_numerica() -> None:
    texto_vinetas = (
        "1. Infraestructura: 1,250 casos\n"
        "2) Sistemas: 15.0 casos\n"
        "3. Total exacto: 1,265"
    )
    nums = numeros(texto_vinetas)
    assert nums == {1250, 15, 1265}
    assert 1 not in nums and 2 not in nums and 3 not in nums

    # numeros_en ignora True, False y None
    en_obj = numeros_en({"ok": True, "vacio": False, "nulo": None, "total": 10, "extra": ["20.0"]})
    assert en_obj == {10, 20}

    # cifras_sin_respaldo detecta cifras inventadas
    huerfanas = cifras_sin_respaldo(
        respuesta="Hay 10 solicitudes urgentes y 9999 proyectadas para 2026.",
        pregunta="¿Cuántas solicitudes urgentes hay en 2026?",
        resultados=[{"ok": True, "total": 10}],
    )
    assert huerfanas == [9999]


def probar_ciclo_agente_simulado() -> None:
    h = Herramientas.desde_csv(DATA_CSV_PATH)
    sistema = cargar_prompt_consulta()
    bitacora = Bitacora(escribir_disco=False)
    reiniciar_simulador()

    res = responder(
        pregunta="¿Cuántas solicitudes de urgencia Alta hay y cuál es el ranking por área?",
        herramientas=h,
        sistema=sistema,
        llamar=llamar_modelo,
        bitacora=bitacora,
    )

    assert res["turnos"] == 4
    assert res["herramientas_usadas"] == ["contar_solicitudes", "ranking_solicitudes"]
    assert res["autocorregido"] is True
    assert res["cifras_sin_respaldo"] == []
    assert "10" in res["respuesta"]
    assert "9999" not in res["respuesta"]
    eventos_guardia = bitacora.buscar_eventos("guardia")
    assert len(eventos_guardia) == 2
    assert eventos_guardia[0]["accion"] == "detectada_cifra_sin_respaldo"
    assert eventos_guardia[0]["cifras"] == [9999]
    assert eventos_guardia[1]["accion"] == "autocorregida"

    # Caso de cifra sin respaldo persistente -> debe agregar [Aviso]
    def llamar_terco(historial, sistema, declaraciones=None, forzar_texto=False):
        return {
            "texto": "Existen 77777 solicitudes urgentes.",
            "llamadas": [],
            "contenido": {"role": "model", "parts": [{"text": "Existen 77777 solicitudes urgentes."}]},
        }

    bit_aviso = Bitacora(escribir_disco=False)
    res_aviso = responder("¿Cuántas hay?", h, sistema, llamar_terco, bit_aviso)
    assert "[Aviso]" in res_aviso["respuesta"]
    assert 77777 in res_aviso["cifras_sin_respaldo"]


def probar_triaje_idempotente() -> None:
    # Limpieza de bloques markdown ```json
    crudo = '```json\n{"area_responsable":"Sistemas","urgencia":"Alta","sentimiento":"Negativo","accion_sugerida":"Revisar servidor"}\n```'
    assert limpiar_json_markdown(crudo).startswith("{")
    parsed = parsear_y_validar_triaje(crudo)
    assert parsed["area_responsable"] == "Sistemas"
    assert parsed["urgencia"] == "Alta"

    # Triaje sobre copia temporal + verificación de idempotencia en segunda corrida
    with tempfile.TemporaryDirectory() as tmpdir:
        csv_tmp = Path(tmpdir) / "solicitudes_test.csv"
        shutil.copyfile(DATA_CSV_PATH, csv_tmp)

        sim = ModeloSimulado()
        bit1 = Bitacora(escribir_disco=False)
        r1 = ejecutar_triaje(llamar=sim.llamar_modelo, ruta_csv=csv_tmp, bitacora=bit1)
        assert r1["procesadas"] == 4
        assert r1["omitidas"] == 21
        assert r1["errores"] == 0

        # Segunda ejecución: todas deben omitirse por idempotencia (procesado == "SI")
        bit2 = Bitacora(escribir_disco=False)
        r2 = ejecutar_triaje(llamar=sim.llamar_modelo, ruta_csv=csv_tmp, bitacora=bit2)
        assert r2["procesadas"] == 0
        assert r2["omitidas"] == 25
        assert r2["errores"] == 0


def probar_funciones_puras_bot() -> None:
    assert leer_permitidos("") == set()
    assert leer_permitidos("12345, 67890, invalido") == {12345, 67890}

    largo = ("Linea de prueba\n" * 50).strip()
    partes = partir_mensaje(largo, limite=100)
    assert len(partes) > 1
    assert all(len(p) <= 100 for p in partes)
    assert partir_mensaje("Corto", limite=4096) == ["Corto"]

    anon1 = usuario_anonimo(123456789)
    anon2 = usuario_anonimo("123456789")
    assert len(anon1) == 10
    assert anon1 == anon2
    assert anon1 != "123456789"


def probar_aislamiento_sdk() -> None:
    """Verifica que `app/modelo.py` sea el único archivo que importa `google.genai`."""
    app_dir = BASE_DIR / "app"
    archivos_con_sdk = []
    for py_file in sorted(app_dir.glob("*.py")):
        contenido = py_file.read_text(encoding="utf-8")
        if "from google import genai" in contenido or "import google.genai" in contenido:
            archivos_con_sdk.append(py_file.name)
    assert archivos_con_sdk == ["modelo.py"], f"SDK importado fuera de modelo.py: {archivos_con_sdk}"


def main() -> None:
    probar_normalizacion()
    probar_herramientas_y_errores()
    probar_guardia_numerica()
    probar_ciclo_agente_simulado()
    probar_triaje_idempotente()
    probar_funciones_puras_bot()
    probar_aislamiento_sdk()
    print("OK")


if __name__ == "__main__":
    main()
