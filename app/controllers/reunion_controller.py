from datetime import date, datetime
import math
from flask import g, jsonify, request
from app.config.db import execute, query
from app.services.audit_service import obtener_parametro, registrar_auditoria
from app.services.auth_service import roles_required, token_required
from app.services.consejo_rules_service import (
    consejero_en_licencia,
    recalcular_asistencia_y_bajas,
)
from app.services.notification_service import calcular_dias_habiles, notificar_roles


def _calcular_quorum_requerido() -> int:
    activos = query(
        """
        SELECT c.ID_Consejero
        FROM consejero c
        JOIN usuario u ON u.ID_Usuario = c.ID_Usuario
        WHERE u.estado = 'Activo' AND u.tipo = 'titular' AND c.mandatoCerrado = 0
        """
    )
    habilitados = [a for a in activos if not consejero_en_licencia(a["ID_Consejero"])]
    total = len(habilitados)
    return max(1, (total // 2) + 1) if total > 0 else 1


def _enriquecer_reunion(r: dict) -> dict:
    if not r:
        return {}
    item = dict(r)
    fecha_raw = item.get("fecha")
    for k in ("fecha", "horaInicio", "horaCierre"):
        if item.get(k) is not None:
            item[k] = str(item[k])
    if fecha_raw is not None:
        try:
            f_dt = fecha_raw if isinstance(fecha_raw, date) else date.fromisoformat(str(fecha_raw)[:10])
            item["dias_habiles_restantes"] = calcular_dias_habiles(date.today(), f_dt)
        except Exception:
            item["dias_habiles_restantes"] = 0
    item["quorum"] = item.get("quorumPresente")  # alias de compatibilidad
    return item


@roles_required("administrador", "director", "secretaria")
def crear_reunion():
    try:
        data = request.get_json(silent=True) or {}
        tipo = (data.get("tipo") or "Consejo").strip()
        if tipo not in ("Comision", "Consejo"):
            tipo = "Consejo"
        subtipo = (data.get("subtipo") or data.get("tipoReunion") or "Ordinaria").strip()
        if subtipo not in ("Ordinaria", "Extraordinaria"):
            subtipo = "Ordinaria"
        fecha = data.get("fecha")
        lugar = (data.get("lugar") or "Sala del Consejo Departamental UTN-FRT").strip()
        if not fecha:
            return jsonify({"error": "La fecha de la reunión es obligatoria."}), 400

        anio = int(str(fecha)[:4])
        limite_ord = obtener_parametro("limite_reuniones_ordinarias_anio", 8)
        aviso_limite = None
        if tipo == "Consejo" and subtipo == "Ordinaria":
            cnt_row = query(
                "SELECT COUNT(*) AS total FROM reunion WHERE tipo = 'Consejo' AND subtipo = 'Ordinaria' AND anioLectivo = %s",
                (anio,),
                one=True,
            )
            existentes_ord = int((cnt_row or {}).get("total") or 0)
            if existentes_ord >= limite_ord and not data.get("forzar"):
                aviso_limite = (
                    f"Se alcanzó o superó el límite anual de {limite_ord} reuniones ordinarias para {anio} "
                    f"(actuales: {existentes_ord})."
                )
                notificar_roles(
                    ["director", "secretaria"],
                    f"Límite anual de reuniones ordinarias ({anio}) — UTN-FRT",
                    aviso_limite,
                )

        quorum_req = data.get("quorumRequerido") or _calcular_quorum_requerido()
        rid = execute(
            """
            INSERT INTO reunion (ID_Comision, tipo, subtipo, estado, anioLectivo, fecha, lugar, quorumPresente, quorumRequerido, observaciones)
            VALUES (%s, %s, %s, 'Convocada', %s, %s, %s, %s, %s, %s)
            """,
            (
                data.get("ID_Comision") or None,
                tipo,
                subtipo,
                anio,
                fecha,
                lugar,
                int(data.get("quorumPresente") or 0),
                int(quorum_req),
                data.get("observaciones"),
            ),
        )

        # Crear temario provisorio automaticamente y vincular temas si se enviaron IDs
        tp_id = execute(
            "INSERT INTO temarioprovisorio (ID_Reunion, estado, fechaCreacion, descripcion) VALUES (%s, 'Provisorio', %s, %s)",
            (rid, date.today().isoformat(), data.get("descripcionTemario") or f"Orden del Día - Reunión {fecha}"),
        )
        temas_ids = data.get("temas") or data.get("temasIds") or []
        for idx, tid in enumerate(temas_ids, start=1):
            execute(
                "UPDATE tema SET ID_TemarioProvisorio = %s, orden = %s WHERE ID_Tema = %s",
                (tp_id, idx, tid),
            )

        # Si ya alcanzó el limite luego de crear, también notifica
        if tipo == "Consejo" and subtipo == "Ordinaria":
            cnt_row = query(
                "SELECT COUNT(*) AS total FROM reunion WHERE tipo = 'Consejo' AND subtipo = 'Ordinaria' AND anioLectivo = %s",
                (anio,),
                one=True,
            )
            if int((cnt_row or {}).get("total") or 0) >= limite_ord and not aviso_limite:
                aviso_limite = f"Con esta reunión se alcanzó el límite anual de {limite_ord} reuniones ordinarias en {anio}."
                notificar_roles(["director", "secretaria"], f"Límite anual de reuniones ordinarias ({anio})", aviso_limite)

        registrar_auditoria("CREAR_REUNION", "reunion", rid, {"tipo": tipo, "subtipo": subtipo, "fecha": fecha})
        return jsonify({
            "mensaje": "Reunión creada correctamente",
            "reunion": _enriquecer_reunion(query("SELECT * FROM reunion WHERE ID_Reunion = %s", (rid,), one=True)),
            "ID_TemarioProvisorio": tp_id,
            "aviso_limite": aviso_limite,
        }), 201
    except Exception as e:
        return jsonify({"error": f"Error al crear reunión: {str(e)}"}), 500


@token_required
def obtener_reuniones():
    try:
        anio = request.args.get("anio", type=int)
        subtipo = (request.args.get("subtipo") or "").strip()
        tipo = (request.args.get("tipo") or "").strip()
        estado = (request.args.get("estado") or "").strip()

        sql = """
            SELECT r.*, c.nombre AS comision_nombre,
                   tp.ID_TemarioProvisorio,
                   (SELECT COUNT(*) FROM tema t WHERE t.ID_TemarioProvisorio = tp.ID_TemarioProvisorio) AS cantidad_temas
            FROM reunion r
            LEFT JOIN comision c ON c.ID_Comision = r.ID_Comision
            LEFT JOIN temarioprovisorio tp ON tp.ID_Reunion = r.ID_Reunion
            WHERE 1=1
        """
        params = []
        if anio:
            sql += " AND r.anioLectivo = %s"
            params.append(anio)
        if tipo:
            sql += " AND r.tipo = %s"
            params.append(tipo)
        if subtipo:
            sql += " AND r.subtipo = %s"
            params.append(subtipo)
        if estado:
            sql += " AND r.estado = %s"
            params.append(estado)
        sql += " ORDER BY r.fecha DESC, r.ID_Reunion DESC"
        return jsonify([_enriquecer_reunion(r) for r in query(sql, tuple(params))]), 200
    except Exception as e:
        return jsonify({"error": f"Error al obtener reuniones: {str(e)}"}), 500


@token_required
def resumen_anual_reuniones():
    try:
        anio = request.args.get("anio", type=int) or date.today().year
        limite_ord = obtener_parametro("limite_reuniones_ordinarias_anio", 8)
        rows = query(
            "SELECT subtipo, COUNT(*) AS total FROM reunion WHERE tipo = 'Consejo' AND COALESCE(anioLectivo, YEAR(fecha)) = %s GROUP BY subtipo",
            (anio,),
        )
        mapa = {r["subtipo"]: int(r["total"]) for r in rows}
        ordinarias = mapa.get("Ordinaria", 0)
        extraordinarias = mapa.get("Extraordinaria", 0)
        return jsonify({
            "anio": anio,
            "ordinarias": ordinarias,
            "extraordinarias": extraordinarias,
            "limite_ordinarias": limite_ord,
            "limite_alcanzado": ordinarias >= limite_ord,
        }), 200
    except Exception as e:
        return jsonify({"error": f"Error al obtener resumen anual: {str(e)}"}), 500


@token_required
def obtener_reunion_por_id(id):
    try:
        r = query(
            "SELECT r.*, c.nombre AS comision_nombre FROM reunion r LEFT JOIN comision c ON c.ID_Comision = r.ID_Comision WHERE r.ID_Reunion = %s",
            (id,),
            one=True,
        )
        if not r:
            return jsonify({"error": "Reunión no encontrada"}), 404
        res = _enriquecer_reunion(r)
        tp = query("SELECT * FROM temarioprovisorio WHERE ID_Reunion = %s ORDER BY ID_TemarioProvisorio DESC LIMIT 1", (id,), one=True)
        res["temario"] = tp
        res["temas"] = (
            query("SELECT * FROM tema WHERE ID_TemarioProvisorio = %s ORDER BY orden ASC, ID_Tema ASC", (tp["ID_TemarioProvisorio"],))
            if tp
            else []
        )
        res["asistencias"] = query(
            """
            SELECT a.*, u.nombre, u.apellido, u.claustro, u.tipo
            FROM asistencia a
            JOIN consejero c ON c.ID_Consejero = a.ID_Consejero
            JOIN usuario u ON u.ID_Usuario = c.ID_Usuario
            WHERE a.ID_Reunion = %s
            ORDER BY u.apellido ASC
            """,
            (id,),
        )
        res["citaciones"] = query(
            """
            SELECT ci.*, u.nombre, u.apellido, u.mail, u.celular
            FROM citacion ci
            JOIN consejero c ON c.ID_Consejero = ci.ID_Consejero
            JOIN usuario u ON u.ID_Usuario = c.ID_Usuario
            WHERE ci.ID_Reunion = %s
            """,
            (id,),
        )
        return jsonify(res), 200
    except Exception as e:
        return jsonify({"error": f"Error al obtener reunión: {str(e)}"}), 500


@token_required
def comparativa_convocados_presentes(id):
    """RF-REU-07: compara convocados (citacion) vs presentes (asistencia)."""
    reunion = query("SELECT * FROM reunion WHERE ID_Reunion = %s", (id,), one=True)
    if not reunion:
        return jsonify({"error": "Reunión no encontrada"}), 404
    convocados = query(
        """
        SELECT ci.ID_Consejero, u.nombre, u.apellido, u.claustro, u.tipo, ci.canal, ci.estado AS estado_citacion
        FROM citacion ci
        JOIN consejero c ON c.ID_Consejero = ci.ID_Consejero
        JOIN usuario u ON u.ID_Usuario = c.ID_Usuario
        WHERE ci.ID_Reunion = %s
        """,
        (id,),
    )
    asistencias = query(
        """
        SELECT a.ID_Consejero, a.estado, u.nombre, u.apellido, u.claustro
        FROM asistencia a
        JOIN consejero c ON c.ID_Consejero = a.ID_Consejero
        JOIN usuario u ON u.ID_Usuario = c.ID_Usuario
        WHERE a.ID_Reunion = %s
        """,
        (id,),
    )
    mapa_asist = {a["ID_Consejero"]: a["estado"] for a in asistencias}
    comparativa = []
    seen = set()
    for c in convocados:
        cid = c["ID_Consejero"]
        seen.add(cid)
        comparativa.append({
            "ID_Consejero": cid,
            "nombre": f"{c['nombre']} {c['apellido']}".strip(),
            "claustro": c["claustro"],
            "convocado": True,
            "asistencia": mapa_asist.get(cid, "sin_registro"),
        })
    for a in asistencias:
        if a["ID_Consejero"] not in seen:
            comparativa.append({
                "ID_Consejero": a["ID_Consejero"],
                "nombre": f"{a['nombre']} {a['apellido']}".strip(),
                "claustro": a["claustro"],
                "convocado": False,
                "asistencia": a["estado"],
            })
    return jsonify({
        "ID_Reunion": id,
        "total_convocados": len(convocados),
        "total_presentes": sum(1 for a in asistencias if a["estado"] == "presente"),
        "total_ausentes": sum(1 for a in asistencias if a["estado"] == "ausente"),
        "detalle": comparativa,
    }), 200


@roles_required("administrador", "director", "secretaria")
def actualizar_reunion(id):
    try:
        existente = query("SELECT * FROM reunion WHERE ID_Reunion = %s", (id,), one=True)
        if not existente:
            return jsonify({"error": "Reunión no encontrada"}), 404
        if existente.get("estado") == "Cerrada":
            return jsonify({"error": "La reunión está cerrada y es inmutable."}), 409

        data = request.get_json(silent=True) or {}
        fecha = data.get("fecha", existente["fecha"])
        anio = int(str(fecha)[:4]) if fecha else existente.get("anioLectivo")
        execute(
            """
            UPDATE reunion
            SET ID_Comision = %s, tipo = %s, subtipo = %s, anioLectivo = %s, fecha = %s,
                lugar = %s, quorumRequerido = %s, observaciones = %s
            WHERE ID_Reunion = %s
            """,
            (
                data.get("ID_Comision", existente.get("ID_Comision")),
                data.get("tipo", existente.get("tipo")),
                data.get("subtipo", existente.get("subtipo")),
                anio,
                fecha,
                data.get("lugar", existente.get("lugar")),
                data.get("quorumRequerido", existente.get("quorumRequerido")),
                data.get("observaciones", existente.get("observaciones")),
                id,
            ),
        )
        registrar_auditoria("ACTUALIZAR_REUNION", "reunion", id, data)
        return obtener_reunion_por_id(id)
    except Exception as e:
        return jsonify({"error": f"Error al actualizar reunión: {str(e)}"}), 500


@roles_required("administrador", "director", "secretaria")
def iniciar_sesion_reunion(id):
    """RF-CONS-03 / RF-CONS-11: Inicia formalmente una sesión verificando quórum."""
    try:
        reunion = query("SELECT * FROM reunion WHERE ID_Reunion = %s", (id,), one=True)
        if not reunion:
            return jsonify({"error": "Reunión no encontrada"}), 404
        if reunion.get("estado") == "Cerrada":
            return jsonify({"error": "La sesión ya fue cerrada."}), 409

        presentes_row = query(
            "SELECT COUNT(*) AS cnt FROM asistencia WHERE ID_Reunion = %s AND estado = 'presente'",
            (id,),
            one=True,
        )
        presentes = int((presentes_row or {}).get("cnt") or reunion.get("quorumPresente") or 0)
        req = int(reunion.get("quorumRequerido") or _calcular_quorum_requerido())
        data = request.get_json(silent=True) or {}
        if data.get("quorumPresente") is not None:
            presentes = int(data["quorumPresente"])

        if presentes < req and not data.get("forzarSinQuorum"):
            return jsonify({
                "error": f"No hay quórum suficiente para iniciar la sesión (presentes: {presentes}, requeridos: {req}).",
                "quorumPresente": presentes,
                "quorumRequerido": req,
            }), 409

        ahora = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        execute(
            """
            UPDATE reunion
            SET estado = 'En Curso', quorumPresente = %s, quorumRequerido = %s,
                horaInicio = COALESCE(horaInicio, %s), iniciadaPor = %s
            WHERE ID_Reunion = %s
            """,
            (presentes, req, ahora, g.current_user["ID_Usuario"], id),
        )
        registrar_auditoria("INICIAR_SESION", "reunion", id, f"Iniciada por {g.current_user['mail']} con quórum {presentes}/{req}")
        return obtener_reunion_por_id(id)
    except Exception as e:
        return jsonify({"error": f"Error al iniciar sesión: {str(e)}"}), 500


@roles_required("administrador", "director", "secretaria")
def cerrar_sesion_reunion(id):
    """
    RF-CONS-12 / CU-02 / RF-AC-01 / RF-CONS-08:
    - Cierra formalmente la reunión (inmutable).
    - Congela votaciones.
    - Recalcula faltas de todos los consejeros involucrados (3 consec. / 5 alt. -> baja + alta de suplente).
    - Genera automáticamente el Acta en estado Borrador compilando presentes, temas y votaciones.
    """
    try:
        reunion = query("SELECT * FROM reunion WHERE ID_Reunion = %s", (id,), one=True)
        if not reunion:
            return jsonify({"error": "Reunión no encontrada"}), 404
        if reunion.get("estado") == "Cerrada":
            return jsonify({"error": "La sesión ya se encuentra cerrada."}), 409

        ahora = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        execute(
            """
            UPDATE reunion
            SET estado = 'Cerrada', horaCierre = COALESCE(horaCierre, %s), cerradaPor = %s
            WHERE ID_Reunion = %s
            """,
            (ahora, g.current_user["ID_Usuario"], id),
        )
        # Congelar votaciones asociadas a la reunion o a sus temas
        tp = query("SELECT * FROM temarioprovisorio WHERE ID_Reunion = %s LIMIT 1", (id,), one=True)
        if tp:
            execute(
                """
                UPDATE votacion v
                JOIN tema t ON t.ID_Tema = v.ID_Tema
                SET v.cerrada = 1, v.ID_Reunion = %s
                WHERE t.ID_TemarioProvisorio = %s
                """,
                (id, tp["ID_TemarioProvisorio"]),
            )

        # Recalcular faltas y bajas automaticas para consejeros convocados/ausentes (CU-02)
        anio = reunion.get("anioLectivo") or (int(str(reunion["fecha"])[:4]) if reunion.get("fecha") else date.today().year)
        convocados = query("SELECT DISTINCT ID_Consejero FROM citacion WHERE ID_Reunion = %s", (id,))
        asist_reg = query("SELECT ID_Consejero, estado FROM asistencia WHERE ID_Reunion = %s", (id,))
        mapa_asist = {a["ID_Consejero"]: a["estado"] for a in asist_reg}
        for c in convocados:
            if c["ID_Consejero"] not in mapa_asist:
                execute(
                    "INSERT INTO asistencia (ID_Consejero, ID_Reunion, estado, fecha) VALUES (%s, %s, 'ausente', %s)",
                    (c["ID_Consejero"], id, reunion.get("fecha") or date.today().isoformat()),
                )

        todos_cons = query("SELECT DISTINCT ID_Consejero FROM asistencia WHERE ID_Reunion = %s", (id,))
        bajas_detectadas = []
        for row_c in todos_cons:
            r_baja = recalcular_asistencia_y_bajas(row_c["ID_Consejero"], anio=anio, usuario_actor=g.current_user)
            if r_baja.get("baja_automatica") or r_baja.get("aviso_enviado"):
                bajas_detectadas.append(r_baja)

        # Generar Acta Borrador automaticamente si no existe una para esta reunion
        acta_existente = query("SELECT * FROM acta WHERE ID_Reunion = %s LIMIT 1", (id,), one=True)
        id_acta = acta_existente["ID_Acta"] if acta_existente else None
        if not acta_existente:
            presentes = query(
                """
                SELECT CONCAT(u.nombre, ' ', u.apellido, ' (', u.claustro, ')') AS txt
                FROM asistencia a
                JOIN consejero c ON c.ID_Consejero = a.ID_Consejero
                JOIN usuario u ON u.ID_Usuario = c.ID_Usuario
                WHERE a.ID_Reunion = %s AND a.estado = 'presente'
                """,
                (id,),
            )
            temas = (
                query("SELECT * FROM tema WHERE ID_TemarioProvisorio = %s ORDER BY orden ASC", (tp["ID_TemarioProvisorio"],))
                if tp
                else []
            )
            lineas_desc = [
                f"Sesión de {reunion.get('tipo')} ({reunion.get('subtipo')}) celebrada el {reunion.get('fecha')} en {reunion.get('lugar')}.",
                f"Presentes ({len(presentes)}): " + (", ".join(p["txt"] for p in presentes) if presentes else "Sin registro"),
                "Temario tratado:",
            ]
            for t in temas:
                res_v = t.get("resultadoVotacion") or t.get("estado") or "-"
                lineas_desc.append(f"  {t.get('orden', '-')}. {t.get('descripcion')} -> {res_v}")

            max_num = query("SELECT COALESCE(MAX(numeroActa), 0) AS mx FROM acta", one=True)
            next_num = int((max_num or {}).get("mx") or 300) + 1
            id_acta = execute(
                """
                INSERT INTO acta (ID_Reunion, numeroActa, fechaAprobacion, descripcion, estado, estadoTexto)
                VALUES (%s, %s, NULL, %s, 0, 'Borrador')
                """,
                (id, next_num, "\n".join(lineas_desc)),
            )

        registrar_auditoria("CERRAR_SESION", "reunion", id, {"ID_Acta": id_acta, "novedades_asistencia": bajas_detectadas})
        return jsonify({
            "mensaje": "Sesión cerrada formalmente y acta en borrador generada.",
            "ID_Reunion": id,
            "ID_Acta": id_acta,
            "novedades_asistencia": bajas_detectadas,
        }), 200
    except Exception as e:
        return jsonify({"error": f"Error al cerrar sesión: {str(e)}"}), 500


@roles_required("administrador", "director", "secretaria")
def generar_orden_del_dia(id):
    """RF-OD-01 / RF-CONS-01: Arma ODD automático tomando temas/expedientes Con Despacho."""
    try:
        reunion = query("SELECT * FROM reunion WHERE ID_Reunion = %s", (id,), one=True)
        if not reunion:
            return jsonify({"error": "Reunión no encontrada"}), 404
        if reunion.get("estado") in ("En Curso", "Cerrada"):
            return jsonify({"error": "No se puede modificar el Orden del Día luego del inicio formal de la sesión."}), 409

        tp = query("SELECT * FROM temarioprovisorio WHERE ID_Reunion = %s LIMIT 1", (id,), one=True)
        if not tp:
            tp_id = execute(
                "INSERT INTO temarioprovisorio (ID_Reunion, estado, fechaCreacion, descripcion) VALUES (%s, 'Orden del Día', %s, %s)",
                (id, date.today().isoformat(), f"Orden del Día - Reunión {reunion.get('fecha')}"),
            )
        else:
            tp_id = tp["ID_TemarioProvisorio"]
            execute("UPDATE temarioprovisorio SET estado = 'Orden del Día' WHERE ID_TemarioProvisorio = %s", (tp_id,))

        # Vincular temas pendientes con despacho que aun no tengan temario asignado
        temas_disp = query(
            "SELECT ID_Tema FROM tema WHERE (ID_TemarioProvisorio IS NULL OR ID_TemarioProvisorio = %s) AND (despacho = 'Despacho' OR estado = 'Con Despacho') ORDER BY ID_Tema ASC",
            (tp_id,),
        )
        max_ord = query("SELECT COALESCE(MAX(orden), 0) AS mx FROM tema WHERE ID_TemarioProvisorio = %s", (tp_id,), one=True)
        orden = int((max_ord or {}).get("mx") or 0)
        agregados = 0
        for td in temas_disp:
            row_t = query("SELECT ID_TemarioProvisorio FROM tema WHERE ID_Tema = %s", (td["ID_Tema"],), one=True)
            if row_t and row_t.get("ID_TemarioProvisorio") is None:
                orden += 1
                execute("UPDATE tema SET ID_TemarioProvisorio = %s, orden = %s WHERE ID_Tema = %s", (tp_id, orden, td["ID_Tema"]))
                agregados += 1

        temas_odd = query("SELECT * FROM tema WHERE ID_TemarioProvisorio = %s ORDER BY orden ASC, ID_Tema ASC", (tp_id,))
        registrar_auditoria("GENERAR_ODD", "temarioprovisorio", tp_id, f"{len(temas_odd)} temas en ODD")
        return jsonify({
            "mensaje": f"Orden del Día conformado ({agregados} temas nuevos agregados).",
            "ID_TemarioProvisorio": tp_id,
            "temas": temas_odd,
        }), 200
    except Exception as e:
        return jsonify({"error": f"Error al generar ODD: {str(e)}"}), 500


@roles_required("administrador", "secretaria")
def eliminar_reunion(id):
    try:
        existente = query("SELECT * FROM reunion WHERE ID_Reunion = %s", (id,), one=True)
        if not existente:
            return jsonify({"error": "Reunión no encontrada"}), 404
        if existente.get("estado") == "Cerrada":
            return jsonify({"error": "No se puede eliminar una reunión cerrada."}), 409
        execute("DELETE FROM reunion WHERE ID_Reunion = %s", (id,))
        registrar_auditoria("ELIMINAR_REUNION", "reunion", id, str(existente.get("fecha")))
        return jsonify({"mensaje": "Reunión eliminada correctamente"}), 200
    except Exception as e:
        return jsonify({"error": f"Error al eliminar reunión: {str(e)}"}), 500
