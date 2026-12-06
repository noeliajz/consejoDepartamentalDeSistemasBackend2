import os
import re
import smtplib
import time
from datetime import date, datetime, timedelta
from email.message import EmailMessage
from urllib.parse import quote
import requests
from app.config.db import execute, query

_META_TOKEN_CACHE = {"token": None, "checked_at": 0.0, "valido": True, "error": None}


def verificar_token_whatsapp_meta(force: bool = False) -> dict:
    """Verifica si el token configurado de WhatsApp Meta API sigue vigente (cache 60s)."""
    phone_id = os.getenv("WHATSAPP_PHONE_NUMBER_ID", "").strip()
    access_token = os.getenv("WHATSAPP_ACCESS_TOKEN", "").strip()
    api_version = os.getenv("WHATSAPP_API_VERSION", "v20.0").strip() or "v20.0"

    if not phone_id or not access_token:
        return {"configurado": False, "valido": False, "error": None}

    now = time.time()
    if (
        not force
        and _META_TOKEN_CACHE["token"] == access_token
        and (now - _META_TOKEN_CACHE["checked_at"]) < 60
    ):
        return {
            "configurado": True,
            "valido": _META_TOKEN_CACHE["valido"],
            "error": _META_TOKEN_CACHE["error"],
        }

    try:
        resp = requests.get(
            f"https://graph.facebook.com/{api_version}/{phone_id}",
            headers={"Authorization": f"Bearer {access_token}"},
            timeout=5,
        )
        if 200 <= resp.status_code < 300:
            valido, err_msg = True, None
        else:
            data = resp.json() if resp.content else {}
            err_obj = data.get("error") or {}
            if resp.status_code == 401 or err_obj.get("code") == 190:
                valido = False
                err_msg = (
                    "El token de WhatsApp Meta API venció o es inválido (código 190). "
                    "Generá un nuevo token en Meta for Developers, pegalo en WHATSAPP_ACCESS_TOKEN (.env) y reiniciá el backend."
                )
            else:
                valido = False
                err_msg = err_obj.get("message") or f"HTTP {resp.status_code}"
    except Exception as exc:
        valido, err_msg = False, f"No se pudo validar Meta API: {str(exc)[:160]}"

    _META_TOKEN_CACHE.update({
        "token": access_token,
        "checked_at": now,
        "valido": valido,
        "error": err_msg,
    })
    return {"configurado": True, "valido": valido, "error": err_msg}


# Feriados nacionales fijos de Argentina (se pueden ampliar por parametro)
FERIADOS_FIJOS_AR = {
    (1, 1),   # Año Nuevo
    (3, 24),  # Memoria por la Verdad y la Justicia
    (4, 2),   # Veteranos y Caidos en Malvinas
    (5, 1),   # Dia del Trabajador
    (5, 25),  # Revolucion de Mayo
    (6, 20),  # Paso a la Inmortalidad de Belgrano
    (7, 9),   # Independencia
    (12, 8),  # Inmaculada Concepcion
    (12, 25), # Navidad
}


def calcular_dias_habiles(fecha_desde: date, fecha_hasta: date) -> int:
    """Cuenta dias habiles estrictos entre fecha_desde (exclusivo) y fecha_hasta (inclusivo)."""
    if isinstance(fecha_desde, datetime):
        fecha_desde = fecha_desde.date()
    if isinstance(fecha_hasta, datetime):
        fecha_hasta = fecha_hasta.date()
    if fecha_hasta <= fecha_desde:
        return 0
    dias = 0
    actual = fecha_desde + timedelta(days=1)
    while actual <= fecha_hasta:
        if actual.weekday() < 5 and (actual.month, actual.day) not in FERIADOS_FIJOS_AR:
            dias += 1
        actual += timedelta(days=1)
    return dias


def normalizar_telefono_ar(celular: str) -> str:
    """Normaliza un celular argentino a formato internacional sin '+' (ej: 5493811234567)."""
    if not celular:
        return ""
    digits = re.sub(r"\D", "", str(celular))
    if not digits:
        return ""
    if digits.startswith("00"):
        digits = digits[2:]
    if digits.startswith("54"):
        return digits
    if digits.startswith("0"):
        digits = digits[1:]
    return f"549{digits}"


def construir_link_whatsapp(celular: str, mensaje: str) -> str:
    tel = normalizar_telefono_ar(celular)
    if not tel:
        return ""
    return f"https://wa.me/{tel}?text={quote(mensaje or '')}"


