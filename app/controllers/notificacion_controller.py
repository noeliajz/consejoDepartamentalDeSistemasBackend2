import os
from datetime import date
from flask import current_app, jsonify, request
from app.config.db import execute, query
from app.services.audit_service import registrar_auditoria
from app.services.auth_service import roles_required, token_required
from app.services.consejo_rules_service import consejero_en_licencia
from app.services.notification_service import (
    construir_link_whatsapp,
    registrar_y_enviar_notificacion,
    verificar_token_whatsapp_meta,
)


@token_required
def estado_config_notificaciones():
    meta_ok = bool(os.getenv("WHATSAPP_PHONE_NUMBER_ID", "").strip() and os.getenv("WHATSAPP_ACCESS_TOKEN", "").strip())
    smtp_ok = bool(os.getenv("SMTP_HOST", "").strip() and os.getenv("SMTP_USER", "").strip() and os.getenv("SMTP_PASSWORD", "").strip())
    meta_valido = meta_ok
    meta_error = None
    if meta_ok and not current_app.config.get("TESTING"):
        estado_meta = verificar_token_whatsapp_meta()
        meta_valido = estado_meta["valido"]
        meta_error = estado_meta["error"]
    return jsonify({
        "whatsapp_meta_configurado": meta_ok,
        "whatsapp_meta_valido": meta_valido,
        "whatsapp_meta_error": meta_error,
        "smtp_configurado": smtp_ok,
    }), 200


@roles_required("administrador", "director", "secretaria")
def enviar_notificaciones():
    """
    Envía notificaciones reales por WhatsApp (Meta Business API o enlace wa.me) y/o Email (SMTP)
    a una lista de usuarioIds, consejeroIds o a todos los consejeros activos, guardando historial en BD.
    """
    try:
        data = request.get_json(silent=True) or {}
        asunto = (data.get("asunto") or "Comunicación Oficial — Consejo Departamental de Sistemas UTN FRT").strip()
        mensaje = (data.get("mensaje") or data.get("contenido") or "").strip()
        canales = data.get("canales") or ["whatsapp", "email"]
        if isinstance(canales, str):
            canales = [canales]
        if not mensaje:
            return jsonify({"error": "El contenido del mensaje es obligatorio."}), 400

        usuario_ids = data.get("usuarioIds") or []
        consejero_ids = data.get("consejeroIds") or []
        solo_activos = data.get("soloActivos", True)
        id_citacion = data.get("ID_Citacion")

        destinatarios = []
        if usuario_ids:
            ph = ",".join(["%s"] * len(usuario_ids))
            destinatarios = query(f"SELECT * FROM usuario WHERE ID_Usuario IN ({ph})", tuple(usuario_ids))
        elif consejero_ids:
            ph = ",".join(["%s"] * len(consejero_ids))
            destinatarios = query(
                f"SELECT u.*, c.ID_Consejero FROM consejero c JOIN usuario u ON u.ID_Usuario = c.ID_Usuario WHERE c.ID_Consejero IN ({ph})",
                tuple(consejero_ids),
            )
        else:
            # Por defecto, todos los consejeros activos (sin licencia si solo_activos=True)
            rows = query(
                "SELECT u.*, c.ID_Consejero FROM consejero c JOIN usuario u ON u.ID_Usuario = c.ID_Usuario WHERE u.estado = 'Activo'"
            )
            destinatarios = [
                r for r in rows
                if not solo_activos or not consejero_en_licencia(r["ID_Consejero"])
            ]

        if not destinatarios:
            return jsonify({"error": "No se encontraron destinatarios habilitados."}), 400

        resultados = []
        for u in destinatarios:
            resultados.extend(
                registrar_y_enviar_notificacion(
                    u,
                    asunto,
                    mensaje,
                    canales=canales,
                    id_citacion=id_citacion,
                )
            )

        registrar_auditoria("ENVIAR_NOTIFICACIONES", "notificacion", None, {"cantidad": len(resultados), "canales": canales, "asunto": asunto})
        return jsonify({
            "mensaje": f"Se procesaron {len(resultados)} envíos en {len(destinatarios)} destinatario(s).",
            "resultados": resultados,
        }), 201
    except Exception as e:
        return jsonify({"error": f"Error al enviar notificaciones: {str(e)}"}), 500


