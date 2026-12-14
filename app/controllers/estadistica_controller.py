from datetime import date
from flask import Response, jsonify, request
from app.config.db import execute, query
from app.services.audit_service import obtener_parametro, registrar_auditoria
from app.services.auth_service import roles_required, token_required
from app.services.drive_service import save_local_file, upload_to_drive_or_local
from app.services.pdf_excel_service import (
    generar_csv_bytes,
    generar_excel_bytes,
    generar_pdf_reporte,
)
from app.services.validation_service import (
    FieldValidator,
    ValidationError,
    parse_query_date,
    parse_query_int,
)


def _extraer_filtros_validados(source_dict) -> dict:
    desde = parse_query_date(source_dict.get("desde"), "desde")
    hasta = parse_query_date(source_dict.get("hasta"), "hasta")
    if desde and hasta and desde > hasta:
        raise ValidationError("La fecha 'desde' no puede ser posterior a la fecha 'hasta'.")
    anio = parse_query_int(source_dict.get("anio"), "anio", min_val=2000, max_val=2100)
    mes = parse_query_int(source_dict.get("mes"), "mes", min_val=1, max_val=12)
    id_reunion = parse_query_int(source_dict.get("ID_Reunion"), "ID_Reunion", min_val=1)
    id_comision = parse_query_int(source_dict.get("ID_Comision"), "ID_Comision", min_val=1)
    min_asistencia = parse_query_int(source_dict.get("min_asistencia"), "min_asistencia", min_val=0, max_val=100)
    claustro = (source_dict.get("claustro") or "").strip()[:50] or None
    tipo_reunion = (source_dict.get("tipo_reunion") or "").strip()[:30] or None
    return {
        "desde": desde,
        "hasta": hasta,
        "anio": anio,
        "mes": mes,
        "ID_Reunion": id_reunion,
        "claustro": claustro,
        "tipo_reunion": tipo_reunion,
        "ID_Comision": id_comision,
        "min_asistencia": min_asistencia,
    }


