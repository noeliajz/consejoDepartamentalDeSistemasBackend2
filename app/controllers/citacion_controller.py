from datetime import date
from flask import g, jsonify, request
from app.config.db import execute, query
from app.services.audit_service import obtener_parametro, registrar_auditoria
from app.services.auth_service import roles_required, token_required
from app.services.consejo_rules_service import consejero_en_licencia
from app.services.notification_service import (
    calcular_dias_habiles,
    registrar_y_enviar_notificacion,
)
from app.services.validation_service import FieldValidator, ValidationError, parse_query_int

CANALES_VALIDOS = {"whatsapp", "email", "correo", "mail", "wsp", "wa"}


def _validar_canales(raw_canales, default=("email", "whatsapp")):
    if not raw_canales:
        return list(default)
    if isinstance(raw_canales, str):
        raw_canales = [raw_canales]
    if not isinstance(raw_canales, list):
        raise ValidationError("El campo 'canales' debe ser una lista de canales válidos ('whatsapp', 'email').", fields={"canales": "Formato inválido."})
    validos = []
    for c in raw_canales:
        cn = str(c).strip().lower()
        if cn not in CANALES_VALIDOS:
            raise ValidationError(f"Canal de envío inválido: '{c}'. Use 'whatsapp' o 'email'.", fields={"canales": "Canal no soportado."})
        validos.append(cn)
    if not validos:
        raise ValidationError("Debe seleccionar al menos un canal de envío.", fields={"canales": "Seleccione al menos un canal."})
    return validos


@roles_required("administrador", "director", "secretaria")
def crear_citacion():
    try:
        data = request.get_json(silent=True) or {}
        v = FieldValidator(data)
        id_consejero = v.integer("ID_Consejero", "Consejero", required=True, min_val=1)
        id_reunion = v.integer("ID_Reunion", "Reunión", required=True, min_val=1)
        mensaje_in = v.string("mensaje", "Mensaje", max_len=2000)
        forzar = v.boolean("forzar", "Permitir envío excepcional", default=False)
        v.raise_if_errors()
        canales = _validar_canales(data.get("canales") or data.get("canal"), default=("whatsapp",))

        reunion = query("SELECT * FROM reunion WHERE ID_Reunion = %s", (id_reunion,), one=True)
        cons = query(
            "SELECT c.*, u.ID_Usuario, u.nombre, u.apellido, u.mail, u.celular, u.estado FROM consejero c JOIN usuario u ON u.ID_Usuario = c.ID_Usuario WHERE c.ID_Consejero = %s",
            (id_consejero,),
            one=True,
        )
        if not reunion or not cons:
            return jsonify({"error": "Reunión o consejero no encontrado."}), 404
        if cons.get("estado") != "Activo" or consejero_en_licencia(id_consejero):
            return jsonify({"error": "Solo se puede citar a consejeros con estado Activo y sin licencia vigente (RF-REU-05)."}), 409

        hoy = date.today()
        f_reunion = reunion["fecha"] if isinstance(reunion["fecha"], date) else date.fromisoformat(str(reunion["fecha"])[:10])
        dias_hab = calcular_dias_habiles(hoy, f_reunion)
        min_dias = obtener_parametro("dias_habiles_citacion", 5)
        if dias_hab < min_dias and reunion.get("subtipo") == "Ordinaria" and not forzar:
            return jsonify({
                "error": f"Las citaciones ordinarias requieren al menos {min_dias} días hábiles de anticipación (actual: {dias_hab}).",
                "dias_habiles": dias_hab,
                "minimo_requerido": min_dias,
            }), 400

        mensaje = mensaje_in or (
            f"UTN-FRT | Consejo Departamental de Sistemas: Se le cita a reunión {reunion.get('tipo')} ({reunion.get('subtipo')}) "
            f"para el día {f_reunion.strftime('%d/%m/%Y')} en {reunion.get('lugar')}. Por favor confirmar asistencia."
        )
        canal_str = ", ".join(canales)[:50]
        cid = execute(
            """
            INSERT INTO citacion (ID_Consejero, ID_Reunion, fechaEnvio, fechaReunion, canal, diasAnticipacion, estado, mensaje, enviadoPor)
            VALUES (%s, %s, %s, %s, %s, %s, 'Enviada', %s, %s)
            """,
            (id_consejero, id_reunion, hoy.isoformat(), f_reunion.isoformat(), canal_str, dias_hab, mensaje, g.current_user["ID_Usuario"]),
        )
        envios = registrar_y_enviar_notificacion(
            cons,
            f"Citación Sesión {reunion.get('subtipo')} ({f_reunion.strftime('%d/%m/%Y')}) — UTN FRT",
            mensaje,
            canales=canales,
            id_citacion=cid,
        )
        registrar_auditoria("CREAR_CITACION", "citacion", cid, {"ID_Reunion": id_reunion, "ID_Consejero": id_consejero, "canales": canales})
        return jsonify({"mensaje": "Citación emitida", "ID_Citacion": cid, "envios": envios}), 201
    except ValidationError:
        raise
    except Exception as e:
        return jsonify({"error": f"Error al crear citación: {str(e)}"}), 500


