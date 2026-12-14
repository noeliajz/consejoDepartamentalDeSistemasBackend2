from flask import Blueprint, g, jsonify, request
from app.config.db import execute, query
from app.services.audit_service import actualizar_parametro, listar_parametros, registrar_auditoria
from app.services.auth_service import roles_required, token_required
from app.services.validation_service import (
    ValidationError,
    parse_query_date,
    parse_query_int,
    validar_parametro_sistema,
)

sistema_bp = Blueprint("sistema_bp", __name__)

_DEFAULTS_ERS = [
    (
        "formatos_adjuntos_permitidos",
        "pdf,docx,xlsx,jpg,jpeg,png",
        "Formatos admitidos para archivos adjuntos de expedientes y Drive (RF-EXP-11 / RF-SYA-03)",
        "string",
    ),
    (
        "tamano_max_adjunto_mb",
        "10",
        "Tamaño máximo por archivo adjunto en MB (RF-EXP-11)",
        "int",
    ),
]


def _asegurar_parametros_ers():
    for clave, valor, desc, tipo in _DEFAULTS_ERS:
        existe = query("SELECT 1 FROM parametros_sistema WHERE clave = %s", (clave,), one=True)
        if not existe:
            execute(
                """
                INSERT INTO parametros_sistema (clave, valor, descripcion, tipoDato)
                VALUES (%s, %s, %s, %s)
                """,
                (clave, valor, desc, tipo),
            )


@sistema_bp.route("/parametros", methods=["GET"])
@token_required
def get_parametros():
    _asegurar_parametros_ers()
    return jsonify(listar_parametros()), 200


@sistema_bp.route("/parametros", methods=["PUT"])
@roles_required("administrador")
def put_parametros():
    _asegurar_parametros_ers()
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict) or not data:
        raise ValidationError("Debe enviar al menos un parámetro para actualizar.")

    items = []
    if isinstance(data.get("parametros"), list):
        for p in data["parametros"]:
            if isinstance(p, dict) and p.get("clave") is not None:
                items.append((p["clave"], p.get("valor")))
    elif data.get("clave"):
        items.append((data["clave"], data.get("valor")))
    else:
        for k, v in data.items():
            items.append((k, v))

    if not items:
        raise ValidationError("No se indicaron parámetros válidos para actualizar.")

    actualizados = []
    for clave, valor in items:
        row_exist = query("SELECT tipoDato FROM parametros_sistema WHERE clave = %s", (clave,), one=True)
        tipo_dato = (row_exist or {}).get("tipoDato", "string")
        val_limpio = validar_parametro_sistema(clave, valor, tipo_dato=tipo_dato)
        actualizados.append(actualizar_parametro(clave, val_limpio, g.current_user["ID_Usuario"]))

    registrar_auditoria("ACTUALIZAR_PARAMETROS", "parametros_sistema", None, data)
    return jsonify({"mensaje": "Parámetros actualizados correctamente", "parametros": actualizados}), 200


@sistema_bp.route("/audit-logs", methods=["GET"])
@roles_required("administrador", "director", "secretaria")
def get_audit_logs():
    entidad = (request.args.get("entidad") or "").strip()[:80]
    accion = (request.args.get("accion") or "").strip()[:100]
    desde = parse_query_date(request.args.get("desde"), "desde")
    hasta = parse_query_date(request.args.get("hasta"), "hasta")
    if desde and hasta and desde > hasta:
        raise ValidationError("La fecha 'desde' no puede ser posterior a la fecha 'hasta'.")
    limit = parse_query_int(request.args.get("limit"), "limit", min_val=1, max_val=500) or 100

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