def _construir_estadisticas(filtros: dict) -> dict:
    desde = filtros.get("desde")
    hasta = filtros.get("hasta")
    anio = filtros.get("anio")
    mes = filtros.get("mes")
    id_reunion = filtros.get("ID_Reunion")
    claustro = filtros.get("claustro")
    tipo_reunion = filtros.get("tipo_reunion")
    id_comision = filtros.get("ID_Comision")
    min_asistencia = filtros.get("min_asistencia")

    # Reuniones filtradas
    w_reu = ["1=1"]
    p_reu = []
    if desde:
        w_reu.append("r.fecha >= %s")
        p_reu.append(desde)
    if hasta:
        w_reu.append("r.fecha <= %s")
        p_reu.append(hasta)
    if anio:
        w_reu.append("YEAR(r.fecha) = %s")
        p_reu.append(int(anio))
    if mes:
        w_reu.append("MONTH(r.fecha) = %s")
        p_reu.append(int(mes))
    if tipo_reunion:
        w_reu.append("r.tipo = %s")
        p_reu.append(tipo_reunion)
    if id_reunion:
        w_reu.append("r.ID_Reunion = %s")
        p_reu.append(int(id_reunion))

    sql_reu = f"SELECT * FROM reunion r WHERE {' AND '.join(w_reu)} ORDER BY r.fecha DESC"
    reuniones = query(sql_reu, tuple(p_reu))

    # Asistencia, licencias y votos emitidos por consejero (RF-RYE-01 / RF-RYE-05)
    w_asist = ["1=1"]
    p_asist = []
    if desde:
        w_asist.append("COALESCE(r.fecha, a.fecha) >= %s")
        p_asist.append(desde)
    if hasta:
        w_asist.append("COALESCE(r.fecha, a.fecha) <= %s")
        p_asist.append(hasta)
    if anio:
        w_asist.append("YEAR(COALESCE(r.fecha, a.fecha)) = %s")
        p_asist.append(int(anio))
    if mes:
        w_asist.append("MONTH(COALESCE(r.fecha, a.fecha)) = %s")
        p_asist.append(int(mes))
    if id_reunion:
        w_asist.append("a.ID_Reunion = %s")
        p_asist.append(int(id_reunion))
    if claustro:
        w_asist.append("LOWER(u.claustro) = LOWER(%s)")
        p_asist.append(claustro)

    asistencia_consejeros = query(
        f"""
        SELECT c.ID_Consejero,
               CONCAT(u.nombre, ' ', u.apellido) AS nombre,
               u.claustro,
               u.tipo,
               u.estado,
               c.faltasConsecutivas,
               c.faltasAlternas,
               SUM(CASE WHEN a.estado = 'presente' THEN 1 ELSE 0 END) AS presentes,
               SUM(CASE WHEN a.estado = 'ausente' THEN 1 ELSE 0 END) AS ausentes,
               COUNT(a.ID_Asistencia) AS total_registros,
               (SELECT COUNT(*) FROM licencia l WHERE l.ID_Consejero = c.ID_Consejero) AS licencias,
               (SELECT COUNT(*) FROM votacion v WHERE v.ID_Consejero = c.ID_Consejero) AS votos_emitidos
        FROM consejero c
        JOIN usuario u ON u.ID_Usuario = c.ID_Usuario
        LEFT JOIN asistencia a ON a.ID_Consejero = c.ID_Consejero
        LEFT JOIN reunion r ON r.ID_Reunion = a.ID_Reunion
        WHERE {' AND '.join(w_asist)}
        GROUP BY c.ID_Consejero, u.nombre, u.apellido, u.claustro, u.tipo, u.estado, c.faltasConsecutivas, c.faltasAlternas
        ORDER BY presentes DESC, nombre ASC
        """,
        tuple(p_asist),
    )

    for ac in asistencia_consejeros:
        tot_r = int(ac.get("total_registros") or 0)
        pres = int(ac.get("presentes") or 0)
        ac["porcentaje_asistencia"] = round((pres / tot_r) * 100, 1) if tot_r else 0.0

    if min_asistencia is not None:
        asistencia_consejeros = [
            ac for ac in asistencia_consejeros if ac["porcentaje_asistencia"] >= min_asistencia
        ]

    # Expedientes / Comisiones con dictámenes, reuniones y tiempo promedio (RF-RYE-02)
    w_exp = ["1=1"]
    p_exp = []
    if desde:
        w_exp.append("e.fechaCreacion >= %s")
        p_exp.append(desde)
    if hasta:
        w_exp.append("e.fechaCreacion <= %s")
        p_exp.append(hasta)
    if anio:
        w_exp.append("YEAR(e.fechaCreacion) = %s")
        p_exp.append(int(anio))
    if mes:
        w_exp.append("MONTH(e.fechaCreacion) = %s")
        p_exp.append(int(mes))
    if id_comision:
        w_exp.append("e.ID_Comision = %s")
        p_exp.append(int(id_comision))

    expedientes_por_comision = query(
        f"""
        SELECT cm.ID_Comision,
               COALESCE(cm.nombre, 'Sin comisión asignada') AS comision,
               COUNT(DISTINCT e.ID_Expediente) AS total_expedientes,
               SUM(CASE WHEN e.despacho = 1 THEN 1 ELSE 0 END) AS con_despacho,
               SUM(CASE WHEN e.estado = 'Aprobado' THEN 1 ELSE 0 END) AS aprobados,
               SUM(CASE WHEN e.estado = 'Rechazado' THEN 1 ELSE 0 END) AS rechazados,
               ROUND(AVG(CASE WHEN e.fechaTratamiento IS NOT NULL AND e.fechaCreacion IS NOT NULL
                              THEN DATEDIFF(e.fechaTratamiento, e.fechaCreacion) END), 1) AS tiempo_promedio_dias
        FROM expediente e
        LEFT JOIN comision cm ON cm.ID_Comision = e.ID_Comision
        WHERE {' AND '.join(w_exp)}
        GROUP BY cm.ID_Comision, COALESCE(cm.nombre, 'Sin comisión asignada')
        ORDER BY total_expedientes DESC
        """,
        tuple(p_exp),
    )

    for ec in expedientes_por_comision:
        cid = ec.get("ID_Comision")
        if cid:
            d_stats = query(
                """
                SELECT
                  SUM(CASE WHEN LOWER(d.resultado) LIKE '%favorable%' AND LOWER(d.resultado) NOT LIKE '%desfavorable%' THEN 1 ELSE 0 END) AS fav,
                  SUM(CASE WHEN LOWER(d.resultado) LIKE '%desfavorable%' OR LOWER(d.resultado) LIKE '%rechaz%' THEN 1 ELSE 0 END) AS desfav
                FROM dictamen d
                JOIN expediente e ON e.ID_Expediente = d.ID_Expediente
                WHERE e.ID_Comision = %s
                """,
                (cid,),
                one=True,
            ) or {}
            r_cnt = query("SELECT COUNT(*) AS cnt FROM reunion WHERE tipo = 'Comision' AND ID_Comision = %s", (cid,), one=True) or {}
            ec["dictamenes_favorables"] = int(d_stats.get("fav") or 0)
            ec["dictamenes_desfavorables"] = int(d_stats.get("desfav") or 0)
            ec["reuniones_comision"] = int(r_cnt.get("cnt") or 0)
        else:
            ec["dictamenes_favorables"] = 0
            ec["dictamenes_desfavorables"] = 0
            ec["reuniones_comision"] = 0
        ec["tiempo_promedio_dias"] = float(ec["tiempo_promedio_dias"]) if ec.get("tiempo_promedio_dias") is not None else 0.0

    # Votaciones filtradas por rango, mes, año y sesión (RF-RYE-04)
    w_vot = ["1=1"]
    p_vot = []
    if desde:
        w_vot.append("v.fecha >= %s")
        p_vot.append(desde)
    if hasta:
        w_vot.append("v.fecha <= %s")
        p_vot.append(hasta)
    if anio:
        w_vot.append("YEAR(v.fecha) = %s")
        p_vot.append(int(anio))
    if mes:
        w_vot.append("MONTH(v.fecha) = %s")
        p_vot.append(int(mes))
    if id_reunion:
        w_vot.append("v.ID_Reunion = %s")
        p_vot.append(int(id_reunion))

    votaciones_por_tema = query(
        f"""
        SELECT t.ID_Tema,
               t.descripcion AS tema,
               t.categoria,
               t.resultadoVotacion,
               SUM(CASE WHEN v.voto = 'favor' THEN 1 ELSE 0 END) AS favor,
               SUM(CASE WHEN v.voto = 'contra' THEN 1 ELSE 0 END) AS contra,
               SUM(CASE WHEN v.voto = 'abstencion' THEN 1 ELSE 0 END) AS abstencion,
               COUNT(v.ID_Votacion) AS total_votos
        FROM tema t
        LEFT JOIN votacion v ON v.ID_Tema = t.ID_Tema
        WHERE {' AND '.join(w_vot)}
        GROUP BY t.ID_Tema, t.descripcion, t.categoria, t.resultadoVotacion
        HAVING total_votos > 0
        ORDER BY t.ID_Tema DESC
        """,
        tuple(p_vot),
    )

    total_presentes = sum(int(x.get("presentes") or 0) for x in asistencia_consejeros)
    total_asist_reg = sum(int(x.get("total_registros") or 0) for x in asistencia_consejeros)
    pct_asistencia = round((total_presentes / total_asist_reg) * 100, 1) if total_asist_reg else 0.0

    temas_aprobados = sum(1 for t in votaciones_por_tema if (t.get("resultadoVotacion") == "Aprobado" or int(t.get("favor") or 0) > int(t.get("contra") or 0)))
    pct_aprobacion = round((temas_aprobados / len(votaciones_por_tema)) * 100, 1) if votaciones_por_tema else 0.0

    # Estadísticas por tipo de reunión con asistencia promedio y límite anual (RF-RYE-03)
    limite_ord = obtener_parametro("limite_reuniones_ordinarias_anio", 8)
    reuniones_por_tipo = {}
    reuniones_por_tipo_detalle = {}
    for r in reuniones:
        clave = f"{r.get('tipo')} ({r.get('subtipo') or 'Ordinaria'})"
        reuniones_por_tipo[clave] = reuniones_por_tipo.get(clave, 0) + 1
        bucket = reuniones_por_tipo_detalle.setdefault(clave, {"cantidad": 0, "suma_asistencia": 0})
        bucket["cantidad"] += 1
        bucket["suma_asistencia"] += int(r.get("quorumPresente") or 0)

    estadisticas_reuniones = []
    for clave, b in reuniones_por_tipo_detalle.items():
        avg_asist = round(b["suma_asistencia"] / b["cantidad"], 1) if b["cantidad"] else 0.0
        estadisticas_reuniones.append({
            "tipo": clave,
            "cantidad": b["cantidad"],
            "asistencia_promedio": avg_asist,
            "limite_anual": limite_ord if "Ordinaria" in clave and "Consejo" in clave else None,
        })

    disposiciones_cnt = query("SELECT COUNT(*) AS total FROM disposicion", one=True)
    actas_cnt = query("SELECT COUNT(*) AS total FROM acta", one=True)
    expedientes_cnt = query("SELECT COUNT(*) AS total FROM expediente", one=True)

    return {
        "totales": {
            "total_reuniones": len(reuniones),
            "total_expedientes": int((expedientes_cnt or {}).get("total") or 0),
            "total_disposiciones": int((disposiciones_cnt or {}).get("total") or 0),
            "total_actas": int((actas_cnt or {}).get("total") or 0),
            "porcentaje_asistencia": pct_asistencia,
            "porcentaje_aprobacion": pct_aprobacion,
            "temas_votados": len(votaciones_por_tema),
            "temas_aprobados": temas_aprobados,
            "limite_reuniones_ordinarias": limite_ord,
        },
        "reuniones_por_tipo": reuniones_por_tipo,
        "estadisticas_reuniones": estadisticas_reuniones,
        "asistencia_consejeros": asistencia_consejeros,
        "expedientes_por_comision": expedientes_por_comision,
        "votaciones_por_tema": votaciones_por_tema,
    }


