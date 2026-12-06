#!/usr/bin/env python3
"""
Ingesta de actas al RAG: lee archivos <numeroActa>.txt (o .pdf) de una carpeta,
los fragmenta, genera los embeddings con OpenAI y los guarda en `acta_fragmento`.

Colocalo en la raíz del backend (donde está la carpeta `app/`) y ejecutá:
    python ingestar_actas.py actas_ejemplo
    python ingestar_actas.py actas_ejemplo --solo-listar     # no llama a OpenAI

Requiere: OPENAI_API_KEY en el .env, y `pip install openai python-dotenv pypdf` (pypdf solo para PDF).
Es seguro volver a correrlo: reemplaza los fragmentos del acta.
"""
import argparse
import os
import sys
from pathlib import Path

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

sys.path.insert(0, os.getcwd())
from app.config.db import query                      # noqa: E402
from app.services.rag_service import ingestar_acta   # noqa: E402


def leer_texto(ruta: Path) -> str:
    if ruta.suffix.lower() == ".pdf":
        from pypdf import PdfReader
        return "\n".join((p.extract_text() or "") for p in PdfReader(str(ruta)).pages)
    return ruta.read_text(encoding="utf-8")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("carpeta")
    ap.add_argument("--solo-listar", action="store_true")
    args = ap.parse_args()

    archivos = sorted(p for p in Path(args.carpeta).iterdir() if p.suffix.lower() in (".txt", ".pdf"))
    if not archivos:
        sys.exit("No hay archivos .txt o .pdf en la carpeta.")

    client = None
    if not args.solo_listar:
        from openai import OpenAI
        key = os.getenv("OPENAI_API_KEY")
        if not key:
            sys.exit("Falta OPENAI_API_KEY en el .env")
        client = OpenAI(api_key=key)

    for ruta in archivos:
        try:
            numero = int(ruta.stem)
        except ValueError:
            print(f"[SALTEADO] {ruta.name}: el nombre debe ser el número de acta (ej.: 301.txt)")
            continue
        filas = query("SELECT ID_Acta FROM acta WHERE numeroActa = %s", (numero,))
        if not filas:
            print(f"[SALTEADO] {ruta.name}: no hay un acta con numeroActa={numero} en la base")
            continue
        if len(filas) > 1:
            print(f"[AVISO] numeroActa={numero} está repetido; se usa ID_Acta={filas[0]['ID_Acta']}")
        id_acta = filas[0]["ID_Acta"]
        texto = leer_texto(ruta)
        if args.solo_listar:
            print(f"[OK] {ruta.name} -> ID_Acta={id_acta}, {len(texto)} caracteres")
            continue
        n = ingestar_acta(id_acta, texto, client)
        print(f"[OK] Acta N.° {numero} (ID_Acta={id_acta}): {n} fragmentos guardados")


if __name__ == "__main__":
    main()