from datetime import date, datetime
from flask import g, jsonify, request
from app.config.db import execute, query
from app.services.audit_service import registrar_auditoria
from app.services.auth_service import roles_required, token_required
from app.services.consejo_rules_service import (
    consejero_en_licencia,
    registrar_historial_expediente,
)
from app.services.validation_service import FieldValidator, ValidationError, parse_query_int


def _sesion_de_tema(id_tema: int):
    return query(
        """
        SELECT r.* FROM tema t
        LEFT JOIN temarioprovisorio tp ON tp.ID_TemarioProvisorio = t.ID_TemarioProvisorio
        LEFT JOIN reunion r ON r.ID_Reunion = tp.ID_Reunion
        WHERE t.ID_Tema = %s
        """,
        (id_tema,),
        one=True,
    )


def _calcular_resumen_tema(id_tema: int) -> dict:
    votos = query("SELECT voto FROM votacion WHERE ID_Tema = %s", (id_tema,))
    favor = sum(1 for v in votos if v["voto"] == "favor")
    contra = sum(1 for v in votos if v["voto"] == "contra")
    abstencion = sum(1 for v in votos if v["voto"] == "abstencion")
    total = len(votos)
    if favor > contra:
        resultado = "Aprobado"
    elif contra > favor:
        resultado = "Rechazado"
    elif total > 0:
        resultado = "Empate"
    else:
        resultado = "Sin votos"
    return {
        "ID_Tema": id_tema,
        "votos_favor": favor,
        "votos_contra": contra,
        "votos_abstencion": abstencion,
        "total_votos": total,
        "resultado": resultado,
    }


@roles_required("administrador", "director", "secretaria", "consejero")
def crear_votacion():
    try:
        v = FieldValidator(request.get_json(silent=True) or {})
        id_tema = v.integer("ID_Tema", "Tema", required=True, min_val=1)
        id_consejero = v.integer("ID_Consejero", "Consejero", min_val=1)
        id_reunion_in = v.integer("ID_Reunion", "Reunión", min_val=1)
        voto = v.enum("voto", "Sentido del voto", ("favor", "contra", "abstencion"), required=True, case_insensitive=True)
        fecha = v.iso_date("fecha", "Fecha", default=date.today().isoformat())
        v.raise_if_errors()

        # Seguridad RF-VOT-01: un usuario con rol 'consejero' SOLO puede emitir su propio voto
        if (g.current_user.get("rol") or "").lower() == "consejero":
            c_prop = query("SELECT ID_Consejero FROM consejero WHERE ID_Usuario = %s", (g.current_user["ID_Usuario"],), one=True)
            if not c_prop:
                return jsonify({"error": "Su usuario no está vinculado a un perfil de consejero habilitado."}), 403
            if id_consejero and int(id_consejero) != int(c_prop["ID_Consejero"]):
                return jsonify({"error": "Un consejero no puede emitir votos en nombre de otro consejero."}), 403
            id_consejero = c_prop["ID_Consejero"]

        if not id_consejero:
            return jsonify({"error": "Debe seleccionar un consejero para registrar el voto.", "campos": {"ID_Consejero": "Obligatorio."}}), 400

        tema = query("SELECT * FROM tema WHERE ID_Tema = %s", (id_tema,), one=True)
        if not tema:
            return jsonify({"error": "Tema no encontrado."}), 404

        reunion = _sesion_de_tema(id_tema)
        id_reunion = id_reunion_in or (reunion.get("ID_Reunion") if reunion else None)
        if reunion and reunion.get("estado") == "Cerrada":
            return jsonify({"error": "La reunión está cerrada; no se pueden emitir ni modificar votos."}), 409

        # Verificar habilitación y presencia del consejero (RF-VOT-01 / Art. 32)
        cons = query(
            "SELECT c.*, u.estado FROM consejero c JOIN usuario u ON u.ID_Usuario = c.ID_Usuario WHERE c.ID_Consejero = %s",
            (id_consejero,),
            one=True,
        )
        if not cons:
            return jsonify({"error": "Consejero no encontrado."}), 404
        if cons.get("estado") != "Activo" or consejero_en_licencia(id_consejero):
            return jsonify({"error": "Solo consejeros activos sin licencia pueden votar."}), 403

        if id_reunion:
            asist_reunion = query("SELECT ID_Asistencia, estado FROM asistencia WHERE ID_Reunion = %s AND ID_Consejero = %s", (id_reunion, id_consejero), one=True)
            if not asist_reunion or asist_reunion.get("estado") != "presente":
                return jsonify({
                    "error": "Solo pueden votar consejeros registrados como 'presente' en la sesión (RF-VOT-01). Registre la asistencia primero."
                }), 403

        ya = query("SELECT * FROM votacion WHERE ID_Consejero = %s AND ID_Tema = %s", (id_consejero, id_tema), one=True)
        if ya:
            if ya.get("cerrada"):
                return jsonify({"error": "La votación ya fue cerrada."}), 409
            execute(
                "UPDATE votacion SET voto = %s, fecha = %s, modificadaPor = %s, fechaModificacion = %s WHERE ID_Votacion = %s",
                (voto, fecha, g.current_user["ID_Usuario"], datetime.now().strftime("%Y-%m-%d %H:%M:%S"), ya["ID_Votacion"]),
            )
            vid = ya["ID_Votacion"]
            msg = "Voto actualizado correctamente"
        else:
            vid = execute(
                "INSERT INTO votacion (ID_Consejero, ID_Tema, ID_Reunion, voto, fecha, cerrada) VALUES (%s, %s, %s, %s, %s, 0)",
                (id_consejero, id_tema, id_reunion, voto, fecha),
            )
            msg = "Voto registrado correctamente"

        resumen = _calcular_resumen_tema(id_tema)
        registrar_auditoria("REGISTRAR_VOTO", "votacion", vid, {"ID_Tema": id_tema, "ID_Consejero": id_consejero, "voto": voto})
        return jsonify({"mensaje": msg, "ID_Votacion": vid, "resumen": resumen}), 201
    except ValidationError:
        raise
    except Exception as e:
        return jsonify({"error": f"Error al registrar votación: {str(e)}"}), 500


