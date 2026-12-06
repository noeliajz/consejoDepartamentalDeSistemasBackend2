from datetime import date
from flask import Response, jsonify, request
from app.config.db import execute, query
from app.services.audit_service import registrar_auditoria
from app.services.auth_service import roles_required, token_required
from app.services.drive_service import delete_drive_or_local, save_local_file, upload_to_drive_or_local
from app.services.pdf_excel_service import generar_pdf_disposicion


@roles_required("administrador", "director", "secretaria")
def crear_disposicion():
    try:
        data = request.get_json(silent=True) or {}
        descripcion = (data.get("descripcion") or "").strip()
        if not descripcion:
            return jsonify({"error": "La descripción de la disposición es obligatoria."}), 400

        tipo = (data.get("tipo") or "Consejo").strip()
        if tipo not in ("Consejo", "Direccion"):
            tipo = "Direccion" if "dir" in tipo.lower() else "Consejo"

        anio = int(data.get("anio") or date.today().year)
        numero = data.get("numero")
        if not numero:
            mx = query("SELECT COALESCE(MAX(numero), 0) AS mx FROM disposicion WHERE anio = %s", (anio,), one=True)
            numero = int((mx or {}).get("mx") or 0) + 1

        estado = (data.get("estado") or "Borrador").strip()
        fecha = data.get("fecha") or date.today().isoformat()
        id_acta = data.get("ID_Acta") or None

        did = execute(
            """
            INSERT INTO disposicion (ID_Acta, ID_Tema, numero, anio, tipo, fecha, resumen, descripcion, estado)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                id_acta,
                data.get("ID_Tema") or None,
                int(numero),
                anio,
                tipo,
                fecha,
                data.get("resumen"),
                descripcion,
                estado,
            ),
        )
        registrar_auditoria("CREAR_DISPOSICION", "disposicion", did, f"Disposición {tipo} {numero}/{anio}")
        return jsonify({"mensaje": "Disposición creada correctamente", "disposicion": query("SELECT * FROM disposicion WHERE ID_Disposicion = %s", (did,), one=True)}), 201
    except Exception as e:
        return jsonify({"error": f"Error al crear disposición: {str(e)}"}), 500


@token_required
def obtener_disposiciones():
    try:
        numero = request.args.get("numero")
        tipo = (request.args.get("tipo") or "").strip()
        anio = request.args.get("anio")
        desde = request.args.get("desde")
        hasta = request.args.get("hasta")

        sql = """
            SELECT d.*, a.numeroActa
            FROM disposicion d
            LEFT JOIN acta a ON a.ID_Acta = d.ID_Acta
            WHERE 1=1
        """
        params = []
        if numero:
            sql += " AND d.numero = %s"
            params.append(numero)
        if tipo:
            sql += " AND LOWER(d.tipo) = LOWER(%s)"
            params.append(tipo)
        if anio:
            sql += " AND d.anio = %s"
            params.append(anio)
        if desde:
            sql += " AND d.fecha >= %s"
            params.append(desde)
        if hasta:
            sql += " AND d.fecha <= %s"
            params.append(hasta)
        sql += " ORDER BY d.anio DESC, d.numero DESC, d.ID_Disposicion DESC"
        rows = query(sql, tuple(params))
        for r in rows:
            if r.get("fecha"):
                r["fecha"] = str(r["fecha"])
        return jsonify(rows), 200
    except Exception as e:
        return jsonify({"error": f"Error al obtener disposiciones: {str(e)}"}), 500


@token_required
def obtener_disposicion_por_id(id):
    row = query("SELECT d.*, a.numeroActa FROM disposicion d LEFT JOIN acta a ON a.ID_Acta = d.ID_Acta WHERE d.ID_Disposicion = %s", (id,), one=True)
    if not row:
        return jsonify({"error": "Disposición no encontrada"}), 404
    if row.get("fecha"):
        row["fecha"] = str(row["fecha"])
    return jsonify(row), 200


@roles_required("administrador", "director", "secretaria")
def actualizar_disposicion(id):
    existente = query("SELECT * FROM disposicion WHERE ID_Disposicion = %s", (id,), one=True)
    if not existente:
        return jsonify({"error": "Disposición no encontrada"}), 404
    data = request.get_json(silent=True) or {}
    execute(
        """
        UPDATE disposicion
        SET ID_Acta = %s, numero = %s, anio = %s, tipo = %s, fecha = %s, resumen = %s, descripcion = %s, estado = %s
        WHERE ID_Disposicion = %s
        """,
        (
            data.get("ID_Acta", existente.get("ID_Acta")),
            data.get("numero", existente["numero"]),
            data.get("anio", existente["anio"]),
            data.get("tipo", existente.get("tipo", "Consejo")),
            data.get("fecha", existente.get("fecha")),
            data.get("resumen", existente.get("resumen")),
            data.get("descripcion", existente.get("descripcion")),
            data.get("estado", existente.get("estado", "Borrador")),
            id,
        ),
    )
    registrar_auditoria("ACTUALIZAR_DISPOSICION", "disposicion", id, data)
    return obtener_disposicion_por_id(id)


@roles_required("administrador", "director", "secretaria")
def eliminar_disposicion(id):
    existente = query("SELECT * FROM disposicion WHERE ID_Disposicion = %s", (id,), one=True)
    if not existente:
        return jsonify({"error": "Disposición no encontrada"}), 404
    if (existente.get("estado") or "").lower() != "borrador":
        return jsonify({"error": "Solo se pueden eliminar disposiciones en estado 'Borrador' (RF-DISP-04)."}), 409
    execute("DELETE FROM disposicion WHERE ID_Disposicion = %s", (id,))
    registrar_auditoria("ELIMINAR_DISPOSICION", "disposicion", id, f"Disposición {existente['numero']}/{existente['anio']}")
    return jsonify({"mensaje": "Disposición eliminada correctamente"}), 200


@token_required
def descargar_pdf_disposicion(id):
    row = query("SELECT d.*, a.numeroActa FROM disposicion d LEFT JOIN acta a ON a.ID_Acta = d.ID_Acta WHERE d.ID_Disposicion = %s", (id,), one=True)
    if not row:
        return jsonify({"error": "Disposición no encontrada"}), 404
    pdf_bytes = generar_pdf_disposicion(row)
    return Response(
        pdf_bytes,
        mimetype="application/pdf",
        headers={"Content-Disposition": f"attachment; filename=Disposicion_{row['numero']}_{row['anio']}.pdf"},
    )


@roles_required("administrador", "director", "secretaria")
def subir_disposicion_drive(id):
    row = query("SELECT d.*, a.numeroActa FROM disposicion d LEFT JOIN acta a ON a.ID_Acta = d.ID_Acta WHERE d.ID_Disposicion = %s", (id,), one=True)
    if not row:
        return jsonify({"error": "Disposición no encontrada"}), 404
    pdf_bytes = generar_pdf_disposicion(row)
    fname = f"Disposicion_{row['tipo']}_{row['numero']}_{row['anio']}.pdf"
    saved = save_local_file(raw_bytes=pdf_bytes, filename=fname)
    drive_res = upload_to_drive_or_local(saved["rutaLocal"], fname, "application/pdf")
    if drive_res.get("driveFileId"):
        execute("UPDATE disposicion SET drive_file_id = %s, drive_url = %s WHERE ID_Disposicion = %s", (drive_res["driveFileId"], drive_res["driveUrl"], id))
    registrar_auditoria("SUBIR_DISPOSICION_DRIVE", "disposicion", id, drive_res)
    return jsonify({"mensaje": "Disposición exportada a almacenamiento", **drive_res}), 200


@roles_required("administrador", "director", "secretaria")
def eliminar_disposicion_drive(id):
    row = query("SELECT * FROM disposicion WHERE ID_Disposicion = %s", (id,), one=True)
    if not row:
        return jsonify({"error": "Disposición no encontrada"}), 404
    fid = row.get("drive_file_id")
    if fid:
        delete_drive_or_local(fid)
        execute("UPDATE disposicion SET drive_file_id = NULL, drive_url = NULL WHERE ID_Disposicion = %s", (id,))
    registrar_auditoria("ELIMINAR_DISPOSICION_DRIVE", "disposicion", id, fid)
    return jsonify({"mensaje": "Disposición desvinculada de Drive"}), 200
