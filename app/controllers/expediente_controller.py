from datetime import date
from flask import Response, g, jsonify, request
from app.config.db import execute, query
from app.services.audit_service import registrar_auditoria
from app.services.auth_service import roles_required, token_required
from app.services.consejo_rules_service import registrar_historial_expediente
from app.services.drive_service import (
    delete_drive_or_local,
    save_local_file,
    upload_to_drive_or_local,
)
from app.services.pdf_excel_service import (
    generar_excel_bytes,
    generar_pdf_trazabilidad,
)


def _enriquecer_expediente(row: dict) -> dict:
    if not row:
        return {}
    item = dict(row)
    item["despacho"] = bool(item.get("despacho"))
    item["esReingreso"] = bool(item.get("esReingreso"))
    for df in ("fechaCreacion", "fechaIngresoConsejo", "fechaTratamiento", "fechaSalida"):
        if item.get(df) is not None:
            item[df] = str(item[df])
    return item


@roles_required("administrador", "director", "secretaria")
def crear_expediente():
    try:
        data = request.get_json(silent=True) or {}
        descripcion = (data.get("descripcion") or "").strip()
        categoria = (data.get("categoria") or "otros").strip().lower()
        if categoria not in ("docente", "estudiante", "otros"):
            categoria = "otros"
        if not descripcion:
            return jsonify({"error": "La descripción del expediente es obligatoria."}), 400

        id_comision = data.get("ID_Comision") or None
        estado_inicial = (data.get("estado") or ("En Comisión" if id_comision else "Ingresado")).strip()
        fecha_creacion = data.get("fechaCreacion") or date.today().isoformat()

        eid = execute(
            """
            INSERT INTO expediente
              (ID_Comision, numeroExpediente, tipoTramite, solicitante, dniLegajo,
               descripcion, categoria, despacho, fechaCreacion, responsable, estado,
               fechaIngresoConsejo, fechaTratamiento, fechaSalida, destinoSalida)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                id_comision,
                (data.get("numeroExpediente") or "S/N").strip(),
                data.get("tipoTramite"),
                data.get("solicitante"),
                data.get("dniLegajo"),
                descripcion,
                categoria,
                1 if data.get("despacho") else 0,
                fecha_creacion,
                data.get("responsable"),
                estado_inicial,
                data.get("fechaIngresoConsejo") or fecha_creacion,
                data.get("fechaTratamiento"),
                data.get("fechaSalida"),
                data.get("destinoSalida"),
            ),
        )
        registrar_historial_expediente(
            eid,
            None,
            estado_inicial,
            motivo=f"Ingreso de expediente ({data.get('numeroExpediente') or 'S/N'})",
            usuario=g.current_user,
        )
        registrar_auditoria("CREAR_EXPEDIENTE", "expediente", eid, {"numero": data.get("numeroExpediente"), "estado": estado_inicial})
        row = query(
            "SELECT e.*, c.nombre AS comision_nombre FROM expediente e LEFT JOIN comision c ON c.ID_Comision = e.ID_Comision WHERE e.ID_Expediente = %s",
            (eid,),
            one=True,
        )
        return jsonify({"mensaje": "Expediente creado correctamente", "expediente": _enriquecer_expediente(row)}), 201
    except Exception as e:
        return jsonify({"error": f"Error al crear expediente: {str(e)}"}), 500


@token_required
def obtener_expedientes():
    try:
        q_txt = (request.args.get("q") or "").strip().lower()
        estado = (request.args.get("estado") or "").strip()
        categoria = (request.args.get("categoria") or "").strip().lower()
        id_com = request.args.get("ID_Comision")
        desde = request.args.get("desde")
        hasta = request.args.get("hasta")

        sql = """
            SELECT e.*, c.nombre AS comision_nombre
            FROM expediente e
            LEFT JOIN comision c ON c.ID_Comision = e.ID_Comision
            WHERE 1=1
        """
        params = []
        if estado:
            sql += " AND LOWER(e.estado) = LOWER(%s)"
            params.append(estado)
        if categoria:
            sql += " AND LOWER(e.categoria) = %s"
            params.append(categoria)
        if id_com:
            sql += " AND e.ID_Comision = %s"
            params.append(id_com)
        if desde:
            sql += " AND e.fechaCreacion >= %s"
            params.append(desde)
        if hasta:
            sql += " AND e.fechaCreacion <= %s"
            params.append(hasta)
        if q_txt:
            sql += " AND (LOWER(e.descripcion) LIKE %s OR LOWER(COALESCE(e.numeroExpediente,'')) LIKE %s OR LOWER(COALESCE(e.solicitante,'')) LIKE %s OR LOWER(COALESCE(e.dniLegajo,'')) LIKE %s OR LOWER(COALESCE(e.responsable,'')) LIKE %s)"
            like = f"%{q_txt}%"
            params.extend([like, like, like, like, like])
        sql += " ORDER BY e.ID_Expediente DESC"

        rows = [_enriquecer_expediente(r) for r in query(sql, tuple(params))]
        return jsonify(rows), 200
    except Exception as e:
        return jsonify({"error": f"Error al obtener expedientes: {str(e)}"}), 500


@token_required
def obtener_expediente_por_id(id):
    try:
        row = query(
            "SELECT e.*, c.nombre AS comision_nombre FROM expediente e LEFT JOIN comision c ON c.ID_Comision = e.ID_Comision WHERE e.ID_Expediente = %s",
            (id,),
            one=True,
        )
        if not row:
            return jsonify({"error": "Expediente no encontrado"}), 404
        res = _enriquecer_expediente(row)
        res["adjuntos"] = query("SELECT * FROM expediente_adjunto WHERE ID_Expediente = %s ORDER BY ID_Adjunto DESC", (id,))
        res["dictamenes"] = query("SELECT * FROM dictamen WHERE ID_Expediente = %s ORDER BY fecha DESC", (id,))
        res["historial"] = query("SELECT * FROM expediente_historial WHERE ID_Expediente = %s ORDER BY fecha DESC, ID_Historial DESC", (id,))
        return jsonify(res), 200
    except Exception as e:
        return jsonify({"error": f"Error al obtener expediente: {str(e)}"}), 500


@roles_required("administrador", "director", "secretaria")
def actualizar_expediente(id):
    try:
        existente = query("SELECT * FROM expediente WHERE ID_Expediente = %s", (id,), one=True)
        if not existente:
            return jsonify({"error": "Expediente no encontrado"}), 404

        data = request.get_json(silent=True) or {}
        estado_actual = (existente.get("estado") or "").strip()

        # RF-EXP-05: Un expediente Con Despacho / Aprobado / Resuelto no puede editarse libremente salvo cambio administrativo de salida/resolucion
        if estado_actual in ("Con Despacho", "Aprobado", "Resuelto"):
            campos_bloqueados = {"descripcion", "categoria", "tipoTramite", "solicitante", "dniLegajo"}
            modificados = [k for k in campos_bloqueados if k in data and data[k] != existente.get(k)]
            if modificados:
                return jsonify({
                    "error": f"El expediente está en estado '{estado_actual}' y es de solo lectura para datos de fondo.",
                    "campos_bloqueados": modificados,
                }), 409

        nuevo_estado = (data.get("estado") or existente["estado"]).strip()
        nueva_com = data.get("ID_Comision", existente.get("ID_Comision"))
        despacho = 1 if data.get("despacho", existente.get("despacho")) else 0
        if nuevo_estado == "Con Despacho":
            despacho = 1

        execute(
            """
            UPDATE expediente
            SET ID_Comision = %s, numeroExpediente = %s, tipoTramite = %s, solicitante = %s, dniLegajo = %s,
                descripcion = %s, categoria = %s, despacho = %s, fechaCreacion = %s, responsable = %s,
                estado = %s, fechaIngresoConsejo = %s, fechaTratamiento = %s, fechaSalida = %s, destinoSalida = %s
            WHERE ID_Expediente = %s
            """,
            (
                nueva_com,
                data.get("numeroExpediente", existente.get("numeroExpediente") or "S/N"),
                data.get("tipoTramite", existente.get("tipoTramite")),
                data.get("solicitante", existente.get("solicitante")),
                data.get("dniLegajo", existente.get("dniLegajo")),
                data.get("descripcion", existente.get("descripcion")),
                data.get("categoria", existente.get("categoria")),
                despacho,
                data.get("fechaCreacion", existente.get("fechaCreacion")),
                data.get("responsable", existente.get("responsable")),
                nuevo_estado,
                data.get("fechaIngresoConsejo", existente.get("fechaIngresoConsejo")),
                data.get("fechaTratamiento", existente.get("fechaTratamiento")),
                data.get("fechaSalida", existente.get("fechaSalida")),
                data.get("destinoSalida", existente.get("destinoSalida")),
                id,
            ),
        )
        if nuevo_estado != estado_actual:
            registrar_historial_expediente(
                id,
                estado_actual,
                nuevo_estado,
                motivo=data.get("motivoCambio") or "Actualización de expediente",
                usuario=g.current_user,
            )
        registrar_auditoria("ACTUALIZAR_EXPEDIENTE", "expediente", id, {"estado": nuevo_estado})
        return obtener_expediente_por_id(id)
    except Exception as e:
        return jsonify({"error": f"Error al actualizar expediente: {str(e)}"}), 500


@roles_required("administrador", "director", "secretaria")
def asignar_comision_expediente(id):
    try:
        existente = query("SELECT * FROM expediente WHERE ID_Expediente = %s", (id,), one=True)
        if not existente:
            return jsonify({"error": "Expediente no encontrado"}), 404
        data = request.get_json(silent=True) or {}
        id_com = data.get("ID_Comision")
        if not id_com:
            return jsonify({"error": "ID_Comision es obligatorio"}), 400
        com = query("SELECT * FROM comision WHERE ID_Comision = %s", (id_com,), one=True)
        if not com:
            return jsonify({"error": "Comisión no encontrada"}), 404

        estado_ant = existente.get("estado")
        execute("UPDATE expediente SET ID_Comision = %s, estado = 'En Comisión' WHERE ID_Expediente = %s", (id_com, id))
        registrar_historial_expediente(
            id,
            estado_ant,
            "En Comisión",
            motivo=f"Derivado a comisión: {com['nombre']}",
            usuario=g.current_user,
        )
        registrar_auditoria("ASIGNAR_COMISION", "expediente", id, f"Comisión {com['nombre']}")
        return obtener_expediente_por_id(id)
    except Exception as e:
        return jsonify({"error": f"Error al asignar comisión: {str(e)}"}), 500


@roles_required("administrador", "director", "secretaria")
def reingresar_expediente(id):
    """CU-11 / CU-16 / RF-EXP-04: Reingreso de expediente rechazado con nuevo informe/anexos."""
    try:
        existente = query("SELECT * FROM expediente WHERE ID_Expediente = %s", (id,), one=True)
        if not existente:
            return jsonify({"error": "Expediente no encontrado"}), 404
        if (existente.get("estado") or "").lower() != "rechazado":
            return jsonify({"error": "Solo pueden reingresarse expedientes en estado 'Rechazado'."}), 409

        data = request.get_json(silent=True) or {}
        motivo = (data.get("motivo") or data.get("anexoInforme") or "Reingreso con nueva documentación").strip()
        nueva_com = data.get("ID_Comision", existente.get("ID_Comision"))
        nuevo_estado = "En Comisión" if nueva_com else "Ingresado"

        execute(
            """
            UPDATE expediente
            SET estado = %s, ID_Comision = %s, despacho = 0, esReingreso = 1,
                fechaIngresoConsejo = %s, fechaTratamiento = NULL
            WHERE ID_Expediente = %s
            """,
            (nuevo_estado, nueva_com, date.today().isoformat(), id),
        )
        registrar_historial_expediente(id, "Rechazado", nuevo_estado, motivo=f"Reingreso: {motivo}", usuario=g.current_user)
        registrar_auditoria("REINGRESAR_EXPEDIENTE", "expediente", id, motivo)
        return obtener_expediente_por_id(id)
    except Exception as e:
        return jsonify({"error": f"Error al reingresar expediente: {str(e)}"}), 500


@roles_required("administrador", "director", "secretaria")
def subir_adjunto_expediente(id):
    try:
        exp = query("SELECT * FROM expediente WHERE ID_Expediente = %s", (id,), one=True)
        if not exp:
            return jsonify({"error": "Expediente no encontrado"}), 404
        if "file" not in request.files:
            return jsonify({"error": "Debe adjuntar un archivo en el campo 'file'."}), 400
        f = request.files["file"]
        if not f or not f.filename:
            return jsonify({"error": "Archivo inválido."}), 400

        tipo_adj = (request.form.get("tipo") or "inicial").strip()
        if tipo_adj not in ("inicial", "anexo_reingreso", "informe", "dictamen"):
            tipo_adj = "inicial"

        saved = save_local_file(file_storage=f, filename=f.filename)
        drive_res = upload_to_drive_or_local(saved["rutaLocal"], f"EXP-{id}_{f.filename}", f.mimetype or "application/octet-stream")

        adj_id = execute(
            """
            INSERT INTO expediente_adjunto
              (ID_Expediente, nombreOriginal, nombreArchivo, mimeType, tamanoBytes, rutaLocal, driveFileId, driveUrl, tipo, subidoPor)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                id,
                saved["nombreOriginal"],
                saved["nombreArchivo"],
                f.mimetype,
                saved["tamanoBytes"],
                saved["rutaLocal"],
                drive_res.get("driveFileId"),
                drive_res.get("driveUrl"),
                tipo_adj,
                g.current_user["ID_Usuario"],
            ),
        )
        if drive_res.get("driveFileId"):
            execute(
                "UPDATE expediente SET drive_file_id = COALESCE(drive_file_id, %s), drive_url = COALESCE(drive_url, %s) WHERE ID_Expediente = %s",
                (drive_res["driveFileId"], drive_res["driveUrl"], id),
            )
        registrar_historial_expediente(
            id,
            exp.get("estado"),
            exp.get("estado"),
            motivo=f"Adjunto cargado ({tipo_adj}): {f.filename}",
            usuario=g.current_user,
        )
        registrar_auditoria("SUBIR_ADJUNTO_EXPEDIENTE", "expediente_adjunto", adj_id, f.filename)
        return jsonify({"mensaje": "Archivo adjuntado correctamente", "adjunto": query("SELECT * FROM expediente_adjunto WHERE ID_Adjunto = %s", (adj_id,), one=True), "storage": drive_res["storage"]}), 201
    except Exception as e:
        return jsonify({"error": f"Error al adjuntar archivo: {str(e)}"}), 500


