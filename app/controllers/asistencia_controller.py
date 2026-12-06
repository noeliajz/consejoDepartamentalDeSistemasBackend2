from datetime import date
from flask import g, jsonify, request
from app.config.db import execute, query
from app.services.audit_service import registrar_auditoria
from app.services.auth_service import roles_required, token_required
from app.services.consejo_rules_service import (
    consejero_en_licencia,
    recalcular_asistencia_y_bajas,
)


def _actualizar_quorum_reunion(id_reunion: int):
    cnt = query(
        "SELECT COUNT(*) AS total FROM asistencia WHERE ID_Reunion = %s AND estado = 'presente'",
        (id_reunion,),
        one=True,
    )
    execute(
        "UPDATE reunion SET quorumPresente = %s WHERE ID_Reunion = %s",
        (int((cnt or {}).get("total") or 0), id_reunion),
    )


@roles_required("administrador", "director", "secretaria")
def crear_asistencia():
    try:
        data = request.get_json(silent=True) or {}
        id_reunion = data.get("ID_Reunion")
        id_consejero = data.get("ID_Consejero")
        estado = (data.get("estado") or "presente").strip().lower()
        if estado not in ("presente", "ausente"):
            return jsonify({"error": "Estado inválido. Use 'presente' o 'ausente'."}), 400
        if not id_reunion or not id_consejero:
            return jsonify({"error": "ID_Reunion e ID_Consejero son obligatorios."}), 400

        reunion = query("SELECT * FROM reunion WHERE ID_Reunion = %s", (id_reunion,), one=True)
        if not reunion:
            return jsonify({"error": "Reunión no encontrada"}), 404
        if reunion.get("estado") == "Cerrada":
            return jsonify({"error": "La reunión está cerrada; no puede modificarse la asistencia."}), 409

        fecha_asist = data.get("fecha") or str(reunion.get("fecha") or date.today().isoformat())
        en_lic = consejero_en_licencia(int(id_consejero), date.fromisoformat(str(fecha_asist)[:10]))

        ya = query(
            "SELECT ID_Asistencia FROM asistencia WHERE ID_Reunion = %s AND ID_Consejero = %s",
            (id_reunion, id_consejero),
            one=True,
        )
        if ya:
            execute("UPDATE asistencia SET estado = %s, fecha = %s WHERE ID_Asistencia = %s", (estado, fecha_asist, ya["ID_Asistencia"]))
            aid = ya["ID_Asistencia"]
        else:
            aid = execute(
                "INSERT INTO asistencia (ID_Consejero, ID_Reunion, estado, fecha) VALUES (%s, %s, %s, %s)",
                (id_consejero, id_reunion, estado, fecha_asist),
            )

        _actualizar_quorum_reunion(int(id_reunion))
        anio = reunion.get("anioLectivo") or int(str(fecha_asist)[:4])
        novedad = recalcular_asistencia_y_bajas(int(id_consejero), anio=anio, usuario_actor=g.current_user)
        registrar_auditoria("REGISTRAR_ASISTENCIA", "asistencia", aid, {"ID_Reunion": id_reunion, "ID_Consejero": id_consejero, "estado": estado, "enLicencia": en_lic})
        return jsonify({
            "mensaje": "Asistencia registrada correctamente",
            "ID_Asistencia": aid,
            "justificadaPorLicencia": en_lic and estado == "ausente",
            "evaluacion_faltas": novedad,
        }), 201
    except Exception as e:
        return jsonify({"error": f"Error al registrar asistencia: {str(e)}"}), 500


