from flask import jsonify, request
from app.config.db import execute, query
from app.services.audit_service import registrar_auditoria
from app.services.auth_service import roles_required, token_required
from app.services.validation_service import FieldValidator, ValidationError


@roles_required("administrador", "director", "secretaria")
def crear_comision():
    try:
        v = FieldValidator(request.get_json(silent=True) or {})
        nombre = v.string("nombre", "Nombre de la comisión", required=True, min_len=3, max_len=150)
        descripcion = v.string("descripcion", "Descripción", max_len=255, default="")
        v.raise_if_errors()

        cid = execute(
            "INSERT INTO comision (nombre, descripcion) VALUES (%s, %s)",
            (nombre, descripcion),
        )
        registrar_auditoria("CREAR_COMISION", "comision", cid, nombre)
        return jsonify({"mensaje": "Comisión creada correctamente", "comision": query("SELECT * FROM comision WHERE ID_Comision = %s", (cid,), one=True)}), 201
    except ValidationError:
        raise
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
        v = FieldValidator(data)
        nombre = v.string("nombre", "Nombre de la comisión", required=True, min_len=3, max_len=150) if "nombre" in data else existente["nombre"]
        descripcion = v.string("descripcion", "Descripción", max_len=255, default="") if "descripcion" in data else existente["descripcion"]
        v.raise_if_errors()

        execute(
            "UPDATE comision SET nombre = %s, descripcion = %s WHERE ID_Comision = %s",
            (nombre, descripcion, id),
        )
        registrar_auditoria("ACTUALIZAR_COMISION", "comision", id, {"nombre": nombre})
        return obtener_comision_por_id(id)
    except ValidationError:
        raise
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
