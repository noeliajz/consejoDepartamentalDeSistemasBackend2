from flask import Blueprint, g, jsonify, request
from app.config.db import query
from app.services.audit_service import actualizar_parametro, listar_parametros, registrar_auditoria
from app.services.auth_service import roles_required, token_required

sistema_bp = Blueprint("sistema_bp", __name__)


@sistema_bp.route("/parametros", methods=["GET"])
@token_required
def get_parametros():
    return jsonify(listar_parametros()), 200


@sistema_bp.route("/parametros", methods=["PUT"])
@roles_required("administrador")
def put_parametros():
    data = request.get_json(silent=True) or {}
    actualizados = []
    if isinstance(data.get("parametros"), list):
        for p in data["parametros"]:
            if p.get("clave") is not None:
                actualizados.append(
                    actualizar_parametro(p["clave"], p.get("valor"), g.current_user["ID_Usuario"])
                )
    elif data.get("clave"):
        actualizados.append(
            actualizar_parametro(data["clave"], data.get("valor"), g.current_user["ID_Usuario"])
        )
    else:
        for k, v in data.items():
            actualizados.append(actualizar_parametro(k, v, g.current_user["ID_Usuario"]))

    registrar_auditoria("ACTUALIZAR_PARAMETROS", "parametros_sistema", None, data)
    return jsonify({"mensaje": "Parámetros actualizados", "parametros": actualizados}), 200


@sistema_bp.route("/audit-logs", methods=["GET"])
@roles_required("administrador", "director", "secretaria")
def get_audit_logs():
    entidad = (request.args.get("entidad") or "").strip()
    accion = (request.args.get("accion") or "").strip()
    desde = request.args.get("desde")
    hasta = request.args.get("hasta")
    limit = min(int(request.args.get("limit") or 100), 500)

    sql = "SELECT * FROM audit_log WHERE 1=1"
    params = []
    if entidad:
        sql += " AND entidad = %s"
        params.append(entidad)
    if accion:
        sql += " AND accion LIKE %s"
        params.append(f"%{accion}%")
    if desde:
        sql += " AND DATE(fecha) >= %s"
        params.append(desde)
    if hasta:
        sql += " AND DATE(fecha) <= %s"
        params.append(hasta)
    sql += " ORDER BY ID_Log DESC LIMIT %s"
    params.append(limit)
    return jsonify(query(sql, tuple(params))), 200