@roles_required("administrador", "director", "secretaria")
def subir_expediente_drive(id):
    """RF-EXP-08: Genera ficha PDF de trazabilidad del expediente y la sube a Drive (o respaldo local)."""
    try:
        exp = query("SELECT * FROM expediente WHERE ID_Expediente = %s", (id,), one=True)
        if not exp:
            return jsonify({"error": "Expediente no encontrado"}), 404
        hist = query("SELECT * FROM expediente_historial WHERE ID_Expediente = %s ORDER BY fecha ASC", (id,))
        dicts = query("SELECT * FROM dictamen WHERE ID_Expediente = %s ORDER BY fecha ASC", (id,))
        adjs = query("SELECT * FROM expediente_adjunto WHERE ID_Expediente = %s", (id,))
        pdf_bytes = generar_pdf_trazabilidad(exp, hist, dicts, adjs)
        fname = f"Expediente_{exp.get('numeroExpediente') or id}.pdf"
        saved = save_local_file(raw_bytes=pdf_bytes, filename=fname)
        drive_res = upload_to_drive_or_local(saved["rutaLocal"], fname, "application/pdf")
        if drive_res.get("driveFileId"):
            execute(
                "UPDATE expediente SET drive_file_id = %s, drive_url = %s WHERE ID_Expediente = %s",
                (drive_res["driveFileId"], drive_res["driveUrl"], id),
            )
        registrar_auditoria("SUBIR_EXPEDIENTE_DRIVE", "expediente", id, drive_res)
        return jsonify({"mensaje": "Expediente exportado a almacenamiento", **drive_res}), 200
    except Exception as e:
        return jsonify({"error": f"Error al subir expediente a Drive: {str(e)}"}), 500


