from flask import jsonify, request
from app.config.db import execute, query
from app.services.audit_service import registrar_auditoria
from app.services.auth_service import roles_required, token_required


@roles_required("administrador", "director", "secretaria")
def crear_comision():
    try:
        data = request.get_json(silent=True) or {}
        nombre = (data.get("nombre") or "").strip()
        descripcion = (data.get("descripcion") or "").strip()
        if not nombre:
            return jsonify({"error": "El nombre de la comisión es obligatorio."}), 400
        cid = execute(
            "INSERT INTO comision (nombre, descripcion) VALUES (%s, %s)",
            (nombre, descripcion),
        )
        registrar_auditoria("CREAR_COMISION", "comision", cid, nombre)
        return jsonify({"mensaje": "Comisión creada correctamente", "comision": query("SELECT * FROM comision WHERE ID_Comision = %s", (cid,), one=True)}), 201
    except Exception as e:
        return jsonify({"error": f"Error al crear comisión: {str(e)}"}), 500


@token_required
def obtener_comisiones():
    try:
        rows = query("SELECT * FROM comision ORDER BY ID_Comision ASC")
        for r in rows:
            cid = r["ID_Comision"]
            r["miembros"] = query(
                """
                SELECT cc.*, u.nombre, u.apellido, u.mail, u.celular, u.claustro, u.tipo
                FROM comisionconsejero cc
                JOIN consejero c ON c.ID_Consejero = cc.ID_Consejero
                JOIN usuario u ON u.ID_Usuario = c.ID_Usuario
                WHERE cc.ID_Comision = %s
                """,
                (cid,),
            )
            r["expedientes"] = query(
                "SELECT ID_Expediente, numeroExpediente, descripcion, estado, despacho FROM expediente WHERE ID_Comision = %s ORDER BY ID_Expediente DESC",
                (cid,),
            )
        return jsonify(rows), 200
    except Exception as e:
        return jsonify({"error": f"Error al obtener comisiones: {str(e)}"}), 500


@token_required
def obtener_comision_por_id(id):
    try:
        r = query("SELECT * FROM comision WHERE ID_Comision = %s", (id,), one=True)
        if not r:
            return jsonify({"error": "Comisión no encontrada"}), 404
        r["miembros"] = query(
            """
            SELECT cc.*, u.nombre, u.apellido, u.mail, u.celular, u.claustro, u.tipo
            FROM comisionconsejero cc
            JOIN consejero c ON c.ID_Consejero = cc.ID_Consejero
            JOIN usuario u ON u.ID_Usuario = c.ID_Usuario
            WHERE cc.ID_Comision = %s
            """,
            (id,),
        )
        r["expedientes"] = query("SELECT * FROM expediente WHERE ID_Comision = %s ORDER BY ID_Expediente DESC", (id,))
        return jsonify(r), 200
    except Exception as e:
        return jsonify({"error": f"Error al obtener comisión: {str(e)}"}), 500


@roles_required("administrador", "director", "secretaria")
def actualizar_comision(id):
    try:
        existente = query("SELECT * FROM comision WHERE ID_Comision = %s", (id,), one=True)
        if not existente:
            return jsonify({"error": "Comisión no encontrada"}), 404
        data = request.get_json(silent=True) or {}
        execute(
            "UPDATE comision SET nombre = %s, descripcion = %s WHERE ID_Comision = %s",
            (data.get("nombre", existente["nombre"]), data.get("descripcion", existente["descripcion"]), id),
        )
        registrar_auditoria("ACTUALIZAR_COMISION", "comision", id, data)
        return obtener_comision_por_id(id)
    except Exception as e:
        return jsonify({"error": f"Error al actualizar comisión: {str(e)}"}), 500


@roles_required("administrador", "secretaria")
def eliminar_comision(id):
    try:
        existente = query("SELECT * FROM comision WHERE ID_Comision = %s", (id,), one=True)
        if not existente:
            return jsonify({"error": "Comisión no encontrada"}), 404
        execute("DELETE FROM comision WHERE ID_Comision = %s", (id,))
        registrar_auditoria("ELIMINAR_COMISION", "comision", id, existente.get("nombre"))
        return jsonify({"mensaje": "Comisión eliminada correctamente"}), 200
    except Exception as e:
        return jsonify({"error": f"Error al eliminar comisión: {str(e)}"}), 500
