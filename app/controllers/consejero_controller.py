from datetime import date
from flask import g, jsonify, request
from app.config.db import execute, query
from app.services.audit_service import registrar_auditoria
from app.services.auth_service import roles_required, token_required
from app.services.consejo_rules_service import (
    consejero_en_licencia,
    recalcular_asistencia_y_bajas,
)


def _enriquecer_consejero(c_row: dict, incluir_detalles=False) -> dict:
    cid = c_row["ID_Consejero"]
    en_licencia = consejero_en_licencia(cid)
    estado_usuario = c_row.get("usuario_estado") or "Activo"
    estado_efectivo = "Con licencia" if (en_licencia and estado_usuario == "Activo") else estado_usuario

    item = {
        "ID_Consejero": cid,
        "ID_Usuario": c_row["ID_Usuario"],
        "ID_Constitucion": c_row.get("ID_Constitucion"),
        "nombre": c_row.get("nombre"),
        "apellido": c_row.get("apellido"),
        "nombreCompleto": f"{c_row.get('nombre', '')} {c_row.get('apellido', '')}".strip(),
        "mail": c_row.get("mail"),
        "celular": c_row.get("celular"),
        "claustro": c_row.get("claustro"),
        "tipo": c_row.get("tipo"),
        "rol": c_row.get("rol"),
        "estado": estado_efectivo,
        "estadoBase": estado_usuario,
        "enLicencia": en_licencia,
        "faltasAlternas": int(c_row.get("faltasAlternas") or 0),
        "faltasConsecutivas": int(c_row.get("faltasConsecutivas") or 0),
        "fechaInicioMandato": str(c_row["fechaInicioMandato"]) if c_row.get("fechaInicioMandato") else None,
        "fechaFinMandato": str(c_row["fechaFinMandato"]) if c_row.get("fechaFinMandato") else None,
        "fechaBaja": str(c_row["fechaBaja"]) if c_row.get("fechaBaja") else None,
        "motivoBaja": c_row.get("motivoBaja"),
        "mandatoCerrado": bool(c_row.get("mandatoCerrado")),
        "fechaCierreMandato": str(c_row["fechaCierreMandato"]) if c_row.get("fechaCierreMandato") else None,
    }
    if incluir_detalles:
        item["licencias"] = query(
            "SELECT * FROM licencia WHERE ID_Consejero = %s ORDER BY fechaInicio DESC",
            (cid,),
        )
        item["asistencias"] = query(
            """
            SELECT a.*, r.tipo AS reunion_tipo, r.subtipo AS reunion_subtipo, r.fecha AS reunion_fecha
            FROM asistencia a
            LEFT JOIN reunion r ON r.ID_Reunion = a.ID_Reunion
            WHERE a.ID_Consejero = %s
            ORDER BY a.fecha DESC, a.ID_Asistencia DESC
            """,
            (cid,),
        )
    return item


