from datetime import datetime
from flask import g, jsonify, request
from app.config.db import execute, query
from app.services.audit_service import registrar_auditoria
from app.services.auth_service import hash_password, roles_required, sanitize_user, token_required

ROLES_VALIDOS = {"administrador", "director", "secretaria", "consejero"}
ESTADOS_VALIDOS = {"Activo", "Inactivo", "Con licencia", "Bloqueado", "Baja"}


@roles_required("administrador")
def crear_usuario():
    try:
        data = request.get_json(silent=True) or {}
        nombre = (data.get("nombre") or "").strip()
        apellido = (data.get("apellido") or "").strip()
        mail = (data.get("mail") or "").strip().lower()
        password = data.get("password") or "UtnFrt2026!"
        rol = (data.get("rol") or "consejero").strip().lower()
        tipo = (data.get("tipo") or "titular").strip().lower()
        estado = (data.get("estado") or "Activo").strip()

        if not nombre or not apellido or not mail:
            return jsonify({"error": "Nombre, apellido y correo electrónico son obligatorios."}), 400
        if rol not in ROLES_VALIDOS:
            return jsonify({"error": f"Rol inválido. Permitidos: {sorted(ROLES_VALIDOS)}"}), 400
        if tipo not in ("titular", "suplente"):
            tipo = "titular"
        if estado not in ESTADOS_VALIDOS:
            estado = "Activo"

        if query("SELECT ID_Usuario FROM usuario WHERE LOWER(mail) = %s", (mail,), one=True):
            return jsonify({"error": "El correo ya está registrado."}), 409

        pw_hash = hash_password(password)
        uid = execute(
            """
            INSERT INTO usuario
              (nombre, apellido, mail, password_hash, celular, claustro, tipo, rol, estado, mandato_anios, modificado_por, fecha_actualizacion)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                nombre,
                apellido,
                mail,
                pw_hash,
                data.get("celular"),
                data.get("claustro") or "Docente",
                tipo,
                rol,
                estado,
                int(data.get("mandato_anios") or 2),
                g.current_user["ID_Usuario"],
                datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            ),
        )
        nuevo = sanitize_user(query("SELECT * FROM usuario WHERE ID_Usuario = %s", (uid,), one=True))
        registrar_auditoria("CREAR_USUARIO", "usuario", uid, f"Creado {mail} con rol {rol}")
        return jsonify({"mensaje": "Usuario creado correctamente", "usuario": nuevo}), 201
    except Exception as e:
        return jsonify({"error": f"Error al crear usuario: {str(e)}"}), 500


@roles_required("administrador")
def obtener_usuarios():
    try:
        q_txt = (request.args.get("q") or "").strip().lower()
        rol_f = (request.args.get("rol") or "").strip().lower()
        estado_f = (request.args.get("estado") or "").strip()

        sql = "SELECT * FROM usuario WHERE 1=1"
        params = []
        if rol_f:
            sql += " AND LOWER(rol) = %s"
            params.append(rol_f)
        if estado_f:
            sql += " AND estado = %s"
            params.append(estado_f)
        if q_txt:
            sql += " AND (LOWER(nombre) LIKE %s OR LOWER(apellido) LIKE %s OR LOWER(mail) LIKE %s)"
            like = f"%{q_txt}%"
            params.extend([like, like, like])
        sql += " ORDER BY ID_Usuario DESC"

        rows = [sanitize_user(u) for u in query(sql, tuple(params))]
        return jsonify(rows), 200
    except Exception as e:
        return jsonify({"error": f"Error al obtener usuarios: {str(e)}"}), 500


@roles_required("administrador")
def obtener_usuario_por_id(id):
    try:
        row = query("SELECT * FROM usuario WHERE ID_Usuario = %s", (id,), one=True)
        if not row:
            return jsonify({"error": "Usuario no encontrado"}), 404
        return jsonify(sanitize_user(row)), 200
    except Exception as e:
        return jsonify({"error": f"Error al obtener usuario: {str(e)}"}), 500


@roles_required("administrador")
def actualizar_usuario(id):
    try:
        existente = query("SELECT * FROM usuario WHERE ID_Usuario = %s", (id,), one=True)
        if not existente:
            return jsonify({"error": "Usuario no encontrado"}), 404

        data = request.get_json(silent=True) or {}
        nombre = (data.get("nombre") if data.get("nombre") is not None else existente["nombre"]).strip()
        apellido = (data.get("apellido") if data.get("apellido") is not None else existente["apellido"]).strip()
        mail = (data.get("mail") if data.get("mail") is not None else existente["mail"]).strip().lower()
        rol = (data.get("rol") if data.get("rol") is not None else existente["rol"]).strip().lower()
        tipo = (data.get("tipo") if data.get("tipo") is not None else existente["tipo"]).strip().lower()
        estado = (data.get("estado") if data.get("estado") is not None else existente["estado"]).strip()

        if rol not in ROLES_VALIDOS:
            return jsonify({"error": f"Rol inválido. Permitidos: {sorted(ROLES_VALIDOS)}"}), 400
        if estado not in ESTADOS_VALIDOS:
            return jsonify({"error": f"Estado inválido. Permitidos: {sorted(ESTADOS_VALIDOS)}"}), 400

        dup = query("SELECT ID_Usuario FROM usuario WHERE LOWER(mail) = %s AND ID_Usuario != %s", (mail, id), one=True)
        if dup:
            return jsonify({"error": "Otro usuario ya utiliza ese correo."}), 409

        pw_hash = existente["password_hash"]
        if data.get("password"):
            pw_hash = hash_password(data["password"])

        bloqueado = 1 if estado == "Bloqueado" else (0 if estado == "Activo" else existente.get("bloqueado", 0))
        intentos = 0 if estado == "Activo" else existente.get("intentos_fallidos", 0)

        execute(
            """
            UPDATE usuario
            SET nombre = %s, apellido = %s, mail = %s, password_hash = %s, celular = %s,
                claustro = %s, tipo = %s, rol = %s, estado = %s, mandato_anios = %s,
                bloqueado = %s, intentos_fallidos = %s,
                modificado_por = %s, fecha_actualizacion = %s
            WHERE ID_Usuario = %s
            """,
            (
                nombre,
                apellido,
                mail,
                pw_hash,
                data.get("celular", existente.get("celular")),
                data.get("claustro", existente.get("claustro")),
                tipo,
                rol,
                estado,
                int(data.get("mandato_anios") if data.get("mandato_anios") is not None else (existente.get("mandato_anios") or 2)),
                bloqueado,
                intentos,
                g.current_user["ID_Usuario"],
                datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                id,
            ),
        )
        actualizado = sanitize_user(query("SELECT * FROM usuario WHERE ID_Usuario = %s", (id,), one=True))
        registrar_auditoria("ACTUALIZAR_USUARIO", "usuario", id, f"Editado por admin ID {g.current_user['ID_Usuario']} ({mail})")
        return jsonify({"mensaje": "Usuario actualizado correctamente", "usuario": actualizado}), 200
    except Exception as e:
        return jsonify({"error": f"Error al actualizar usuario: {str(e)}"}), 500


@roles_required("administrador")
def desbloquear_usuario(id):
    try:
        existente = query("SELECT * FROM usuario WHERE ID_Usuario = %s", (id,), one=True)
        if not existente:
            return jsonify({"error": "Usuario no encontrado"}), 404
        execute(
            """
            UPDATE usuario
            SET bloqueado = 0, intentos_fallidos = 0, estado = 'Activo',
                modificado_por = %s, fecha_actualizacion = %s
            WHERE ID_Usuario = %s
            """,
            (g.current_user["ID_Usuario"], datetime.now().strftime("%Y-%m-%d %H:%M:%S"), id),
        )
        registrar_auditoria("DESBLOQUEAR_USUARIO", "usuario", id, f"Reactivado por admin {g.current_user['mail']}")
        return jsonify({"mensaje": "Usuario desbloqueado y reactivado correctamente."}), 200
    except Exception as e:
        return jsonify({"error": f"Error al desbloquear usuario: {str(e)}"}), 500


@roles_required("administrador")
def eliminar_usuario(id):
    try:
        if int(id) == int(g.current_user["ID_Usuario"]):
            return jsonify({"error": "No puede eliminar su propio usuario administrador activo."}), 400
        existente = query("SELECT * FROM usuario WHERE ID_Usuario = %s", (id,), one=True)
        if not existente:
            return jsonify({"error": "Usuario no encontrado"}), 404
        execute("DELETE FROM usuario WHERE ID_Usuario = %s", (id,))
        registrar_auditoria("ELIMINAR_USUARIO", "usuario", id, f"Eliminado usuario {existente.get('mail')}")
        return jsonify({"mensaje": "Usuario eliminado correctamente"}), 200
    except Exception as e:
        return jsonify({"error": f"Error al eliminar usuario: {str(e)}"}), 500
