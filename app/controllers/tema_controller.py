from datetime import date
from flask import jsonify, request
from app.config.db import execute, query
from app.services.audit_service import registrar_auditoria
from app.services.auth_service import roles_required, token_required


def _tema_sesion_bloqueada(tema_row: dict) -> bool:
    tp_id = tema_row.get("ID_TemarioProvisorio")
    if not tp_id:
        return False
    r = query(
        """
        SELECT r.estado FROM temarioprovisorio tp
        JOIN reunion r ON r.ID_Reunion = tp.ID_Reunion
        WHERE tp.ID_TemarioProvisorio = %s
        """,
        (tp_id,),
        one=True,
    )
    return bool(r and r.get("estado") in ("En Curso", "Cerrada"))


@roles_required("administrador", "director", "secretaria")
def crear_tema():
    try:
        data = request.get_json(silent=True) or {}
        descripcion = (data.get("descripcion") or "").strip()
        if not descripcion:
            return jsonify({"error": "La descripción del tema es obligatoria."}), 400

        categoria = (data.get("categoria") or "general").strip().lower()
        if categoria not in ("docente", "estudiante", "otros", "general"):
            categoria = "general"

        despacho = (data.get("despacho") or "Pendiente").strip()
        if despacho not in ("Pendiente", "Despacho"):
            despacho = "Despacho" if str(despacho).lower() in ("1", "true", "con despacho", "despacho") else "Pendiente"

        estado = data.get("estado") or ("Con Despacho" if despacho == "Despacho" else "Provisorio")
        tp_id = data.get("ID_TemarioProvisorio") or None
        if tp_id:
            tp_row = query("SELECT ID_TemarioProvisorio FROM temarioprovisorio WHERE ID_TemarioProvisorio = %s", (tp_id,), one=True)
            if not tp_row:
                return jsonify({"error": "El temario indicado no existe"}), 404

        tid = execute(
            """
            INSERT INTO tema
              (ID_TemarioProvisorio, ID_Expediente, estado, descripcion, categoria, despacho, fechaIngreso, fechaTratamiento, orden)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                tp_id,
                data.get("ID_Expediente") or None,
                estado,
                descripcion,
                categoria,
                despacho,
                data.get("fechaIngreso") or date.today().isoformat(),
                data.get("fechaTratamiento") or None,
                int(data.get("orden") or 1),
            ),
        )
        registrar_auditoria("CREAR_TEMA", "tema", tid, {"descripcion": descripcion[:80], "despacho": despacho})
        return jsonify({"mensaje": "Tema registrado correctamente", "tema": query("SELECT * FROM tema WHERE ID_Tema = %s", (tid,), one=True)}), 201
    except Exception as e:
        return jsonify({"error": f"Error al crear tema: {str(e)}"}), 500


@token_required
def obtener_temas():
    try:
        id_temario = request.args.get("ID_TemarioProvisorio")
        despacho = request.args.get("despacho")
        categoria = (request.args.get("categoria") or "").strip().lower()
        sql = """
            SELECT t.*, tp.ID_Reunion, r.fecha AS reunion_fecha, r.estado AS reunion_estado, e.numeroExpediente
            FROM tema t
            LEFT JOIN temarioprovisorio tp ON tp.ID_TemarioProvisorio = t.ID_TemarioProvisorio
            LEFT JOIN reunion r ON r.ID_Reunion = tp.ID_Reunion
            LEFT JOIN expediente e ON e.ID_Expediente = t.ID_Expediente
            WHERE 1=1
        """
        params = []
        if id_temario:
            sql += " AND t.ID_TemarioProvisorio = %s"
            params.append(id_temario)
        if despacho:
            sql += " AND t.despacho = %s"
            params.append(despacho)
        if categoria:
            sql += " AND LOWER(t.categoria) = %s"
            params.append(categoria)
        sql += " ORDER BY COALESCE(t.orden, 999) ASC, t.ID_Tema DESC"
        rows = query(sql, tuple(params))
        for r in rows:
            for k in ("fechaIngreso", "fechaTratamiento", "reunion_fecha"):
                if r.get(k):
                    r[k] = str(r[k])
        return jsonify(rows), 200
    except Exception as e:
        return jsonify({"error": f"Error al obtener temas: {str(e)}"}), 500


@token_required
def obtener_tema_por_id(id):
    row = query("SELECT * FROM tema WHERE ID_Tema = %s", (id,), one=True)
    if not row:
        return jsonify({"error": "Tema no encontrado"}), 404
    return jsonify(row), 200


@roles_required("administrador", "director", "secretaria")
def actualizar_tema(id):
    try:
        existente = query("SELECT * FROM tema WHERE ID_Tema = %s", (id,), one=True)
        if not existente:
            return jsonify({"error": "Tema no encontrado"}), 404

        data = request.get_json(silent=True) or {}
        # RF-CONS-02: No reordenar ni alterar temario de sesion iniciada o cerrada salvo estado post-votacion
        if _tema_sesion_bloqueada(existente) and any(k in data for k in ("orden", "descripcion", "ID_TemarioProvisorio")):
            return jsonify({"error": "No se puede modificar el Orden del Día luego de iniciada o cerrada la sesión."}), 409

        despacho = data.get("despacho", existente.get("despacho", "Pendiente"))
        estado = data.get("estado") or ("Con Despacho" if despacho == "Despacho" and existente.get("estado") == "Provisorio" else existente.get("estado"))
        categoria = (data.get("categoria") or existente.get("categoria") or "general").lower()
        if categoria not in ("docente", "estudiante", "otros", "general"):
            categoria = "general"

        execute(
            """
            UPDATE tema
            SET ID_TemarioProvisorio = %s, ID_Expediente = %s, estado = %s, descripcion = %s,
                categoria = %s, despacho = %s, fechaIngreso = %s, fechaTratamiento = %s, orden = %s
            WHERE ID_Tema = %s
            """,
            (
                data.get("ID_TemarioProvisorio", existente.get("ID_TemarioProvisorio")),
                data.get("ID_Expediente", existente.get("ID_Expediente")),
                estado,
                data.get("descripcion", existente.get("descripcion")),
                categoria,
                despacho,
                data.get("fechaIngreso", existente.get("fechaIngreso")),
                data.get("fechaTratamiento", existente.get("fechaTratamiento")),
                int(data.get("orden", existente.get("orden") or 1)),
                id,
            ),
        )
        registrar_auditoria("ACTUALIZAR_TEMA", "tema", id, data)
        return obtener_tema_por_id(id)
    except Exception as e:
        return jsonify({"error": f"Error al actualizar tema: {str(e)}"}), 500


@roles_required("administrador", "director", "secretaria")
def reordenar_temas():
    """RF-OD-04 / RF-CONS-02: Reordena temas en el Orden del Día antes del inicio formal."""
    try:
        data = request.get_json(silent=True) or {}
        ordenes = data.get("ordenes") or []  # [{"ID_Tema": 1, "orden": 1}, ...]
        if not ordenes:
            return jsonify({"error": "Debe enviar la lista 'ordenes'."}), 400

        for item in ordenes:
            tid = item.get("ID_Tema")
            if not tid:
                continue
            row = query("SELECT * FROM tema WHERE ID_Tema = %s", (tid,), one=True)
            if row and _tema_sesion_bloqueada(row):
                return jsonify({"error": f"El tema {tid} pertenece a una sesión ya iniciada o cerrada."}), 409

        for idx, item in enumerate(ordenes, start=1):
            tid = item.get("ID_Tema")
            if tid:
                execute("UPDATE tema SET orden = %s WHERE ID_Tema = %s", (int(item.get("orden") or idx), tid))
        registrar_auditoria("REORDENAR_ODD", "tema", None, ordenes)
        return jsonify({"mensaje": "Orden del Día actualizado correctamente"}), 200
    except Exception as e:
        return jsonify({"error": f"Error al reordenar temas: {str(e)}"}), 500


@roles_required("administrador", "secretaria")
def eliminar_tema(id):
    existente = query("SELECT * FROM tema WHERE ID_Tema = %s", (id,), one=True)
    if not existente:
        return jsonify({"error": "Tema no encontrado"}), 404
    if _tema_sesion_bloqueada(existente):
        return jsonify({"error": "No se puede eliminar un tema de una sesión iniciada o cerrada."}), 409
    execute("DELETE FROM tema WHERE ID_Tema = %s", (id,))
    registrar_auditoria("ELIMINAR_TEMA", "tema", id, existente.get("descripcion"))
    return jsonify({"mensaje": "Tema eliminado"}), 200