@roles_required("administrador", "director", "secretaria")
def cerrar_votacion_tema(id_tema):
    """
    RF-VOT-02 / RF-VOT-04 / RF-DISP-01 / RF-DISP-08:
    Calcula mayoría simple, guarda resultado en tema, actualiza expediente vinculado y genera Disposición borrador si se aprueba.
    """
    try:
        tema = query("SELECT * FROM tema WHERE ID_Tema = %s", (id_tema,), one=True)
        if not tema:
            return jsonify({"error": "Tema no encontrado."}), 404

        resumen = _calcular_resumen_tema(int(id_tema))
        if resumen["total_votos"] == 0:
            return jsonify({"error": "No hay votos registrados para cerrar este tema."}), 400

        resultado = resumen["resultado"]
        hoy = date.today().isoformat()
        execute(
            "UPDATE votacion SET cerrada = 1, modificadaPor = %s, fechaModificacion = %s WHERE ID_Tema = %s",
            (g.current_user["ID_Usuario"], datetime.now().strftime("%Y-%m-%d %H:%M:%S"), id_tema),
        )
        execute(
            "UPDATE tema SET estado = 'Tratado', resultadoVotacion = %s, fechaTratamiento = %s WHERE ID_Tema = %s",
            (resultado, hoy, id_tema),
        )

        # Actualizar expediente asociado si existe
        id_exp = tema.get("ID_Expediente")
        if id_exp:
            exp = query("SELECT * FROM expediente WHERE ID_Expediente = %s", (id_exp,), one=True)
            if exp:
                nuevo_est = "Aprobado" if resultado == "Aprobado" else ("Rechazado" if resultado == "Rechazado" else exp.get("estado"))
                execute(
                    "UPDATE expediente SET estado = %s, fechaTratamiento = %s WHERE ID_Expediente = %s",
                    (nuevo_est, hoy, id_exp),
                )
                if nuevo_est != exp.get("estado"):
                    registrar_historial_expediente(
                        id_exp,
                        exp.get("estado"),
                        nuevo_est,
                        motivo=f"Votación en Consejo: {resultado} ({resumen['votos_favor']}F/{resumen['votos_contra']}C/{resumen['votos_abstencion']}A)",
                        usuario=g.current_user,
                    )

        # RF-DISP-01 / RF-DISP-08: Disposición en Borrador con numeración correlativa independiente por tipo y año
        id_disp = None
        if resultado == "Aprobado":
            reunion = _sesion_de_tema(int(id_tema))
            id_acta = None
            if reunion:
                acta = query("SELECT ID_Acta FROM acta WHERE ID_Reunion = %s LIMIT 1", (reunion["ID_Reunion"],), one=True)
                id_acta = acta["ID_Acta"] if acta else None
            anio = date.today().year
            max_d = query(
                "SELECT COALESCE(MAX(numero), 0) AS mx FROM disposicion WHERE anio = %s AND tipo = 'Consejo'",
                (anio,),
                one=True,
            )
            next_num = int((max_d or {}).get("mx") or 0) + 1
            id_disp = execute(
                """
                INSERT INTO disposicion (ID_Acta, ID_Tema, numero, anio, tipo, fecha, resumen, descripcion, estado)
                VALUES (%s, %s, %s, %s, 'Consejo', %s, %s, %s, 'Borrador')
                """,
                (
                    id_acta,
                    id_tema,
                    next_num,
                    anio,
                    hoy,
                    f"Disposición generada por aprobación del tema #{id_tema}",
                    f"El Consejo Departamental de Sistemas (UTN-FRT) resuelve APROBAR el tema: {tema.get('descripcion')}. Resultado votación: {resumen['votos_favor']} a favor, {resumen['votos_contra']} en contra, {resumen['votos_abstencion']} abstenciones.",
                ),
            )

        registrar_auditoria("CERRAR_VOTACION", "tema", id_tema, {"resumen": resumen, "ID_Disposicion": id_disp})
        return jsonify({
            "mensaje": f"Votación cerrada: {resultado}.",
            "resumen": resumen,
            "ID_Disposicion": id_disp,
        }), 200
    except Exception as e:
        return jsonify({"error": f"Error al cerrar votación: {str(e)}"}), 500


