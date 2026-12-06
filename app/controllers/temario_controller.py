from datetime import date
from flask import jsonify, request
from app.config.db import execute, query
from app.services.audit_service import registrar_auditoria
from app.services.auth_service import roles_required, token_required


def _reunion_bloqueada_odd(id_temario: int) -> bool:
    if not id_temario:
        return False
    tp = query(
        """
        SELECT r.estado FROM temarioprovisorio tp
        JOIN reunion r ON r.ID_Reunion = tp.ID_Reunion
        WHERE tp.ID_TemarioProvisorio = %s
        """,
        (id_temario,),
        one=True,
    )
    return bool(tp and tp.get("estado") in ("En Curso", "Cerrada"))


@roles_required("administrador", "director", "secretaria")
def crear_temario():
    try:
        data = request.get_json(silent=True) or {}
        id_reunion = data.get("ID_Reunion")
        if not id_reunion:
            return jsonify({"error": "ID_Reunion es obligatorio"}), 400
        tid = execute(
            "INSERT INTO temarioprovisorio (ID_Reunion, estado, fechaCreacion, descripcion) VALUES (%s, %s, %s, %s)",
            (
                id_reunion,
                data.get("estado") or "Provisorio",
                data.get("fechaCreacion") or date.today().isoformat(),
                data.get("descripcion") or "",
            ),
        )
        registrar_auditoria("CREAR_TEMARIO", "temarioprovisorio", tid, {"ID_Reunion": id_reunion})
        return jsonify({"mensaje": "Temario creado", "ID_TemarioProvisorio": tid}), 201
    except Exception as e:
        return jsonify({"error": f"Error al crear temario: {str(e)}"}), 500


@token_required
def obtener_temarios():
    rows = query(
        """
        SELECT tp.*, r.fecha AS reunion_fecha, r.tipo AS reunion_tipo, r.subtipo AS reunion_subtipo, r.estado AS reunion_estado
        FROM temarioprovisorio tp
        LEFT JOIN reunion r ON r.ID_Reunion = tp.ID_Reunion
        ORDER BY tp.ID_TemarioProvisorio DESC
        """
    )
    for r in rows:
        r["temas"] = query(
            "SELECT * FROM tema WHERE ID_TemarioProvisorio = %s ORDER BY orden ASC, ID_Tema ASC",
            (r["ID_TemarioProvisorio"],),
        )
    return jsonify(rows), 200


@token_required
def obtener_temario_por_id(id):
    r = query("SELECT * FROM temarioprovisorio WHERE ID_TemarioProvisorio = %s", (id,), one=True)
    if not r:
        return jsonify({"error": "Temario no encontrado"}), 404
    r["temas"] = query("SELECT * FROM tema WHERE ID_TemarioProvisorio = %s ORDER BY orden ASC, ID_Tema ASC", (id,))
    return jsonify(r), 200


@roles_required("administrador", "director", "secretaria")
def actualizar_temario(id):
    existente = query("SELECT * FROM temarioprovisorio WHERE ID_TemarioProvisorio = %s", (id,), one=True)
    if not existente:
        return jsonify({"error": "Temario no encontrado"}), 404
    if _reunion_bloqueada_odd(id):
        return jsonify({"error": "No se puede modificar el Orden del Día una vez iniciada o cerrada la sesión."}), 409
    data = request.get_json(silent=True) or {}
    execute(
        "UPDATE temarioprovisorio SET estado = %s, descripcion = %s, modificadoAntesInicio = 1 WHERE ID_TemarioProvisorio = %s",
        (data.get("estado", existente["estado"]), data.get("descripcion", existente["descripcion"]), id),
    )
    registrar_auditoria("ACTUALIZAR_TEMARIO", "temarioprovisorio", id, data)
    return obtener_temario_por_id(id)


@roles_required("administrador", "secretaria")
def eliminar_temario(id):
    if _reunion_bloqueada_odd(id):
        return jsonify({"error": "No se puede eliminar un temario de sesión iniciada/cerrada."}), 409
    execute("DELETE FROM temarioprovisorio WHERE ID_TemarioProvisorio = %s", (id,))
    return jsonify({"mensaje": "Temario eliminado"}), 200