@roles_required("administrador", "director", "secretaria")
def eliminar_expediente_drive(id):
    try:
        exp = query("SELECT * FROM expediente WHERE ID_Expediente = %s", (id,), one=True)
        if not exp:
            return jsonify({"error": "Expediente no encontrado"}), 404
        fid = exp.get("drive_file_id")
        if fid:
            delete_drive_or_local(fid)
            execute("UPDATE expediente SET drive_file_id = NULL, drive_url = NULL WHERE ID_Expediente = %s", (id,))
        registrar_auditoria("ELIMINAR_EXPEDIENTE_DRIVE", "expediente", id, f"File ID {fid}")
        return jsonify({"mensaje": "Archivo desvinculado de Google Drive"}), 200
    except Exception as e:
        return jsonify({"error": f"Error al eliminar de Drive: {str(e)}"}), 500


@token_required
def obtener_trazabilidad_expediente(id):
    try:
        exp = query(
            "SELECT e.*, c.nombre AS comision_nombre FROM expediente e LEFT JOIN comision c ON c.ID_Comision = e.ID_Comision WHERE e.ID_Expediente = %s",
            (id,),
            one=True,
        )
        if not exp:
            return jsonify({"error": "Expediente no encontrado"}), 404
        hist = query("SELECT * FROM expediente_historial WHERE ID_Expediente = %s ORDER BY fecha ASC, ID_Historial ASC", (id,))
        dicts = query("SELECT * FROM dictamen WHERE ID_Expediente = %s ORDER BY fecha ASC", (id,))
        adjs = query("SELECT * FROM expediente_adjunto WHERE ID_Expediente = %s ORDER BY fechaSubida ASC", (id,))
        temas = query(
            """
            SELECT t.*, tp.ID_Reunion, r.fecha AS fecha_reunion, a.ID_Acta, a.numeroActa, d.ID_Disposicion, d.numero AS disposicion_numero, d.anio AS disposicion_anio
            FROM tema t
            LEFT JOIN temarioprovisorio tp ON tp.ID_TemarioProvisorio = t.ID_TemarioProvisorio
            LEFT JOIN reunion r ON r.ID_Reunion = tp.ID_Reunion
            LEFT JOIN acta a ON a.ID_Reunion = r.ID_Reunion
            LEFT JOIN disposicion d ON d.ID_Tema = t.ID_Tema
            WHERE t.ID_Expediente = %s
            """,
            (id,),
        )
        return jsonify({
            "expediente": _enriquecer_expediente(exp),
            "historial": hist,
            "dictamenes": dicts,
            "adjuntos": adjs,
            "temas_y_resoluciones": temas,
        }), 200
    except Exception as e:
        return jsonify({"error": f"Error al consultar trazabilidad: {str(e)}"}), 500


