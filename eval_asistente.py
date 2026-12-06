#!/usr/bin/env python3
"""
Evaluación del asistente del Consejo Departamental (corrección #1 de CoNaIISI 2026).

Uso:
    python eval_asistente.py --url http://localhost:5000/api/chat --casos casos.json
    python eval_asistente.py --url ... --token <JWT> --casos casos.json --out resultados.csv

Cada caso de casos.json:
{
  "id": "S1",
  "pregunta": "¿Quiénes son los consejeros activos?",
  "ruta_esperada": "SQL",                      # SQL | RAG | RAG+SQL | directa (o una lista de rutas válidas)
  "herramientas_esperadas": ["consultar_consejeros_db"],
  "esperado_contiene": ["Pérez"],              # textos que deben aparecer en la respuesta
  "acta_esperada": null,                       # numeroActa que debe estar en las fuentes (solo RAG)
  "sin_resultado": false                       # true = la respuesta correcta es "No se encontró..."
}

Métricas (ver sección de evaluación del paper):
  - ruta_ok        : la ruta usada coincide con la esperada
  - herramienta_ok : se invocaron todas las herramientas esperadas
  - respuesta_ok   : la respuesta contiene todos los textos esperados (o el mensaje de "no se encontró")
  - recall@k (RAG) : el acta esperada figura entre los fragmentos recuperados (k = RAG_TOP_K)
  - tiempo         : segundos por consulta (el que informa el backend, o el medido por el cliente)
La corrección de respuesta_ok es automática pero superficial: revisá a mano los casos RAG.
"""
import argparse
import csv
import json
import statistics
import time

import requests

NO_ENCONTRADO = "no se encontró la información solicitada"


def ejecutar(url, token, pregunta, timeout):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    t0 = time.time()
    r = requests.post(url, json={"message": pregunta}, headers=headers, timeout=timeout)
    medido = round(time.time() - t0, 2)
    try:
        data = r.json()
    except ValueError:
        data = {"respuesta": r.text}
    return r.status_code, data, medido


def evaluar(caso, status, data, medido):
    respuesta = (data.get("respuesta") or "").lower()
    usadas = [h["nombre"] for h in data.get("herramientas", [])]
    fuentes = data.get("fuentes", [])

    esperadas = caso.get("herramientas_esperadas", [])
    rutas_ok = caso.get("ruta_esperada")
    rutas_ok = [rutas_ok] if isinstance(rutas_ok, str) else list(rutas_ok or [])
    res = {
        "id": caso["id"],
        "pregunta": caso["pregunta"],
        "http": status,
        "ruta_esperada": "/".join(rutas_ok) if len(rutas_ok) > 1 else (rutas_ok[0] if rutas_ok else None),
        "grupo": rutas_ok[0] if rutas_ok else None,
        "ruta_obtenida": data.get("ruta"),
        "herramientas_obtenidas": ";".join(usadas),
        "tiempo_s": data.get("tiempo_segundos", medido),
        "respuesta": data.get("respuesta"),
    }
    res["ruta_ok"] = res["ruta_obtenida"] in rutas_ok
    res["herramienta_ok"] = all(h in usadas for h in esperadas)

    if caso.get("sin_resultado"):
        res["respuesta_ok"] = NO_ENCONTRADO in respuesta
    else:
        res["respuesta_ok"] = status == 200 and all(
            t.lower() in respuesta for t in caso.get("esperado_contiene", [])
        )

    acta = caso.get("acta_esperada")
    if acta is not None:
        res["recall_at_k"] = any(
            f.get("tipo") == "acta" and f.get("numeroActa") == acta for f in fuentes
        )
    else:
        res["recall_at_k"] = None
    return res


def resumen(filas):
    def pct(xs):
        xs = [x for x in xs if x is not None]
        return f"{100 * sum(xs) / len(xs):.0f}% ({sum(xs)}/{len(xs)})" if xs else "n/a"

    print("\n=== RESUMEN ===")
    for ruta in ("SQL", "RAG", "RAG+SQL", "directa"):
        sub = [f for f in filas if f["grupo"] == ruta]
        if not sub:
            continue
        tiempos = [f["tiempo_s"] for f in sub if f["tiempo_s"] is not None]
        print(f"\nRuta esperada: {ruta}  ({len(sub)} casos)")
        print(f"  ruta correcta      : {pct([f['ruta_ok'] for f in sub])}")
        print(f"  herramienta correcta: {pct([f['herramienta_ok'] for f in sub])}")
        print(f"  respuesta correcta : {pct([f['respuesta_ok'] for f in sub])}")
        if ruta != "SQL":
            print(f"  recall@k           : {pct([f['recall_at_k'] for f in sub])}")
        if tiempos:
            print(f"  tiempo medio/mediana: {statistics.mean(tiempos):.2f}s / {statistics.median(tiempos):.2f}s")
    print(f"\nTotal respuesta correcta: {pct([f['respuesta_ok'] for f in filas])}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", required=True, help="URL del endpoint de chat (POST {message})")
    ap.add_argument("--casos", required=True)
    ap.add_argument("--token", default=None, help="JWT si el endpoint requiere autenticación")
    ap.add_argument("--out", default="resultados_evaluacion.csv")
    ap.add_argument("--timeout", type=int, default=60)
    args = ap.parse_args()

    with open(args.casos, encoding="utf-8") as fh:
        casos = json.load(fh)

    filas = []
    for caso in casos:
        try:
            status, data, medido = ejecutar(args.url, args.token, caso["pregunta"], args.timeout)
        except requests.RequestException as e:
            status, data, medido = 0, {"respuesta": f"ERROR: {e}"}, None
        fila = evaluar(caso, status, data, medido)
        filas.append(fila)
        marca = "OK " if fila["respuesta_ok"] else "FAIL"
        print(f"[{marca}] {fila['id']:>4} ruta={fila['ruta_obtenida']} t={fila['tiempo_s']}s  {caso['pregunta'][:60]}")

    with open(args.out, "w", newline="", encoding="utf-8-sig") as fh:
        w = csv.DictWriter(fh, fieldnames=list(filas[0].keys()))
        w.writeheader()
        w.writerows(filas)
    print(f"\nDetalle guardado en {args.out}")
    resumen(filas)


if __name__ == "__main__":
    main()