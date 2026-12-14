from datetime import date, datetime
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
from app.services.notification_service import registrar_y_enviar_notificacion
from app.services.pdf_excel_service import (
    generar_excel_bytes,
    generar_pdf_trazabilidad,
)
from app.services.validation_service import (
    DNI_LEGAJO_RE,
    EXP_NUM_RE,
    FieldValidator,
    ValidationError,
    parse_query_date,
    parse_query_int,
    validar_archivo_subido,
)

CATEGORIAS_EXP = ("docente", "estudiante", "otros")
ESTADOS_EXP = ("Ingresado", "En Comisión", "Con Despacho", "Aprobado", "Rechazado", "Resuelto")
TIPOS_ADJUNTO = ("inicial", "anexo_reingreso", "informe", "dictamen")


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
        v = FieldValidator(data)

        numero_exp = v.string(
            "numeroExpediente",
            "Número de expediente",
            max_len=50,
            pattern=EXP_NUM_RE,
            pattern_msg="El número de expediente solo puede contener letras, números, '/', '-', '_' y puntos (o 'S/N').",
            default="S/N",
        )
        tipo_tramite = v.string("tipoTramite", "Tipo de trámite", max_len=120)
        solicitante = v.string("solicitante", "Solicitante", max_len=150)
        dni_legajo = v.string(
            "dniLegajo",
            "DNI / Legajo",
            max_len=50,
            pattern=DNI_LEGAJO_RE,
            pattern_msg="El DNI / Legajo contiene caracteres no válidos.",
        )
        descripcion = v.string("descripcion", "Descripción del trámite", required=True, min_len=5, max_len=5000)
        categoria = v.enum("categoria", "Categoría", CATEGORIAS_EXP, default="otros", case_insensitive=True)
        id_comision = v.integer("ID_Comision", "Comisión", min_val=1)
        responsable = v.string("responsable", "Responsable de presentación", max_len=150)
        fecha_creacion = v.iso_date("fechaCreacion", "Fecha de creación", default=date.today().isoformat())
        fecha_ingreso = v.iso_date("fechaIngresoConsejo", "Fecha de ingreso al Consejo", default=fecha_creacion)
        fecha_tratamiento = v.iso_date("fechaTratamiento", "Fecha de tratamiento")
        fecha_salida = v.iso_date("fechaSalida", "Fecha de salida")
        destino_salida = v.string("destinoSalida", "Destino de salida", max_len=150)
        despacho = 1 if v.boolean("despacho", "Despacho", default=False) else 0
        estado_inicial = v.enum(
            "estado",
            "Estado inicial",
            ESTADOS_EXP,
            default=("En Comisión" if id_comision else "Ingresado"),
        )
        v.date_order("fechaCreacion", fecha_creacion, "fechaSalida", fecha_salida, "La fecha de salida no puede ser anterior a la creación.")

        # RF-EXP-02: responsable obligatorio (admite fallback a solicitante o usuario actual para compatibilidad API)
        if not responsable:
            responsable = solicitante or f"{g.current_user.get('nombre', '')} {g.current_user.get('apellido', '')}".strip()

        v.raise_if_errors()

        if id_comision:
            com = query("SELECT ID_Comision, nombre FROM comision WHERE ID_Comision = %s", (id_comision,), one=True)
            if not com:
                return jsonify({"error": "La comisión seleccionada no existe."}), 404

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
                numero_exp or "S/N",
                tipo_tramite,
                solicitante,
                dni_legajo,
                descripcion,
                categoria,
                despacho,
                fecha_creacion,
                responsable,
                estado_inicial,
                fecha_ingreso or fecha_creacion,
                fecha_tratamiento,
                fecha_salida,
                destino_salida,
            ),
        )
        registrar_historial_expediente(
            eid,
            None,
            estado_inicial,
            motivo=f"Ingreso de expediente ({numero_exp or 'S/N'})",
            usuario=g.current_user,
        )
        registrar_auditoria("CREAR_EXPEDIENTE", "expediente", eid, {"numero": numero_exp, "estado": estado_inicial})
        row = query(
            "SELECT e.*, c.nombre AS comision_nombre FROM expediente e LEFT JOIN comision c ON c.ID_Comision = e.ID_Comision WHERE e.ID_Expediente = %s",
            (eid,),
            one=True,
        )
        return jsonify({"mensaje": "Expediente creado correctamente", "expediente": _enriquecer_expediente(row)}), 201
    except ValidationError:
        raise
    except Exception as e:
        return jsonify({"error": f"Error al crear expediente: {str(e)}"}), 500


