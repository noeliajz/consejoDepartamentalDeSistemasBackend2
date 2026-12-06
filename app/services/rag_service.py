# app/services/rag_service.py
#
# RAG sobre las actas de reunión:
#   1) ingestar_acta(): fragmenta el texto del acta, genera embeddings con la API
#      de OpenAI y los guarda en la tabla `acta_fragmento` (ver migracion_rag.sql).
#   2) buscar_en_actas(): embebe la consulta, calcula similitud coseno contra los
#      fragmentos guardados y devuelve los más relevantes con su acta de origen.

import json
import math
import os

from app.config.db import query, get_db

EMBEDDING_MODEL = os.getenv("OPENAI_EMBEDDING_MODEL", "text-embedding-3-small")
CHUNK_SIZE = int(os.getenv("RAG_CHUNK_SIZE", 800))        # caracteres por fragmento
CHUNK_OVERLAP = int(os.getenv("RAG_CHUNK_OVERLAP", 150))  # solapamiento entre fragmentos
TOP_K = int(os.getenv("RAG_TOP_K", 3))
MIN_SCORE = float(os.getenv("RAG_MIN_SCORE", 0.2))        # similitud mínima aceptada

MENSAJE_SIN_RESULTADO = "No se encontró la información solicitada."


# ---------------------------------------------------------------------------
# Utilidades
# ---------------------------------------------------------------------------
def dividir_en_fragmentos(texto, tamano=CHUNK_SIZE, solapamiento=CHUNK_OVERLAP):
    """Corta el texto en fragmentos de ~`tamano` caracteres, preferentemente al final de una oración."""
    texto = " ".join((texto or "").split())
    if not texto:
        return []
    if solapamiento >= tamano:
        solapamiento = tamano // 4

    fragmentos = []
    inicio = 0
    n = len(texto)
    while inicio < n:
        fin = min(inicio + tamano, n)
        if fin < n:
            corte = texto.rfind(". ", inicio + tamano // 2, fin)
            if corte != -1:
                corte += 1
            else:
                corte = texto.rfind(" ", inicio + tamano // 2, fin)
            if corte != -1:
                fin = corte
        fragmento = texto[inicio:fin].strip()
        if fragmento:
            fragmentos.append(fragmento)
        if fin >= n:
            break
        inicio = max(fin - solapamiento, inicio + 1)
        if inicio > 0 and texto[inicio - 1] != " ":
            sig = texto.find(" ", inicio, fin)
            if sig != -1:
                inicio = sig + 1
    return fragmentos


def similitud_coseno(a, b):
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0 or nb == 0:
        return 0.0
    return dot / (na * nb)


def _embeddings(client, textos):
    """Devuelve un vector por texto, en el mismo orden."""
    vectores = []
    for i in range(0, len(textos), 64):
        lote = textos[i:i + 64]
        resp = client.embeddings.create(model=EMBEDDING_MODEL, input=lote)
        vectores.extend(d.embedding for d in sorted(resp.data, key=lambda d: d.index))
    return vectores


# ---------------------------------------------------------------------------
# Ingesta
# ---------------------------------------------------------------------------
def ingestar_acta(id_acta, texto, client):
    """Fragmenta `texto`, genera los embeddings y reemplaza los fragmentos del acta.
    Devuelve la cantidad de fragmentos guardados."""
    acta = query("SELECT ID_Acta FROM acta WHERE ID_Acta = %s", (id_acta,), one=True)
    if not acta:
        raise ValueError(f"No existe el acta con ID {id_acta}")

    fragmentos = dividir_en_fragmentos(texto)
    if not fragmentos:
        raise ValueError(
            "El acta no tiene texto extraíble (si es un PDF escaneado hace falta OCR)"
        )

    vectores = _embeddings(client, fragmentos)
    filas = [
        (id_acta, i + 1, frag, json.dumps(vec), EMBEDDING_MODEL)
        for i, (frag, vec) in enumerate(zip(fragmentos, vectores))
    ]

    conn = get_db()
    try:
        cur = conn.cursor()
        cur.execute("DELETE FROM acta_fragmento WHERE ID_Acta = %s", (id_acta,))
        cur.executemany(
            """INSERT INTO acta_fragmento (ID_Acta, nroFragmento, texto, embedding, modelo)
               VALUES (%s, %s, %s, %s, %s)""",
            filas,
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

    return len(filas)


# ---------------------------------------------------------------------------
# Búsqueda semántica
# ---------------------------------------------------------------------------
def buscar_en_actas(consulta, client, top_k=TOP_K):
    """Búsqueda semántica en las actas. Devuelve {"fragmentos": [...]} o {"mensaje": ...}."""
    consulta = (consulta or "").strip()
    if not consulta:
        return {"mensaje": MENSAJE_SIN_RESULTADO}

    filas = query(
        """SELECT f.ID_Acta, a.numeroActa, a.ID_Reunion, f.nroFragmento, f.texto, f.embedding
           FROM acta_fragmento f
           JOIN acta a ON a.ID_Acta = f.ID_Acta
           WHERE f.modelo = %s""",
        (EMBEDDING_MODEL,),
    )
    if not filas:
        return {"mensaje": MENSAJE_SIN_RESULTADO}

    vector = _embeddings(client, [consulta])[0]

    puntuados = []
    for f in filas:
        score = similitud_coseno(vector, json.loads(f["embedding"]))
        puntuados.append((score, f))
    puntuados.sort(key=lambda par: par[0], reverse=True)

    elegidos = [(s, f) for s, f in puntuados[:top_k] if s >= MIN_SCORE]
    if not elegidos:
        return {"mensaje": MENSAJE_SIN_RESULTADO}

    return {
        "fragmentos": [
            {
                "ID_Acta": f["ID_Acta"],
                "numeroActa": f["numeroActa"],
                "ID_Reunion": f["ID_Reunion"],
                "fragmento": f["nroFragmento"],
                "score": round(s, 3),
                "texto": f["texto"],
            }
            for s, f in elegidos
        ]
    }


def buscar_fragmentos_actas(prompt, client, top_k=TOP_K):
    """Compatibilidad con la versión anterior: devuelve el contexto como texto."""
    res = buscar_en_actas(prompt, client, top_k)
    if "fragmentos" not in res:
        return "Sin contexto documental disponible."
    return "\n\n".join(
        f"[Acta N.° {f['numeroActa']} - fragmento {f['fragmento']}]: {f['texto']}"
        for f in res["fragmentos"]
    )