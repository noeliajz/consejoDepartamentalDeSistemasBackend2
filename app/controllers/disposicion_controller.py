from datetime import date, datetime
from flask import Response, g, jsonify, request
from app.config.db import execute, query
from app.services.audit_service import registrar_auditoria
from app.services.auth_service import roles_required, token_required
from app.services.drive_service import delete_drive_or_local, save_local_file, upload_to_drive_or_local
from app.services.pdf_excel_service import generar_pdf_disposicion
from app.services.validation_service import (
    FieldValidator,
    ValidationError,
    parse_query_date,
    parse_query_int,
)

TIPOS_DISP = ("Consejo", "Direccion")
ESTADOS_DISP = ("Borrador", "Publicada", "Aprobada", "Emitida", "Vigente")


@roles_required("administrador", "director", "secretaria")
def crear_disposicion():
    try:
        data = request.get_json(silent=True) or {}
        norm = dict(data)
        if isinstance(norm.get("tipo"), str) and norm["tipo"].strip().lower().startswith("direc"):
            norm["tipo"] = "Direccion"

        v = FieldValidator(norm)
        descripcion = v.string("descripcion", "Texto dispositivo", required=True, min_len=5, max_len=10000)
        resumen = v.string("resumen", "Resumen", max_len=255)
        tipo = v.enum("tipo", "Tipo de disposición", TIPOS_DISP, default="Consejo", case_insensitive=True)
        anio = v.integer("anio", "Año", min_val=2000, max_val=2100, default=date.today().year)
        numero = v.integer("numero", "Número", min_val=1, max_val=999999)
        estado = v.enum("estado", "Estado", ESTADOS_DISP, default="Borrador")
        fecha = v.iso_date("fecha", "Fecha", default=date.today().isoformat())
        id_acta = v.integer("ID_Acta", "Acta asociada", min_val=1)
        id_tema = v.integer("ID_Tema", "Tema asociado", min_val=1)
        v.raise_if_errors()

        if id_acta and not query("SELECT 1 FROM acta WHERE ID_Acta = %s", (id_acta,), one=True):
            return jsonify({"error": "El acta asociada no existe."}), 404

        # RF-DISP-08 (Art. 38 Reglamento Interno UTN): numeración correlativa independiente por tipo y año
        if not numero:
            mx = query(
                "SELECT COALESCE(MAX(numero), 0) AS mx FROM disposicion WHERE anio = %s AND tipo = %s",
                (anio, tipo),
                one=True,
            )
            numero = int((mx or {}).get("mx") or 0) + 1

        did = execute(
            """
            INSERT INTO disposicion (ID_Acta, ID_Tema, numero, anio, tipo, fecha, resumen, descripcion, estado)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (id_acta, id_tema, numero, anio, tipo, fecha, resumen, descripcion, estado),
        )
        registrar_auditoria("CREAR_DISPOSICION", "disposicion", did, f"Disposición {tipo} {numero}/{anio}")
        return jsonify({"mensaje": "Disposición creada correctamente", "disposicion": query("SELECT * FROM disposicion WHERE ID_Disposicion = %s", (did,), one=True)}), 201
    except ValidationError:
        raise
    except Exception as e:
        return jsonify({"error": f"Error al crear disposición: {str(e)}"}), 500


@token_required
def obtener_disposiciones():
    try:
        numero = parse_query_int(request.args.get("numero"), "numero", min_val=1)
        tipo = (request.args.get("tipo") or "").strip()
        anio = parse_query_int(request.args.get("anio"), "anio", min_val=2000, max_val=2100)
        desde = parse_query_date(request.args.get("desde"), "desde")
        hasta = parse_query_date(request.args.get("hasta"), "hasta")
        if desde and hasta and desde > hasta:
            raise ValidationError("La fecha 'desde' no puede ser posterior a la fecha 'hasta'.")

        sql = """
            SELECT d.*, a.numeroActa
            FROM disposicion d
            LEFT JOIN acta a ON a.ID_Acta = d.ID_Acta
            WHERE COALESCE(d.eliminado, 0) = 0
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
    except ValidationError:
        raise
    except Exception as e:
        return jsonify({"error": f"Error al obtener disposiciones: {str(e)}"}), 500


@token_required
def obtener_disposicion_por_id(id):
    row = query("SELECT d.*, a.numeroActa FROM disposicion d LEFT JOIN acta a ON a.ID_Acta = d.ID_Acta WHERE d.ID_Disposicion = %s AND COALESCE(d.eliminado, 0) = 0", (id,), one=True)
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

    # RF-DISP-03: Solo editable mientras no haya sido publicada ni subida a Google Drive
    estado_actual = (existente.get("estado") or "Borrador").strip()
    if estado_actual.lower() != "borrador" or existente.get("drive_file_id"):
        return jsonify({
            "error": "Esta disposición ya fue publicada o subida a Google Drive y es de solo lectura (RF-DISP-03)."
        }), 409

    data = request.get_json(silent=True) or {}
    norm = dict(data)
    if isinstance(norm.get("tipo"), str) and norm["tipo"].strip().lower().startswith("direc"):
        norm["tipo"] = "Direccion"

    v = FieldValidator(norm)
    id_acta = v.integer("ID_Acta", "Acta", min_val=1) if "ID_Acta" in norm else existente.get("ID_Acta")
    numero = v.integer("numero", "Número", min_val=1, max_val=999999) if "numero" in norm else existente["numero"]
    anio = v.integer("anio", "Año", min_val=2000, max_val=2100) if "anio" in norm else existente["anio"]
    tipo = v.enum("tipo", "Tipo", TIPOS_DISP, required=True, case_insensitive=True) if "tipo" in norm else existente.get("tipo", "Consejo")
    fecha = v.iso_date("fecha", "Fecha") if "fecha" in norm else existente.get("fecha")
    resumen = v.string("resumen", "Resumen", max_len=255) if "resumen" in norm else existente.get("resumen")
    descripcion = v.string("descripcion", "Descripción", required=True, min_len=5, max_len=10000) if "descripcion" in norm else existente.get("descripcion")
    estado = v.enum("estado", "Estado", ESTADOS_DISP, required=True) if "estado" in norm else estado_actual
    v.raise_if_errors()

    execute(
        """
        UPDATE disposicion
        SET ID_Acta = %s, numero = %s, anio = %s, tipo = %s, fecha = %s, resumen = %s, descripcion = %s, estado = %s
        WHERE ID_Disposicion = %s
        """,
        (id_acta, numero, anio, tipo, fecha, resumen, descripcion, estado, id),
    )
    registrar_auditoria("ACTUALIZAR_DISPOSICION", "disposicion", id, {"numero": numero, "anio": anio, "estado": estado})
    return obtener_disposicion_por_id(id)


@roles_required("administrador", "director", "secretaria")
def eliminar_disposicion(id):
    existente = query("SELECT * FROM disposicion WHERE ID_Disposicion = %s AND COALESCE(eliminado, 0) = 0", (id,), one=True)
    if not existente:
        return jsonify({"error": "Disposición no encontrada"}), 404
    # RF-DISP-04: No se podrán eliminar disposiciones ya publicadas o subidas al Google Drive
    if (existente.get("estado") or "").lower() != "borrador" or existente.get("drive_file_id"):
        return jsonify({"error": "Solo se pueden eliminar disposiciones en estado 'Borrador' que no hayan sido subidas a Google Drive (RF-DISP-04)."}), 409
    # RNF-LEGAL-04: Borrado lógico para garantizar retención mínima de 10 años
    execute(
        "UPDATE disposicion SET eliminado = 1, fecha_eliminacion = %s, eliminado_por = %s WHERE ID_Disposicion = %s",
        (datetime.now().strftime("%Y-%m-%d %H:%M:%S"), g.current_user["ID_Usuario"], id),
    )
    registrar_auditoria("ELIMINAR_DISPOSICION_LOGICA", "disposicion", id, f"Disposición {existente['numero']}/{existente['anio']} archivada (retención 10 años)")
    return jsonify({"mensaje": "Disposición archivada correctamente (retención histórica 10 años - RNF-LEGAL-04).", "borrado_logico": True}), 200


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
