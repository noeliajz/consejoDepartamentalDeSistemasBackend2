from flask import jsonify, request
from app.config.db import execute, query
from app.services.audit_service import obtener_parametro, registrar_auditoria
from app.services.auth_service import roles_required, token_required


def _validar_composicion(id_constitucion: int) -> dict:
    esperado = obtener_parametro(
        "constitucion_composicion",
        {"total": 11, "director": 1, "docente": 5, "estudiante": 3, "graduado": 2},
    )
    miembros = query(
        """
        SELECT c.ID_Consejero, u.ID_Usuario, u.nombre, u.apellido, u.claustro, u.tipo, u.rol, u.estado
        FROM consejero c
        JOIN usuario u ON u.ID_Usuario = c.ID_Usuario
        WHERE c.ID_Constitucion = %s
        """,
        (id_constitucion,),
    )
    titulares = [m for m in miembros if m.get("tipo") == "titular" and m.get("estado") != "Baja"]
    directores = [m for m in titulares if (m.get("rol") or "").lower() == "director"]
    docentes = [m for m in titulares if "docente" in (m.get("claustro") or "").lower() and (m.get("rol") or "").lower() != "director"]
    estudiantes = [m for m in titulares if "estudiante" in (m.get("claustro") or "").lower()]
    graduados = [m for m in titulares if "graduado" in (m.get("claustro") or "").lower()]

    conteo = {
        "total_titulares": len(titulares),
        "director": len(directores),
        "docente": len(docentes),
        "estudiante": len(estudiantes),
        "graduado": len(graduados),
        "suplentes": len([m for m in miembros if m.get("tipo") == "suplente"]),
    }
    completa = (
        conteo["total_titulares"] == esperado.get("total", 11)
        and conteo["director"] == esperado.get("director", 1)
        and conteo["docente"] == esperado.get("docente", 5)
        and conteo["estudiante"] == esperado.get("estudiante", 3)
        and conteo["graduado"] == esperado.get("graduado", 2)
    )
    return {"esperado": esperado, "actual": conteo, "completa": completa, "miembros": miembros}


@roles_required("administrador", "director", "secretaria")
def crear_constitucion():
    try:
        data = request.get_json(silent=True) or {}
        fecha_inicio = data.get("fechaInicio")
        fecha_fin = data.get("fechaFin")
        descripcion = (data.get("descripcion") or "").strip()
        if not fecha_inicio or not descripcion:
            return jsonify({"error": "fechaInicio y descripcion son obligatorios."}), 400
        if fecha_fin and fecha_inicio > fecha_fin:
            return jsonify({"error": "fechaInicio no puede ser mayor que fechaFin."}), 400

        if data.get("cerrarAnteriores", True):
            execute("UPDATE constitucion SET estado = 'Cerrada' WHERE estado = 'Activa'")

        cid = execute(
            "INSERT INTO constitucion (fechaInicio, fechaFin, descripcion, estado) VALUES (%s, %s, %s, 'Activa')",
            (fecha_inicio, fecha_fin, descripcion),
        )
        # Asociar miembros iniciales si se envian usuarioIds
        usuario_ids = data.get("usuarioIds") or []
        for uid in usuario_ids:
            ya = query("SELECT ID_Consejero FROM consejero WHERE ID_Usuario = %s", (uid,), one=True)
            if ya:
                execute(
                    "UPDATE consejero SET ID_Constitucion = %s, fechaInicioMandato = %s, fechaFinMandato = %s WHERE ID_Consejero = %s",
                    (cid, fecha_inicio, fecha_fin, ya["ID_Consejero"]),
                )
            else:
                execute(
                    "INSERT INTO consejero (ID_Usuario, ID_Constitucion, fechaInicioMandato, fechaFinMandato) VALUES (%s, %s, %s, %s)",
                    (uid, cid, fecha_inicio, fecha_fin),
                )

        registrar_auditoria("CREAR_CONSTITUCION", "constitucion", cid, descripcion)
        res = query("SELECT * FROM constitucion WHERE ID_Constitucion = %s", (cid,), one=True)
        res["validacion_composicion"] = _validar_composicion(cid)
        return jsonify({"mensaje": "Constitución registrada correctamente", "constitucion": res}), 201
    except Exception as e:
        return jsonify({"error": f"Error al crear constitución: {str(e)}"}), 500


@token_required
def obtener_constituciones():
    try:
        rows = query("SELECT * FROM constitucion ORDER BY fechaInicio DESC, ID_Constitucion DESC")
        for r in rows:
            r["validacion_composicion"] = _validar_composicion(r["ID_Constitucion"])
        return jsonify(rows), 200
    except Exception as e:
        return jsonify({"error": f"Error al obtener constituciones: {str(e)}"}), 500


@token_required
def obtener_constitucion_por_id(id):
    try:
        row = query("SELECT * FROM constitucion WHERE ID_Constitucion = %s", (id,), one=True)
        if not row:
            return jsonify({"error": "Constitución no encontrada"}), 404
        row["validacion_composicion"] = _validar_composicion(id)
        return jsonify(row), 200
    except Exception as e:
        return jsonify({"error": f"Error al obtener constitución: {str(e)}"}), 500


@roles_required("administrador", "director", "secretaria")
def actualizar_constitucion(id):
    try:
        existente = query("SELECT * FROM constitucion WHERE ID_Constitucion = %s", (id,), one=True)
        if not existente:
            return jsonify({"error": "Constitución no encontrada"}), 404
        data = request.get_json(silent=True) or {}
        execute(
            "UPDATE constitucion SET fechaInicio = %s, fechaFin = %s, descripcion = %s, estado = %s WHERE ID_Constitucion = %s",
            (
                data.get("fechaInicio", existente["fechaInicio"]),
                data.get("fechaFin", existente["fechaFin"]),
                data.get("descripcion", existente["descripcion"]),
                data.get("estado", existente.get("estado", "Activa")),
                id,
            ),
        )
        registrar_auditoria("ACTUALIZAR_CONSTITUCION", "constitucion", id, data)
        return obtener_constitucion_por_id(id)
    except Exception as e:
        return jsonify({"error": f"Error al actualizar constitución: {str(e)}"}), 500


@roles_required("administrador", "secretaria")
def eliminar_constitucion(id):
    try:
        existente = query("SELECT * FROM constitucion WHERE ID_Constitucion = %s", (id,), one=True)
        if not existente:
            return jsonify({"error": "Constitución no encontrada"}), 404
        execute("DELETE FROM constitucion WHERE ID_Constitucion = %s", (id,))
        registrar_auditoria("ELIMINAR_CONSTITUCION", "constitucion", id, existente.get("descripcion"))
        return jsonify({"mensaje": "Constitución eliminada correctamente"}), 200
    except Exception as e:
        return jsonify({"error": f"Error al eliminar constitución: {str(e)}"}), 500