@roles_required("administrador", "director", "secretaria")
def crear_consejero():
    try:
        data = request.get_json(silent=True) or {}
        id_usuario = data.get("ID_Usuario")
        id_constitucion = data.get("ID_Constitucion")

        if not id_usuario:
            return jsonify({"error": "ID_Usuario es obligatorio"}), 400
        user = query("SELECT * FROM usuario WHERE ID_Usuario = %s", (id_usuario,), one=True)
        if not user:
            return jsonify({"error": "Usuario no encontrado"}), 404

        dup = query("SELECT ID_Consejero FROM consejero WHERE ID_Usuario = %s", (id_usuario,), one=True)
        if dup:
            return jsonify({"error": "El usuario ya está registrado como consejero"}), 409

        if not id_constitucion:
            const_act = query("SELECT ID_Constitucion FROM constitucion WHERE estado = 'Activa' ORDER BY ID_Constitucion DESC LIMIT 1", one=True)
            if not const_act:
                const_act = query("SELECT ID_Constitucion FROM constitucion ORDER BY ID_Constitucion DESC LIMIT 1", one=True)
            if not const_act:
                return jsonify({"error": "Debe crear primero una Constitución del Consejo"}), 400
            id_constitucion = const_act["ID_Constitucion"]

        cid = execute(
            """
            INSERT INTO consejero
              (ID_Usuario, ID_Constitucion, faltasAlternas, faltasConsecutivas, fechaInicioMandato, fechaFinMandato)
            VALUES (%s, %s, %s, %s, %s, %s)
            """,
            (
                id_usuario,
                id_constitucion,
                int(data.get("faltasAlternas") or 0),
                int(data.get("faltasConsecutivas") or 0),
                data.get("fechaInicioMandato") or date.today().isoformat(),
                data.get("fechaFinMandato"),
            ),
        )
        row = query(
            """
            SELECT c.*, u.nombre, u.apellido, u.mail, u.celular, u.claustro, u.tipo, u.rol, u.estado AS usuario_estado
            FROM consejero c JOIN usuario u ON u.ID_Usuario = c.ID_Usuario
            WHERE c.ID_Consejero = %s
            """,
            (cid,),
            one=True,
        )
        registrar_auditoria("CREAR_CONSEJERO", "consejero", cid, f"Usuario {id_usuario} en constitución {id_constitucion}")
        return jsonify({"mensaje": "Consejero creado correctamente", "consejero": _enriquecer_consejero(row)}), 201
    except Exception as e:
        return jsonify({"error": f"Error al crear consejero: {str(e)}"}), 500


@token_required
def obtener_consejeros():
    try:
        q_txt = (request.args.get("q") or "").strip().lower()
        claustro = (request.args.get("claustro") or "").strip().lower()
        tipo = (request.args.get("tipo") or "").strip().lower()
        estado_f = (request.args.get("estado") or "").strip().lower()
        const_id = request.args.get("constitucionId")

        sql = """
            SELECT c.*, u.nombre, u.apellido, u.mail, u.celular, u.claustro, u.tipo, u.rol, u.estado AS usuario_estado
            FROM consejero c
            JOIN usuario u ON u.ID_Usuario = c.ID_Usuario
            WHERE 1=1
        """
        params = []
        if claustro:
            sql += " AND LOWER(u.claustro) = %s"
            params.append(claustro)
        if tipo:
            sql += " AND LOWER(u.tipo) = %s"
            params.append(tipo)
        if const_id:
            sql += " AND c.ID_Constitucion = %s"
            params.append(const_id)
        if q_txt:
            sql += " AND (LOWER(u.nombre) LIKE %s OR LOWER(u.apellido) LIKE %s OR LOWER(u.mail) LIKE %s)"
            like = f"%{q_txt}%"
            params.extend([like, like, like])
        sql += " ORDER BY c.ID_Consejero ASC"

        rows = query(sql, tuple(params))
        res = [_enriquecer_consejero(r, incluir_detalles=False) for r in rows]
        if estado_f:
            res = [r for r in res if (r.get("estado") or "").lower() == estado_f]
        return jsonify(res), 200
    except Exception as e:
        return jsonify({"error": f"Error al obtener consejeros: {str(e)}"}), 500


@token_required
def obtener_consejero_por_id(id):
    try:
        row = query(
            """
            SELECT c.*, u.nombre, u.apellido, u.mail, u.celular, u.claustro, u.tipo, u.rol, u.estado AS usuario_estado
            FROM consejero c
            JOIN usuario u ON u.ID_Usuario = c.ID_Usuario
            WHERE c.ID_Consejero = %s
            """,
            (id,),
            one=True,
        )
        if not row:
            return jsonify({"error": "Consejero no encontrado"}), 404
        return jsonify(_enriquecer_consejero(row, incluir_detalles=True)), 200
    except Exception as e:
        return jsonify({"error": f"Error al obtener consejero: {str(e)}"}), 500