@token_required
def obtener_expedientes():
    try:
        q_txt = (request.args.get("q") or "").strip().lower()[:150]
        estado = (request.args.get("estado") or "").strip()
        categoria = (request.args.get("categoria") or "").strip().lower()
        id_com = parse_query_int(request.args.get("ID_Comision"), "ID_Comision", min_val=1)
        desde = parse_query_date(request.args.get("desde"), "desde")
        hasta = parse_query_date(request.args.get("hasta"), "hasta")
        if desde and hasta and desde > hasta:
            raise ValidationError("La fecha 'desde' no puede ser posterior a la fecha 'hasta'.")

        sql = """
            SELECT e.*, c.nombre AS comision_nombre
            FROM expediente e
            LEFT JOIN comision c ON c.ID_Comision = e.ID_Comision
            WHERE COALESCE(e.eliminado, 0) = 0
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
    except ValidationError:
        raise
    except Exception as e:
        return jsonify({"error": f"Error al obtener expedientes: {str(e)}"}), 500


@token_required
def obtener_expediente_por_id(id):
    try:
        row = query(
            "SELECT e.*, c.nombre AS comision_nombre FROM expediente e LEFT JOIN comision c ON c.ID_Comision = e.ID_Comision WHERE e.ID_Expediente = %s AND COALESCE(e.eliminado, 0) = 0",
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

        # RF-EXP-05: Un expediente Con Despacho / Aprobado / Resuelto es solo lectura para datos de fondo
        if estado_actual in ("Con Despacho", "Aprobado", "Resuelto"):
            campos_bloqueados = {
                "numeroExpediente",
                "descripcion",
                "categoria",
                "tipoTramite",
                "solicitante",
                "dniLegajo",
                "responsable",
                "fechaCreacion",
            }
            modificados = [
                k for k in campos_bloqueados
                if k in data and str(data[k] or "").strip() != str(existente.get(k) or "").strip()
            ]
            if modificados:
                return jsonify({
                    "error": f"El expediente está en estado '{estado_actual}' y es de solo lectura para datos de fondo (RF-EXP-05).",
                    "campos_bloqueados": modificados,
                }), 409

        v = FieldValidator(data)
        numero_exp = (
            v.string("numeroExpediente", "Número de expediente", max_len=50, pattern=EXP_NUM_RE, default=existente.get("numeroExpediente") or "S/N")
            if "numeroExpediente" in data
            else (existente.get("numeroExpediente") or "S/N")
        )
        tipo_tramite = v.string("tipoTramite", "Tipo de trámite", max_len=120) if "tipoTramite" in data else existente.get("tipoTramite")
        solicitante = v.string("solicitante", "Solicitante", max_len=150) if "solicitante" in data else existente.get("solicitante")
        dni_legajo = v.string("dniLegajo", "DNI / Legajo", max_len=50, pattern=DNI_LEGAJO_RE) if "dniLegajo" in data else existente.get("dniLegajo")
        descripcion = (
            v.string("descripcion", "Descripción", required=True, min_len=5, max_len=5000)
            if "descripcion" in data
            else existente.get("descripcion")
        )
        categoria = (
            v.enum("categoria", "Categoría", CATEGORIAS_EXP, required=True, case_insensitive=True)
            if "categoria" in data
            else existente.get("categoria")
        )
        responsable = v.string("responsable", "Responsable", max_len=150) if "responsable" in data else existente.get("responsable")
        nuevo_estado = (
            v.enum("estado", "Estado", ESTADOS_EXP, required=True)
            if "estado" in data
            else existente["estado"]
        )
        nueva_com = v.integer("ID_Comision", "Comisión", min_val=1) if "ID_Comision" in data else existente.get("ID_Comision")
        fecha_creacion = v.iso_date("fechaCreacion", "Fecha de creación") if "fechaCreacion" in data else existente.get("fechaCreacion")
        fecha_ingreso = v.iso_date("fechaIngresoConsejo", "Fecha ingreso Consejo") if "fechaIngresoConsejo" in data else existente.get("fechaIngresoConsejo")
        fecha_tratamiento = v.iso_date("fechaTratamiento", "Fecha tratamiento") if "fechaTratamiento" in data else existente.get("fechaTratamiento")
        fecha_salida = v.iso_date("fechaSalida", "Fecha salida") if "fechaSalida" in data else existente.get("fechaSalida")
        destino_salida = v.string("destinoSalida", "Destino de salida", max_len=150) if "destinoSalida" in data else existente.get("destinoSalida")
        motivo_cambio = v.string("motivoCambio", "Motivo del cambio", max_len=255, default="Actualización de expediente")
        despacho = 1 if v.boolean("despacho", "Despacho", default=bool(existente.get("despacho"))) else 0
        if nuevo_estado == "Con Despacho":
            despacho = 1
        v.raise_if_errors()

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
                numero_exp,
                tipo_tramite,
                solicitante,
                dni_legajo,
                descripcion,
                categoria,
                despacho,
                fecha_creacion,
                responsable,
                nuevo_estado,
                fecha_ingreso,
                fecha_tratamiento,
                fecha_salida,
                destino_salida,
                id,
            ),
        )
        if nuevo_estado != estado_actual:
            registrar_historial_expediente(
                id,
                estado_actual,
                nuevo_estado,
                motivo=motivo_cambio,
                usuario=g.current_user,
            )
        registrar_auditoria("ACTUALIZAR_EXPEDIENTE", "expediente", id, {"estado": nuevo_estado})
        return obtener_expediente_por_id(id)
    except ValidationError:
        raise
    except Exception as e:
        return jsonify({"error": f"Error al actualizar expediente: {str(e)}"}), 500


@roles_required("administrador", "director", "secretaria")
def asignar_comision_expediente(id):
    """RF-EXP-06: Asigna expediente a una comisión, actualiza estado y notifica a los integrantes."""
    try:
        existente = query("SELECT * FROM expediente WHERE ID_Expediente = %s", (id,), one=True)
        if not existente:
            return jsonify({"error": "Expediente no encontrado"}), 404
        v = FieldValidator(request.get_json(silent=True) or {})
        id_com = v.integer("ID_Comision", "Comisión", required=True, min_val=1)
        v.raise_if_errors()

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

        # Notificar a integrantes activos de la comisión asignada (RF-EXP-06)
        integrantes = query(
            """
            SELECT u.*
            FROM comisionconsejero cc
            JOIN consejero c ON c.ID_Consejero = cc.ID_Consejero
            JOIN usuario u ON u.ID_Usuario = c.ID_Usuario
            WHERE cc.ID_Comision = %s AND u.estado = 'Activo'
            """,
            (id_com,),
        )
        num_exp = existente.get("numeroExpediente") or f"#{id}"
        for miembro in integrantes:
            registrar_y_enviar_notificacion(
                miembro,
                f"Nuevo expediente asignado a {com['nombre']} — UTN FRT",
                f"Se derivó el expediente {num_exp} ('{(existente.get('descripcion') or '')[:140]}') a la comisión {com['nombre']} para su análisis y dictamen.",
            )

        registrar_auditoria("ASIGNAR_COMISION", "expediente", id, f"Comisión {com['nombre']} ({len(integrantes)} notificados)")
        return obtener_expediente_por_id(id)
    except ValidationError:
        raise
    except Exception as e:
        return jsonify({"error": f"Error al asignar comisión: {str(e)}"}), 500


@roles_required("administrador", "director", "secretaria")
def reingresar_expediente(id):
    """CU-11 / CU-16 / RF-EXP-04: Reingreso de expediente rechazado con nomenclatura extendida [Num] - Informe N° X."""
    try:
        existente = query("SELECT * FROM expediente WHERE ID_Expediente = %s", (id,), one=True)
        if not existente:
            return jsonify({"error": "Expediente no encontrado"}), 404
        if (existente.get("estado") or "").lower() != "rechazado":
            return jsonify({
                "error": f"El expediente N° {existente.get('numeroExpediente') or id} no cumple la condición de estar Rechazado (estado actual: {existente.get('estado')})."
            }), 409

        data = request.get_json(silent=True) or {}
        norm = dict(data)
        if "motivo" not in norm and "anexoInforme" in norm:
            norm["motivo"] = norm["anexoInforme"]
        v = FieldValidator(norm)
        motivo = v.string("motivo", "Motivo / informe de reingreso", required=True, min_len=5, max_len=1000)
        nueva_com = v.integer("ID_Comision", "Comisión", min_val=1, default=existente.get("ID_Comision"))
        v.raise_if_errors()

        # Contar reingresos previos para nomenclatura extendida [Numero_de_Expediente] - Informe N° X (RF-EXP-04)
        prev = query(
            "SELECT COUNT(*) AS cnt FROM expediente_historial WHERE ID_Expediente = %s AND motivo LIKE 'Reingreso%%'",
            (id,),
            one=True,
        )
        nro_informe = int((prev or {}).get("cnt") or 0) + 1
        num_original = existente.get("numeroExpediente") or f"EXP-{id}"
        nomenclatura_ext = f"{num_original} - Informe N° {nro_informe}"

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
        registrar_historial_expediente(
            id,
            "Rechazado",
            nuevo_estado,
            motivo=f"Reingreso [{nomenclatura_ext}]: {motivo}",
            usuario=g.current_user,
        )
        registrar_auditoria("REINGRESAR_EXPEDIENTE", "expediente", id, {"nomenclatura": nomenclatura_ext, "motivo": motivo})
        resp = query(
            "SELECT e.*, c.nombre AS comision_nombre FROM expediente e LEFT JOIN comision c ON c.ID_Comision = e.ID_Comision WHERE e.ID_Expediente = %s",
            (id,),
            one=True,
        )
        out = _enriquecer_expediente(resp)
        out["nomenclatura_reingreso"] = nomenclatura_ext
        out["historial"] = query("SELECT * FROM expediente_historial WHERE ID_Expediente = %s ORDER BY fecha DESC, ID_Historial DESC", (id,))
        return jsonify(out), 200
    except ValidationError:
        raise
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
        validar_archivo_subido(f)

        tipo_adj = (request.form.get("tipo") or "inicial").strip()
        if tipo_adj not in TIPOS_ADJUNTO:
            return jsonify({"error": f"Tipo de adjunto inválido. Permitidos: {', '.join(TIPOS_ADJUNTO)}."}), 400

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
    except ValidationError:
        raise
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
    if fmt not in ("pdf", "xlsx", "excel"):
        raise ValidationError("Formato inválido. Use 'pdf' o 'xlsx'.")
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
        existente = query("SELECT * FROM expediente WHERE ID_Expediente = %s AND COALESCE(eliminado, 0) = 0", (id,), one=True)
        if not existente:
            return jsonify({"error": "Expediente no encontrado"}), 404
        # RNF-LEGAL-04: Borrado lógico para garantizar retención mínima de 10 años
        execute(
            "UPDATE expediente SET eliminado = 1, fecha_eliminacion = %s, eliminado_por = %s WHERE ID_Expediente = %s",
            (datetime.now().strftime("%Y-%m-%d %H:%M:%S"), g.current_user["ID_Usuario"], id),
        )
        registrar_auditoria("ELIMINAR_EXPEDIENTE_LOGICA", "expediente", id, f"{existente.get('numeroExpediente')} archivado (retención 10 años)")
        return jsonify({"mensaje": "Expediente archivado correctamente (retención histórica 10 años - RNF-LEGAL-04).", "borrado_logico": True}), 200
    except Exception as e:
        return jsonify({"error": f"Error al eliminar expediente: {str(e)}"}), 500
