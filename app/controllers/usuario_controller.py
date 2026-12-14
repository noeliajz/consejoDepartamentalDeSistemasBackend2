import os
from datetime import datetime
from flask import g, jsonify, request
from app.config.db import execute, query
from app.services.audit_service import registrar_auditoria
from app.services.auth_service import hash_password, roles_required, sanitize_user, token_required
from app.services.notification_service import registrar_y_enviar_notificacion
from app.services.validation_service import (
    FieldValidator,
    NOMBRE_RE,
    ValidationError,
)

ROLES_VALIDOS = ("administrador", "director", "secretaria", "consejero")
ESTADOS_VALIDOS = ("Activo", "Inactivo", "Con licencia", "Bloqueado", "Baja")
CLAUSTROS_VALIDOS = ("Docente", "Estudiante", "Graduado", "NoDocente")
TIPOS_VALIDOS = ("titular", "suplente")


@roles_required("administrador")
def crear_usuario():
    try:
        v = FieldValidator(request.get_json(silent=True) or {})
        nombre = v.string(
            "nombre",
            "Nombre",
            required=True,
            min_len=2,
            max_len=100,
            pattern=NOMBRE_RE,
            pattern_msg="El nombre solo puede contener letras y espacios.",
        )
        apellido = v.string(
            "apellido",
            "Apellido",
            required=True,
            min_len=2,
            max_len=100,
            pattern=NOMBRE_RE,
            pattern_msg="El apellido solo puede contener letras y espacios.",
        )
        mail = v.email("mail", "Correo electrónico", required=True, max_len=150)
        password = v.password("password", "Contraseña inicial", required=True, enforce_policy=True)
        celular = v.phone("celular", "Celular", required=False, max_len=30)
        claustro = v.enum("claustro", "Claustro", CLAUSTROS_VALIDOS, default="Docente", case_insensitive=True)
        tipo = v.enum("tipo", "Carácter", TIPOS_VALIDOS, default="titular", case_insensitive=True)
        rol = v.enum("rol", "Rol", ROLES_VALIDOS, default="consejero", case_insensitive=True)
        estado = v.enum("estado", "Estado", ESTADOS_VALIDOS, default="Activo")
        mandato_anios = v.integer("mandato_anios", "Años de mandato", min_val=1, max_val=10, default=2)
        v.raise_if_errors()

        if query("SELECT ID_Usuario FROM usuario WHERE LOWER(mail) = %s", (mail,), one=True):
            return jsonify({"error": "El correo electrónico ya está registrado.", "campos": {"mail": "Ya existe una cuenta con ese correo."}}), 409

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
                celular,
                claustro,
                tipo,
                rol,
                estado,
                mandato_anios,
                g.current_user["ID_Usuario"],
                datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            ),
        )
        nuevo_raw = query("SELECT * FROM usuario WHERE ID_Usuario = %s", (uid,), one=True)
        nuevo = sanitize_user(nuevo_raw)
        registrar_auditoria("CREAR_USUARIO", "usuario", uid, f"Creado {mail} con rol {rol}")

        # RF-US-01 / CU-17: Envío automático de correo de bienvenida con acceso y enlace al manual de usuario
        frontend_url = os.getenv("FRONTEND_URL", "http://localhost:5173").strip().rstrip("/")
        asunto_bienv = "Bienvenido/a al Sistema del Consejo Departamental — UTN FRT"
        mensaje_bienv = (
            f"Hola {nombre} {apellido},\n\n"
            f"Se creó tu cuenta en el Sistema de Gestión del Consejo Departamental (UTN-FRT) con rol '{rol}'.\n"
            f"Podés ingresar en: {frontend_url}/Login\n"
            f"Manual de usuario y guía contextual: {frontend_url}/Dashboard?ayuda=1\n\n"
            f"Por seguridad, recordá resguardar tu contraseña y no compartir tus credenciales."
        )
        envio_bienv = registrar_y_enviar_notificacion(nuevo_raw, asunto_bienv, mensaje_bienv, canales=("email",))

        return jsonify({
            "mensaje": "Usuario creado correctamente",
            "usuario": nuevo,
            "notificacion_bienvenida": envio_bienv,
        }), 201
    except ValidationError:
        raise
    except Exception as e:
        return jsonify({"error": f"Error al crear usuario: {str(e)}"}), 500