@token_required
def dashboard_estadisticas():
    try:
        filtros = _extraer_filtros_validados(request.args)
        return jsonify(_construir_estadisticas(filtros)), 200
    except ValidationError:
        raise
    except Exception as e:
        return jsonify({"error": f"Error al calcular estadísticas: {str(e)}"}), 500


@token_required
def exportar_reporte_estadisticas():
    try:
        fmt = (request.args.get("formato") or "pdf").strip().lower()
        tipo = (request.args.get("tipo") or "general").strip().lower()
        if fmt not in ("pdf", "xlsx", "excel", "csv"):
            raise ValidationError("Formato inválido. Opciones permitidas: pdf, xlsx, csv.")
        if tipo not in ("general", "consejeros", "comisiones", "votaciones"):
            raise ValidationError("Tipo de reporte inválido. Opciones: general, consejeros, comisiones, votaciones.")

        filtros = _extraer_filtros_validados(request.args)
        data = _construir_estadisticas(filtros)

        if tipo == "consejeros":
            titulo = "Reporte de Asistencia, Licencias y Votos de Consejeros — UTN FRT"
            cols = ["nombre", "claustro", "tipo", "estado", "presentes", "ausentes", "licencias", "votos_emitidos", "faltasConsecutivas", "faltasAlternas"]
            filas = data["asistencia_consejeros"]
        elif tipo == "comisiones":
            titulo = "Reporte de Expedientes y Dictámenes por Comisión — UTN FRT"
            cols = ["comision", "total_expedientes", "con_despacho", "dictamenes_favorables", "dictamenes_desfavorables", "reuniones_comision", "tiempo_promedio_dias"]
            filas = data["expedientes_por_comision"]
        elif tipo == "votaciones":
            titulo = "Reporte de Resultados de Votaciones — UTN FRT"
            cols = ["ID_Tema", "tema", "categoria", "favor", "contra", "abstencion", "resultadoVotacion"]
            filas = data["votaciones_por_tema"]
        else:
            titulo = "Reporte General del Consejo Departamental de Sistemas — UTN FRT"
            cols = ["nombre", "claustro", "estado", "presentes", "ausentes", "licencias", "votos_emitidos"]
            filas = data["asistencia_consejeros"]

        if fmt in ("xlsx", "excel"):
            hojas = {
                "Consejeros": (["nombre", "claustro", "tipo", "estado", "presentes", "ausentes", "licencias", "votos_emitidos", "faltasConsecutivas", "faltasAlternas"], data["asistencia_consejeros"]),
                "Comisiones": (["comision", "total_expedientes", "con_despacho", "dictamenes_favorables", "dictamenes_desfavorables", "reuniones_comision", "tiempo_promedio_dias"], data["expedientes_por_comision"]),
                "Votaciones": (["ID_Tema", "tema", "categoria", "favor", "contra", "abstencion", "resultadoVotacion"], data["votaciones_por_tema"]),
                "Reuniones": (["tipo", "cantidad", "asistencia_promedio", "limite_anual"], data["estadisticas_reuniones"]),
            }
            content = generar_excel_bytes(titulo, hojas)
            return Response(
                content,
                mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                headers={"Content-Disposition": f"attachment; filename=reporte_{tipo}_{date.today().isoformat()}.xlsx"},
            )

        if fmt == "csv":
            content = generar_csv_bytes(cols, filas)
            return Response(
                content,
                mimetype="text/csv; charset=utf-8",
                headers={"Content-Disposition": f"attachment; filename=reporte_{tipo}_{date.today().isoformat()}.csv"},
            )

        resumen = {
            "Total Reuniones": data["totales"]["total_reuniones"],
            "Total Expedientes": data["totales"]["total_expedientes"],
            "Total Actas": data["totales"]["total_actas"],
            "Total Disposiciones": data["totales"]["total_disposiciones"],
            "% Asistencia": f"{data['totales']['porcentaje_asistencia']}%",
            "% Aprobación Temas": f"{data['totales']['porcentaje_aprobacion']}%",
        }
        pdf_bytes = generar_pdf_reporte(titulo, resumen, filas, cols)
        return Response(
            pdf_bytes,
            mimetype="application/pdf",
            headers={"Content-Disposition": f"attachment; filename=reporte_{tipo}_{date.today().isoformat()}.pdf"},
        )
    except ValidationError:
        raise
    except Exception as e:
        return jsonify({"error": f"Error al exportar reporte: {str(e)}"}), 500


