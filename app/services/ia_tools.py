# app/services/ia_tools.py
#
# Herramientas (function calling) del asistente. Todas las consultas están
# alineadas con el esquema real de la base `consejo_departamental`.
# La búsqueda semántica en actas (RAG) también es una herramienta: el modelo
# decide si responde por SQL, por RAG o combinando ambas rutas.

import logging
import re

from app.config.db import query
from app.services.rag_service import buscar_en_actas

log = logging.getLogger(__name__)


def _numero(valor):
    """'EXP-0012' -> 12 ; '2026-109' -> 109 ; '45' -> 45 ; 'texto' -> None."""
    nums = re.findall(r"\d+", str(valor or ""))
    return int(nums[-1]) if nums else None


def _entero(valor):
    return int(valor) if valor is not None else 0


# ---------------------------------------------------------------------------
# 1. Funciones de consulta SQL
# ---------------------------------------------------------------------------
def consultar_consejeros_db():
    sql = """
        SELECT u.nombre, u.apellido, u.mail, u.rol, u.claustro, u.tipo, u.estado
        FROM usuario u
        JOIN consejero c ON u.ID_Usuario = c.ID_Usuario
        WHERE u.estado = 'Activo'
        ORDER BY u.apellido, u.nombre
    """
    res = query(sql)
    return res if res else {"mensaje": "No hay consejeros activos registrados."}


def consultar_quorum_ultima_reunion():
    sql = """
        SELECT ID_Reunion, tipo, fecha, lugar, quorumPresente, quorumRequerido
        FROM reunion
        WHERE fecha <= CURDATE()
        ORDER BY fecha DESC, ID_Reunion DESC
        LIMIT 1
    """
    reunion = query(sql, one=True)
    programada = False
    if not reunion:
        # No hay reuniones ya realizadas: se toma la última registrada
        reunion = query(
            """SELECT ID_Reunion, tipo, fecha, lugar, quorumPresente, quorumRequerido
               FROM reunion ORDER BY fecha DESC, ID_Reunion DESC LIMIT 1""",
            one=True,
        )
        programada = True
    if not reunion:
        return {"mensaje": "No hay reuniones registradas."}

    asist = query(
        """SELECT COUNT(*) AS total, COALESCE(SUM(estado = 'presente'), 0) AS presentes
           FROM asistencia WHERE ID_Reunion = %s""",
        (reunion["ID_Reunion"],),
        one=True,
    )
    presentes = _entero(asist["presentes"]) if asist else 0
    total = _entero(asist["total"]) if asist else 0
    requerido = reunion["quorumRequerido"]

    return {
        "reunion": reunion,
        "reunion_programada_a_futuro": programada,
        "asistencias_registradas": total,
        "presentes": presentes,
        "ausentes": total - presentes,
        "quorum_requerido": requerido,
        "hay_quorum": (presentes >= requerido) if requerido is not None else None,
    }


def buscar_expediente_db(numero_expediente):
    num = _numero(numero_expediente)
    texto = str(numero_expediente or "").strip()
    sql = """
        SELECT e.*, c.nombre AS comision
        FROM expediente e
        LEFT JOIN comision c ON c.ID_Comision = e.ID_Comision
        WHERE e.ID_Expediente = %s OR e.descripcion LIKE %s
        ORDER BY (e.ID_Expediente = %s) DESC
        LIMIT 1
    """
    exp = query(sql, (num or 0, f"%{texto}%", num or 0), one=True)
    if not exp:
        return {"mensaje": f"No se encontró el expediente {numero_expediente}."}

    exp["codigo"] = f"EXP-{exp['ID_Expediente']:04d}"
    exp["dictamenes"] = query(
        "SELECT fecha, resultado, descripcion FROM dictamen WHERE ID_Expediente = %s ORDER BY fecha",
        (exp["ID_Expediente"],),
    )
    return exp


def buscar_expedientes_db(busqueda=""):
    base = """
        SELECT e.ID_Expediente, e.descripcion, e.categoria, e.estado, e.responsable,
               e.despacho, e.fechaIngresoConsejo, e.fechaTratamiento, c.nombre AS comision
        FROM expediente e
        LEFT JOIN comision c ON c.ID_Comision = e.ID_Comision
    """
    if busqueda:
        sql = base + """
            WHERE e.descripcion LIKE %s OR e.responsable LIKE %s
               OR e.estado LIKE %s OR e.categoria = %s OR e.ID_Expediente = %s
            ORDER BY e.ID_Expediente DESC LIMIT 5
        """
        like = f"%{busqueda}%"
        res = query(sql, (like, like, like, str(busqueda).lower(), _numero(busqueda) or 0))
    else:
        res = query(base + " ORDER BY e.ID_Expediente DESC LIMIT 5")
    return res if res else {"mensaje": "No se encontraron expedientes."}


