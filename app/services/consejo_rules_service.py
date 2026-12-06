from datetime import date
from app.config.db import execute, query
from app.services.audit_service import obtener_parametro, registrar_auditoria
from app.services.notification_service import notificar_roles, registrar_y_enviar_notificacion


def consejero_en_licencia(id_consejero: int, fecha_ref: date = None) -> bool:
    fecha_ref = fecha_ref or date.today()
    row = query(
        """
        SELECT 1 FROM licencia
        WHERE ID_Consejero = %s
          AND estado = 'Activa'
          AND fechaInicio <= %s
          AND fechaFin >= %s
        LIMIT 1
        """,
        (id_consejero, fecha_ref.isoformat(), fecha_ref.isoformat()),
        one=True,
    )
    return row is not None


def estado_efectivo_usuario(usuario_row: dict, id_consejero: int = None) -> str:
    estado = usuario_row.get("estado") or "Activo"
    if estado in ("Baja", "Bloqueado", "Inactivo"):
        return estado
    if id_consejero and consejero_en_licencia(id_consejero):
        return "Con licencia"
    return estado


def recalcular_asistencia_y_bajas(id_consejero: int, anio: int = None, usuario_actor=None) -> dict:
    """
    Recalcula faltas consecutivas y alternadas en el año para un consejero:
    - Excluye ausencias durante licencias activas (RF-US-06).
    - Avisa al Director/Secretaría al alcanzar umbral preventivo (2 consec. o 4 alt., configurable).
    - Da de baja automática y promueve suplente del mismo claustro al alcanzar 3 consec. o 5 alt. (RF-US-08, RF-US-10, CU-02).
    """
    anio = anio or date.today().year
    c_row = query(
        """
        SELECT c.*, u.ID_Usuario, u.nombre, u.apellido, u.mail, u.celular, u.claustro, u.tipo, u.rol, u.estado AS usuario_estado
        FROM consejero c
        JOIN usuario u ON u.ID_Usuario = c.ID_Usuario
        WHERE c.ID_Consejero = %s
        """,
        (id_consejero,),
        one=True,
    )
    if not c_row:
        return {"error": "Consejero no encontrado"}

    asistencias = query(
        """
        SELECT a.ID_Asistencia, a.estado, COALESCE(r.fecha, a.fecha) AS fecha_efectiva
        FROM asistencia a
        LEFT JOIN reunion r ON r.ID_Reunion = a.ID_Reunion
        WHERE a.ID_Consejero = %s
          AND YEAR(COALESCE(r.fecha, a.fecha)) = %s
        ORDER BY COALESCE(r.fecha, a.fecha) ASC, a.ID_Asistencia ASC
        """,
        (id_consejero, anio),
    )

    faltas_alt = 0
    racha_actual = 0
    max_consec = 0

    for reg in asistencias:
        f_ef = reg.get("fecha_efectiva")
        if hasattr(f_ef, "date"):
            f_ef = f_ef.date()
        estado_a = (reg.get("estado") or "").lower()
        if estado_a == "ausente":
            if f_ef and consejero_en_licencia(id_consejero, f_ef):
                # Ausencia justificada por licencia vigente: no corta ni suma falta injustificada
                continue
            faltas_alt += 1
            racha_actual += 1
            if racha_actual > max_consec:
                max_consec = racha_actual
        elif estado_a == "presente":
            racha_actual = 0

    execute(
        "UPDATE consejero SET faltasAlternas = %s, faltasConsecutivas = %s WHERE ID_Consejero = %s",
        (faltas_alt, max_consec, id_consejero),
    )

    lim_consec = obtener_parametro("faltas_consecutivas_baja", 3)
    lim_alt = obtener_parametro("faltas_alternadas_baja", 5)
    aviso_consec = obtener_parametro("faltas_consecutivas_aviso", 2)
    aviso_alt = obtener_parametro("faltas_alternadas_aviso", 4)

    nombre_full = f"{c_row['nombre']} {c_row['apellido']}".strip()
    resultado = {
        "ID_Consejero": id_consejero,
        "nombre": nombre_full,
        "faltasConsecutivas": max_consec,
        "faltasAlternadas": faltas_alt,
        "baja_automatica": False,
        "suplente_activado": None,
        "aviso_enviado": False,
    }

    # Evaluar Baja Reglamentaria (3 consecutivas o 5 alternadas en el año)
    alcanza_baja = (
        c_row.get("tipo") == "titular"
        and c_row.get("usuario_estado") != "Baja"
        and (max_consec >= lim_consec or faltas_alt >= lim_alt)
    )

    if alcanza_baja:
        hoy = date.today().isoformat()
        motivo = (
            f"Baja automática reglamentaria (art. 12 Reglamento Interno UTN): "
            f"{max_consec} faltas injustificadas consecutivas / {faltas_alt} alternadas en {anio}."
        )
        execute(
            "UPDATE usuario SET estado = 'Baja' WHERE ID_Usuario = %s",
            (c_row["ID_Usuario"],),
        )
        execute(
            "UPDATE consejero SET fechaBaja = %s, motivoBaja = %s WHERE ID_Consejero = %s",
            (hoy, motivo, id_consejero),
        )
        resultado["baja_automatica"] = True

        # Buscar suplente disponible del mismo claustro (RF-US-10)
        suplente = query(
            """
            SELECT c.*, u.ID_Usuario, u.nombre, u.apellido, u.mail, u.celular, u.claustro, u.tipo, u.rol, u.estado
            FROM consejero c
            JOIN usuario u ON u.ID_Usuario = c.ID_Usuario
            WHERE LOWER(u.claustro) = LOWER(%s)
              AND u.tipo = 'suplente'
              AND u.estado IN ('Activo', 'Inactivo')
              AND c.mandatoCerrado = 0
              AND c.fechaBaja IS NULL
            ORDER BY c.ID_Consejero ASC
            LIMIT 1
            """,
            (c_row["claustro"],),
            one=True,
        )

        suplente_txt = "No se encontró suplente disponible en el mismo claustro."
        if suplente:
            execute(
                "UPDATE usuario SET estado = 'Activo', tipo = 'titular' WHERE ID_Usuario = %s",
                (suplente["ID_Usuario"],),
            )
            sup_nombre = f"{suplente['nombre']} {suplente['apellido']}".strip()
            resultado["suplente_activado"] = {
                "ID_Consejero": suplente["ID_Consejero"],
                "ID_Usuario": suplente["ID_Usuario"],
                "nombre": sup_nombre,
                "claustro": suplente["claustro"],
            }
            suplente_txt = f"Se habilitó automáticamente como titular al suplente {sup_nombre} (claustro {suplente['claustro']})."
            registrar_y_enviar_notificacion(
                suplente,
                "Habilitación como Consejero Titular — UTN FRT",
                f"Estimado/a {sup_nombre}, ante la baja de {nombre_full}, usted fue habilitado automáticamente como Consejero Titular del Consejo Departamental de Sistemas (UTN-FRT).",
            )

        msg_baja = (
            f"BAJA AUTOMÁTICA DE CONSEJERO (UTN-FRT): {nombre_full} (Claustro {c_row['claustro']}) "
            f"acumuló {max_consec} faltas consecutivas y {faltas_alt} alternadas en {anio}. {suplente_txt}"
        )
        notificar_roles(["director", "secretaria"], "Baja automática de consejero — Consejo Departamental UTN-FRT", msg_baja)
        registrar_auditoria("BAJA_AUTOMATICA", "consejero", id_consejero, msg_baja, usuario=usuario_actor)
        resultado["aviso_enviado"] = True
    elif c_row.get("usuario_estado") != "Baja" and (max_consec >= aviso_consec or faltas_alt >= aviso_alt):
        msg_aviso = (
            f"ALERTA PREVENTIVA DE INASISTENCIAS (UTN-FRT): {nombre_full} (Claustro {c_row['claustro']}) "
            f"registra {max_consec} faltas consecutivas y {faltas_alt} alternadas (límite reglamentario: {lim_consec} consec. / {lim_alt} alt.)."
        )
        notificar_roles(["director", "secretaria"], "Alerta de inasistencias de consejero", msg_aviso)
        resultado["aviso_enviado"] = True

    return resultado


def registrar_historial_expediente(
    id_expediente: int,
    estado_anterior: str,
    estado_nuevo: str,
    motivo: str = None,
    usuario: dict = None,
):
    uid = usuario.get("ID_Usuario") if isinstance(usuario, dict) else None
    uname = (
        f"{usuario.get('nombre', '')} {usuario.get('apellido', '')}".strip()
        if isinstance(usuario, dict)
        else "Sistema"
    )
    execute(
        """
        INSERT INTO expediente_historial (ID_Expediente, estadoAnterior, estadoNuevo, motivo, usuarioId, usuarioNombre)
        VALUES (%s, %s, %s, %s, %s, %s)
        """,
        (id_expediente, estado_anterior, estado_nuevo, motivo, uid, uname),
    )