@roles_required("administrador", "director", "secretaria")
def subir_reporte_drive():
    try:
        data_req = request.get_json(silent=True) or {}
        tipo = (data_req.get("tipo") or "general").lower()
        if tipo not in ("general", "consejeros", "comisiones", "votaciones"):
            raise ValidationError("Tipo de reporte inválido.")
        filtros = _extraer_filtros_validados(data_req)
        stats = _construir_estadisticas(filtros)
        pdf_bytes = generar_pdf_reporte(
            f"Reporte {tipo.capitalize()} — UTN FRT",
            stats["totales"],
            stats["asistencia_consejeros"],
            ["nombre", "claustro", "estado", "presentes", "ausentes"],
        )
        fname = f"Reporte_{tipo}_{date.today().isoformat()}.pdf"
        saved = save_local_file(raw_bytes=pdf_bytes, filename=fname)
        drive_res = upload_to_drive_or_local(saved["rutaLocal"], fname, "application/pdf")
        registrar_auditoria("SUBIR_REPORTE_DRIVE", "estadistica", None, drive_res)
        return jsonify({"mensaje": "Reporte guardado en almacenamiento", **drive_res}), 201
    except ValidationError:
        raise
    except Exception as e:
        return jsonify({"error": f"Error al subir reporte a Drive: {str(e)}"}), 500


