from datetime import date
from flask import Blueprint, g, jsonify, request
from app.config.db import execute, query
from app.services.audit_service import registrar_auditoria
from app.services.auth_service import roles_required, token_required
from app.services.consejo_rules_service import registrar_historial_expediente

dictamen_bp = Blueprint("dictamen_bp", __name__)


@dictamen_bp.route("/dictamenes", methods=["GET"])
@token_required
def listar_dictamenes():
    id_exp = request.args.get("ID_Expediente")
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
        data = request.get_json(silent=True) or {}
        id_exp = data.get("ID_Expediente")
        resultado = (data.get("resultado") or "").strip()
        descripcion = (data.get("descripcion") or "").strip()
        fecha = data.get("fecha") or date.today().isoformat()

        if not id_exp or not resultado or not descripcion:
            return jsonify({"error": "ID_Expediente, resultado y descripcion son obligatorios."}), 400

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
            execute("UPDATE expediente SET despacho = 0, estado = 'Rechazado', motivoRechazo = %s WHERE ID_Expediente = %s", (descripcion, id_exp))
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
    except Exception as e:
        return jsonify({"error": f"Error al emitir dictamen: {str(e)}"}), 500
