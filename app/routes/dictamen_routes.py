from datetime import date
from flask import Blueprint, g, jsonify, request
from app.config.db import execute, query
from app.services.audit_service import registrar_auditoria
from app.services.auth_service import roles_required, token_required
from app.services.consejo_rules_service import registrar_historial_expediente
from app.services.validation_service import FieldValidator, ValidationError, parse_query_int

dictamen_bp = Blueprint("dictamen_bp", __name__)

RESULTADOS_VALIDOS = ("Favorable", "Desfavorable", "Pendiente")


@dictamen_bp.route("/dictamenes", methods=["GET"])
@token_required
def listar_dictamenes():
    id_exp = parse_query_int(request.args.get("ID_Expediente"), "ID_Expediente", min_val=1)
    sql = """
        SELECT d.*, e.numeroExpediente, e.descripcion AS expediente_descripcion, c.nombre AS comision_nombre
        FROM dictamen d
        JOIN expediente e ON e.ID_Expediente = d.ID_Expediente
        LEFT JOIN comision c ON c.ID_Comision = e.ID_Comision
        WHERE 1=1
    """
    params = []
    if id_exp:
        sql += " AND d.ID_Expediente = %s"
        params.append(id_exp)
    sql += " ORDER BY d.fecha DESC, d.ID_Dictamen DESC"
    return jsonify(query(sql, tuple(params))), 200


@dictamen_bp.route("/dictamenes", methods=["POST"])
@roles_required("administrador", "director", "secretaria", "consejero")
def emitir_dictamen():
    try:
        v = FieldValidator(request.get_json(silent=True) or {})
        id_exp = v.integer("ID_Expediente", "Expediente", required=True, min_val=1)
        resultado = v.string("resultado", "Resultado del dictamen", required=True, min_len=3, max_len=100)
        descripcion = v.string("descripcion", "Fundamentación del dictamen", required=True, min_len=5, max_len=255)
        fecha = v.iso_date("fecha", "Fecha", default=date.today().isoformat())
        v.raise_if_errors()

        exp = query("SELECT * FROM expediente WHERE ID_Expediente = %s", (id_exp,), one=True)
        if not exp:
            return jsonify({"error": "Expediente no encontrado."}), 404

        did = execute(
            "INSERT INTO dictamen (ID_Expediente, fecha, resultado, descripcion) VALUES (%s, %s, %s, %s)",
            (id_exp, fecha, resultado, descripcion),
        )

        res_low = resultado.lower()
        estado_ant = exp.get("estado")
        tema_creado = None
        if any(k in res_low for k in ("favorable", "despacho", "aproba")):
            # RF-CONS-10: expediente pasa a Con Despacho y se agrega tema provisorio con despacho
            execute(
                "UPDATE expediente SET despacho = 1, estado = 'Con Despacho' WHERE ID_Expediente = %s",
                (id_exp,),
            )
            registrar_historial_expediente(
                id_exp,
                estado_ant,
                "Con Despacho",
                motivo=f"Dictamen favorable emitido: {descripcion}",
                usuario=g.current_user,
            )
            ya_tema = query("SELECT ID_Tema FROM tema WHERE ID_Expediente = %s", (id_exp,), one=True)
            if ya_tema:
                execute(
                    "UPDATE tema SET despacho = 'Despacho', estado = 'Con Despacho', fechaIngreso = COALESCE(fechaIngreso, %s) WHERE ID_Tema = %s",
                    (fecha, ya_tema["ID_Tema"]),
                )
                tema_creado = ya_tema["ID_Tema"]
            else:
                tema_creado = execute(
                    """
                    INSERT INTO tema (ID_TemarioProvisorio, ID_Expediente, estado, descripcion, categoria, despacho, fechaIngreso, orden)
                    VALUES (NULL, %s, 'Con Despacho', %s, %s, 'Despacho', %s, 1)
                    """,
                    (
                        id_exp,
                        f"Exp. {exp.get('numeroExpediente') or id_exp}: {exp.get('descripcion')}",
                        exp.get("categoria") or "general",
                        fecha,
                    ),
                )
        elif any(k in res_low for k in ("desfavorable", "rechaz")):
            execute("UPDATE expediente SET despacho = 0, estado = 'Rechazado', motivoRechazo = %s WHERE ID_Expediente = %s", (descripcion[:255], id_exp))
            registrar_historial_expediente(
                id_exp,
                estado_ant,
                "Rechazado",
                motivo=f"Dictamen desfavorable: {descripcion}",
                usuario=g.current_user,
            )

        registrar_auditoria("EMITIR_DICTAMEN", "dictamen", did, {"ID_Expediente": id_exp, "resultado": resultado})
        return jsonify({
            "mensaje": "Dictamen emitido correctamente",
            "ID_Dictamen": did,
            "ID_Tema": tema_creado,
        }), 201
    except ValidationError:
        raise
    except Exception as e:
        return jsonify({"error": f"Error al emitir dictamen: {str(e)}"}), 500
