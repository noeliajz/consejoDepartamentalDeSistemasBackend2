import re
from datetime import date, datetime
from flask import Response, g, jsonify, request
from app.config.db import execute, query
from app.services.audit_service import obtener_parametro, registrar_auditoria
from app.services.auth_service import roles_required, token_required
from app.services.consejo_rules_service import (
    consejero_en_licencia,
    recalcular_asistencia_y_bajas,
)
from app.services.notification_service import calcular_dias_habiles, notificar_roles
from app.services.pdf_excel_service import generar_pdf_orden_dia
from app.services.validation_service import FieldValidator, ValidationError, parse_query_int

HORA_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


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
        norm = dict(data)
        if "subtipo" not in norm and "tipoReunion" in norm:
            norm["subtipo"] = norm["tipoReunion"]

        v = FieldValidator(norm)
        tipo = v.enum("tipo", "Ámbito de reunión", ("Comision", "Consejo"), default="Consejo")
        subtipo = v.enum("subtipo", "Subtipo de reunión", ("Ordinaria", "Extraordinaria"), default="Ordinaria")
        fecha = v.iso_date("fecha", "Fecha de reunión", required=True)
        hora_programada = v.string(
            "horaProgramada",
            "Hora programada",
            required=False,
            max_len=10,
            pattern=HORA_RE,
            pattern_msg="La hora programada debe tener formato HH:MM (ej. 18:30).",
        )
        lugar = v.string("lugar", "Lugar", required=False, min_len=3, max_len=150, default="Sala del Consejo Departamental UTN-FRT")
        id_comision = v.integer("ID_Comision", "Comisión", min_val=1)
        quorum_pres = v.integer("quorumPresente", "Quórum presente", min_val=0, max_val=200, default=0)
        quorum_req_in = v.integer("quorumRequerido", "Quórum requerido", min_val=1, max_val=200)
        observaciones = v.string("observaciones", "Observaciones", max_len=2000)
        desc_temario = v.string("descripcionTemario", "Descripción del temario", max_len=255)
        forzar = v.boolean("forzar", "Forzar creación", default=False)

        if tipo == "Comision" and not id_comision:
            v.add_error("ID_Comision", "Debe seleccionar una comisión cuando el ámbito es 'Comisión'.")

        temas_ids_raw = data.get("temas") or data.get("temasIds") or []
        temas_ids = []
        if not isinstance(temas_ids_raw, list):
            v.add_error("temas", "La lista de temas debe ser un arreglo de IDs numéricos.")
        else:
            for tid in temas_ids_raw:
                try:
                    t_int = int(tid)
                    if t_int < 1:
                        raise ValueError()
                    temas_ids.append(t_int)
                except (ValueError, TypeError):
                    v.add_error("temas", "Todos los IDs de temas deben ser números enteros positivos.")
                    break
        v.raise_if_errors()

        if id_comision and not query("SELECT 1 FROM comision WHERE ID_Comision = %s", (id_comision,), one=True):
            return jsonify({"error": "La comisión indicada no existe."}), 404

        # CU-01 (2a1): Detectar superposición de fecha/hora/lugar/tipo
        if not forzar:
            dup_reu = query(
                """
                SELECT ID_Reunion FROM reunion
                WHERE fecha = %s AND tipo = %s AND COALESCE(ID_Comision, 0) = COALESCE(%s, 0)
                  AND LOWER(lugar) = LOWER(%s) AND COALESCE(horaProgramada, '') = COALESCE(%s, '')
                  AND estado != 'Cerrada' AND COALESCE(eliminado, 0) = 0
                LIMIT 1
                """,
                (fecha, tipo, id_comision, lugar, hora_programada or ""),
                one=True,
            )
            if dup_reu:
                return jsonify({
                    "error": "Ya existe una reunión programada en la fecha y lugar seleccionados. Ingrese otra fecha o lugar.",
                    "campos": {"fecha": "Fecha superpuesta con otra reunión existente."},
                }), 409

        anio = int(fecha[:4])
        limite_ord = obtener_parametro("limite_reuniones_ordinarias_anio", 8)
        aviso_limite = None
        if tipo == "Consejo" and subtipo == "Ordinaria":
            cnt_row = query(
                "SELECT COUNT(*) AS total FROM reunion WHERE tipo = 'Consejo' AND subtipo = 'Ordinaria' AND anioLectivo = %s",
                (anio,),
                one=True,
            )
            existentes_ord = int((cnt_row or {}).get("total") or 0)
            if existentes_ord >= limite_ord and not forzar:
                aviso_limite = (
                    f"Se alcanzó o superó el límite anual de {limite_ord} reuniones ordinarias para {anio} "
                    f"(actuales: {existentes_ord})."
                )
                notificar_roles(
                    ["director", "secretaria"],
                    f"Límite anual de reuniones ordinarias ({anio}) — UTN-FRT",
                    aviso_limite,
                )

        quorum_req = quorum_req_in or _calcular_quorum_requerido()
        rid = execute(
            """
            INSERT INTO reunion (ID_Comision, tipo, subtipo, estado, anioLectivo, fecha, horaProgramada, lugar, quorumPresente, quorumRequerido, observaciones)
            VALUES (%s, %s, %s, 'Convocada', %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                id_comision,
                tipo,
                subtipo,
                anio,
                fecha,
                hora_programada,
                lugar,
                quorum_pres,
                quorum_req,
                observaciones,
            ),
        )

        # Crear temario provisorio automaticamente y vincular temas si se enviaron IDs
        tp_id = execute(
            "INSERT INTO temarioprovisorio (ID_Reunion, estado, fechaCreacion, descripcion) VALUES (%s, 'Provisorio', %s, %s)",
            (rid, date.today().isoformat(), desc_temario or f"Orden del Día - Reunión {fecha}"),
        )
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
    except ValidationError:
        raise
    except Exception as e:
        return jsonify({"error": f"Error al crear reunión: {str(e)}"}), 500


@token_required
def obtener_reuniones():
    try:
        anio = parse_query_int(request.args.get("anio"), "anio", min_val=2000, max_val=2100)
        id_comision_f = parse_query_int(request.args.get("ID_Comision"), "ID_Comision", min_val=1)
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
            WHERE COALESCE(r.eliminado, 0) = 0
        """
        params = []
        if anio:
            sql += " AND r.anioLectivo = %s"
            params.append(anio)
        if id_comision_f:
            sql += " AND r.ID_Comision = %s"
            params.append(id_comision_f)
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
    except ValidationError:
        raise
    except Exception as e:
        return jsonify({"error": f"Error al obtener reuniones: {str(e)}"}), 500


@token_required
def resumen_anual_reuniones():
    try:
        anio = parse_query_int(request.args.get("anio"), "anio", min_val=2000, max_val=2100) or date.today().year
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
    except ValidationError:
        raise
    except Exception as e:
        return jsonify({"error": f"Error al obtener resumen anual: {str(e)}"}), 500


@token_required
def obtener_reunion_por_id(id):
    try:
        r = query(
            "SELECT r.*, c.nombre AS comision_nombre FROM reunion r LEFT JOIN comision c ON c.ID_Comision = r.ID_Comision WHERE r.ID_Reunion = %s AND COALESCE(r.eliminado, 0) = 0",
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
        v = FieldValidator(data)
        tipo = v.enum("tipo", "Tipo", ("Comision", "Consejo"), required=True) if "tipo" in data else existente.get("tipo")
        subtipo = v.enum("subtipo", "Subtipo", ("Ordinaria", "Extraordinaria"), required=True) if "subtipo" in data else existente.get("subtipo")
        fecha = v.iso_date("fecha", "Fecha", required=True) if "fecha" in data else str(existente["fecha"])
        hora_programada = (
            v.string(
                "horaProgramada",
                "Hora programada",
                required=False,
                max_len=10,
                pattern=HORA_RE,
                pattern_msg="La hora programada debe tener formato HH:MM (ej. 18:30).",
            )
            if "horaProgramada" in data
            else existente.get("horaProgramada")
        )
        lugar = v.string("lugar", "Lugar", required=True, min_len=3, max_len=150) if "lugar" in data else existente.get("lugar")
        id_com = v.integer("ID_Comision", "Comisión", min_val=1) if "ID_Comision" in data else existente.get("ID_Comision")
        quorum_req = v.integer("quorumRequerido", "Quórum requerido", min_val=1, max_val=200) if "quorumRequerido" in data else existente.get("quorumRequerido")
        observaciones = v.string("observaciones", "Observaciones", max_len=2000) if "observaciones" in data else existente.get("observaciones")
        v.raise_if_errors()

        anio = int(fecha[:4]) if fecha else existente.get("anioLectivo")
        execute(
            """
            UPDATE reunion
            SET ID_Comision = %s, tipo = %s, subtipo = %s, anioLectivo = %s, fecha = %s,
                horaProgramada = %s, lugar = %s, quorumRequerido = %s, observaciones = %s
            WHERE ID_Reunion = %s
            """,
            (id_com, tipo, subtipo, anio, fecha, hora_programada, lugar, quorum_req, observaciones, id),
        )
        registrar_auditoria("ACTUALIZAR_REUNION", "reunion", id, {"fecha": fecha, "lugar": lugar})
        return obtener_reunion_por_id(id)
    except ValidationError:
        raise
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

        data = request.get_json(silent=True) or {}
        v = FieldValidator(data)
        qp_in = v.integer("quorumPresente", "Quórum presente", min_val=0, max_val=200)
        forzar_sin_q = v.boolean("forzarSinQuorum", "Forzar sin quórum", default=False)
        v.raise_if_errors()

        presentes_row = query(
            "SELECT COUNT(*) AS cnt FROM asistencia WHERE ID_Reunion = %s AND estado = 'presente'",
            (id,),
            one=True,
        )
        presentes = int((presentes_row or {}).get("cnt") or reunion.get("quorumPresente") or 0)
        req = int(reunion.get("quorumRequerido") or _calcular_quorum_requerido())
        if qp_in is not None:
            presentes = qp_in

        if presentes < req and not forzar_sin_q:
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
    except ValidationError:
        raise
    except Exception as e:
        return jsonify({"error": f"Error al iniciar sesión: {str(e)}"}), 500


@roles_required("administrador", "director", "secretaria")
def cerrar_sesion_reunion(id):
    """
    RF-CONS-12 / CU-02 / RF-AC-01 / RF-CONS-08:
    - Cierra formalmente la reunión (inmutable).
    - Congela votaciones.
    - Recalcula faltas de todos los consejeros involucrados (3 consec. / 5 alt. -> baja + alta de suplente).
    - Genera automáticamente el Acta en estado Borrador compilando presentes, ausentes, temas y votaciones nominales.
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

        # Generar Acta Borrador automaticamente si no existe una para esta reunion (RF-AC-01 / RF-CONS-08)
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
            ausentes = query(
                """
                SELECT CONCAT(u.nombre, ' ', u.apellido, ' (', u.claustro, ')') AS txt
                FROM asistencia a
                JOIN consejero c ON c.ID_Consejero = a.ID_Consejero
                JOIN usuario u ON u.ID_Usuario = c.ID_Usuario
                WHERE a.ID_Reunion = %s AND a.estado = 'ausente'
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
                f"Fecha y hora de cierre: {ahora}.",
                f"Presentes ({len(presentes)}): " + (", ".join(p["txt"] for p in presentes) if presentes else "Sin registro"),
                f"Ausentes ({len(ausentes)}): " + (", ".join(a["txt"] for a in ausentes) if ausentes else "Ninguno"),
                "Temario tratado y votación nominal:",
            ]
            for t in temas:
                res_v = t.get("resultadoVotacion") or t.get("estado") or "-"
                votos_t = query(
                    """
                    SELECT CONCAT(u.nombre, ' ', u.apellido) AS nom, v.voto
                    FROM votacion v
                    JOIN consejero c ON c.ID_Consejero = v.ID_Consejero
                    JOIN usuario u ON u.ID_Usuario = c.ID_Usuario
                    WHERE v.ID_Tema = %s
                    """,
                    (t["ID_Tema"],),
                )
                det_votos = "; ".join(f"{vt['nom']}: {vt['voto']}" for vt in votos_t) if votos_t else "Sin votos registrados"
                lineas_desc.append(f"  {t.get('orden', '-')}. {t.get('descripcion')} -> {res_v} [{det_votos}]")

            max_num = query("SELECT COALESCE(MAX(numeroActa), 0) AS mx FROM acta", one=True)
            next_num = int((max_num or {}).get("mx") or 300) + 1
            id_acta = execute(
                """
                INSERT INTO acta (ID_Reunion, numeroActa, fechaAprobacion, descripcion, observaciones, estado, estadoTexto)
                VALUES (%s, %s, NULL, %s, %s, 0, 'Borrador')
                """,
                (id, next_num, "\n".join(lineas_desc), reunion.get("observaciones") or ""),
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


@token_required
def descargar_pdf_orden_dia(id):
    """CU-05: Exporta el Orden del Día de la reunión en formato PDF oficial UTN-FRT."""
    reunion = query(
        "SELECT r.*, c.nombre AS comision_nombre FROM reunion r LEFT JOIN comision c ON c.ID_Comision = r.ID_Comision WHERE r.ID_Reunion = %s AND COALESCE(r.eliminado, 0) = 0",
        (id,),
        one=True,
    )
    if not reunion:
        return jsonify({"error": "Reunión no encontrada"}), 404
    tp = query("SELECT * FROM temarioprovisorio WHERE ID_Reunion = %s ORDER BY ID_TemarioProvisorio DESC LIMIT 1", (id,), one=True)
    temas = (
        query(
            """
            SELECT t.*, e.numeroExpediente
            FROM tema t
            LEFT JOIN expediente e ON e.ID_Expediente = t.ID_Expediente
            WHERE t.ID_TemarioProvisorio = %s
            ORDER BY t.orden ASC, t.ID_Tema ASC
            """,
            (tp["ID_TemarioProvisorio"],),
        )
        if tp
        else []
    )
    pdf_bytes = generar_pdf_orden_dia(reunion, temario=tp, temas=temas)
    return Response(
        pdf_bytes,
        mimetype="application/pdf",
        headers={"Content-Disposition": f"attachment; filename=OrdenDelDia_Reunion_{id}.pdf"},
    )


@roles_required("administrador", "secretaria")
def eliminar_reunion(id):
    try:
        existente = query("SELECT * FROM reunion WHERE ID_Reunion = %s AND COALESCE(eliminado, 0) = 0", (id,), one=True)
        if not existente:
            return jsonify({"error": "Reunión no encontrada"}), 404
        if existente.get("estado") == "Cerrada":
            return jsonify({"error": "No se puede eliminar una reunión cerrada."}), 409
        # RNF-LEGAL-04: Borrado lógico para garantizar retención mínima de 10 años
        execute(
            "UPDATE reunion SET eliminado = 1, fecha_eliminacion = %s, eliminado_por = %s WHERE ID_Reunion = %s",
            (datetime.now().strftime("%Y-%m-%d %H:%M:%S"), g.current_user["ID_Usuario"], id),
        )
        registrar_auditoria("ELIMINAR_REUNION_LOGICA", "reunion", id, f"Reunión {existente.get('fecha')} archivada (retención 10 años)")
        return jsonify({"mensaje": "Reunión archivada correctamente (retención histórica 10 años - RNF-LEGAL-04).", "borrado_logico": True}), 200
    except Exception as e:
        return jsonify({"error": f"Error al eliminar reunión: {str(e)}"}), 500