@token_required
def exportar_trazabilidad_expediente(id):
    fmt = (request.args.get("formato") or "pdf").lower()
    exp = query(
        "SELECT e.*, c.nombre AS comision_nombre FROM expediente e LEFT JOIN comision c ON c.ID_Comision = e.ID_Comision WHERE e.ID_Expediente = %s",
        (id,),
        one=True,
    )
    if not exp:
        return jsonify({"error": "Expediente no encontrado"}), 404
    hist = query("SELECT * FROM expediente_historial WHERE ID_Expediente = %s ORDER BY fecha ASC", (id,))
    dicts = query("SELECT * FROM dictamen WHERE ID_Expediente = %s ORDER BY fecha ASC", (id,))
    adjs = query("SELECT * FROM expediente_adjunto WHERE ID_Expediente = %s", (id,))

    if fmt in ("xlsx", "excel"):
        xlsx_bytes = generar_excel_bytes(
            f"Trazabilidad Expediente #{id}",
            {
                "Historial": (["fecha", "estadoAnterior", "estadoNuevo", "usuarioNombre", "motivo"], hist),
                "Dictamenes": (["fecha", "resultado", "descripcion"], dicts),
            },
        )
        return Response(
            xlsx_bytes,
            mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": f"attachment; filename=trazabilidad_exp_{id}.xlsx"},
        )

    pdf_bytes = generar_pdf_trazabilidad(exp, hist, dicts, adjs)
    return Response(
        pdf_bytes,
        mimetype="application/pdf",
        headers={"Content-Disposition": f"attachment; filename=trazabilidad_exp_{id}.pdf"},
    )


@roles_required("administrador", "secretaria")
def eliminar_expediente(id):
    try:
        existente = query("SELECT * FROM expediente WHERE ID_Expediente = %s", (id,), one=True)
        if not existente:
            return jsonify({"error": "Expediente no encontrado"}), 404
        execute("DELETE FROM expediente WHERE ID_Expediente = %s", (id,))
        registrar_auditoria("ELIMINAR_EXPEDIENTE", "expediente", id, existente.get("numeroExpediente"))
        return jsonify({"mensaje": "Expediente eliminado correctamente"}), 200
    except Exception as e:
        return jsonify({"error": f"Error al eliminar expediente: {str(e)}"}), 500
