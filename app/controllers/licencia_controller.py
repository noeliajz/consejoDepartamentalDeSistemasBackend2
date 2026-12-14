from datetime import date
from flask import jsonify, request
from app.config.db import execute, query
from app.services.audit_service import registrar_auditoria
from app.services.auth_service import roles_required
from app.services.notification_service import notificar_roles, registrar_y_enviar_notificacion
from app.services.validation_service import FieldValidator, ValidationError, parse_query_int

ESTADOS_LICENCIA = ("Activa", "Finalizada", "Anulada")


@roles_required("administrador")
def crear_licencia():
    try:
        v = FieldValidator(request.get_json(silent=True) or {})
        id_consejero = v.integer("ID_Consejero", "Consejero", required=True, min_val=1)
        fecha_inicio = v.iso_date("fechaInicio", "Fecha de inicio", required=True)
        fecha_fin = v.iso_date("fechaFin", "Fecha de fin", required=True)
        motivo = v.string("motivo", "Motivo de la licencia", required=True, min_len=3, max_len=255)
        v.date_order("fechaInicio", fecha_inicio, "fechaFin", fecha_fin, "La fecha de inicio no puede ser posterior a la fecha de fin.")
        v.raise_if_errors()

        cons = query(
            """
            SELECT c.*, u.ID_Usuario, u.nombre, u.apellido, u.claustro, u.tipo, u.estado
            FROM consejero c
            JOIN usuario u ON u.ID_Usuario = c.ID_Usuario
            WHERE c.ID_Consejero = %s
            """,
            (id_consejero,),
            one=True,
        )
        if not cons:
            return jsonify({"error": "Consejero no encontrado"}), 404

        solapada = query(
            """
            SELECT ID_Licencia FROM licencia
            WHERE ID_Consejero = %s AND estado = 'Activa'
              AND NOT (fechaFin < %s OR fechaInicio > %s)
            LIMIT 1
            """,
            (id_consejero, fecha_inicio, fecha_fin),
            one=True,
        )
        if solapada:
            return jsonify({"error": "El consejero ya posee una licencia activa superpuesta en ese rango."}), 409

        lid = execute(
            """
            INSERT INTO licencia (ID_Consejero, fechaInicio, fechaFin, motivo, estado)
            VALUES (%s, %s, %s, %s, 'Activa')
            """,
            (id_consejero, fecha_inicio, fecha_fin, motivo),
        )

        # RF-US-10 (Art. 40 Reglamento Interno UTN): activar suplente del mismo claustro ante licencia de titular
        suplente_activado = None
        if (cons.get("tipo") or "").lower() == "titular":
            suplente = query(
                """
                SELECT c.*, u.ID_Usuario, u.nombre, u.apellido, u.mail, u.celular, u.claustro, u.tipo, u.estado
                FROM consejero c
                JOIN usuario u ON u.ID_Usuario = c.ID_Usuario
                WHERE LOWER(u.claustro) = LOWER(%s)
                  AND u.tipo = 'suplente'
                  AND u.estado = 'Inactivo'
                  AND c.mandatoCerrado = 0
                  AND c.fechaBaja IS NULL
                ORDER BY c.ID_Consejero ASC
                LIMIT 1
                """,
                (cons["claustro"],),
                one=True,
            )
            if suplente:
                execute("UPDATE usuario SET estado = 'Activo' WHERE ID_Usuario = %s", (suplente["ID_Usuario"],))
                titular_nom = f"{cons['nombre']} {cons['apellido']}".strip()
                sup_nom = f"{suplente['nombre']} {suplente['apellido']}".strip()
                suplente_activado = {
                    "ID_Consejero": suplente["ID_Consejero"],
                    "nombre": sup_nom,
                    "titular_reemplazado": titular_nom,
                    "causa": f"Licencia del titular ({fecha_inicio} a {fecha_fin}): {motivo}",
                }
                registrar_y_enviar_notificacion(
                    suplente,
                    "Activación por licencia de Consejero Titular — UTN FRT",
                    f"Estimado/a {sup_nom}, ante la licencia de {titular_nom} ({fecha_inicio} al {fecha_fin}), usted fue activado como suplente del claustro {cons['claustro']} (art. 40 Reglamento Interno UTN).",
                )
                notificar_roles(
                    ["director", "secretaria"],
                    "Reemplazo automático por licencia de consejero",
                    f"Se activó al suplente {sup_nom} en reemplazo de {titular_nom} por licencia ({fecha_inicio} a {fecha_fin}). Motivo: {motivo}.",
                )
                registrar_auditoria(
                    "ACTIVAR_SUPLENTE_LICENCIA",
                    "consejero",
                    suplente["ID_Consejero"],
                    suplente_activado,
                )

        nueva = query("SELECT * FROM licencia WHERE ID_Licencia = %s", (lid,), one=True)
        registrar_auditoria("CREAR_LICENCIA", "licencia", lid, f"Consejero {id_consejero}: {fecha_inicio} a {fecha_fin}")
        return jsonify({
            "mensaje": "Licencia registrada correctamente",
            "licencia": nueva,
            "suplente_activado": suplente_activado,
        }), 201
    except ValidationError:
        raise
    except Exception as e:
        return jsonify({"error": f"Error al crear licencia: {str(e)}"}), 500


