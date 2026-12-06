#!/usr/bin/env python3
"""Hace una pregunta al asistente y muestra la respuesta de forma legible.

Uso (desde la raíz del backend, con el servidor corriendo):
    python preguntar.py "¿Hasta cuándo se prorrogó la entrega del Trabajo Final de Grado?"
"""
import json
import sys

import requests

URL = "http://127.0.0.1:5000/api/chat"

if len(sys.argv) < 2:
    sys.exit('Uso: python preguntar.py "tu pregunta"')

r = requests.post(URL, json={"message": " ".join(sys.argv[1:])}, timeout=90)
print("HTTP", r.status_code)
try:
    d = r.json()
except ValueError:
    sys.exit(r.text)

print("\nRESPUESTA:\n", d.get("respuesta"))
print("\nRuta:", d.get("ruta"), "| Tiempo:", d.get("tiempo_segundos"), "s")
print("Herramientas:", [h["nombre"] for h in d.get("herramientas", [])])
print("Fuentes:", json.dumps(d.get("fuentes", []), ensure_ascii=False))