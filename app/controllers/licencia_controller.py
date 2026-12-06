from datetime import date
from flask import jsonify, request
from app.config.db import execute, query
from app.services.audit_service import registrar_auditoria
from app.services.auth_service import roles_required, token_required


@roles_required("administrador", "director", "secretaria", "consejero")
def crear_licencia():
    try:
        data = request.get_json(silent=True) or {}
        id_consejero = data.get("ID_Consejero")
        fecha_inicio = data.get("fechaInicio")
        fecha_fin = data.get("fechaFin")
        motivo = (data.get("motivo") or "").strip()

        if not id_consejero or not fecha_inicio or not fecha_fin or not motivo:
            return jsonify({"error": "ID_Consejero, fechaInicio, fechaFin y motivo son obligatorios."}), 400
        if fecha_inicio > fecha_fin:
            return jsonify({"error": "La fecha de inicio no puede ser posterior a la fecha de fin."}), 400

        cons = query("SELECT ID_Consejero FROM consejero WHERE ID_Consejero = %s", (id_consejero,), one=True)
        if not cons:
            return jsonify({"error": "Consejero no encontrado"}), 404

        solapada = query(
            """
            SELECT ID_Licencia FROM licencia
            WHERE ID_Consejero = %s AND estado = 'Activa'
              AND NOT (fechaFin < %s OR fechaInicio > %s)
            LIMIT 1
            """,
            (id_consejero, fecha_inicio, fecha_fin),
            one=True,
        )
        if solapada:
            return jsonify({"error": "El consejero ya posee una licencia activa superpuesta en ese rango."}), 409

        lid = execute(
            """
            INSERT INTO licencia (ID_Consejero, fechaInicio, fechaFin, motivo, estado)
            VALUES (%s, %s, %s, %s, 'Activa')
            """,
            (id_consejero, fecha_inicio, fecha_fin, motivo),
        )
        nueva = query("SELECT * FROM licencia WHERE ID_Licencia = %s", (lid,), one=True)
        registrar_auditoria("CREAR_LICENCIA", "licencia", lid, f"Consejero {id_consejero}: {fecha_inicio} a {fecha_fin}")
        return jsonify({"mensaje": "Licencia registrada correctamente", "licencia": nueva}), 201
    except Exception as e:
        return jsonify({"error": f"Error al crear licencia: {str(e)}"}), 500


@token_required
def obtener_licencias():
    try:
        id_consejero = request.args.get("ID_Consejero")
        solo_activas = request.args.get("vigente") in ("1", "true", "si")
        sql = """
            SELECT l.*, u.nombre, u.apellido, u.claustro, u.tipo
            FROM licencia l
            JOIN consejero c ON c.ID_Consejero = l.ID_Consejero
            JOIN usuario u ON u.ID_Usuario = c.ID_Usuario
            WHERE 1=1
        """
        params = []
        if id_consejero:
            sql += " AND l.ID_Consejero = %s"
            params.append(id_consejero)
        if solo_activas:
            hoy = date.today().isoformat()
            sql += " AND l.estado = 'Activa' AND l.fechaInicio <= %s AND l.fechaFin >= %s"
            params.extend([hoy, hoy])
        sql += " ORDER BY l.fechaInicio DESC, l.ID_Licencia DESC"
        rows = query(sql, tuple(params))
        for r in rows:
            r["vigenteHoy"] = bool(
                r.get("estado") == "Activa"
                and r.get("fechaInicio")
                and r.get("fechaFin")
                and str(r["fechaInicio"]) <= date.today().isoformat() <= str(r["fechaFin"])
            )
        return jsonify(rows), 200
    except Exception as e:
        return jsonify({"error": f"Error al obtener licencias: {str(e)}"}), 500


@token_required
def obtener_licencia_por_id(id):
    try:
        row = query("SELECT * FROM licencia WHERE ID_Licencia = %s", (id,), one=True)
        if not row:
            return jsonify({"error": "Licencia no encontrada"}), 404
        return jsonify(row), 200
    except Exception as e:
        return jsonify({"error": f"Error al obtener licencia: {str(e)}"}), 500


@roles_required("administrador", "director", "secretaria")
def actualizar_licencia(id):
    try:
        existente = query("SELECT * FROM licencia WHERE ID_Licencia = %s", (id,), one=True)
        if not existente:
            return jsonify({"error": "Licencia no encontrada"}), 404
        data = request.get_json(silent=True) or {}
        fecha_inicio = str(data.get("fechaInicio") or existente["fechaInicio"])
        fecha_fin = str(data.get("fechaFin") or existente["fechaFin"])
        if fecha_inicio > fecha_fin:
            return jsonify({"error": "La fecha de inicio no puede ser mayor que la fecha de fin."}), 400
        execute(
            """
            UPDATE licencia SET fechaInicio = %s, fechaFin = %s, motivo = %s, estado = %s
            WHERE ID_Licencia = %s
            """,
            (
                fecha_inicio,
                fecha_fin,
                data.get("motivo", existente["motivo"]),
                data.get("estado", existente["estado"]),
                id,
            ),
        )
        registrar_auditoria("ACTUALIZAR_LICENCIA", "licencia", id, data)
        return jsonify({"mensaje": "Licencia actualizada correctamente", "licencia": query("SELECT * FROM licencia WHERE ID_Licencia = %s", (id,), one=True)}), 200
    except Exception as e:
        return jsonify({"error": f"Error al actualizar licencia: {str(e)}"}), 500


@roles_required("administrador", "director", "secretaria")
def finalizar_licencia(id):
    try:
        existente = query("SELECT * FROM licencia WHERE ID_Licencia = %s", (id,), one=True)
        if not existente:
            return jsonify({"error": "Licencia no encontrada"}), 404
        execute("UPDATE licencia SET estado = 'Finalizada' WHERE ID_Licencia = %s", (id,))
        registrar_auditoria("FINALIZAR_LICENCIA", "licencia", id, "Licencia finalizada")
        return jsonify({"mensaje": "Licencia finalizada correctamente"}), 200
    except Exception as e:
        return jsonify({"error": f"Error al finalizar licencia: {str(e)}"}), 500


@roles_required("administrador", "secretaria")
def eliminar_licencia(id):
    try:
        existente = query("SELECT * FROM licencia WHERE ID_Licencia = %s", (id,), one=True)
        if not existente:
            return jsonify({"error": "Licencia no encontrada"}), 404
        execute("DELETE FROM licencia WHERE ID_Licencia = %s", (id,))
        registrar_auditoria("ELIMINAR_LICENCIA", "licencia", id, "Licencia eliminada")
        return jsonify({"mensaje": "Licencia eliminada correctamente"}), 200
    except Exception as e:
        return jsonify({"error": f"Error al eliminar licencia: {str(e)}"}), 500