@roles_required("administrador", "director", "secretaria")
def crear_estadistica():
    v = FieldValidator(request.get_json(silent=True) or {})
    id_reunion = v.integer("ID_Reunion", "Reunión", required=True, min_val=1)
    periodo = v.string("periodo", "Período", max_len=50, default=str(date.today().year))
    tot_r = v.integer("totalReuniones", "Total reuniones", min_val=0, max_val=10000, default=0)
    cant_a = v.integer("cantidadAsistencia", "Cantidad asistencia", min_val=0, max_val=10000, default=0)
    tot_e = v.integer("totalExpedientes", "Total expedientes", min_val=0, max_val=100000, default=0)
    cant_d = v.integer("cantidadDisposicion", "Cantidad disposiciones", min_val=0, max_val=100000, default=0)
    v.raise_if_errors()

    eid = execute(
        "INSERT INTO estadistica (ID_Reunion, periodo, totalReuniones, cantidadAsistencia, totalExpedientes, cantidadDisposicion) VALUES (%s, %s, %s, %s, %s, %s)",
        (id_reunion, periodo, tot_r, cant_a, tot_e, cant_d),
    )
    return jsonify({"mensaje": "Estadística guardada", "ID_Estadistica": eid}), 201


@token_required
def obtener_estadisticas():
    return jsonify(query("SELECT * FROM estadistica ORDER BY ID_Estadistica DESC")), 200