@roles_required("administrador")
def obtener_usuarios():
    try:
        q_txt = (request.args.get("q") or "").strip().lower()[:100]
        rol_f = (request.args.get("rol") or "").strip().lower()
        estado_f = (request.args.get("estado") or "").strip()

        sql = "SELECT * FROM usuario WHERE COALESCE(eliminado, 0) = 0"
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
        row = query("SELECT * FROM usuario WHERE ID_Usuario = %s AND COALESCE(eliminado, 0) = 0", (id,), one=True)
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
        v = FieldValidator(data)

        nombre = (
            v.string(
                "nombre",
                "Nombre",
                required=True,
                min_len=2,
                max_len=100,
                pattern=NOMBRE_RE,
                pattern_msg="El nombre solo puede contener letras y espacios.",
            )
            if "nombre" in data
            else existente["nombre"]
        )
        apellido = (
            v.string(
                "apellido",
                "Apellido",
                required=True,
                min_len=2,
                max_len=100,
                pattern=NOMBRE_RE,
                pattern_msg="El apellido solo puede contener letras y espacios.",
            )
            if "apellido" in data
            else existente["apellido"]
        )
        mail = (
            v.email("mail", "Correo electrónico", required=True, max_len=150)
            if "mail" in data
            else existente["mail"]
        )
        rol = (
            v.enum("rol", "Rol", ROLES_VALIDOS, required=True, case_insensitive=True)
            if "rol" in data
            else existente["rol"]
        )
        tipo = (
            v.enum("tipo", "Carácter", TIPOS_VALIDOS, required=True, case_insensitive=True)
            if "tipo" in data
            else existente["tipo"]
        )
        estado = (
            v.enum("estado", "Estado", ESTADOS_VALIDOS, required=True)
            if "estado" in data
            else existente["estado"]
        )
        celular = (
            v.phone("celular", "Celular", required=False, max_len=30)
            if "celular" in data
            else existente.get("celular")
        )
        claustro = (
            v.enum("claustro", "Claustro", CLAUSTROS_VALIDOS, required=True, case_insensitive=True)
            if "claustro" in data
            else existente.get("claustro")
        )
        mandato_anios = (
            v.integer("mandato_anios", "Años de mandato", min_val=1, max_val=10, default=existente.get("mandato_anios") or 2)
            if "mandato_anios" in data
            else (existente.get("mandato_anios") or 2)
        )
        nueva_password = None
        if data.get("password"):
            nueva_password = v.password("password", "Nueva contraseña", required=False, enforce_policy=True)
        v.raise_if_errors()

        dup = query("SELECT ID_Usuario FROM usuario WHERE LOWER(mail) = %s AND ID_Usuario != %s", (mail, id), one=True)
        if dup:
            return jsonify({"error": "Otro usuario ya utiliza ese correo electrónico.", "campos": {"mail": "Correo duplicado."}}), 409

        pw_hash = hash_password(nueva_password) if nueva_password else existente["password_hash"]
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
                celular,
                claustro,
                tipo,
                rol,
                estado,
                mandato_anios,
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
    except ValidationError:
        raise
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
        existente = query("SELECT * FROM usuario WHERE ID_Usuario = %s AND COALESCE(eliminado, 0) = 0", (id,), one=True)
        if not existente:
            return jsonify({"error": "Usuario no encontrado"}), 404
        # RNF-LEGAL-04: Borrado lógico para garantizar retención mínima de 10 años
        execute(
            "UPDATE usuario SET eliminado = 1, estado = 'Inactivo', fecha_eliminacion = %s, eliminado_por = %s WHERE ID_Usuario = %s",
            (datetime.now().strftime("%Y-%m-%d %H:%M:%S"), g.current_user["ID_Usuario"], id),
        )
        registrar_auditoria("ELIMINAR_USUARIO_LOGICA", "usuario", id, f"Usuario {existente.get('mail')} archivado (retención 10 años)")
        return jsonify({"mensaje": "Usuario archivado correctamente (retención histórica 10 años - RNF-LEGAL-04).", "borrado_logico": True}), 200
    except Exception as e:
        return jsonify({"error": f"Error al eliminar usuario: {str(e)}"}), 500