@roles_required("administrador", "director", "secretaria")
def actualizar_consejero(id):
    try:
        existente = query("SELECT * FROM consejero WHERE ID_Consejero = %s", (id,), one=True)
        if not existente:
            return jsonify({"error": "Consejero no encontrado"}), 404
        data = request.get_json(silent=True) or {}

        execute(
            """
            UPDATE consejero
            SET ID_Constitucion = %s, faltasAlternas = %s, faltasConsecutivas = %s,
                fechaInicioMandato = %s, fechaFinMandato = %s
            WHERE ID_Consejero = %s
            """,
            (
                data.get("ID_Constitucion", existente["ID_Constitucion"]),
                data.get("faltasAlternas", existente["faltasAlternas"]),
                data.get("faltasConsecutivas", existente["faltasConsecutivas"]),
                data.get("fechaInicioMandato", existente["fechaInicioMandato"]),
                data.get("fechaFinMandato", existente["fechaFinMandato"]),
                id,
            ),
        )
        # Sincronizar campos de usuario si vienen en el payload
        user_fields = {}
        for k in ("nombre", "apellido", "mail", "celular", "claustro", "tipo", "estado"):
            if data.get(k) is not None:
                user_fields[k] = data[k]
        if user_fields:
            sets = ", ".join(f"{k} = %s" for k in user_fields)
            execute(f"UPDATE usuario SET {sets} WHERE ID_Usuario = %s", (*user_fields.values(), existente["ID_Usuario"]))

        registrar_auditoria("ACTUALIZAR_CONSEJERO", "consejero", id, data)
        return obtener_consejero_por_id(id)
    except Exception as e:
        return jsonify({"error": f"Error al actualizar consejero: {str(e)}"}), 500


@roles_required("administrador", "director", "secretaria")
def cerrar_mandato_consejero(id):
    try:
        c_row = query("SELECT * FROM consejero WHERE ID_Consejero = %s", (id,), one=True)
        if not c_row:
            return jsonify({"error": "Consejero no encontrado"}), 404
        data = request.get_json(silent=True) or {}
        fecha_cierre = data.get("fechaCierreMandato") or date.today().isoformat()
        execute(
            "UPDATE consejero SET mandatoCerrado = 1, fechaCierreMandato = %s, fechaFinMandato = COALESCE(fechaFinMandato, %s) WHERE ID_Consejero = %s",
            (fecha_cierre, fecha_cierre, id),
        )
        execute("UPDATE usuario SET estado = 'Inactivo' WHERE ID_Usuario = %s", (c_row["ID_Usuario"],))
        registrar_auditoria("CIERRE_MANDATO", "consejero", id, f"Mandato cerrado en fecha {fecha_cierre}")
        return jsonify({"mensaje": "Mandato cerrado correctamente.", "fechaCierreMandato": fecha_cierre}), 200
    except Exception as e:
        return jsonify({"error": f"Error al cerrar mandato: {str(e)}"}), 500


@roles_required("administrador", "director", "secretaria")
def recalcular_faltas_consejero(id):
    try:
        anio = request.args.get("anio", type=int) or date.today().year
        res = recalcular_asistencia_y_bajas(id, anio=anio, usuario_actor=g.current_user)
        if "error" in res:
            return jsonify(res), 404
        return jsonify(res), 200
    except Exception as e:
        return jsonify({"error": f"Error al recalcular faltas: {str(e)}"}), 500


@roles_required("administrador", "secretaria")
def eliminar_consejero(id):
    try:
        existente = query("SELECT * FROM consejero WHERE ID_Consejero = %s", (id,), one=True)
        if not existente:
            return jsonify({"error": "Consejero no encontrado"}), 404
        execute("DELETE FROM consejero WHERE ID_Consejero = %s", (id,))
        registrar_auditoria("ELIMINAR_CONSEJERO", "consejero", id, f"Usuario {existente['ID_Usuario']}")
        return jsonify({"mensaje": "Consejero eliminado correctamente"}), 200
    except Exception as e:
        return jsonify({"error": f"Error al eliminar consejero: {str(e)}"}), 500