@token_required
def obtener_estadistica_por_id(id):
    row = query("SELECT * FROM estadistica WHERE ID_Estadistica = %s", (id,), one=True)
    if not row:
        return jsonify({"error": "Estadística no encontrada"}), 404
    return jsonify(row), 200


@roles_required("administrador", "secretaria")
def actualizar_estadistica(id):
    existente = query("SELECT * FROM estadistica WHERE ID_Estadistica = %s", (id,), one=True)
    if not existente:
        return jsonify({"error": "Estadística no encontrada"}), 404
    data = request.get_json(silent=True) or {}
    v = FieldValidator(data)
    periodo = v.string("periodo", "Período", max_len=50) if "periodo" in data else existente["periodo"]
    tot_r = v.integer("totalReuniones", "Total reuniones", min_val=0, max_val=10000) if "totalReuniones" in data else existente["totalReuniones"]
    cant_a = v.integer("cantidadAsistencia", "Cantidad asistencia", min_val=0, max_val=10000) if "cantidadAsistencia" in data else existente["cantidadAsistencia"]
    tot_e = v.integer("totalExpedientes", "Total expedientes", min_val=0, max_val=100000) if "totalExpedientes" in data else existente["totalExpedientes"]
    cant_d = v.integer("cantidadDisposicion", "Cantidad disposiciones", min_val=0, max_val=100000) if "cantidadDisposicion" in data else existente["cantidadDisposicion"]
    v.raise_if_errors()

    execute(
        "UPDATE estadistica SET periodo = %s, totalReuniones = %s, cantidadAsistencia = %s, totalExpedientes = %s, cantidadDisposicion = %s WHERE ID_Estadistica = %s",
        (periodo, tot_r, cant_a, tot_e, cant_d, id),
    )
    return obtener_estadistica_por_id(id)


@roles_required("administrador", "secretaria")
def eliminar_estadistica(id):
    execute("DELETE FROM estadistica WHERE ID_Estadistica = %s", (id,))
    return jsonify({"mensaje": "Estadística eliminada"}), 200
