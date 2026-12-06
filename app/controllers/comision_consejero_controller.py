from flask import jsonify, request
from app.config.db import execute, query
from app.services.audit_service import registrar_auditoria
from app.services.auth_service import roles_required, token_required


@roles_required("administrador", "director", "secretaria")
def crear_comision_consejero():
    try:
        data = request.get_json(silent=True) or {}
        id_com = data.get("ID_Comision")
        id_cons = data.get("ID_Consejero")
        es_oyente = 1 if data.get("esOyente") else 0
        presente = 1 if data.get("presente", True) else 0

        if not id_com or not id_cons:
            return jsonify({"error": "ID_Comision e ID_Consejero son obligatorios."}), 400
        if not query("SELECT 1 FROM comision WHERE ID_Comision = %s", (id_com,), one=True):
            return jsonify({"error": "Comisión no encontrada"}), 404
        if not query("SELECT 1 FROM consejero WHERE ID_Consejero = %s", (id_cons,), one=True):
            return jsonify({"error": "Consejero no encontrado"}), 404

        dup = query(
            "SELECT ID_ComisionConsejero FROM comisionconsejero WHERE ID_Comision = %s AND ID_Consejero = %s",
            (id_com, id_cons),
            one=True,
        )
        if dup:
            execute(
                "UPDATE comisionconsejero SET esOyente = %s, presente = %s WHERE ID_ComisionConsejero = %s",
                (es_oyente, presente, dup["ID_ComisionConsejero"]),
            )
            return jsonify({"mensaje": "Participación actualizada", "ID_ComisionConsejero": dup["ID_ComisionConsejero"]}), 200

        ccid = execute(
            "INSERT INTO comisionconsejero (ID_Comision, ID_Consejero, esOyente, presente) VALUES (%s, %s, %s, %s)",
            (id_com, id_cons, es_oyente, presente),
        )
        registrar_auditoria("ASIGNAR_CONSEJERO_COMISION", "comisionconsejero", ccid, {"ID_Comision": id_com, "ID_Consejero": id_cons, "esOyente": bool(es_oyente)})
        return jsonify({"mensaje": "Consejero/oyente agregado a la comisión", "ID_ComisionConsejero": ccid}), 201
    except Exception as e:
        return jsonify({"error": f"Error al asignar consejero a comisión: {str(e)}"}), 500


@token_required
def obtener_comision_consejeros():
    try:
        id_com = request.args.get("ID_Comision")
        sql = """
            SELECT cc.*, c.ID_Usuario, u.nombre, u.apellido, u.claustro, u.tipo, com.nombre AS comision_nombre
            FROM comisionconsejero cc
            JOIN consejero c ON c.ID_Consejero = cc.ID_Consejero
            JOIN usuario u ON u.ID_Usuario = c.ID_Usuario
            JOIN comision com ON com.ID_Comision = cc.ID_Comision
            WHERE 1=1
        """
        params = []
        if id_com:
            sql += " AND cc.ID_Comision = %s"
            params.append(id_com)
        sql += " ORDER BY cc.ID_ComisionConsejero DESC"
        rows = query(sql, tuple(params))
        for r in rows:
            r["esOyente"] = bool(r.get("esOyente"))
            r["presente"] = bool(r.get("presente"))
        return jsonify(rows), 200
    except Exception as e:
        return jsonify({"error": f"Error al listar comision-consejeros: {str(e)}"}), 500


@token_required
def obtener_comision_consejero_por_id(id):
    row = query("SELECT * FROM comisionconsejero WHERE ID_ComisionConsejero = %s", (id,), one=True)
    if not row:
        return jsonify({"error": "Registro no encontrado"}), 404
    row["esOyente"] = bool(row.get("esOyente"))
    row["presente"] = bool(row.get("presente"))
    return jsonify(row), 200


@roles_required("administrador", "director", "secretaria")
def actualizar_comision_consejero(id):
    existente = query("SELECT * FROM comisionconsejero WHERE ID_ComisionConsejero = %s", (id,), one=True)
    if not existente:
        return jsonify({"error": "Registro no encontrado"}), 404
    data = request.get_json(silent=True) or {}
    es_oyente = 1 if data.get("esOyente", existente["esOyente"]) else 0
    presente = 1 if data.get("presente", existente["presente"]) else 0
    execute(
        "UPDATE comisionconsejero SET esOyente = %s, presente = %s WHERE ID_ComisionConsejero = %s",
        (es_oyente, presente, id),
    )
    registrar_auditoria("ACTUALIZAR_COMISION_CONSEJERO", "comisionconsejero", id, {"esOyente": bool(es_oyente), "presente": bool(presente)})
    return obtener_comision_consejero_por_id(id)


@roles_required("administrador", "director", "secretaria")
def eliminar_comision_consejero(id):
    existente = query("SELECT * FROM comisionconsejero WHERE ID_ComisionConsejero = %s", (id,), one=True)
    if not existente:
        return jsonify({"error": "Registro no encontrado"}), 404
    execute("DELETE FROM comisionconsejero WHERE ID_ComisionConsejero = %s", (id,))
    registrar_auditoria("ELIMINAR_COMISION_CONSEJERO", "comisionconsejero", id, "Quitado de comisión")
    return jsonify({"mensaje": "Participante quitado de la comisión"}), 200
