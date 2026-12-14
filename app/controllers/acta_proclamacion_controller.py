from flask import Response, jsonify, request
from app.config.db import execute, query
from app.services.audit_service import registrar_auditoria
from app.services.auth_service import roles_required, token_required
from app.services.pdf_excel_service import UTNPDF, _safe_text
from app.services.validation_service import FieldValidator, ValidationError


@roles_required("administrador", "director", "secretaria")
def crear_acta_proclamacion():
    try:
        v = FieldValidator(request.get_json(silent=True) or {})
        id_const = v.integer("ID_Constitucion", "Constitución", required=True, min_val=1)
        numero_acta = v.integer("numeroActa", "Número de acta", required=True, min_val=1, max_val=99999999)
        fecha = v.iso_date("fecha", "Fecha", required=True)
        informe = v.string("informe", "Informe / nómina", max_len=255, default="")
        aprobado = 1 if v.boolean("aprobado", "Aprobado", default=False) else 0
        v.raise_if_errors()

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
    except ValidationError:
        raise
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
        v = FieldValidator(data)
        id_const = v.integer("ID_Constitucion", "Constitución", min_val=1, default=existente["ID_Constitucion"]) if "ID_Constitucion" in data else existente["ID_Constitucion"]
        numero_acta = v.integer("numeroActa", "Número de acta", min_val=1, max_val=99999999, default=existente["numeroActa"]) if "numeroActa" in data else existente["numeroActa"]
        fecha = v.iso_date("fecha", "Fecha", required=True) if "fecha" in data else existente["fecha"]
        informe = v.string("informe", "Informe", max_len=255, default="") if "informe" in data else existente["informe"]
        aprobado = (1 if v.boolean("aprobado", "Aprobado", default=bool(existente["aprobado"])) else 0) if "aprobado" in data else existente["aprobado"]
        v.raise_if_errors()

        execute(
            """
            UPDATE actadeproclamacion
            SET ID_Constitucion = %s, numeroActa = %s, fecha = %s, informe = %s, aprobado = %s
            WHERE ID_ActaProclamacion = %s
            """,
            (id_const, numero_acta, fecha, informe, aprobado, id),
        )
        registrar_auditoria("ACTUALIZAR_ACTA_PROCLAMACION", "actadeproclamacion", id, {"numeroActa": numero_acta})
        return obtener_acta_proclamacion_por_id(id)
    except ValidationError:
        raise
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
    pdf.line_cell(8, f"ACTA DE PROCLAMACIÓN N° {row['numeroActa']}")
    pdf.set_font("Helvetica", "", 10)
    pdf.line_cell(6, f"Fecha: {row['fecha']} | Aprobada: {'Sí' if row['aprobado'] else 'No'}")
    pdf.line_cell(6, f"Constitución: {row.get('constitucion_descripcion') or row['ID_Constitucion']}")
    pdf.ln(4)
    pdf.body_multi(6, row.get("informe") or "Sin informe.")
    pdf_bytes = bytes(pdf.output())
    return Response(
        pdf_bytes,
        mimetype="application/pdf",
        headers={"Content-Disposition": f"attachment; filename=acta_proclamacion_{row['numeroActa']}.pdf"},
    )