def enviar_whatsapp_meta(celular: str, mensaje: str, template_params=None) -> dict:
    """
    Envía mensaje por WhatsApp Business API (Meta Cloud API).
    Si no hay WHATSAPP_PHONE_NUMBER_ID / WHATSAPP_ACCESS_TOKEN configurados,
    opera en modo fallback registrado sin fallar y entrega enlace directo wa.me.
    """
    tel = normalizar_telefono_ar(celular)
    wa_link = construir_link_whatsapp(celular, mensaje)
    if not tel:
        return {
            "ok": False,
            "estado": "Error",
            "proveedor": "meta_cloud_api",
            "referencia": None,
            "error": "El usuario no posee número de celular válido.",
            "wa_link": "",
        }

    phone_id = os.getenv("WHATSAPP_PHONE_NUMBER_ID", "").strip()
    access_token = os.getenv("WHATSAPP_ACCESS_TOKEN", "").strip()
    api_version = os.getenv("WHATSAPP_API_VERSION", "v20.0").strip() or "v20.0"
    template_name = os.getenv("WHATSAPP_TEMPLATE_NAME", "").strip()
    template_lang = os.getenv("WHATSAPP_TEMPLATE_LANG", "es_AR").strip() or "es_AR"

    if not phone_id or not access_token:
        return {
            "ok": True,
            "simulado": True,
            "estado": "Pendiente Envío Manual (wa.me)",
            "proveedor": "wa_me_fallback",
            "referencia": None,
            "error": None,
            "wa_link": wa_link,
        }

    url = f"https://graph.facebook.com/{api_version}/{phone_id}/messages"
    headers = {
        "Authorization": f"Bearer {access_token}",
        "Content-Type": "application/json",
    }

    # Sanitizar parametros de plantilla (Meta no permite saltos de linea/tabs ni >4 espacios seguidos)
    def _clean_param(val: str) -> str:
        return re.sub(r"\s+", " ", str(val or "")).strip()[:900] or "Notificación del Consejo Departamental"

    def _build_template_payload(destino: str, params_list: list) -> dict:
        return {
            "messaging_product": "whatsapp",
            "to": destino,
            "type": "template",
            "template": {
                "name": template_name,
                "language": {"code": template_lang},
                "components": [
                    {
                        "type": "body",
                        "parameters": [{"type": "text", "text": _clean_param(p)} for p in params_list],
                    }
                ],
            },
        }

    def _build_text_payload(destino: str) -> dict:
        return {
            "messaging_product": "whatsapp",
            "recipient_type": "individual",
            "to": destino,
            "type": "text",
            "text": {"preview_url": False, "body": mensaje},
        }

    def _send_with_ar_retry(build_fn):
        r = requests.post(url, json=build_fn(tel), headers=headers, timeout=15)
        d = r.json() if r.content else {}
        err_o = d.get("error") or {}
        # En Argentina, Meta sandbox a veces registra 54+area+num (sin el 9) en la lista permitida
        if r.status_code >= 400 and err_o.get("code") == 131030 and tel.startswith("549"):
            alt_tel = "54" + tel[3:]
            r_alt = requests.post(url, json=build_fn(alt_tel), headers=headers, timeout=15)
            d_alt = r_alt.json() if r_alt.content else {}
            err_alt = d_alt.get("error") or {}
            if 200 <= r_alt.status_code < 300:
                return r_alt, d_alt, {}
            if err_alt.get("code") != 131030:
                return r_alt, d_alt, err_alt
        return r, d, err_o

    try:
        # Si hay plantilla configurada, intentamos primero con plantilla (llega incluso fuera de ventana 24h)
        if template_name:
            params_efectivos = template_params if template_params else [mensaje]
            resp, data, err_obj = _send_with_ar_retry(lambda dest: _build_template_payload(dest, params_efectivos))
            # Si la plantilla todavia esta pendiente o no coincide, hacemos fallback automatico a texto libre
            if resp.status_code >= 400 and err_obj.get("code") in (132000, 132001, 132005, 132007, 132012, 132015, 132016):
                resp, data, err_obj = _send_with_ar_retry(_build_text_payload)
        else:
            resp, data, err_obj = _send_with_ar_retry(_build_text_payload)

        if 200 <= resp.status_code < 300:
            msg_id = (data.get("messages") or [{}])[0].get("id")
            return {
                "ok": True,
                "simulado": False,
                "estado": "Enviada",
                "proveedor": "meta_cloud_api",
                "referencia": msg_id,
                "error": None,
                "wa_link": wa_link,
            }
        err_msg = err_obj.get("message") or f"HTTP {resp.status_code}"
        es_auth_err = (
            resp.status_code == 401
            or err_obj.get("code") == 190
            or "authentication" in err_msg.lower()
            or "session has expired" in err_msg.lower()
        )
        if es_auth_err:
            err_msg = (
                "Token de WhatsApp Meta API vencido o inválido (expira cada 24 hs si es temporal). "
                "Actualizá WHATSAPP_ACCESS_TOKEN en .env y reiniciá el backend, o usá el enlace directo 'Abrir WhatsApp'."
            )
            _META_TOKEN_CACHE.update({
                "token": access_token,
                "checked_at": time.time(),
                "valido": False,
                "error": err_msg,
            })
        return {
            "ok": False,
            "simulado": False,
            "token_expirado": es_auth_err,
            "estado": "Error",
            "proveedor": "meta_cloud_api",
            "referencia": None,
            "error": err_msg[:250],
            "wa_link": wa_link,
        }
    except Exception as exc:
        return {
            "ok": False,
            "simulado": False,
            "estado": "Error",
            "proveedor": "meta_cloud_api",
            "referencia": None,
            "error": str(exc)[:240],
            "wa_link": wa_link,
        }


