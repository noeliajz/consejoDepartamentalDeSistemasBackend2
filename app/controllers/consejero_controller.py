from datetime import date, datetime
from flask import g, jsonify, request
from app.config.db import execute, query
from app.services.audit_service import registrar_auditoria
from app.services.auth_service import roles_required
from app.services.consejo_rules_service import (
    consejero_en_licencia,
    recalcular_asistencia_y_bajas,
)
from app.services.validation_service import (
    FieldValidator,
    NOMBRE_RE,
    ValidationError,
    parse_query_int,
)

CLAUSTROS_VALIDOS = ("Docente", "Estudiante", "Graduado", "NoDocente")
TIPOS_VALIDOS = ("titular", "suplente")
ESTADOS_VALIDOS = ("Activo", "Inactivo", "Con licencia", "Bloqueado", "Baja")


def _enriquecer_consejero(c_row: dict, incluir_detalles=False) -> dict:
    cid = c_row["ID_Consejero"]
    en_licencia = consejero_en_licencia(cid)
    estado_usuario = c_row.get("usuario_estado") or "Activo"
    estado_efectivo = "Con licencia" if (en_licencia and estado_usuario == "Activo") else estado_usuario

    item = {
        "ID_Consejero": cid,
        "ID_Usuario": c_row["ID_Usuario"],
        "ID_Constitucion": c_row.get("ID_Constitucion"),
        "nombre": c_row.get("nombre"),
        "apellido": c_row.get("apellido"),
        "nombreCompleto": f"{c_row.get('nombre', '')} {c_row.get('apellido', '')}".strip(),
        "mail": c_row.get("mail"),
        "celular": c_row.get("celular"),
        "claustro": c_row.get("claustro"),
        "tipo": c_row.get("tipo"),
        "rol": c_row.get("rol"),
        "estado": estado_efectivo,
        "estadoBase": estado_usuario,
        "enLicencia": en_licencia,
        "faltasAlternas": int(c_row.get("faltasAlternas") or 0),
        "faltasConsecutivas": int(c_row.get("faltasConsecutivas") or 0),
        "fechaInicioMandato": str(c_row["fechaInicioMandato"]) if c_row.get("fechaInicioMandato") else None,
        "fechaFinMandato": str(c_row["fechaFinMandato"]) if c_row.get("fechaFinMandato") else None,
        "fechaBaja": str(c_row["fechaBaja"]) if c_row.get("fechaBaja") else None,
        "motivoBaja": c_row.get("motivoBaja"),
        "mandatoCerrado": bool(c_row.get("mandatoCerrado")),
        "fechaCierreMandato": str(c_row["fechaCierreMandato"]) if c_row.get("fechaCierreMandato") else None,
    }
    if incluir_detalles:
        item["licencias"] = query(
            "SELECT * FROM licencia WHERE ID_Consejero = %s ORDER BY fechaInicio DESC",
            (cid,),
        )
        item["asistencias"] = query(
            """
            SELECT a.*, r.tipo AS reunion_tipo, r.subtipo AS reunion_subtipo, r.fecha AS reunion_fecha
            FROM asistencia a
            LEFT JOIN reunion r ON r.ID_Reunion = a.ID_Reunion
            WHERE a.ID_Consejero = %s
            ORDER BY a.fecha DESC, a.ID_Asistencia DESC
            """,
            (cid,),
        )
    return item


