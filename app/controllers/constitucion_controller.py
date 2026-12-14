from flask import jsonify, request
from app.config.db import execute, query
from app.services.audit_service import obtener_parametro, registrar_auditoria
from app.services.auth_service import roles_required, token_required
from app.services.validation_service import FieldValidator, ValidationError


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
        v = FieldValidator(data)
        fecha_inicio = v.iso_date("fechaInicio", "Fecha de inicio", required=True)
        fecha_fin = v.iso_date("fechaFin", "Fecha de fin")
        descripcion = v.string("descripcion", "Descripción", required=True, min_len=3, max_len=255)
        cerrar_anteriores = v.boolean("cerrarAnteriores", "Cerrar anteriores", default=True)
        v.date_order("fechaInicio", fecha_inicio, "fechaFin", fecha_fin, "La fecha de fin no puede ser anterior a la fecha de inicio.")

        raw_uids = data.get("usuarioIds") or []
        if not isinstance(raw_uids, list):
            v.add_error("usuarioIds", "usuarioIds debe ser una lista de IDs numéricos.")
        else:
            usuario_ids = []
            seen = set()
            for uid in raw_uids:
                try:
                    n = int(uid)
                    if n < 1:
                        raise ValueError()
                except (ValueError, TypeError):
                    v.add_error("usuarioIds", "Todos los IDs de usuario deben ser enteros positivos.")
                    break
                if n in seen:
                    v.add_error("usuarioIds", "No se pueden incluir miembros duplicados en la constitución (CU-12).")
                    break
                seen.add(n)
                usuario_ids.append(n)
        v.raise_if_errors()

        if cerrar_anteriores:
            execute("UPDATE constitucion SET estado = 'Cerrada' WHERE estado = 'Activa'")

        cid = execute(
            "INSERT INTO constitucion (fechaInicio, fechaFin, descripcion, estado) VALUES (%s, %s, %s, 'Activa')",
            (fecha_inicio, fecha_fin, descripcion),
        )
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
    except ValidationError:
        raise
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
        v = FieldValidator(data)
        fecha_inicio = (
            v.iso_date("fechaInicio", "Fecha de inicio", required=True)
            if "fechaInicio" in data
            else str(existente["fechaInicio"])
        )
        fecha_fin = (
            v.iso_date("fechaFin", "Fecha de fin")
            if "fechaFin" in data
            else (str(existente["fechaFin"]) if existente.get("fechaFin") else None)
        )
        descripcion = (
            v.string("descripcion", "Descripción", required=True, min_len=3, max_len=255)
            if "descripcion" in data
            else existente["descripcion"]
        )
        estado = (
            v.enum("estado", "Estado", ("Activa", "Cerrada"), required=True)
            if "estado" in data
            else existente.get("estado", "Activa")
        )
        v.date_order("fechaInicio", fecha_inicio, "fechaFin", fecha_fin)
        v.raise_if_errors()

        execute(
            "UPDATE constitucion SET fechaInicio = %s, fechaFin = %s, descripcion = %s, estado = %s WHERE ID_Constitucion = %s",
            (fecha_inicio, fecha_fin, descripcion, estado, id),
        )
        registrar_auditoria("ACTUALIZAR_CONSTITUCION", "constitucion", id, {"descripcion": descripcion, "estado": estado})
        return obtener_constitucion_por_id(id)
    except ValidationError:
        raise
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
