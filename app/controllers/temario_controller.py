from datetime import date
from flask import jsonify, request
from app.config.db import execute, query
from app.services.audit_service import registrar_auditoria
from app.services.auth_service import roles_required, token_required
from app.services.notification_service import registrar_y_enviar_notificacion
from app.services.validation_service import FieldValidator, ValidationError

ESTADOS_TEMARIO = ("Provisorio", "Orden del Día", "Aprobado", "Cerrado")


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


def notificar_cambio_odd(id_temario: int, motivo: str = "Se modificó el Orden del Día antes del inicio de la sesión."):
    """RF-CONS-02: Notifica automáticamente a los consejeros convocados cuando cambia el ODD."""
    if not id_temario:
        return
    tp = query(
        """
        SELECT tp.ID_Reunion, r.fecha, r.tipo, r.subtipo, r.estado
        FROM temarioprovisorio tp
        JOIN reunion r ON r.ID_Reunion = tp.ID_Reunion
        WHERE tp.ID_TemarioProvisorio = %s
        """,
        (id_temario,),
        one=True,
    )
    if not tp or tp.get("estado") in ("En Curso", "Cerrada"):
        return
    convocados = query(
        """
        SELECT DISTINCT u.*
        FROM citacion ci
        JOIN consejero c ON c.ID_Consejero = ci.ID_Consejero
        JOIN usuario u ON u.ID_Usuario = c.ID_Usuario
        WHERE ci.ID_Reunion = %s AND u.estado = 'Activo'
        """,
        (tp["ID_Reunion"],),
    )
    for u in convocados:
        registrar_y_enviar_notificacion(
            u,
            f"Actualización de Orden del Día ({tp.get('fecha')}) — UTN FRT",
            f"UTN-FRT | Consejo Departamental: Se actualizó el Orden del Día de la sesión {tp.get('subtipo')} del {tp.get('fecha')}. Detalle: {motivo}",
            canales=("email",),
        )


@roles_required("administrador", "director", "secretaria")
def crear_temario():
    try:
        v = FieldValidator(request.get_json(silent=True) or {})
        id_reunion = v.integer("ID_Reunion", "Reunión", required=True, min_val=1)
        estado = v.enum("estado", "Estado", ESTADOS_TEMARIO, default="Provisorio")
        fecha_creacion = v.iso_date("fechaCreacion", "Fecha de creación", default=date.today().isoformat())
        descripcion = v.string("descripcion", "Descripción", max_len=255, default="")
        v.raise_if_errors()

        if not query("SELECT 1 FROM reunion WHERE ID_Reunion = %s", (id_reunion,), one=True):
            return jsonify({"error": "La reunión indicada no existe."}), 404

        tid = execute(
            "INSERT INTO temarioprovisorio (ID_Reunion, estado, fechaCreacion, descripcion) VALUES (%s, %s, %s, %s)",
            (id_reunion, estado, fecha_creacion, descripcion),
        )
        registrar_auditoria("CREAR_TEMARIO", "temarioprovisorio", tid, {"ID_Reunion": id_reunion})
        return jsonify({"mensaje": "Temario creado", "ID_TemarioProvisorio": tid}), 201
    except ValidationError:
        raise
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
    v = FieldValidator(data)
    estado = v.enum("estado", "Estado", ESTADOS_TEMARIO, required=True) if "estado" in data else existente["estado"]
    descripcion = v.string("descripcion", "Descripción", max_len=255, default="") if "descripcion" in data else existente["descripcion"]
    motivo = v.string("motivo", "Motivo de modificación", max_len=255, default="Actualización del Orden del Día.")
    v.raise_if_errors()

    execute(
        "UPDATE temarioprovisorio SET estado = %s, descripcion = %s, modificadoAntesInicio = 1 WHERE ID_TemarioProvisorio = %s",
        (estado, descripcion, id),
    )
    notificar_cambio_odd(id, motivo)
    registrar_auditoria("ACTUALIZAR_TEMARIO", "temarioprovisorio", id, {"estado": estado, "motivo": motivo})
    return obtener_temario_por_id(id)


@roles_required("administrador", "secretaria")
def eliminar_temario(id):
    if _reunion_bloqueada_odd(id):
        return jsonify({"error": "No se puede eliminar un temario de sesión iniciada/cerrada."}), 409
    execute("DELETE FROM temarioprovisorio WHERE ID_TemarioProvisorio = %s", (id,))
    return jsonify({"mensaje": "Temario eliminado"}), 200
