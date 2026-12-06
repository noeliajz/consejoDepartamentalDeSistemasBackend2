from flask import Blueprint, Response, jsonify, request
from app.config.db import execute, query
from app.services.audit_service import registrar_auditoria
from app.services.auth_service import roles_required, token_required
from app.services.pdf_excel_service import UTNPDF, _safe_text


@roles_required("administrador", "director", "secretaria")
def crear_acta_proclamacion():
    try:
        data = request.get_json(silent=True) or {}
        id_const = data.get("ID_Constitucion")
        numero_acta = data.get("numeroActa")
        fecha = data.get("fecha")
        informe = data.get("informe") or ""
        aprobado = 1 if data.get("aprobado") else 0

        if not id_const or not numero_acta or not fecha:
            return jsonify({"error": "ID_Constitucion, numeroActa y fecha son obligatorios."}), 400
        if not query("SELECT ID_Constitucion FROM constitucion WHERE ID_Constitucion = %s", (id_const,), one=True):
            return jsonify({"error": "La constitución indicada no existe."}), 404

        aid = execute(
            """
            INSERT INTO actadeproclamacion (ID_Constitucion, numeroActa, fecha, informe, aprobado)
            VALUES (%s, %s, %s, %s, %s)
            """,
            (id_const, numero_acta, fecha, informe, aprobado),
        )
        registrar_auditoria("CREAR_ACTA_PROCLAMACION", "actadeproclamacion", aid, f"Acta Proclamación {numero_acta}")
        return jsonify({"mensaje": "Acta de proclamación creada correctamente", "ID_ActaProclamacion": aid}), 201
    except Exception as e:
        return jsonify({"error": f"Error al crear acta de proclamación: {str(e)}"}), 500


@token_required
def obtener_actas_proclamacion():
    try:
        rows = query(
            """
            SELECT ap.*, c.descripcion AS constitucion_descripcion
            FROM actadeproclamacion ap
            LEFT JOIN constitucion c ON c.ID_Constitucion = ap.ID_Constitucion
            ORDER BY ap.fecha DESC, ap.ID_ActaProclamacion DESC
            """
        )
        return jsonify(rows), 200
    except Exception as e:
        return jsonify({"error": f"Error al obtener actas de proclamación: {str(e)}"}), 500


@token_required
def obtener_acta_proclamacion_por_id(id):
    try:
        row = query("SELECT * FROM actadeproclamacion WHERE ID_ActaProclamacion = %s", (id,), one=True)
        if not row:
            return jsonify({"error": "Acta de proclamación no encontrada"}), 404
        return jsonify(row), 200
    except Exception as e:
        return jsonify({"error": f"Error al obtener acta de proclamación: {str(e)}"}), 500


@roles_required("administrador", "director", "secretaria")
def actualizar_acta_proclamacion(id):
    try:
        existente = query("SELECT * FROM actadeproclamacion WHERE ID_ActaProclamacion = %s", (id,), one=True)
        if not existente:
            return jsonify({"error": "Acta de proclamación no encontrada"}), 404
        data = request.get_json(silent=True) or {}
        execute(
            """
            UPDATE actadeproclamacion
            SET ID_Constitucion = %s, numeroActa = %s, fecha = %s, informe = %s, aprobado = %s
            WHERE ID_ActaProclamacion = %s
            """,
            (
                data.get("ID_Constitucion", existente["ID_Constitucion"]),
                data.get("numeroActa", existente["numeroActa"]),
                data.get("fecha", existente["fecha"]),
                data.get("informe", existente["informe"]),
                1 if data.get("aprobado", existente["aprobado"]) else 0,
                id,
            ),
        )
        registrar_auditoria("ACTUALIZAR_ACTA_PROCLAMACION", "actadeproclamacion", id, data)
        return obtener_acta_proclamacion_por_id(id)
    except Exception as e:
        return jsonify({"error": f"Error al actualizar acta de proclamación: {str(e)}"}), 500


@roles_required("administrador", "secretaria")
def eliminar_acta_proclamacion(id):
    try:
        existente = query("SELECT * FROM actadeproclamacion WHERE ID_ActaProclamacion = %s", (id,), one=True)
        if not existente:
            return jsonify({"error": "Acta de proclamación no encontrada"}), 404
        execute("DELETE FROM actadeproclamacion WHERE ID_ActaProclamacion = %s", (id,))
        registrar_auditoria("ELIMINAR_ACTA_PROCLAMACION", "actadeproclamacion", id, "Eliminada")
        return jsonify({"mensaje": "Acta de proclamación eliminada"}), 200
    except Exception as e:
        return jsonify({"error": f"Error al eliminar acta de proclamación: {str(e)}"}), 500


@token_required
def descargar_pdf_proclamacion(id):
    row = query(
        """
        SELECT ap.*, c.descripcion AS constitucion_descripcion
        FROM actadeproclamacion ap
        LEFT JOIN constitucion c ON c.ID_Constitucion = ap.ID_Constitucion
        WHERE ap.ID_ActaProclamacion = %s
        """,
        (id,),
        one=True,
    )
    if not row:
        return jsonify({"error": "Acta de proclamación no encontrada"}), 404
    pdf = UTNPDF(f"Acta de Proclamación N° {row['numeroActa']}")
    pdf.add_page()
    pdf.set_font("Helvetica", "B", 13)
    pdf.cell(0, 8, _safe_text(f"ACTA DE PROCLAMACIÓN N° {row['numeroActa']}"), ln=True)
    pdf.set_font("Helvetica", "", 10)
    pdf.cell(0, 6, _safe_text(f"Fecha: {row['fecha']} | Aprobada: {'Sí' if row['aprobado'] else 'No'}"), ln=True)
    pdf.cell(0, 6, _safe_text(f"Constitución: {row.get('constitucion_descripcion') or row['ID_Constitucion']}"), ln=True)
    pdf.ln(4)
    pdf.multi_cell(0, 6, _safe_text(row.get("informe") or "Sin informe."))
    pdf_bytes = bytes(pdf.output())
    return Response(
        pdf_bytes,
        mimetype="application/pdf",
        headers={"Content-Disposition": f"attachment; filename=acta_proclamacion_{row['numeroActa']}.pdf"},
    )
