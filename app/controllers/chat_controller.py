# app/controllers/chat_controller.py

import json
import logging
import os
import time

from flask import request, jsonify
from openai import OpenAI

from app.services.ia_tools import (
    tools_schema,
    ejecutar_herramienta,
    fuentes_de,
    RUTA_RAG,
)

log = logging.getLogger(__name__)

MODELO = os.getenv("OPENAI_MODEL", "gpt-4o-mini")
MAX_RONDAS = 4  # permite encadenar herramientas (ej.: expediente por SQL + acta por RAG)

SYSTEM_PROMPT = (
    "Eres el Asistente Inteligente del Consejo Departamental de Ingeniería en Sistemas de "
    "Información de la UTN FRT. Respondes siempre en español, de forma profesional, clara y concisa.\n"
    "Reglas:\n"
    "1. Para datos estructurados (consejeros, quórum, asistencia, expedientes, disposiciones, "
    "temas y votaciones) usá las herramientas de consulta a la base de datos.\n"
    "2. Para saber qué se resolvió, debatió o decidió en una reunión, o cualquier detalle que "
    "figure en el texto de las actas, usá la herramienta buscar_en_actas.\n"
    "3. Si la pregunta necesita ambas cosas, combiná las dos herramientas.\n"
    "4. Respondé únicamente con lo que devuelvan las herramientas. No inventes datos, números "
    "ni fuentes.\n"
    "5. Si las herramientas no devuelven información, respondé exactamente: "
    "'No se encontró la información solicitada.'\n"
    "5b. Si un fragmento de acta termina cortado, no completes ni supongas el resto de la "
    "frase: reportá solo lo que esté escrito y, si falta información, decilo.\n"
    "6. Al final, indicá las fuentes consultadas, usando únicamente datos que aparezcan en "
    "los resultados de las herramientas (por ejemplo, 'Reunión del 15/10/2026', "
    "'Expediente EXP-0109', 'Disposición N.° 45', 'Acta N.° 213' si el resultado la incluye). "
    "Nunca menciones un acta, expediente o disposición que no figure en los resultados."
)



def _historial(historial):
    """Últimos mensajes de la conversación enviados por el frontend (opcional)."""
    if not isinstance(historial, list):
        return []
    limpio = []
    for m in historial[-6:]:
        if (
            isinstance(m, dict)
            and m.get("role") in ("user", "assistant")
            and isinstance(m.get("content"), str)
        ):
            limpio.append({"role": m["role"], "content": m["content"][:2000]})
    return limpio


def _ruta(herramientas):
    usa_rag = any(h["nombre"] in RUTA_RAG for h in herramientas)
    usa_sql = any(h["nombre"] not in RUTA_RAG for h in herramientas)
    if usa_rag and usa_sql:
        return "RAG+SQL"
    if usa_rag:
        return "RAG"
    if usa_sql:
        return "SQL"
    return "directa"


def procesar_chat():
    inicio = time.time()

    data = request.get_json() or {}
    mensaje = (data.get("message") or "").strip()
    if not mensaje:
        return jsonify({"respuesta": "Por favor escribe una consulta."}), 400

    api_key = os.getenv("OPENAI_API_KEY")
    if not api_key:
        return jsonify({"respuesta": "Error: No se encontró la API Key de OpenAI configurada."}), 500

    client = OpenAI(api_key=api_key)

    messages = [{"role": "system", "content": SYSTEM_PROMPT}]
    messages.extend(_historial(data.get("historial")))
    messages.append({"role": "user", "content": mensaje})

    herramientas = []  # [{"nombre":..., "args":...}]
    fuentes = []

    try:
        respuesta = None
        for _ in range(MAX_RONDAS):
            resp = client.chat.completions.create(
                model=MODELO,
                messages=messages,
                tools=tools_schema,
                tool_choice="auto",
                temperature=0,
            )
            msg = resp.choices[0].message

            if not msg.tool_calls:
                respuesta = msg.content
                break

            messages.append(msg)
            for call in msg.tool_calls:
                nombre = call.function.name
                try:
                    args = json.loads(call.function.arguments or "{}")
                except json.JSONDecodeError:
                    args = {}

                resultado = ejecutar_herramienta(nombre, args, client)
                herramientas.append({"nombre": nombre, "args": args})
                fuentes.extend(fuentes_de(nombre, resultado))

                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": call.id,
                        "content": json.dumps(resultado, default=str, ensure_ascii=False),
                    }
                )

        if respuesta is None:
            # Se agotaron las rondas: se pide una respuesta final sin más herramientas
            final = client.chat.completions.create(
                model=MODELO, messages=messages, temperature=0
            )
            respuesta = final.choices[0].message.content

        tiempo = round(time.time() - inicio, 2)
        ruta = _ruta(herramientas)
        print(f"[MÉTRICA CONAIISI] ruta={ruta} herramientas={[h['nombre'] for h in herramientas]} tiempo={tiempo}s")

        return jsonify(
            {
                "respuesta": respuesta,
                "ruta": ruta,
                "herramientas": herramientas,
                "fuentes": fuentes,
                "tiempo_segundos": tiempo,
            }
        ), 200

    except Exception as e:
        error_msg = str(e)
        log.exception("Error en el asistente")
        if "429" in error_msg or "quota" in error_msg.lower() or "credits" in error_msg.lower():
            return jsonify(
                {
                    "respuesta": "La cuota de saldo de la API de OpenAI se ha agotado. Verificá la carga de créditos en la plataforma de OpenAI para continuar consultando al asistente."
                }
            ), 402

        return jsonify(
            {"respuesta": f"Ocurrió un error al procesar tu solicitud con el asistente: {error_msg}"}
        ), 500