@roles_required("administrador", "director", "secretaria")
def convocar_consejo_reunion():
    """RF-CONS-04 / RF-REU-05 / RF-COM-03: Convoca masivamente a todos los consejeros activos (y miembros de comisión si aplica)."""
    try:
        data = request.get_json(silent=True) or {}
        v = FieldValidator(data)
        id_reunion = v.integer("ID_Reunion", "Reunión", required=True, min_val=1)
        asunto_in = v.string("asunto", "Asunto", max_len=200)
        mensaje_in = v.string("mensaje", "Mensaje", max_len=2000)
        forzar = v.boolean("forzar", "Permitir envío excepcional", default=False)
        v.raise_if_errors()
        canales = _validar_canales(data.get("canales"), default=("email", "whatsapp"))

        reunion = query("SELECT * FROM reunion WHERE ID_Reunion = %s", (id_reunion,), one=True)
        if not reunion:
            return jsonify({"error": "Reunión no encontrada"}), 404

        hoy = date.today()
        f_reunion = reunion["fecha"] if isinstance(reunion["fecha"], date) else date.fromisoformat(str(reunion["fecha"])[:10])
        dias_hab = calcular_dias_habiles(hoy, f_reunion)
        min_dias = obtener_parametro("dias_habiles_citacion", 5)
        if dias_hab < min_dias and reunion.get("subtipo") == "Ordinaria" and not forzar:
            if f_reunion < hoy:
                msg_err = (
                    f"La reunión seleccionada ya pasó ({f_reunion.strftime('%d/%m/%Y')}; 0 días hábiles, "
                    f"mínimo reglamentario: {min_dias}). Marcá 'Permitir envío excepcional' o elegí una reunión futura."
                )
            else:
                msg_err = (
                    f"Anticipación insuficiente ({dias_hab} días hábiles; mínimo reglamentario: {min_dias}). "
                    f"Marcá 'Permitir envío excepcional' para convocar de todos modos."
                )
            return jsonify({
                "error": msg_err,
                "dias_habiles": dias_hab,
                "minimo_requerido": min_dias,
                "requiere_forzar": True,
                "fecha_pasada": f_reunion < hoy,
            }), 400

        if reunion.get("tipo") == "Comision" and reunion.get("ID_Comision"):
            candidatos = query(
                """
                SELECT c.*, u.ID_Usuario, u.nombre, u.apellido, u.mail, u.celular, u.estado, u.claustro, u.tipo
                FROM comisionconsejero cc
                JOIN consejero c ON c.ID_Consejero = cc.ID_Consejero
                JOIN usuario u ON u.ID_Usuario = c.ID_Usuario
                WHERE cc.ID_Comision = %s AND u.estado = 'Activo' AND cc.esOyente = 0
                """,
                (reunion["ID_Comision"],),
            )
        else:
            candidatos = query(
                """
                SELECT c.*, u.ID_Usuario, u.nombre, u.apellido, u.mail, u.celular, u.estado, u.claustro, u.tipo
                FROM consejero c
                JOIN usuario u ON u.ID_Usuario = c.ID_Usuario
                WHERE u.estado = 'Activo' AND u.tipo = 'titular' AND c.mandatoCerrado = 0
                """
            )

        activos_sin_lic = [c for c in candidatos if not consejero_en_licencia(c["ID_Consejero"], f_reunion)]
        if not activos_sin_lic:
            return jsonify({"error": "No hay consejeros activos disponibles para convocar."}), 400

        mensaje = mensaje_in or (
            f"UTN-FRT | Consejo Departamental de Sistemas: Se le convoca a reunión {reunion.get('tipo')} ({reunion.get('subtipo')}) "
            f"el día {f_reunion.strftime('%d/%m/%Y')} en {reunion.get('lugar')}."
        )
        asunto = asunto_in or f"Citación Sesión {reunion.get('subtipo')} ({f_reunion.strftime('%d/%m/%Y')}) — UTN FRT"

        detalle = []
        canal_str = ", ".join(canales)[:50]
        for cons in activos_sin_lic:
            cid = execute(
                """
                INSERT INTO citacion (ID_Consejero, ID_Reunion, fechaEnvio, fechaReunion, canal, diasAnticipacion, estado, mensaje, enviadoPor)
                VALUES (%s, %s, %s, %s, %s, %s, 'Enviada', %s, %s)
                """,
                (cons["ID_Consejero"], id_reunion, hoy.isoformat(), f_reunion.isoformat(), canal_str, dias_hab, mensaje, g.current_user["ID_Usuario"]),
            )
            envios = registrar_y_enviar_notificacion(cons, asunto, mensaje, canales=canales, id_citacion=cid)
            detalle.append({
                "ID_Citacion": cid,
                "ID_Consejero": cons["ID_Consejero"],
                "nombre": f"{cons['nombre']} {cons['apellido']}".strip(),
                "envios": envios,
            })

        registrar_auditoria("CONVOCAR_REUNION", "reunion", id_reunion, f"Convocados {len(activos_sin_lic)} consejeros por {canal_str}")
        return jsonify({
            "mensaje": f"Se convocó a {len(activos_sin_lic)} consejeros activos.",
            "dias_habiles": dias_hab,
            "total_convocados": len(activos_sin_lic),
            "detalle": detalle,
        }), 201
    except ValidationError:
        raise
    except Exception as e:
        return jsonify({"error": f"Error al convocar reunión: {str(e)}"}), 500