@token_required
def obtener_votaciones():
    try:
        id_tema = parse_query_int(request.args.get("ID_Tema"), "ID_Tema", min_val=1)
        id_reunion = parse_query_int(request.args.get("ID_Reunion"), "ID_Reunion", min_val=1)
        sql = """
            SELECT v.*, u.nombre, u.apellido, u.claustro, t.descripcion AS tema_descripcion, t.resultadoVotacion
            FROM votacion v
            JOIN consejero c ON c.ID_Consejero = v.ID_Consejero
            JOIN usuario u ON u.ID_Usuario = c.ID_Usuario
            JOIN tema t ON t.ID_Tema = v.ID_Tema
            WHERE 1=1
        """
        params = []
        if id_tema:
            sql += " AND v.ID_Tema = %s"
            params.append(id_tema)
        if id_reunion:
            sql += " AND v.ID_Reunion = %s"
            params.append(id_reunion)
        sql += " ORDER BY v.ID_Votacion DESC"
        rows = query(sql, tuple(params))
        for r in rows:
            if r.get("fecha"):
                r["fecha"] = str(r["fecha"])
            r["cerrada"] = bool(r.get("cerrada"))
        return jsonify(rows), 200
    except ValidationError:
        raise
    except Exception as e:
        return jsonify({"error": f"Error al obtener votaciones: {str(e)}"}), 500


@token_required
def obtener_votacion_por_id(id):
    row = query("SELECT * FROM votacion WHERE ID_Votacion = %s", (id,), one=True)
    if not row:
        return jsonify({"error": "Votación no encontrada"}), 404
    return jsonify(row), 200


@token_required
def obtener_resultados_por_tema(id_tema):
    res = _calcular_resumen_tema(int(id_tema))
    votos_det = query(
        """
        SELECT v.*, u.nombre, u.apellido, u.claustro
        FROM votacion v
        JOIN consejero c ON c.ID_Consejero = v.ID_Consejero
        JOIN usuario u ON u.ID_Usuario = c.ID_Usuario
        WHERE v.ID_Tema = %s
        ORDER BY u.apellido ASC
        """,
        (id_tema,),
    )
    res["detalle_votos"] = votos_det
    return jsonify(res), 200


@roles_required("administrador", "director", "secretaria")
def actualizar_votacion(id):
    existente = query("SELECT * FROM votacion WHERE ID_Votacion = %s", (id,), one=True)
    if not existente:
        return jsonify({"error": "Votación no encontrada"}), 404
    reunion = _sesion_de_tema(existente["ID_Tema"])
    if reunion and reunion.get("estado") == "Cerrada":
        return jsonify({"error": "No se puede modificar el voto porque la sesión está cerrada."}), 409

    v = FieldValidator(request.get_json(silent=True) or {})
    voto = v.enum("voto", "Sentido del voto", ("favor", "contra", "abstencion"), default=existente["voto"], case_insensitive=True)
    v.raise_if_errors()

    execute(
        "UPDATE votacion SET voto = %s, modificadaPor = %s, fechaModificacion = %s WHERE ID_Votacion = %s",
        (voto, g.current_user["ID_Usuario"], datetime.now().strftime("%Y-%m-%d %H:%M:%S"), id),
    )
    registrar_auditoria("MODIFICAR_VOTO", "votacion", id, {"voto": voto})
    return jsonify({"mensaje": "Voto actualizado", "resumen": _calcular_resumen_tema(existente["ID_Tema"])}), 200


@roles_required("administrador", "director", "secretaria")
def eliminar_votacion(id):
    existente = query("SELECT * FROM votacion WHERE ID_Votacion = %s", (id,), one=True)
    if not existente:
        return jsonify({"error": "Votación no encontrada"}), 404
    reunion = _sesion_de_tema(existente["ID_Tema"])
    if reunion and reunion.get("estado") == "Cerrada":
        return jsonify({"error": "No se puede eliminar un voto de una sesión ya cerrada (RF-VOT-03)."}), 409

    body = request.get_json(silent=True) or {}
    motivo = (body.get("motivo") or request.args.get("motivo") or "Eliminación de voto previa al cierre").strip()[:255]
    execute("DELETE FROM votacion WHERE ID_Votacion = %s", (id,))
    registrar_auditoria("ELIMINAR_VOTO", "votacion", id, {"ID_Tema": existente["ID_Tema"], "motivo": motivo})
    return jsonify({"mensaje": "Voto eliminado correctamente"}), 200