def buscar_disposiciones_db(busqueda=""):
    base = """
        SELECT d.ID_Disposicion, d.numero, d.anio, d.descripcion, d.estado,
               a.numeroActa
        FROM disposicion d
        LEFT JOIN acta a ON a.ID_Acta = d.ID_Acta
    """
    if busqueda:
        sql = base + """
            WHERE d.descripcion LIKE %s OR d.numero = %s
            ORDER BY d.anio DESC, d.numero DESC LIMIT 5
        """
        res = query(sql, (f"%{busqueda}%", _numero(busqueda) or 0))
    else:
        res = query(base + " ORDER BY d.anio DESC, d.numero DESC LIMIT 5")
    return res if res else {"mensaje": "No se encontraron disposiciones."}


def obtener_resumen_reunion_db(id_reunion=None):
    if id_reunion:
        reunion = query("SELECT * FROM reunion WHERE ID_Reunion = %s", (id_reunion,), one=True)
    else:
        reunion = query(
            "SELECT * FROM reunion WHERE fecha <= CURDATE() ORDER BY fecha DESC, ID_Reunion DESC LIMIT 1",
            one=True,
        ) or query("SELECT * FROM reunion ORDER BY fecha DESC, ID_Reunion DESC LIMIT 1", one=True)
    if not reunion:
        return {"mensaje": "No se encontró la reunión solicitada."}

    # tema no tiene ID_Reunion: se llega por el temario provisorio
    temas = query(
        """SELECT t.ID_Tema, t.descripcion, t.estado, t.orden,
                  v.favor, v.contra, v.abstencion, v.resultado
           FROM tema t
           JOIN temarioprovisorio tp ON tp.ID_TemarioProvisorio = t.ID_TemarioProvisorio
           LEFT JOIN resultadovotacionportema v ON v.ID_Tema = t.ID_Tema
           WHERE tp.ID_Reunion = %s
           ORDER BY t.orden, t.ID_Tema""",
        (reunion["ID_Reunion"],),
    )
    actas = query(
        "SELECT ID_Acta, numeroActa, fechaAprobacion, descripcion, estado FROM acta WHERE ID_Reunion = %s",
        (reunion["ID_Reunion"],),
    )
    return {"reunion": reunion, "temas": temas, "actas": actas}


def consultar_asistencia_consejero_db(nombre):
    like = f"%{(nombre or '').strip()}%"
    sql = """
        SELECT c.ID_Consejero, u.nombre, u.apellido, c.faltasAlternas, c.faltasConsecutivas,
               COUNT(a.ID_Asistencia) AS total,
               COALESCE(SUM(a.estado = 'presente'), 0) AS presentes
        FROM consejero c
        JOIN usuario u ON u.ID_Usuario = c.ID_Usuario
        LEFT JOIN asistencia a ON a.ID_Consejero = c.ID_Consejero
        WHERE CONCAT(u.nombre, ' ', u.apellido) LIKE %s
           OR CONCAT(u.apellido, ' ', u.nombre) LIKE %s
        GROUP BY c.ID_Consejero, u.nombre, u.apellido, c.faltasAlternas, c.faltasConsecutivas
        LIMIT 5
    """
    filas = query(sql, (like, like))
    if not filas:
        return {"mensaje": f"No se encontró un consejero que coincida con '{nombre}'."}
    for f in filas:
        total, presentes = _entero(f["total"]), _entero(f["presentes"])
        f["total"], f["presentes"] = total, presentes
        f["porcentaje_asistencia"] = round(presentes * 100 / total) if total else None
    return filas


def consultar_votacion_tema_db(busqueda=""):
    base = """
        SELECT t.ID_Tema, t.descripcion, t.estado,
               v.favor, v.contra, v.abstencion, v.total, v.resultado
        FROM tema t
        JOIN resultadovotacionportema v ON v.ID_Tema = t.ID_Tema
    """
    if busqueda:
        res = query(
            base + " WHERE t.descripcion LIKE %s OR t.ID_Tema = %s ORDER BY t.ID_Tema DESC LIMIT 5",
            (f"%{busqueda}%", _numero(busqueda) or 0),
        )
    else:
        res = query(base + " ORDER BY t.ID_Tema DESC LIMIT 5")
    if not res:
        return {"mensaje": "No se encontraron votaciones para esa búsqueda."}
    for r in res:
        for campo in ("favor", "contra", "abstencion", "total"):
            r[campo] = _entero(r[campo])
    return res


# ---------------------------------------------------------------------------
# 2. Esquema de herramientas para OpenAI
# ---------------------------------------------------------------------------
def _sin_parametros():
    return {"type": "object", "properties": {}}