@roles_required("administrador")
def crear_consejero():
    try:
        v = FieldValidator(request.get_json(silent=True) or {})
        id_usuario = v.integer("ID_Usuario", "Usuario", required=True, min_val=1)
        id_constitucion = v.integer("ID_Constitucion", "Constitución", min_val=1)
        faltas_alt = v.integer("faltasAlternas", "Faltas alternadas", min_val=0, max_val=100, default=0)
        faltas_con = v.integer("faltasConsecutivas", "Faltas consecutivas", min_val=0, max_val=100, default=0)
        fecha_inicio = v.iso_date("fechaInicioMandato", "Fecha de inicio de mandato", default=date.today().isoformat())
        fecha_fin = v.iso_date("fechaFinMandato", "Fecha de fin de mandato")
        v.date_order("fechaInicioMandato", fecha_inicio, "fechaFinMandato", fecha_fin, "La fecha de fin de mandato no puede ser anterior al inicio.")
        v.raise_if_errors()

        user = query("SELECT * FROM usuario WHERE ID_Usuario = %s", (id_usuario,), one=True)
        if not user:
            return jsonify({"error": "Usuario no encontrado"}), 404

        dup = query("SELECT ID_Consejero FROM consejero WHERE ID_Usuario = %s", (id_usuario,), one=True)
        if dup:
            return jsonify({"error": "El usuario ya está registrado como consejero"}), 409

        if not id_constitucion:
            const_act = query("SELECT ID_Constitucion FROM constitucion WHERE estado = 'Activa' ORDER BY ID_Constitucion DESC LIMIT 1", one=True)
            if not const_act:
                const_act = query("SELECT ID_Constitucion FROM constitucion ORDER BY ID_Constitucion DESC LIMIT 1", one=True)
            if not const_act:
                return jsonify({"error": "Debe crear primero una Constitución del Consejo"}), 400
            id_constitucion = const_act["ID_Constitucion"]
        elif not query("SELECT 1 FROM constitucion WHERE ID_Constitucion = %s", (id_constitucion,), one=True):
            return jsonify({"error": "La constitución seleccionada no existe"}), 404

        cid = execute(
            """
            INSERT INTO consejero
              (ID_Usuario, ID_Constitucion, faltasAlternas, faltasConsecutivas, fechaInicioMandato, fechaFinMandato)
            VALUES (%s, %s, %s, %s, %s, %s)
            """,
            (
                id_usuario,
                id_constitucion,
                faltas_alt,
                faltas_con,
                fecha_inicio,
                fecha_fin,
            ),
        )
        row = query(
            """
            SELECT c.*, u.nombre, u.apellido, u.mail, u.celular, u.claustro, u.tipo, u.rol, u.estado AS usuario_estado
            FROM consejero c JOIN usuario u ON u.ID_Usuario = c.ID_Usuario
            WHERE c.ID_Consejero = %s AND COALESCE(c.eliminado, 0) = 0
            """,
            (cid,),
            one=True,
        )
        registrar_auditoria("CREAR_CONSEJERO", "consejero", cid, f"Usuario {id_usuario} en constitución {id_constitucion}")
        return jsonify({"mensaje": "Consejero creado correctamente", "consejero": _enriquecer_consejero(row)}), 201
    except ValidationError:
        raise
    except Exception as e:
        return jsonify({"error": f"Error al crear consejero: {str(e)}"}), 500


@roles_required("administrador", "director", "secretaria")
def obtener_consejeros():
    try:
        q_txt = (request.args.get("q") or "").strip().lower()[:100]
        claustro = (request.args.get("claustro") or "").strip().lower()
        tipo = (request.args.get("tipo") or "").strip().lower()
        estado_f = (request.args.get("estado") or "").strip().lower()
        const_id = parse_query_int(request.args.get("constitucionId"), "constitucionId", min_val=1)

        sql = """
            SELECT c.*, u.nombre, u.apellido, u.mail, u.celular, u.claustro, u.tipo, u.rol, u.estado AS usuario_estado
            FROM consejero c
            JOIN usuario u ON u.ID_Usuario = c.ID_Usuario
            WHERE COALESCE(c.eliminado, 0) = 0 AND COALESCE(u.eliminado, 0) = 0
        """
        params = []
        if claustro:
            sql += " AND LOWER(u.claustro) = %s"
            params.append(claustro)
        if tipo:
            sql += " AND LOWER(u.tipo) = %s"
            params.append(tipo)
        if const_id:
            sql += " AND c.ID_Constitucion = %s"
            params.append(const_id)
        if q_txt:
            sql += " AND (LOWER(u.nombre) LIKE %s OR LOWER(u.apellido) LIKE %s OR LOWER(u.mail) LIKE %s)"
            like = f"%{q_txt}%"
            params.extend([like, like, like])
        sql += " ORDER BY c.ID_Consejero ASC"

        rows = query(sql, tuple(params))
        res = [_enriquecer_consejero(r, incluir_detalles=False) for r in rows]
        if estado_f:
            res = [r for r in res if (r.get("estado") or "").lower() == estado_f]
        return jsonify(res), 200
    except ValidationError:
        raise
    except Exception as e:
        return jsonify({"error": f"Error al obtener consejeros: {str(e)}"}), 500