def enviar_email_smtp(destinatario: str, asunto: str, cuerpo: str) -> dict:
    if not destinatario:
        return {
            "ok": False,
            "estado": "Error",
            "proveedor": "smtp",
            "error": "El destinatario no posee correo electrónico.",
        }

    smtp_host = os.getenv("SMTP_HOST", "").strip()
    smtp_port = int(os.getenv("SMTP_PORT", "587") or 587)
    smtp_user = os.getenv("SMTP_USER", "").strip()
    smtp_password = os.getenv("SMTP_PASSWORD", "").strip()
    smtp_from = os.getenv("SMTP_FROM", smtp_user or "consejo.sistemas@frt.utn.edu.ar").strip()
    use_tls = os.getenv("SMTP_USE_TLS", "true").lower() in ("1", "true", "yes")

    if not smtp_host or not smtp_user or not smtp_password:
        return {
            "ok": True,
            "simulado": True,
            "estado": "Simulado (sin SMTP configurado)",
            "proveedor": "smtp_simulado",
            "error": None,
        }

    try:
        msg = EmailMessage()
        msg["Subject"] = asunto
        msg["From"] = smtp_from
        msg["To"] = destinatario
        msg.set_content(cuerpo)

        with smtplib.SMTP(smtp_host, smtp_port, timeout=15) as server:
            if use_tls:
                server.starttls()
            server.login(smtp_user, smtp_password)
            server.send_message(msg)

        return {
            "ok": True,
            "simulado": False,
            "estado": "Enviada",
            "proveedor": "smtp",
            "error": None,
        }
    except Exception as exc:
        return {
            "ok": False,
            "simulado": False,
            "estado": "Error",
            "proveedor": "smtp",
            "error": str(exc)[:240],
        }


def registrar_y_enviar_notificacion(
    usuario: dict,
    asunto: str,
    contenido: str,
    canales=("email", "whatsapp"),
    id_citacion=None,
    template_params=None,
) -> list:
    """Persiste cada envío por canal en la tabla `notificacion` y retorna resultados + enlaces wa.me."""
    resultados = []
    hoy = date.today().isoformat()
    uid = usuario.get("ID_Usuario")
    nombre_completo = f"{usuario.get('nombre', '')} {usuario.get('apellido', '')}".strip()

    for canal in canales:
        canal_norm = canal.lower().strip()
        if canal_norm in ("whatsapp", "wsp", "wa"):
            res = enviar_whatsapp_meta(usuario.get("celular"), contenido, template_params=template_params)
            dest = normalizar_telefono_ar(usuario.get("celular")) or usuario.get("celular") or nombre_completo
            canal_db = "WhatsApp"
        elif canal_norm in ("email", "correo", "mail"):
            res = enviar_email_smtp(usuario.get("mail"), asunto, contenido)
            dest = usuario.get("mail") or nombre_completo
            canal_db = "Email"
        else:
            continue

        notif_id = execute(
            """
            INSERT INTO notificacion
              (ID_Citacion, ID_Usuario, destinatario, asunto, contenido, fechaEnvio, canal, proveedor, referenciaExterna, estado, errorDetalle)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                id_citacion,
                uid,
                dest,
                asunto,
                contenido,
                hoy,
                canal_db,
                res.get("proveedor"),
                res.get("referencia"),
                res.get("estado"),
                res.get("error"),
            ),
        )
        resultados.append({
            "ID_Notificacion": notif_id,
            "ID_Usuario": uid,
            "nombre": nombre_completo,
            "canal": canal_db,
            "destinatario": dest,
            **res,
        })
    return resultados


def notificar_roles(roles, asunto: str, contenido: str, canales=("email", "whatsapp")) -> list:
    if not roles:
        return []
    placeholders = ",".join(["%s"] * len(roles))
    usuarios = query(
        f"SELECT * FROM usuario WHERE LOWER(rol) IN ({placeholders}) AND estado = 'Activo'",
        tuple(r.lower() for r in roles),
    )
    todos = []
    for u in usuarios:
        todos.extend(registrar_y_enviar_notificacion(u, asunto, contenido, canales=canales))
    return todos