tools_schema = [
    {
        "type": "function",
        "function": {
            "name": "consultar_consejeros_db",
            "description": "Lista los consejeros activos con nombre, claustro, tipo (titular o suplente) y rol.",
            "parameters": _sin_parametros(),
        },
    },
    {
        "type": "function",
        "function": {
            "name": "consultar_quorum_ultima_reunion",
            "description": "Devuelve presentes, ausentes, quórum requerido y si hubo quórum en la última reunión realizada.",
            "parameters": _sin_parametros(),
        },
    },
    {
        "type": "function",
        "function": {
            "name": "buscar_expediente_db",
            "description": "Datos de UN expediente (estado, categoría, comisión, responsable, fechas y dictámenes) por su número, por ejemplo 12, EXP-0012 o 2026-109, o por palabra clave de la descripción.",
            "parameters": {
                "type": "object",
                "properties": {
                    "numero_expediente": {
                        "type": "string",
                        "description": "Número o código del expediente, ej: 109, EXP-0109.",
                    }
                },
                "required": ["numero_expediente"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "buscar_expedientes_db",
            "description": "Lista hasta 5 expedientes filtrando por palabra clave en descripción, responsable, estado o categoría (docente, estudiante, otros). Sin parámetro devuelve los más recientes.",
            "parameters": {
                "type": "object",
                "properties": {
                    "busqueda": {"type": "string", "description": "Palabra clave a buscar."}
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "buscar_disposiciones_db",
            "description": "Busca disposiciones del Consejo por número o por palabra clave en su descripción. Indica el acta de origen.",
            "parameters": {
                "type": "object",
                "properties": {
                    "busqueda": {"type": "string", "description": "Número de disposición o palabra clave."}
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "obtener_resumen_reunion_db",
            "description": "Datos de una reunión (fecha, lugar, quórum), los temas tratados con su resultado de votación y las actas asociadas. Sin id usa la última reunión realizada.",
            "parameters": {
                "type": "object",
                "properties": {
                    "id_reunion": {"type": "integer", "description": "ID numérico opcional de la reunión."}
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "consultar_asistencia_consejero_db",
            "description": "Asistencia de un consejero: reuniones presentes, total, porcentaje y faltas alternas y consecutivas.",
            "parameters": {
                "type": "object",
                "properties": {
                    "nombre": {"type": "string", "description": "Nombre y/o apellido del consejero."}
                },
                "required": ["nombre"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "consultar_votacion_tema_db",
            "description": "Resultado de la votación de un tema (a favor, en contra, abstenciones y resultado). Sin parámetro devuelve las últimas votaciones.",
            "parameters": {
                "type": "object",
                "properties": {
                    "busqueda": {"type": "string", "description": "Palabra clave del tema o su ID."}
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "buscar_en_actas",
            "description": "Búsqueda semántica en el TEXTO de las actas de reunión. Usala para saber qué se resolvió, debatió o decidió en una reunión, o cualquier detalle que solo figure en el contenido de las actas.",
            "parameters": {
                "type": "object",
                "properties": {
                    "consulta": {
                        "type": "string",
                        "description": "Qué se quiere encontrar en las actas, redactado como frase completa.",
                    }
                },
                "required": ["consulta"],
            },
        },
    },
]


# ---------------------------------------------------------------------------
# 3. Despacho de herramientas
# ---------------------------------------------------------------------------
HERRAMIENTAS = {
    "consultar_consejeros_db": lambda a, c: consultar_consejeros_db(),
    "consultar_quorum_ultima_reunion": lambda a, c: consultar_quorum_ultima_reunion(),
    "buscar_expediente_db": lambda a, c: buscar_expediente_db(a.get("numero_expediente", "")),
    "buscar_expedientes_db": lambda a, c: buscar_expedientes_db(a.get("busqueda", "")),
    "buscar_disposiciones_db": lambda a, c: buscar_disposiciones_db(a.get("busqueda", "")),
    "obtener_resumen_reunion_db": lambda a, c: obtener_resumen_reunion_db(a.get("id_reunion")),
    "consultar_asistencia_consejero_db": lambda a, c: consultar_asistencia_consejero_db(a.get("nombre", "")),
    "consultar_votacion_tema_db": lambda a, c: consultar_votacion_tema_db(a.get("busqueda", "")),
    "buscar_en_actas": lambda a, c: buscar_en_actas(a.get("consulta", ""), c),
}

RUTA_RAG = {"buscar_en_actas"}


def ejecutar_herramienta(nombre, args, client):
    """Ejecuta una herramienta. Si falla, devuelve el error al modelo en lugar de romper el chat."""
    fn = HERRAMIENTAS.get(nombre)
    if not fn:
        return {"error": f"Función no reconocida: {nombre}"}
    try:
        return fn(args or {}, client)
    except Exception as e:
        log.exception("Falló la herramienta %s", nombre)
        return {"error": f"No se pudo ejecutar {nombre}: {e}"}


def fuentes_de(nombre, resultado):
    """Fuentes que respaldan el resultado de una herramienta (para mostrarlas al usuario)."""
    if not isinstance(resultado, (dict, list)):
        return []
    if isinstance(resultado, dict) and ("error" in resultado or "mensaje" in resultado):
        return []
    if nombre in RUTA_RAG:
        return [
            {
                "tipo": "acta",
                "ID_Acta": f["ID_Acta"],
                "numeroActa": f["numeroActa"],
                "fragmento": f["fragmento"],
                "score": f["score"],
            }
            for f in resultado.get("fragmentos", [])
        ]
    return [{"tipo": "bd", "herramienta": nombre}]