@token_required
def obtener_citaciones():
    id_reunion = parse_query_int(request.args.get("ID_Reunion"), "ID_Reunion", min_val=1)
    sql = """
        SELECT ci.*, u.nombre, u.apellido, u.mail, u.celular, r.tipo AS reunion_tipo, r.subtipo AS reunion_subtipo, r.lugar
        FROM citacion ci
        JOIN consejero c ON c.ID_Consejero = ci.ID_Consejero
        JOIN usuario u ON u.ID_Usuario = c.ID_Usuario
        JOIN reunion r ON r.ID_Reunion = ci.ID_Reunion
        WHERE 1=1
    """
    params = []
    if id_reunion:
        sql += " AND ci.ID_Reunion = %s"
        params.append(id_reunion)
    sql += " ORDER BY ci.ID_Citacion DESC"
    return jsonify(query(sql, tuple(params))), 200


@token_required
def obtener_citacion_por_id(id):
    row = query("SELECT * FROM citacion WHERE ID_Citacion = %s", (id,), one=True)
    if not row:
        return jsonify({"error": "Citación no encontrada"}), 404
    return jsonify(row), 200


@roles_required("administrador", "secretaria")
def actualizar_citacion(id):
    existente = query("SELECT * FROM citacion WHERE ID_Citacion = %s", (id,), one=True)
    if not existente:
        return jsonify({"error": "Citación no encontrada"}), 404
    data = request.get_json(silent=True) or {}
    v = FieldValidator(data)
    canal = v.string("canal", "Canal", max_len=50) if "canal" in data else existente["canal"]
    estado = v.enum("estado", "Estado", ("Pendiente", "Enviada", "Parcial", "Error")) if "estado" in data else existente.get("estado", "Enviada")
    mensaje = v.string("mensaje", "Mensaje", max_len=2000) if "mensaje" in data else existente.get("mensaje")
    v.raise_if_errors()

    execute("UPDATE citacion SET canal = %s, estado = %s, mensaje = %s WHERE ID_Citacion = %s", (canal, estado, mensaje, id))
    return obtener_citacion_por_id(id)


@roles_required("administrador", "secretaria")
def eliminar_citacion(id):
    existente = query("SELECT * FROM citacion WHERE ID_Citacion = %s", (id,), one=True)
    if not existente:
        return jsonify({"error": "Citación no encontrada"}), 404
    execute("DELETE FROM citacion WHERE ID_Citacion = %s", (id,))
    return jsonify({"mensaje": "Citación eliminada"}), 200