@roles_required("administrador", "director", "secretaria")
def crear_notificacion():
    try:
        data = request.get_json(silent=True) or {}
        contenido = (data.get("contenido") or data.get("mensaje") or "").strip()
        if not contenido:
            return jsonify({"error": "El contenido es obligatorio"}), 400
        nid = execute(
            """
            INSERT INTO notificacion (ID_Citacion, ID_Usuario, destinatario, asunto, contenido, fechaEnvio, canal, proveedor, estado)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                data.get("ID_Citacion"),
                data.get("ID_Usuario"),
                data.get("destinatario"),
                data.get("asunto") or "Notificación UTN-FRT",
                contenido,
                data.get("fechaEnvio") or date.today().isoformat(),
                data.get("canal") or "WhatsApp",
                data.get("proveedor") or "manual",
                data.get("estado") or "Enviada",
            ),
        )
        return jsonify({"mensaje": "Notificación registrada", "ID_Notificacion": nid}), 201
    except Exception as e:
        return jsonify({"error": f"Error al crear notificación: {str(e)}"}), 500


@token_required
def obtener_notificaciones():
    try:
        canal = (request.args.get("canal") or "").strip()
        sql = """
            SELECT n.*, u.nombre AS usuario_nombre, u.apellido AS usuario_apellido, u.mail AS usuario_mail, u.celular AS usuario_celular
            FROM notificacion n
            LEFT JOIN usuario u ON u.ID_Usuario = n.ID_Usuario
            WHERE 1=1
        """
        params = []
        if canal:
            sql += " AND LOWER(n.canal) = LOWER(%s)"
            params.append(canal)
        sql += " ORDER BY n.ID_Notificacion DESC LIMIT 200"
        rows = query(sql, tuple(params))
        for r in rows:
            if r.get("fechaEnvio"):
                r["fechaEnvio"] = str(r["fechaEnvio"])
            if (r.get("canal") or "").lower() == "whatsapp":
                tel = r.get("usuario_celular") or r.get("destinatario")
                if tel and any(ch.isdigit() for ch in str(tel)):
                    r["wa_link"] = construir_link_whatsapp(str(tel), r.get("contenido") or "")
        return jsonify(rows), 200
    except Exception as e:
        return jsonify({"error": f"Error al obtener notificaciones: {str(e)}"}), 500


@token_required
def obtener_notificacion_por_id(id):
    row = query("SELECT * FROM notificacion WHERE ID_Notificacion = %s", (id,), one=True)
    if not row:
        return jsonify({"error": "Notificación no encontrada"}), 404
    return jsonify(row), 200


@roles_required("administrador", "director", "secretaria")
def actualizar_notificacion(id):
    existente = query("SELECT * FROM notificacion WHERE ID_Notificacion = %s", (id,), one=True)
    if not existente:
        return jsonify({"error": "Notificación no encontrada"}), 404
    data = request.get_json(silent=True) or {}
    execute(
        "UPDATE notificacion SET contenido = %s, estado = %s, canal = %s WHERE ID_Notificacion = %s",
        (data.get("contenido", existente["contenido"]), data.get("estado", existente["estado"]), data.get("canal", existente["canal"]), id),
    )
    return obtener_notificacion_por_id(id)


@roles_required("administrador", "secretaria")
def eliminar_notificacion(id):
    existente = query("SELECT * FROM notificacion WHERE ID_Notificacion = %s", (id,), one=True)
    if not existente:
        return jsonify({"error": "Notificación no encontrada"}), 404
    execute("DELETE FROM notificacion WHERE ID_Notificacion = %s", (id,))
    return jsonify({"mensaje": "Notificación eliminada"}), 200