@roles_required("administrador", "director", "secretaria")
def obtener_consejero_por_id(id):
    try:
        row = query(
            """
            SELECT c.*, u.nombre, u.apellido, u.mail, u.celular, u.claustro, u.tipo, u.rol, u.estado AS usuario_estado
            FROM consejero c
            JOIN usuario u ON u.ID_Usuario = c.ID_Usuario
            WHERE c.ID_Consejero = %s AND COALESCE(c.eliminado, 0) = 0
            """,
            (id,),
            one=True,
        )
        if not row:
            return jsonify({"error": "Consejero no encontrado"}), 404
        return jsonify(_enriquecer_consejero(row, incluir_detalles=True)), 200
    except Exception as e:
        return jsonify({"error": f"Error al obtener consejero: {str(e)}"}), 500


@roles_required("administrador")
def actualizar_consejero(id):
    try:
        existente = query("SELECT * FROM consejero WHERE ID_Consejero = %s", (id,), one=True)
        if not existente:
            return jsonify({"error": "Consejero no encontrado"}), 404
        data = request.get_json(silent=True) or {}
        v = FieldValidator(data)

        id_const = (
            v.integer("ID_Constitucion", "Constitución", min_val=1, default=existente["ID_Constitucion"])
            if "ID_Constitucion" in data
            else existente["ID_Constitucion"]
        )
        faltas_alt = (
            v.integer("faltasAlternas", "Faltas alternadas", min_val=0, max_val=100, default=existente["faltasAlternas"])
            if "faltasAlternas" in data
            else existente["faltasAlternas"]
        )
        faltas_con = (
            v.integer("faltasConsecutivas", "Faltas consecutivas", min_val=0, max_val=100, default=existente["faltasConsecutivas"])
            if "faltasConsecutivas" in data
            else existente["faltasConsecutivas"]
        )
        fecha_inicio = (
            v.iso_date("fechaInicioMandato", "Inicio de mandato")
            if "fechaInicioMandato" in data
            else (str(existente["fechaInicioMandato"]) if existente.get("fechaInicioMandato") else None)
        )
        fecha_fin = (
            v.iso_date("fechaFinMandato", "Fin de mandato")
            if "fechaFinMandato" in data
            else (str(existente["fechaFinMandato"]) if existente.get("fechaFinMandato") else None)
        )
        v.date_order("fechaInicioMandato", fecha_inicio, "fechaFinMandato", fecha_fin, "La fecha de fin de mandato no puede ser anterior al inicio.")

        user_fields = {}
        if "nombre" in data and data.get("nombre") is not None:
            user_fields["nombre"] = v.string("nombre", "Nombre", required=True, min_len=2, max_len=100, pattern=NOMBRE_RE, pattern_msg="El nombre solo puede contener letras y espacios.")
        if "apellido" in data and data.get("apellido") is not None:
            user_fields["apellido"] = v.string("apellido", "Apellido", required=True, min_len=2, max_len=100, pattern=NOMBRE_RE, pattern_msg="El apellido solo puede contener letras y espacios.")
        if "mail" in data and data.get("mail") is not None:
            user_fields["mail"] = v.email("mail", "Correo electrónico", required=True, max_len=150)
        if "celular" in data:
            user_fields["celular"] = v.phone("celular", "Celular", required=False, max_len=30)
        if "claustro" in data and data.get("claustro") is not None:
            user_fields["claustro"] = v.enum("claustro", "Claustro", CLAUSTROS_VALIDOS, required=True, case_insensitive=True)
        if "tipo" in data and data.get("tipo") is not None:
            user_fields["tipo"] = v.enum("tipo", "Tipo", TIPOS_VALIDOS, required=True, case_insensitive=True)
        if "estado" in data and data.get("estado") is not None:
            user_fields["estado"] = v.enum("estado", "Estado", ESTADOS_VALIDOS, required=True)
        v.raise_if_errors()

        if "mail" in user_fields:
            dup = query(
                "SELECT ID_Usuario FROM usuario WHERE LOWER(mail) = %s AND ID_Usuario != %s",
                (user_fields["mail"], existente["ID_Usuario"]),
                one=True,
            )
            if dup:
                return jsonify({"error": "Otro usuario ya utiliza ese correo electrónico.", "campos": {"mail": "Correo duplicado."}}), 409

        execute(
            """
            UPDATE consejero
            SET ID_Constitucion = %s, faltasAlternas = %s, faltasConsecutivas = %s,
                fechaInicioMandato = %s, fechaFinMandato = %s
            WHERE ID_Consejero = %s
            """,
            (id_const, faltas_alt, faltas_con, fecha_inicio, fecha_fin, id),
        )
        if user_fields:
            sets = ", ".join(f"{k} = %s" for k in user_fields)
            execute(f"UPDATE usuario SET {sets} WHERE ID_Usuario = %s", (*user_fields.values(), existente["ID_Usuario"]))

        registrar_auditoria("ACTUALIZAR_CONSEJERO", "consejero", id, {"consejero": id, "campos": list(user_fields.keys())})
        return obtener_consejero_por_id(id)
    except ValidationError:
        raise
    except Exception as e:
        return jsonify({"error": f"Error al actualizar consejero: {str(e)}"}), 500


