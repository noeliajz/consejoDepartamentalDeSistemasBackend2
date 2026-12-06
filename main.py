import os
from dotenv import load_dotenv
from flasgger import Swagger
from flask import Flask, jsonify
from flask_cors import CORS

load_dotenv()

from app.config.db import query
from app.routes.acta_proclamacion_routes import acta_proclamacion_bp
from app.routes.acta_reunion_routes import acta_reunion_bp
from app.routes.asistencia_routes import asistencia_bp
from app.routes.auth_routes import auth_bp
from app.routes.citacion_routes import citacion_bp
from app.routes.comision_consejero_routes import comision_consejero_bp
from app.routes.comision_routes import comision_bp
from app.routes.consejero_routes import consejero_bp
from app.routes.constitucion_routes import constitucion_bp
from app.routes.dashboard_routes import dashboard_bp
from app.routes.dictamen_routes import dictamen_bp
from app.routes.disposicion_routes import disposicion_bp
from app.routes.drive_routes import drive_bp
from app.routes.estadistica_routes import estadistica_bp
from app.routes.expediente_routes import expediente_bp
from app.routes.licencia_routes import licencia_bp
from app.routes.notificacion_routes import notificacion_bp
from app.routes.reunion_routes import reunion_bp
from app.routes.sistema_routes import sistema_bp
from app.routes.tema_routes import tema_bp
from app.routes.temario_routes import temario_bp
from app.routes.usuario_routes import usuario_bp
from app.routes.votacion_routes import votacion_bp


def create_app():
    app = Flask(__name__)

    origins_raw = os.getenv(
        "CORS_ORIGINS",
        "http://localhost:5173,http://127.0.0.1:5173,https://consejo-departamental-utn.netlify.app",
    )
    origins = [o.strip() for o in origins_raw.split(",") if o.strip()]
    CORS(app, resources={r"/api/*": {"origins": origins}}, supports_credentials=True)

    app.config["SWAGGER"] = {
        "title": "API Consejo Departamental de Sistemas — UTN FRT",
        "uiversion": 3,
        "description": "Documentación OpenAPI del Sistema de Gestión del Consejo Departamental de Ingeniería en Sistemas de Información (UTN Facultad Regional Tucumán).",
        "version": "2.0.0",
    }
    Swagger(app)

    @app.route("/")
    def home():
        return jsonify({
            "sistema": "Consejo Departamental de Sistemas — UTN FRT",
            "estado": "Activo",
            "docs": "/apidocs",
        })

    @app.route("/api/publico/resumen", methods=["GET"])
    def public_summary():
        """Portal público institucional (sin exponer datos personales ni sensibles)."""
        try:
            tot_exp = query("SELECT COUNT(*) AS c FROM expediente", one=True)["c"]
            tot_reu = query("SELECT COUNT(*) AS c FROM reunion", one=True)["c"]
            tot_act = query("SELECT COUNT(*) AS c FROM acta WHERE estado = 1", one=True)["c"]
            tot_disp = query("SELECT COUNT(*) AS c FROM disposicion", one=True)["c"]
            ult_exp = query(
                "SELECT ID_Expediente, numeroExpediente, descripcion, categoria, estado, fechaCreacion FROM expediente ORDER BY ID_Expediente DESC LIMIT 5"
            )
            for e in ult_exp:
                if e.get("fechaCreacion"):
                    e["fechaCreacion"] = str(e["fechaCreacion"])
            ult_actas = query(
                "SELECT ID_Acta, numeroActa, fechaAprobacion, estadoTexto FROM acta WHERE estado = 1 ORDER BY ID_Acta DESC LIMIT 5"
            )
            for a in ult_actas:
                if a.get("fechaAprobacion"):
                    a["fechaAprobacion"] = str(a["fechaAprobacion"])
            prox = query(
                "SELECT ID_Reunion, tipo, subtipo, fecha, lugar, estado FROM reunion ORDER BY fecha DESC LIMIT 3"
            )
            for r in prox:
                if r.get("fecha"):
                    r["fecha"] = str(r["fecha"])
            return jsonify({
                "metricas": {
                    "expedientes": tot_exp,
                    "reuniones": tot_reu,
                    "actasAprobadas": tot_act,
                    "disposiciones": tot_disp,
                },
                "expedientesRecientes": ult_exp,
                "actasPublicas": ult_actas,
                "reunionesRecientes": prox,
            }), 200
        except Exception as e:
            return jsonify({"error": str(e)}), 500

    for bp in (
        expediente_bp,
        usuario_bp,
        acta_proclamacion_bp,
        acta_reunion_bp,
        asistencia_bp,
        citacion_bp,
        comision_bp,
        disposicion_bp,
        estadistica_bp,
        notificacion_bp,
        reunion_bp,
        tema_bp,
        temario_bp,
        auth_bp,
        dashboard_bp,
        votacion_bp,
        consejero_bp,
        licencia_bp,
        constitucion_bp,
        comision_consejero_bp,
        dictamen_bp,
        drive_bp,
        sistema_bp,
    ):
        app.register_blueprint(bp, url_prefix="/api")

    return app


app = create_app()

if __name__ == "__main__":
    debug_mode = os.getenv("FLASK_DEBUG", "false").lower() in ("1", "true", "yes")
    app.run(host="0.0.0.0", port=int(os.getenv("PORT", "5000")), debug=debug_mode)
