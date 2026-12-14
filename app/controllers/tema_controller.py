from datetime import date
from flask import jsonify, request
from app.config.db import execute, query
from app.controllers.temario_controller import notificar_cambio_odd
from app.services.audit_service import registrar_auditoria
from app.services.auth_service import roles_required, token_required
from app.services.validation_service import FieldValidator, ValidationError, parse_query_int

CATEGORIAS_TEMA = ("docente", "estudiante", "otros", "general")
ESTADOS_TEMA = ("Provisorio", "Con Despacho", "Tratado", "Aprobado", "Rechazado", "Sin Tratamiento", "Pendiente")


def _tema_sesion_bloqueada(tema_row: dict) -> bool:
    tp_id = tema_row.get("ID_TemarioProvisorio")
    if not tp_id:
        return False
    r = query(
        """
        SELECT r.estado FROM temarioprovisorio tp
        JOIN reunion r ON r.ID_Reunion = tp.ID_Reunion
        WHERE tp.ID_TemarioProvisorio = %s
        """,
        (tp_id,),
        one=True,
    )
    return bool(r and r.get("estado") in ("En Curso", "Cerrada"))


@roles_required("administrador", "director", "secretaria")
def crear_tema():
    try:
        data = request.get_json(silent=True) or {}
        v = FieldValidator(data)
        descripcion = v.string("descripcion", "Descripción del tema", required=True, min_len=3, max_len=2000)
        categoria = v.enum("categoria", "Categoría", CATEGORIAS_TEMA, default="general", case_insensitive=True)
        despacho_raw = data.get("despacho")
        if despacho_raw in (1, True, "1", "true", "Con Despacho", "con despacho", "Despacho", "despacho"):
            despacho = "Despacho"
        elif despacho_raw in (None, "", 0, False, "0", "false", "Pendiente", "pendiente"):
            despacho = "Pendiente"
        else:
            v.add_error("despacho", "Despacho inválido. Use 'Pendiente' o 'Despacho'.")
            despacho = "Pendiente"

        estado = v.enum(
            "estado",
            "Estado",
            ESTADOS_TEMA,
            default=("Con Despacho" if despacho == "Despacho" else "Provisorio"),
        )
        tp_id = v.integer("ID_TemarioProvisorio", "Temario", min_val=1)
        id_exp = v.integer("ID_Expediente", "Expediente", min_val=1)
        fecha_ingreso = v.iso_date("fechaIngreso", "Fecha de ingreso", default=date.today().isoformat())
        fecha_trat = v.iso_date("fechaTratamiento", "Fecha de tratamiento")
        orden = v.integer("orden", "Orden", min_val=1, max_val=500, default=1)
        v.raise_if_errors()

        if tp_id:
            tp_row = query("SELECT ID_TemarioProvisorio FROM temarioprovisorio WHERE ID_TemarioProvisorio = %s", (tp_id,), one=True)
            if not tp_row:
                return jsonify({"error": "El temario indicado no existe"}), 404

        tid = execute(
            """
            INSERT INTO tema
              (ID_TemarioProvisorio, ID_Expediente, estado, descripcion, categoria, despacho, fechaIngreso, fechaTratamiento, orden)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (tp_id, id_exp, estado, descripcion, categoria, despacho, fecha_ingreso, fecha_trat, orden),
        )
        registrar_auditoria("CREAR_TEMA", "tema", tid, {"descripcion": descripcion[:80], "despacho": despacho})
        return jsonify({"mensaje": "Tema registrado correctamente", "tema": query("SELECT * FROM tema WHERE ID_Tema = %s", (tid,), one=True)}), 201
    except ValidationError:
        raise
    except Exception as e:
        return jsonify({"error": f"Error al crear tema: {str(e)}"}), 500


@token_required
def obtener_temas():
    try:
        id_temario = parse_query_int(request.args.get("ID_TemarioProvisorio"), "ID_TemarioProvisorio", min_val=1)
        despacho = request.args.get("despacho")
        categoria = (request.args.get("categoria") or "").strip().lower()
        sql = """
            SELECT t.*, tp.ID_Reunion, r.fecha AS reunion_fecha, r.estado AS reunion_estado, e.numeroExpediente
            FROM tema t
            LEFT JOIN temarioprovisorio tp ON tp.ID_TemarioProvisorio = t.ID_TemarioProvisorio
            LEFT JOIN reunion r ON r.ID_Reunion = tp.ID_Reunion
            LEFT JOIN expediente e ON e.ID_Expediente = t.ID_Expediente
            WHERE 1=1
        """
        params = []
        if id_temario:
            sql += " AND t.ID_TemarioProvisorio = %s"
            params.append(id_temario)
        if despacho:
            sql += " AND t.despacho = %s"
            params.append(despacho)
        if categoria:
            sql += " AND LOWER(t.categoria) = %s"
            params.append(categoria)
        sql += " ORDER BY COALESCE(t.orden, 999) ASC, t.ID_Tema DESC"
        rows = query(sql, tuple(params))
        for r in rows:
            for k in ("fechaIngreso", "fechaTratamiento", "reunion_fecha"):
                if r.get(k):
                    r[k] = str(r[k])
        return jsonify(rows), 200
    except ValidationError:
        raise
    except Exception as e:
        return jsonify({"error": f"Error al obtener temas: {str(e)}"}), 500


@token_required
def obtener_tema_por_id(id):
    row = query("SELECT * FROM tema WHERE ID_Tema = %s", (id,), one=True)
    if not row:
        return jsonify({"error": "Tema no encontrado"}), 404
    return jsonify(row), 200


@roles_required("administrador", "director", "secretaria")
def actualizar_tema(id):
    try:
        existente = query("SELECT * FROM tema WHERE ID_Tema = %s", (id,), one=True)
        if not existente:
            return jsonify({"error": "Tema no encontrado"}), 404

        data = request.get_json(silent=True) or {}
        # RF-CONS-02: No reordenar ni alterar temario de sesión iniciada o cerrada salvo estado post-votación
        if _tema_sesion_bloqueada(existente) and any(k in data for k in ("orden", "descripcion", "ID_TemarioProvisorio")):
            return jsonify({"error": "No se puede modificar el Orden del Día luego de iniciada o cerrada la sesión."}), 409

        v = FieldValidator(data)
        tp_id = v.integer("ID_TemarioProvisorio", "Temario", min_val=1) if "ID_TemarioProvisorio" in data else existente.get("ID_TemarioProvisorio")
        id_exp = v.integer("ID_Expediente", "Expediente", min_val=1) if "ID_Expediente" in data else existente.get("ID_Expediente")
        descripcion = v.string("descripcion", "Descripción", required=True, min_len=3, max_len=2000) if "descripcion" in data else existente.get("descripcion")
        categoria = v.enum("categoria", "Categoría", CATEGORIAS_TEMA, required=True, case_insensitive=True) if "categoria" in data else (existente.get("categoria") or "general")
        despacho = v.enum("despacho", "Despacho", ("Pendiente", "Despacho"), required=True) if "despacho" in data else existente.get("despacho", "Pendiente")
        estado = (
            v.enum("estado", "Estado", ESTADOS_TEMA, required=True)
            if "estado" in data
            else ("Con Despacho" if despacho == "Despacho" and existente.get("estado") == "Provisorio" else existente.get("estado"))
        )
        fecha_ingreso = v.iso_date("fechaIngreso", "Fecha de ingreso") if "fechaIngreso" in data else existente.get("fechaIngreso")
        fecha_trat = v.iso_date("fechaTratamiento", "Fecha de tratamiento") if "fechaTratamiento" in data else existente.get("fechaTratamiento")
        orden = v.integer("orden", "Orden", min_val=1, max_val=500) if "orden" in data else int(existente.get("orden") or 1)
        v.raise_if_errors()

        execute(
            """
            UPDATE tema
            SET ID_TemarioProvisorio = %s, ID_Expediente = %s, estado = %s, descripcion = %s,
                categoria = %s, despacho = %s, fechaIngreso = %s, fechaTratamiento = %s, orden = %s
            WHERE ID_Tema = %s
            """,
            (tp_id, id_exp, estado, descripcion, categoria, despacho, fecha_ingreso, fecha_trat, orden, id),
        )
        if tp_id and any(k in data for k in ("orden", "descripcion", "ID_TemarioProvisorio")):
            notificar_cambio_odd(tp_id, f"Modificación del tema #{id}: {str(descripcion)[:100]}")
        registrar_auditoria("ACTUALIZAR_TEMA", "tema", id, {"estado": estado, "despacho": despacho})
        return obtener_tema_por_id(id)
    except ValidationError:
        raise
    except Exception as e:
        return jsonify({"error": f"Error al actualizar tema: {str(e)}"}), 500


@roles_required("administrador", "director", "secretaria")
def reordenar_temas():
    """RF-OD-04 / RF-CONS-02: Reordena temas en el Orden del Día antes del inicio formal y notifica cambios."""
    try:
        data = request.get_json(silent=True) or {}
        ordenes = data.get("ordenes") or []
        if not isinstance(ordenes, list) or not ordenes:
            return jsonify({"error": "Debe enviar la lista 'ordenes' con al menos un elemento."}), 400

        temarios_afectados = set()
        for item in ordenes:
            if not isinstance(item, dict) or not item.get("ID_Tema"):
                return jsonify({"error": "Cada elemento de 'ordenes' debe incluir ID_Tema válido."}), 400
            try:
                tid = int(item["ID_Tema"])
                ord_n = int(item.get("orden") or 1)
                if tid < 1 or ord_n < 1 or ord_n > 500:
                    raise ValueError()
            except (ValueError, TypeError):
                return jsonify({"error": "ID_Tema y orden deben ser números enteros positivos."}), 400
            row = query("SELECT * FROM tema WHERE ID_Tema = %s", (tid,), one=True)
            if row and _tema_sesion_bloqueada(row):
                return jsonify({"error": f"El tema {tid} pertenece a una sesión ya iniciada o cerrada."}), 409
            if row and row.get("ID_TemarioProvisorio"):
                temarios_afectados.add(row["ID_TemarioProvisorio"])

        for idx, item in enumerate(ordenes, start=1):
            tid = int(item["ID_Tema"])
            execute("UPDATE tema SET orden = %s WHERE ID_Tema = %s", (int(item.get("orden") or idx), tid))

        for tp_id in temarios_afectados:
            execute("UPDATE temarioprovisorio SET modificadoAntesInicio = 1 WHERE ID_TemarioProvisorio = %s", (tp_id,))
            notificar_cambio_odd(tp_id, "Se reordenaron los puntos del Orden del Día.")

        registrar_auditoria("REORDENAR_ODD", "tema", None, ordenes)
        return jsonify({"mensaje": "Orden del Día actualizado correctamente"}), 200
    except Exception as e:
        return jsonify({"error": f"Error al reordenar temas: {str(e)}"}), 500


@roles_required("administrador", "secretaria")
def eliminar_tema(id):
    existente = query("SELECT * FROM tema WHERE ID_Tema = %s", (id,), one=True)
    if not existente:
        return jsonify({"error": "Tema no encontrado"}), 404
    if _tema_sesion_bloqueada(existente):
        return jsonify({"error": "No se puede eliminar un tema de una sesión iniciada o cerrada."}), 409
    tp_id = existente.get("ID_TemarioProvisorio")
    execute("DELETE FROM tema WHERE ID_Tema = %s", (id,))
    if tp_id:
        notificar_cambio_odd(tp_id, f"Se retiró del Orden del Día el tema: {str(existente.get('descripcion') or '')[:100]}")
    registrar_auditoria("ELIMINAR_TEMA", "tema", id, existente.get("descripcion"))
    return jsonify({"mensaje": "Tema eliminado"}), 200