@roles_required("administrador")
def cerrar_mandato_consejero(id):
    try:
        c_row = query("SELECT * FROM consejero WHERE ID_Consejero = %s", (id,), one=True)
        if not c_row:
            return jsonify({"error": "Consejero no encontrado"}), 404
        v = FieldValidator(request.get_json(silent=True) or {})
        fecha_cierre = v.iso_date("fechaCierreMandato", "Fecha de cierre de mandato", default=date.today().isoformat())
        v.raise_if_errors()

        execute(
            "UPDATE consejero SET mandatoCerrado = 1, fechaCierreMandato = %s, fechaFinMandato = COALESCE(fechaFinMandato, %s) WHERE ID_Consejero = %s",
            (fecha_cierre, fecha_cierre, id),
        )
        execute("UPDATE usuario SET estado = 'Inactivo' WHERE ID_Usuario = %s", (c_row["ID_Usuario"],))
        registrar_auditoria("CIERRE_MANDATO", "consejero", id, f"Mandato cerrado en fecha {fecha_cierre}")
        return jsonify({"mensaje": "Mandato cerrado correctamente.", "fechaCierreMandato": fecha_cierre}), 200
    except ValidationError:
        raise
    except Exception as e:
        return jsonify({"error": f"Error al cerrar mandato: {str(e)}"}), 500


@roles_required("administrador")
def recalcular_faltas_consejero(id):
    try:
        anio = parse_query_int(request.args.get("anio"), "anio", min_val=2000, max_val=2100) or date.today().year
        res = recalcular_asistencia_y_bajas(id, anio=anio, usuario_actor=g.current_user)
        if "error" in res:
            return jsonify(res), 404
        return jsonify(res), 200
    except ValidationError:
        raise
    except Exception as e:
        return jsonify({"error": f"Error al recalcular faltas: {str(e)}"}), 500


@roles_required("administrador")
def eliminar_consejero(id):
    try:
        existente = query("SELECT * FROM consejero WHERE ID_Consejero = %s AND COALESCE(eliminado, 0) = 0", (id,), one=True)
        if not existente:
            return jsonify({"error": "Consejero no encontrado"}), 404
        # RNF-LEGAL-04: Borrado lógico para preservar historial institucional mínimo 10 años
        execute(
            "UPDATE consejero SET eliminado = 1, fecha_eliminacion = %s, eliminado_por = %s, mandatoCerrado = 1 WHERE ID_Consejero = %s",
            (datetime.now().strftime("%Y-%m-%d %H:%M:%S"), g.current_user["ID_Usuario"], id),
        )
        execute("UPDATE usuario SET estado = 'Inactivo' WHERE ID_Usuario = %s", (existente["ID_Usuario"],))
        registrar_auditoria("ELIMINAR_CONSEJERO_LOGICA", "consejero", id, f"Usuario {existente['ID_Usuario']} archivado (retención 10 años)")
        return jsonify({"mensaje": "Consejero archivado correctamente (retención histórica 10 años - RNF-LEGAL-04).", "borrado_logico": True}), 200
    except Exception as e:
        return jsonify({"error": f"Error al eliminar consejero: {str(e)}"}), 500