@token_required
def obtener_asistencias():
    try:
        id_reunion = request.args.get("ID_Reunion")
        id_consejero = request.args.get("ID_Consejero")
        sql = """
            SELECT a.*, u.ID_Usuario, u.nombre, u.apellido, u.claustro, u.tipo,
                   r.fecha AS reunion_fecha, r.tipo AS reunion_tipo, r.subtipo AS reunion_subtipo
            FROM asistencia a
            JOIN consejero c ON c.ID_Consejero = a.ID_Consejero
            JOIN usuario u ON u.ID_Usuario = c.ID_Usuario
            LEFT JOIN reunion r ON r.ID_Reunion = a.ID_Reunion
            WHERE 1=1
        """
        params = []
        if id_reunion:
            sql += " AND a.ID_Reunion = %s"
            params.append(id_reunion)
        if id_consejero:
            sql += " AND a.ID_Consejero = %s"
            params.append(id_consejero)
        sql += " ORDER BY a.fecha DESC, a.ID_Asistencia DESC"
        rows = query(sql, tuple(params))
        for r in rows:
            if r.get("fecha"):
                r["fecha"] = str(r["fecha"])
            if r.get("reunion_fecha"):
                r["reunion_fecha"] = str(r["reunion_fecha"])
        return jsonify(rows), 200
    except Exception as e:
        return jsonify({"error": f"Error al obtener asistencias: {str(e)}"}), 500


@token_required
def obtener_asistencia_por_id(id):
    row = query("SELECT * FROM asistencia WHERE ID_Asistencia = %s", (id,), one=True)
    if not row:
        return jsonify({"error": "Asistencia no encontrada"}), 404
    return jsonify(row), 200


@roles_required("administrador", "director", "secretaria")
def actualizar_asistencia(id):
    try:
        existente = query("SELECT * FROM asistencia WHERE ID_Asistencia = %s", (id,), one=True)
        if not existente:
            return jsonify({"error": "Asistencia no encontrada"}), 404
        reunion = query("SELECT * FROM reunion WHERE ID_Reunion = %s", (existente["ID_Reunion"],), one=True)
        if reunion and reunion.get("estado") == "Cerrada":
            return jsonify({"error": "No se puede modificar asistencia de una sesión cerrada."}), 409

        data = request.get_json(silent=True) or {}
        estado = (data.get("estado") or existente["estado"]).strip().lower()
        if estado not in ("presente", "ausente"):
            return jsonify({"error": "Estado inválido"}), 400
        execute("UPDATE asistencia SET estado = %s WHERE ID_Asistencia = %s", (estado, id))
        _actualizar_quorum_reunion(existente["ID_Reunion"])
        anio = (reunion or {}).get("anioLectivo") or date.today().year
        novedad = recalcular_asistencia_y_bajas(existente["ID_Consejero"], anio=anio, usuario_actor=g.current_user)
        registrar_auditoria("ACTUALIZAR_ASISTENCIA", "asistencia", id, {"estado": estado})
        return jsonify({"mensaje": "Asistencia actualizada", "evaluacion_faltas": novedad}), 200
    except Exception as e:
        return jsonify({"error": f"Error al actualizar asistencia: {str(e)}"}), 500


@roles_required("administrador", "secretaria")
def eliminar_asistencia(id):
    existente = query("SELECT * FROM asistencia WHERE ID_Asistencia = %s", (id,), one=True)
    if not existente:
        return jsonify({"error": "Asistencia no encontrada"}), 404
    reunion = query("SELECT * FROM reunion WHERE ID_Reunion = %s", (existente["ID_Reunion"],), one=True)
    if reunion and reunion.get("estado") == "Cerrada":
        return jsonify({"error": "No se puede eliminar asistencia de una sesión cerrada."}), 409
    execute("DELETE FROM asistencia WHERE ID_Asistencia = %s", (id,))
    _actualizar_quorum_reunion(existente["ID_Reunion"])
    recalcular_asistencia_y_bajas(existente["ID_Consejero"], anio=(reunion or {}).get("anioLectivo") or date.today().year)
    registrar_auditoria("ELIMINAR_ASISTENCIA", "asistencia", id, "Eliminada")
    return jsonify({"mensaje": "Asistencia eliminada"}), 200
