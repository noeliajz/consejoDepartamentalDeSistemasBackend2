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
from app.services.validation_service import FieldValidator, ValidationError

CANALES_VALIDOS = {"whatsapp", "email", "correo", "mail", "wsp", "wa"}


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
    try:
        data = request.get_json(silent=True) or {}
        norm = dict(data)
        if "mensaje" not in norm and "contenido" in norm:
            norm["mensaje"] = norm["contenido"]

        v = FieldValidator(norm)
        asunto = v.string("asunto", "Asunto", min_len=3, max_len=200, default="Comunicación Oficial — Consejo Departamental de Sistemas UTN FRT")
        mensaje = v.string("mensaje", "Contenido del mensaje", required=True, min_len=5, max_len=2000)
        solo_activos = v.boolean("soloActivos", "Solo activos", default=True)
        id_citacion = v.integer("ID_Citacion", "Citación", min_val=1)

        raw_canales = data.get("canales") or ["whatsapp", "email"]
        if isinstance(raw_canales, str):
            raw_canales = [raw_canales]
        if not isinstance(raw_canales, list) or not raw_canales:
            v.add_error("canales", "Debe seleccionar al menos un canal de envío.")
            canales = []
        else:
            canales = []
            for c in raw_canales:
                cn = str(c).strip().lower()
                if cn not in CANALES_VALIDOS:
                    v.add_error("canales", f"Canal inválido: '{c}'. Use 'whatsapp' o 'email'.")
                    break
                canales.append(cn)

        def _parse_id_list(key):
            raw = data.get(key) or []
            if not isinstance(raw, list):
                v.add_error(key, f"'{key}' debe ser una lista de IDs.")
                return []
            out = []
            for x in raw:
                try:
                    n = int(x)
                    if n < 1:
                        raise ValueError()
                    out.append(n)
                except (ValueError, TypeError):
                    v.add_error(key, f"Todos los valores de '{key}' deben ser enteros positivos.")
                    return []
            return out

        usuario_ids = _parse_id_list("usuarioIds")
        consejero_ids = _parse_id_list("consejeroIds")
        v.raise_if_errors()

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
    except ValidationError:
        raise
    except Exception as e:
        return jsonify({"error": f"Error al enviar notificaciones: {str(e)}"}), 500


@roles_required("administrador", "director", "secretaria")
def crear_notificacion():
    try:
        data = request.get_json(silent=True) or {}
        norm = dict(data)
        if "contenido" not in norm and "mensaje" in norm:
            norm["contenido"] = norm["mensaje"]

        v = FieldValidator(norm)
        contenido = v.string("contenido", "Contenido", required=True, min_len=3, max_len=2000)
        asunto = v.string("asunto", "Asunto", max_len=200, default="Notificación UTN-FRT")
        destinatario = v.string("destinatario", "Destinatario", max_len=150)
        canal = v.string("canal", "Canal", max_len=50, default="WhatsApp")
        proveedor = v.string("proveedor", "Proveedor", max_len=50, default="manual")
        estado = v.string("estado", "Estado", max_len=50, default="Enviada")
        fecha_envio = v.iso_date("fechaEnvio", "Fecha de envío", default=date.today().isoformat())
        id_citacion = v.integer("ID_Citacion", "Citación", min_val=1)
        id_usuario = v.integer("ID_Usuario", "Usuario", min_val=1)
        v.raise_if_errors()

        nid = execute(
            """
            INSERT INTO notificacion (ID_Citacion, ID_Usuario, destinatario, asunto, contenido, fechaEnvio, canal, proveedor, estado)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (id_citacion, id_usuario, destinatario, asunto, contenido, fecha_envio, canal, proveedor, estado),
        )
        return jsonify({"mensaje": "Notificación registrada", "ID_Notificacion": nid}), 201
    except ValidationError:
        raise
    except Exception as e:
        return jsonify({"error": f"Error al crear notificación: {str(e)}"}), 500


@token_required
def obtener_notificaciones():
    try:
        canal = (request.args.get("canal") or "").strip()[:50]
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
    v = FieldValidator(data)
    contenido = v.string("contenido", "Contenido", required=True, min_len=3, max_len=2000) if "contenido" in data else existente["contenido"]
    estado = v.string("estado", "Estado", max_len=50) if "estado" in data else existente["estado"]
    canal = v.string("canal", "Canal", max_len=50) if "canal" in data else existente["canal"]
    v.raise_if_errors()

    execute(
        "UPDATE notificacion SET contenido = %s, estado = %s, canal = %s WHERE ID_Notificacion = %s",
        (contenido, estado, canal, id),
    )
    return obtener_notificacion_por_id(id)


@roles_required("administrador", "secretaria")
def eliminar_notificacion(id):
    existente = query("SELECT * FROM notificacion WHERE ID_Notificacion = %s", (id,), one=True)
    if not existente:
        return jsonify({"error": "Notificación no encontrada"}), 404
    execute("DELETE FROM notificacion WHERE ID_Notificacion = %s", (id,))
    return jsonify({"mensaje": "Notificación eliminada"}), 200
