from datetime import date, datetime
from flask import Response, g, jsonify, request
from app.config.db import execute, query
from app.services.audit_service import registrar_auditoria
from app.services.auth_service import roles_required, token_required
from app.services.drive_service import delete_drive_or_local, save_local_file, upload_to_drive_or_local
from app.services.pdf_excel_service import generar_pdf_acta
from app.services.validation_service import FieldValidator, ValidationError


def _enriquecer_acta(a: dict) -> dict:
    if not a:
        return {}
    item = dict(a)
    if item.get("fechaAprobacion"):
        item["fechaAprobacion"] = str(item["fechaAprobacion"])
    if item.get("fecha_reunion"):
        item["fecha_reunion"] = str(item["fecha_reunion"])
    est_txt = item.get("estadoTexto") or ("Aprobada" if item.get("estado") in (1, True) else "Borrador")
    item["estadoTexto"] = est_txt
    item["aprobada"] = est_txt == "Aprobada"
    return item


def _datos_completos_pdf_acta(acta_row: dict):
    id_reunion = acta_row["ID_Reunion"]
    temas = query(
        "SELECT t.* FROM tema t JOIN temarioprovisorio tp ON tp.ID_TemarioProvisorio = t.ID_TemarioProvisorio WHERE tp.ID_Reunion = %s ORDER BY t.orden ASC",
        (id_reunion,),
    )
    asistencias = query(
        "SELECT a.estado, CONCAT(u.nombre, ' ', u.apellido) AS consejero_nombre, u.claustro FROM asistencia a JOIN consejero c ON c.ID_Consejero = a.ID_Consejero JOIN usuario u ON u.ID_Usuario = c.ID_Usuario WHERE a.ID_Reunion = %s",
        (id_reunion,),
    )
    return temas, asistencias