@token_required
def exportar_mis_datos():
    """RNF-LEGAL-01 (Ley 27.457): Portabilidad de datos personales del usuario autenticado."""
    try:
        uid = g.current_user["ID_Usuario"]
        u = sanitize_user(query("SELECT * FROM usuario WHERE ID_Usuario = %s", (uid,), one=True))
        if not u:
            return jsonify({"error": "Usuario no encontrado"}), 404
        consejero = query("SELECT * FROM consejero WHERE ID_Usuario = %s", (uid,), one=True)
        asistencias = []
        licencias = []
        votaciones = []
        if consejero:
            cid = consejero["ID_Consejero"]
            asistencias = query("SELECT ID_Asistencia, ID_Reunion, estado, fecha FROM asistencia WHERE ID_Consejero = %s ORDER BY fecha DESC", (cid,))
            licencias = query("SELECT ID_Licencia, fechaInicio, fechaFin, motivo, estado FROM licencia WHERE ID_Consejero = %s ORDER BY fechaInicio DESC", (cid,))
            votaciones = query("SELECT ID_Votacion, ID_Tema, ID_Reunion, voto, fecha FROM votacion WHERE ID_Consejero = %s ORDER BY fecha DESC", (cid,))
        notifs = query("SELECT ID_Notificacion, canal, asunto, estado, fechaEnvio FROM notificacion WHERE ID_Usuario = %s ORDER BY ID_Notificacion DESC LIMIT 200", (uid,))

        def _norm_dates(rows):
            out = []
            for r in rows:
                d = dict(r)
                for k, val in d.items():
                    if hasattr(val, "isoformat"):
                        d[k] = val.isoformat()
                out.append(d)
            return out

        registrar_auditoria("EXPORTAR_DATOS_PERSONALES", "usuario", uid, "Portabilidad Ley 27.457")
        return jsonify({
            "ley_aplicable": "Ley 27.457 — Protección de Datos Personales (RNF-LEGAL-01)",
            "fecha_exportacion": datetime.now().isoformat(),
            "usuario": u,
            "perfil_consejero": _norm_dates([consejero])[0] if consejero else None,
            "asistencias": _norm_dates(asistencias),
            "licencias": _norm_dates(licencias),
            "votaciones": _norm_dates(votaciones),
            "notificaciones": _norm_dates(notifs),
        }), 200
    except Exception as e:
        return jsonify({"error": f"Error al exportar datos personales: {str(e)}"}), 500


@token_required
def solicitar_derecho_olvido():
    """RNF-LEGAL-01 (Ley 27.457): Anonimización de datos personales preservando integridad de actas/votos (RNF-LEGAL-04)."""
    try:
        data = request.get_json(silent=True) or {}
        v = FieldValidator(data)
        confirmar = v.boolean("confirmar", "Confirmación explícita", default=False)
        target_id = v.integer("ID_Usuario", "Usuario objetivo", min_val=1)
        v.raise_if_errors()

        if not confirmar:
            return jsonify({"error": "Debe confirmar explícitamente la solicitud de anonimización (confirmar: true)."}), 400

        uid_actor = int(g.current_user["ID_Usuario"])
        rol_actor = (g.current_user.get("rol") or "").lower()
        uid_obj = int(target_id) if (target_id and rol_actor == "administrador") else uid_actor

        existente = query("SELECT * FROM usuario WHERE ID_Usuario = %s", (uid_obj,), one=True)
        if not existente:
            return jsonify({"error": "Usuario no encontrado"}), 404
        if existente.get("rol") == "administrador" and uid_obj == uid_actor:
            return jsonify({"error": "Un administrador no puede anonimizar su propia cuenta activa."}), 400

        ahora = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        anon_mail = f"anon_{uid_obj}@anonimizado.utn.local"
        execute(
            """
            UPDATE usuario
            SET nombre = 'Usuario', apellido = %s, mail = %s, celular = NULL,
                password_hash = NULL, reset_token = NULL, reset_token_expira = NULL,
                estado = 'Inactivo', anonimizado = 1, eliminado = 1,
                fecha_eliminacion = %s, eliminado_por = %s
            WHERE ID_Usuario = %s
            """,
            (f"Anonimizado #{uid_obj}", anon_mail, ahora, uid_actor, uid_obj),
        )
        registrar_auditoria("DERECHO_AL_OLVIDO_ANONIMIZACION", "usuario", uid_obj, "Datos personales anonimizados conforme Ley 27.457")
        return jsonify({
            "mensaje": "Datos personales anonimizados correctamente conforme a la Ley 27.457 (se preserva la integridad referencial institucional por 10 años).",
            "ID_Usuario": uid_obj,
            "anonimizado": True,
        }), 200
    except ValidationError:
        raise
    except Exception as e:
        return jsonify({"error": f"Error al procesar derecho al olvido: {str(e)}"}), 500
