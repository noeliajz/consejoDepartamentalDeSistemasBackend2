from datetime import date
from flask import Blueprint, jsonify
from app.config.db import query
from app.services.audit_service import obtener_parametro
from app.services.auth_service import token_required
from app.services.consejo_rules_service import consejero_en_licencia

dashboard_bp = Blueprint("dashboard_bp", __name__)


@dashboard_bp.route("/dashboard", methods=["GET"])
@token_required
def get_dashboard():
    try:
        hoy = date.today().isoformat()
        anio = date.today().year

        tot_exp = query("SELECT COUNT(*) AS c FROM expediente", one=True)["c"]
        exp_semana = query(
            "SELECT COUNT(*) AS c FROM expediente WHERE YEARWEEK(fechaCreacion, 1) = YEARWEEK(CURDATE(), 1)",
            one=True,
        )["c"]
        actas_total = query("SELECT COUNT(*) AS c FROM acta", one=True)["c"]
        actas_borrador = query("SELECT COUNT(*) AS c FROM acta WHERE estado = 0", one=True)["c"]
        disp_total = query("SELECT COUNT(*) AS c FROM disposicion", one=True)["c"]

        cons_rows = query(
            "SELECT c.ID_Consejero, c.faltasConsecutivas, c.faltasAlternas, u.nombre, u.apellido, u.estado FROM consejero c JOIN usuario u ON u.ID_Usuario = c.ID_Usuario"
        )
        cons_activos = sum(1 for c in cons_rows if c["estado"] == "Activo" and not consejero_en_licencia(c["ID_Consejero"]))
        cons_licencia = sum(1 for c in cons_rows if c["estado"] == "Activo" and consejero_en_licencia(c["ID_Consejero"]))
        cons_baja = sum(1 for c in cons_rows if c["estado"] == "Baja")

        proxima_reunion = query(
            "SELECT * FROM reunion WHERE fecha >= %s ORDER BY fecha ASC LIMIT 1",
            (hoy,),
            one=True,
        ) or query("SELECT * FROM reunion ORDER BY fecha DESC LIMIT 1", one=True)
        if proxima_reunion:
            for k in ("fecha", "horaInicio", "horaCierre"):
                if proxima_reunion.get(k):
                    proxima_reunion[k] = str(proxima_reunion[k])

        ultimos_exp = query(
            "SELECT e.*, c.nombre AS comision_nombre FROM expediente e LEFT JOIN comision c ON c.ID_Comision = e.ID_Comision ORDER BY e.ID_Expediente DESC LIMIT 5"
        )
        for e in ultimos_exp:
            if e.get("fechaCreacion"):
                e["fechaCreacion"] = str(e["fechaCreacion"])

        estados_exp = query("SELECT estado, COUNT(*) AS cantidad FROM expediente GROUP BY estado")
        ultimos_temas = query("SELECT ID_Tema, descripcion, categoria, despacho, estado, orden FROM tema ORDER BY COALESCE(orden, 99) ASC, ID_Tema DESC LIMIT 5")
        ultimas_notif = query("SELECT ID_Notificacion, asunto, canal, destinatario, estado, fechaEnvio FROM notificacion ORDER BY ID_Notificacion DESC LIMIT 5")
        for n in ultimas_notif:
            if n.get("fechaEnvio"):
                n["fechaEnvio"] = str(n["fechaEnvio"])

        # Alertas dinamicas reales
        alertas = []
        aviso_consec = obtener_parametro("faltas_consecutivas_aviso", 2)
        aviso_alt = obtener_parametro("faltas_alternadas_aviso", 4)
        lim_consec = obtener_parametro("faltas_consecutivas_baja", 3)
        lim_alt = obtener_parametro("faltas_alternadas_baja", 5)

        for c in cons_rows:
            fc = int(c.get("faltasConsecutivas") or 0)
            fa = int(c.get("faltasAlternas") or 0)
            nom = f"{c['nombre']} {c['apellido']}".strip()
            if c["estado"] == "Baja":
                continue
            if fc >= lim_consec or fa >= lim_alt:
                alertas.append({"tipo": "error", "mensaje": f"{nom} alcanzó el límite reglamentario ({fc} consec. / {fa} alt.). Corresponde baja y reemplazo."})
            elif fc >= aviso_consec or fa >= aviso_alt:
                alertas.append({"tipo": "warning", "mensaje": f"{nom} está próximo al límite de inasistencias ({fc}/{lim_consec} consec., {fa}/{lim_alt} alt.)."})

        ord_anio = query(
            "SELECT COUNT(*) AS c FROM reunion WHERE tipo = 'Consejo' AND subtipo = 'Ordinaria' AND COALESCE(anioLectivo, YEAR(fecha)) = %s",
            (anio,),
            one=True,
        )["c"]
        lim_ord = obtener_parametro("limite_reuniones_ordinarias_anio", 8)
        if ord_anio >= lim_ord:
            alertas.append({"tipo": "warning", "mensaje": f"Se alcanzó el límite de {lim_ord} reuniones ordinarias en {anio} ({ord_anio} registradas)."})

        if actas_borrador > 0:
            alertas.append({"tipo": "info", "mensaje": f"Hay {actas_borrador} acta(s) en estado Borrador pendiente(s) de aprobación."})

        return jsonify({
            "metricas": {
                "expedientesTotales": tot_exp,
                "expedientesSemana": exp_semana,
                "consejerosActivos": cons_activos,
                "consejerosLicencia": cons_licencia,
                "consejerosBaja": cons_baja,
                "actasTotales": actas_total,
                "actasBorrador": actas_borrador,
                "disposicionesTotales": disp_total,
                "reunionesOrdinariasAnio": ord_anio,
                "limiteOrdinariasAnio": lim_ord,
            },
            "proximaReunion": proxima_reunion,
            "ultimosExpedientes": ultimos_exp,
            "estadosExpedientes": estados_exp,
            "ordenDia": ultimos_temas,
            "ultimasNotificaciones": ultimas_notif,
            "alertas": alertas,
        }), 200
    except Exception as e:
        return jsonify({"error": f"Error en dashboard: {str(e)}"}), 500