@roles_required("administrador", "director", "secretaria")
def obtener_licencias():
    try:
        id_consejero = parse_query_int(request.args.get("ID_Consejero"), "ID_Consejero", min_val=1)
        solo_activas = request.args.get("vigente") in ("1", "true", "si")
        sql = """
            SELECT l.*, u.nombre, u.apellido, u.claustro, u.tipo
            FROM licencia l
            JOIN consejero c ON c.ID_Consejero = l.ID_Consejero
            JOIN usuario u ON u.ID_Usuario = c.ID_Usuario
            WHERE 1=1
        """
        params = []
        if id_consejero:
            sql += " AND l.ID_Consejero = %s"
            params.append(id_consejero)
        if solo_activas:
            hoy = date.today().isoformat()
            sql += " AND l.estado = 'Activa' AND l.fechaInicio <= %s AND l.fechaFin >= %s"
            params.extend([hoy, hoy])
        sql += " ORDER BY l.fechaInicio DESC, l.ID_Licencia DESC"
        rows = query(sql, tuple(params))
        for r in rows:
            r["vigenteHoy"] = bool(
                r.get("estado") == "Activa"
                and r.get("fechaInicio")
                and r.get("fechaFin")
                and str(r["fechaInicio"]) <= date.today().isoformat() <= str(r["fechaFin"])
            )
        return jsonify(rows), 200
    except ValidationError:
        raise
    except Exception as e:
        return jsonify({"error": f"Error al obtener licencias: {str(e)}"}), 500


@roles_required("administrador", "director", "secretaria")
def obtener_licencia_por_id(id):
    try:
        row = query("SELECT * FROM licencia WHERE ID_Licencia = %s", (id,), one=True)
        if not row:
            return jsonify({"error": "Licencia no encontrada"}), 404
        return jsonify(row), 200
    except Exception as e:
        return jsonify({"error": f"Error al obtener licencia: {str(e)}"}), 500


@roles_required("administrador")
def actualizar_licencia(id):
    try:
        existente = query("SELECT * FROM licencia WHERE ID_Licencia = %s", (id,), one=True)
        if not existente:
            return jsonify({"error": "Licencia no encontrada"}), 404
        data = request.get_json(silent=True) or {}
        v = FieldValidator(data)
        fecha_inicio = (
            v.iso_date("fechaInicio", "Fecha de inicio", required=True)
            if "fechaInicio" in data
            else str(existente["fechaInicio"])
        )
        fecha_fin = (
            v.iso_date("fechaFin", "Fecha de fin", required=True)
            if "fechaFin" in data
            else str(existente["fechaFin"])
        )
        motivo = (
            v.string("motivo", "Motivo", required=True, min_len=3, max_len=255)
            if "motivo" in data
            else existente["motivo"]
        )
        estado = (
            v.enum("estado", "Estado", ESTADOS_LICENCIA, required=True)
            if "estado" in data
            else existente["estado"]
        )
        v.date_order("fechaInicio", fecha_inicio, "fechaFin", fecha_fin, "La fecha de inicio no puede ser mayor que la fecha de fin.")
        v.raise_if_errors()

        execute(
            """
            UPDATE licencia SET fechaInicio = %s, fechaFin = %s, motivo = %s, estado = %s
            WHERE ID_Licencia = %s
            """,
            (fecha_inicio, fecha_fin, motivo, estado, id),
        )
        registrar_auditoria("ACTUALIZAR_LICENCIA", "licencia", id, {"fechaInicio": fecha_inicio, "fechaFin": fecha_fin, "estado": estado})
        return jsonify({"mensaje": "Licencia actualizada correctamente", "licencia": query("SELECT * FROM licencia WHERE ID_Licencia = %s", (id,), one=True)}), 200
    except ValidationError:
        raise
    except Exception as e:
        return jsonify({"error": f"Error al actualizar licencia: {str(e)}"}), 500


@roles_required("administrador")
def finalizar_licencia(id):
    try:
        existente = query("SELECT * FROM licencia WHERE ID_Licencia = %s", (id,), one=True)
        if not existente:
            return jsonify({"error": "Licencia no encontrada"}), 404
        execute("UPDATE licencia SET estado = 'Finalizada' WHERE ID_Licencia = %s", (id,))
        registrar_auditoria("FINALIZAR_LICENCIA", "licencia", id, "Licencia finalizada")
        return jsonify({"mensaje": "Licencia finalizada correctamente"}), 200
    except Exception as e:
        return jsonify({"error": f"Error al finalizar licencia: {str(e)}"}), 500


@roles_required("administrador")
def eliminar_licencia(id):
    try:
        existente = query("SELECT * FROM licencia WHERE ID_Licencia = %s", (id,), one=True)
        if not existente:
            return jsonify({"error": "Licencia no encontrada"}), 404
        execute("DELETE FROM licencia WHERE ID_Licencia = %s", (id,))
        registrar_auditoria("ELIMINAR_LICENCIA", "licencia", id, "Licencia eliminada")
        return jsonify({"mensaje": "Licencia eliminada correctamente"}), 200
    except Exception as e:
        return jsonify({"error": f"Error al eliminar licencia: {str(e)}"}), 500