@roles_required("administrador", "director", "secretaria")
def crear_acta_reunion():
    try:
        data = request.get_json(silent=True) or {}
        v = FieldValidator(data)
        id_reunion = v.integer("ID_Reunion", "Reunión", required=True, min_val=1)
        numero = v.integer("numeroActa", "Número de acta", min_val=1, max_val=99999999)
        descripcion = v.string("descripcion", "Desarrollo de la sesión", max_len=15000, default="")
        informe_dir = v.string("informeDireccion", "Informe de Dirección", max_len=5000, default="")
        observaciones = v.string("observaciones", "Observaciones", max_len=5000, default="")
        fecha_aprob_in = v.iso_date("fechaAprobacion", "Fecha de aprobación")
        v.raise_if_errors()

        if not query("SELECT ID_Reunion FROM reunion WHERE ID_Reunion = %s", (id_reunion,), one=True):
            return jsonify({"error": "La reunión indicada no existe"}), 404

        if not numero:
            mx = query("SELECT COALESCE(MAX(numeroActa), 0) AS mx FROM acta", one=True)
            numero = int((mx or {}).get("mx") or 300) + 1

        estado_txt = "Aprobada" if data.get("estado") in (1, True, "Aprobada", "aprobada") else "Borrador"
        estado_bin = 1 if estado_txt == "Aprobada" else 0
        fecha_aprob = fecha_aprob_in or (date.today().isoformat() if estado_bin else None)

        aid = execute(
            """
            INSERT INTO acta (ID_Reunion, numeroActa, fechaAprobacion, descripcion, informeDireccion, observaciones, estado, estadoTexto)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (id_reunion, numero, fecha_aprob, descripcion, informe_dir, observaciones, estado_bin, estado_txt),
        )
        registrar_auditoria("CREAR_ACTA", "acta", aid, f"Acta N° {numero} ({estado_txt})")
        return jsonify({"mensaje": "Acta creada correctamente", "acta": _enriquecer_acta(query("SELECT * FROM acta WHERE ID_Acta = %s", (aid,), one=True))}), 201
    except ValidationError:
        raise
    except Exception as e:
        return jsonify({"error": f"Error al crear acta: {str(e)}"}), 500


@token_required
def obtener_actas_reunion():
    rows = query(
        """
        SELECT a.*, r.fecha AS fecha_reunion, r.tipo AS reunion_tipo, r.subtipo AS reunion_subtipo, r.lugar
        FROM acta a
        LEFT JOIN reunion r ON r.ID_Reunion = a.ID_Reunion
        WHERE COALESCE(a.eliminado, 0) = 0
        ORDER BY a.ID_Acta DESC
        """
    )
    return jsonify([_enriquecer_acta(r) for r in rows]), 200


@token_required
def obtener_acta_reunion_por_id(id):
    row = query(
        """
        SELECT a.*, r.fecha AS fecha_reunion, r.tipo AS reunion_tipo, r.subtipo AS reunion_subtipo, r.lugar
        FROM acta a
        LEFT JOIN reunion r ON r.ID_Reunion = a.ID_Reunion
        WHERE a.ID_Acta = %s AND COALESCE(a.eliminado, 0) = 0
        """,
        (id,),
        one=True,
    )
    if not row:
        return jsonify({"error": "Acta no encontrada"}), 404
    res = _enriquecer_acta(row)
    temas, asistencias = _datos_completos_pdf_acta(row)
    res["temas"] = temas
    res["asistencias"] = asistencias
    return jsonify(res), 200


@roles_required("administrador", "director", "secretaria")
def actualizar_acta_reunion(id):
    existente = query("SELECT * FROM acta WHERE ID_Acta = %s", (id,), one=True)
    if not existente:
        return jsonify({"error": "Acta no encontrada"}), 404
    if existente.get("estado") == 1 or existente.get("estadoTexto") == "Aprobada":
        return jsonify({"error": "El acta ya está Aprobada y es inmutable (RF-AC-02)."}), 409

    data = request.get_json(silent=True) or {}
    v = FieldValidator(data)
    numero = v.integer("numeroActa", "Número de acta", min_val=1, max_val=99999999) if "numeroActa" in data else existente["numeroActa"]
    descripcion = v.string("descripcion", "Desarrollo", max_len=15000, default="") if "descripcion" in data else existente["descripcion"]
    informe_dir = v.string("informeDireccion", "Informe de Dirección", max_len=5000, default="") if "informeDireccion" in data else existente.get("informeDireccion")
    observaciones = v.string("observaciones", "Observaciones", max_len=5000, default="") if "observaciones" in data else existente.get("observaciones")
    fecha_aprob = v.iso_date("fechaAprobacion", "Fecha de aprobación") if "fechaAprobacion" in data else existente.get("fechaAprobacion")
    v.raise_if_errors()

    execute(
        """
        UPDATE acta
        SET numeroActa = %s, descripcion = %s, informeDireccion = %s, observaciones = %s, fechaAprobacion = %s
        WHERE ID_Acta = %s
        """,
        (numero, descripcion, informe_dir, observaciones, fecha_aprob, id),
    )
    registrar_auditoria("ACTUALIZAR_ACTA", "acta", id, "Acta actualizada en borrador")
    return obtener_acta_reunion_por_id(id)


@roles_required("administrador", "director")
def aprobar_acta_reunion(id):
    """RF-AC-04 / CU-13: Aprueba formalmente el acta y la bloquea para futuras ediciones."""
    existente = query("SELECT * FROM acta WHERE ID_Acta = %s", (id,), one=True)
    if not existente:
        return jsonify({"error": "Acta no encontrada"}), 404
    if existente.get("estado") == 1:
        return jsonify({"error": "El acta ya fue aprobada anteriormente."}), 409

    v = FieldValidator(request.get_json(silent=True) or {})
    fecha_aprob = v.iso_date("fechaAprobacion", "Fecha de aprobación", default=date.today().isoformat())
    v.raise_if_errors()

    execute(
        """
        UPDATE acta
        SET estado = 1, estadoTexto = 'Aprobada', fechaAprobacion = %s, aprobadaPor = %s
        WHERE ID_Acta = %s
        """,
        (fecha_aprob, g.current_user["ID_Usuario"], id),
    )
    registrar_auditoria("APROBAR_ACTA", "acta", id, f"Acta N° {existente['numeroActa']} aprobada el {fecha_aprob}")
    return obtener_acta_reunion_por_id(id)


@token_required
def descargar_pdf_acta(id):
    acta_row = query(
        "SELECT a.*, r.fecha AS fecha_reunion FROM acta a LEFT JOIN reunion r ON r.ID_Reunion = a.ID_Reunion WHERE a.ID_Acta = %s",
        (id,),
        one=True,
    )
    if not acta_row:
        return jsonify({"error": "Acta no encontrada"}), 404
    temas, asistencias = _datos_completos_pdf_acta(acta_row)
    pdf_bytes = generar_pdf_acta(acta_row, temas=temas, asistencias=asistencias)
    return Response(
        pdf_bytes,
        mimetype="application/pdf",
        headers={"Content-Disposition": f"attachment; filename=Acta_{acta_row['numeroActa']}.pdf"},
    )


@roles_required("administrador", "director", "secretaria")
def subir_acta_drive(id):
    acta_row = query(
        "SELECT a.*, r.fecha AS fecha_reunion FROM acta a LEFT JOIN reunion r ON r.ID_Reunion = a.ID_Reunion WHERE a.ID_Acta = %s AND COALESCE(a.eliminado, 0) = 0",
        (id,),
        one=True,
    )
    if not acta_row:
        return jsonify({"error": "Acta no encontrada"}), 404
    # RF-AC-06: Solo se pueden subir a Google Drive actas formalmente aprobadas
    if not (acta_row.get("estado") in (1, True) or acta_row.get("estadoTexto") == "Aprobada"):
        return jsonify({
            "error": "Solo se pueden subir a Google Drive actas en estado 'Aprobada' (RF-AC-06). Apruebe el acta primero."
        }), 409
    temas, asistencias = _datos_completos_pdf_acta(acta_row)
    pdf_bytes = generar_pdf_acta(acta_row, temas=temas, asistencias=asistencias)
    fname = f"Acta_{acta_row['numeroActa']}.pdf"
    saved = save_local_file(raw_bytes=pdf_bytes, filename=fname)
    drive_res = upload_to_drive_or_local(saved["rutaLocal"], fname, "application/pdf")
    if drive_res.get("driveFileId"):
        execute("UPDATE acta SET drive_file_id = %s, drive_url = %s WHERE ID_Acta = %s", (drive_res["driveFileId"], drive_res["driveUrl"], id))
    registrar_auditoria("SUBIR_ACTA_DRIVE", "acta", id, drive_res)
    return jsonify({"mensaje": "Acta subida correctamente", **drive_res}), 200


@roles_required("administrador", "director", "secretaria")
def eliminar_acta_drive(id):
    acta_row = query("SELECT * FROM acta WHERE ID_Acta = %s", (id,), one=True)
    if not acta_row:
        return jsonify({"error": "Acta no encontrada"}), 404
    fid = acta_row.get("drive_file_id")
    if fid:
        delete_drive_or_local(fid)
        execute("UPDATE acta SET drive_file_id = NULL, drive_url = NULL WHERE ID_Acta = %s", (id,))
    registrar_auditoria("ELIMINAR_ACTA_DRIVE", "acta", id, fid)
    return jsonify({"mensaje": "Acta desvinculada de Drive"}), 200


@roles_required("administrador", "secretaria")
def eliminar_acta_reunion(id):
    existente = query("SELECT * FROM acta WHERE ID_Acta = %s AND COALESCE(eliminado, 0) = 0", (id,), one=True)
    if not existente:
        return jsonify({"error": "Acta no encontrada"}), 404
    if existente.get("estado") == 1 or existente.get("estadoTexto") == "Aprobada":
        return jsonify({"error": "No se puede eliminar un acta aprobada (RF-AC-03)."}), 409
    # RNF-LEGAL-04: Borrado lógico para garantizar retención histórica mínima de 10 años
    execute(
        "UPDATE acta SET eliminado = 1, fecha_eliminacion = %s, eliminado_por = %s WHERE ID_Acta = %s",
        (datetime.now().strftime("%Y-%m-%d %H:%M:%S"), g.current_user["ID_Usuario"], id),
    )
    registrar_auditoria("ELIMINAR_ACTA_LOGICA", "acta", id, f"Acta N° {existente['numeroActa']} archivada (retención 10 años)")
    return jsonify({"mensaje": "Acta archivada correctamente (retención histórica 10 años - RNF-LEGAL-04).", "borrado_logico": True}), 200
