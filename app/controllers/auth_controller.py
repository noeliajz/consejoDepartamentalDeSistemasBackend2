from datetime import datetime, timedelta
import secrets
from flask import g, jsonify, request
from app.config.db import execute, query
from app.services.audit_service import obtener_parametro, registrar_auditoria
from app.services.auth_service import (
    generate_token,
    hash_password,
    sanitize_user,
    token_required,
    verify_password,
)
from app.services.notification_service import registrar_y_enviar_notificacion


def iniciar_sesion():
    try:
        data = request.get_json(silent=True) or {}
        mail = (data.get("mail") or data.get("email") or "").strip().lower()
        password = data.get("password") or ""

        if not mail or not password:
            return jsonify({"error": "Debe ingresar correo electrónico y contraseña."}), 400

        usuario = query("SELECT * FROM usuario WHERE LOWER(mail) = %s", (mail,), one=True)
        if not usuario:
            registrar_auditoria("LOGIN_FALLIDO", "auth", None, f"Correo inexistente: {mail}")
            return jsonify({"error": "Credenciales inválidas."}), 401

        if usuario.get("bloqueado") or usuario.get("estado") == "Bloqueado":
            return jsonify({
                "error": "Cuenta bloqueada por superar el máximo de intentos fallidos. Un administrador debe reactivarla.",
                "bloqueado": True,
            }), 403

        if usuario.get("estado") in ("Baja", "Inactivo"):
            return jsonify({"error": f"Su usuario se encuentra en estado {usuario.get('estado')}."}), 403

        pw_hash = usuario.get("password_hash") or ""
        if not verify_password(password, pw_hash):
            max_intentos = obtener_parametro("max_intentos_login", 3)
            intentos = int(usuario.get("intentos_fallidos") or 0) + 1
            if intentos >= max_intentos:
                execute(
                    "UPDATE usuario SET intentos_fallidos = %s, bloqueado = 1, estado = 'Bloqueado' WHERE ID_Usuario = %s",
                    (intentos, usuario["ID_Usuario"]),
                )
                registrar_auditoria("CUENTA_BLOQUEADA", "usuario", usuario["ID_Usuario"], f"Bloqueo tras {intentos} intentos fallidos", usuario=usuario)
                return jsonify({
                    "error": f"Cuenta bloqueada tras {max_intentos} intentos fallidos consecutivos. Contacte al administrador.",
                    "bloqueado": True,
                    "intentos_fallidos": intentos,
                }), 403

            execute(
                "UPDATE usuario SET intentos_fallidos = %s WHERE ID_Usuario = %s",
                (intentos, usuario["ID_Usuario"]),
            )
            restantes = max_intentos - intentos
            registrar_auditoria("LOGIN_FALLIDO", "usuario", usuario["ID_Usuario"], f"Contraseña incorrecta ({intentos}/{max_intentos})", usuario=usuario)
            return jsonify({
                "error": f"Contraseña incorrecta. Le quedan {restantes} intento(s) antes del bloqueo.",
                "intentos_fallidos": intentos,
                "intentos_restantes": restantes,
            }), 401

        # Login exitoso -> reset intentos
        execute("UPDATE usuario SET intentos_fallidos = 0 WHERE ID_Usuario = %s", (usuario["ID_Usuario"],))
        usuario_limpio = sanitize_user(usuario)
        token = generate_token(usuario_limpio)
        registrar_auditoria("LOGIN_EXITOSO", "auth", usuario["ID_Usuario"], f"Inicio de sesión ({usuario['rol']})", usuario=usuario_limpio)

        return jsonify({
            "mensaje": "Inicio de sesión exitoso.",
            "token": token,
            "usuario": usuario_limpio,
        }), 200
    except Exception as e:
        return jsonify({"error": f"Error al iniciar sesión: {str(e)}"}), 500


def registrarse():
    try:
        data = request.get_json(silent=True) or {}
        nombre = (data.get("nombre") or "").strip()
        apellido = (data.get("apellido") or "").strip()
        mail = (data.get("mail") or data.get("email") or "").strip().lower()
        password = data.get("password") or ""
        celular = (data.get("celular") or "").strip() or None
        claustro = (data.get("claustro") or "Docente").strip()
        tipo = (data.get("tipo") or "titular").strip().lower()
        if tipo not in ("titular", "suplente"):
            tipo = "titular"

        if not nombre or not apellido or not mail or not password:
            return jsonify({"error": "Nombre, apellido, correo y contraseña son obligatorios."}), 400
        if len(password) < 6:
            return jsonify({"error": "La contraseña debe tener al menos 6 caracteres."}), 400

        existente = query("SELECT ID_Usuario FROM usuario WHERE LOWER(mail) = %s", (mail,), one=True)
        if existente:
            return jsonify({"error": "Ya existe un usuario registrado con ese correo."}), 409

        # Seguridad: registro publico siempre crea rol 'consejero' (nunca administrador/director)
        rol_seguro = "consejero"
        pw_hash = hash_password(password)

        uid = execute(
            """
            INSERT INTO usuario (nombre, apellido, mail, password_hash, celular, claustro, tipo, rol, estado, mandato_anios)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (nombre, apellido, mail, pw_hash, celular, claustro, tipo, rol_seguro, "Activo", data.get("mandato_anios", 2)),
        )
        nuevo = sanitize_user(query("SELECT * FROM usuario WHERE ID_Usuario = %s", (uid,), one=True))
        token = generate_token(nuevo)
        registrar_auditoria("REGISTRO_USUARIO", "usuario", uid, f"Registro público de {mail}", usuario=nuevo)
        return jsonify({
            "mensaje": "Usuario registrado correctamente.",
            "token": token,
            "usuario": nuevo,
        }), 201
    except Exception as e:
        return jsonify({"error": f"Error al registrar usuario: {str(e)}"}), 500


@token_required
def perfil_actual():
    return jsonify({"usuario": g.current_user}), 200


def solicitar_recuperacion():
    try:
        data = request.get_json(silent=True) or {}
        mail = (data.get("mail") or data.get("email") or "").strip().lower()
        if not mail:
            return jsonify({"error": "Debe ingresar su correo electrónico."}), 400

        usuario = query("SELECT * FROM usuario WHERE LOWER(mail) = %s", (mail,), one=True)
        if not usuario:
            # Respuesta generica para no filtrar existencia de correos, pero con indicador claro
            return jsonify({"mensaje": "Si el correo existe en el sistema, se enviaron las instrucciones de recuperación."}), 200

        codigo = f"{secrets.randbelow(900000) + 100000}"
        expira = (datetime.now() + timedelta(minutes=30)).strftime("%Y-%m-%d %H:%M:%S")
        execute(
            "UPDATE usuario SET reset_token = %s, reset_token_expira = %s WHERE ID_Usuario = %s",
            (codigo, expira, usuario["ID_Usuario"]),
        )

        texto = (
            f"Hola {usuario['nombre']}, recibimos una solicitud para restablecer tu contraseña "
            f"en el Sistema del Consejo Departamental de Sistemas (UTN-FRT). "
            f"Tu código de verificación (válido por 30 minutos) es: {codigo}"
        )
        resultados = registrar_y_enviar_notificacion(
            usuario,
            "Recuperación de contraseña — Consejo Departamental UTN-FRT",
            texto,
            canales=("email", "whatsapp") if usuario.get("celular") else ("email",),
        )
        registrar_auditoria("SOLICITAR_RECUPERACION", "usuario", usuario["ID_Usuario"], "Código de recuperación generado", usuario=usuario)

        resp = {
            "mensaje": "Código de recuperación enviado a sus canales registrados.",
            "envios": resultados,
        }
        # Si ambos canales quedaron simulados (sin SMTP/Meta configurado), devolvemos pista de desarrollo para pruebas locales
        if all(r.get("simulado") for r in resultados):
            resp["codigo_temporal_dev"] = codigo
        return jsonify(resp), 200
    except Exception as e:
        return jsonify({"error": f"Error al solicitar recuperación: {str(e)}"}), 500


def restablecer_contrasena():
    try:
        data = request.get_json(silent=True) or {}
        mail = (data.get("mail") or data.get("email") or "").strip().lower()
        codigo = (data.get("codigo") or data.get("token") or "").strip()
        nueva = data.get("nueva_password") or data.get("password") or ""

        if not mail or not codigo or not nueva:
            return jsonify({"error": "Correo, código de verificación y nueva contraseña son obligatorios."}), 400
        if len(nueva) < 6:
            return jsonify({"error": "La nueva contraseña debe tener al menos 6 caracteres."}), 400

        usuario = query("SELECT * FROM usuario WHERE LOWER(mail) = %s", (mail,), one=True)
        if not usuario or str(usuario.get("reset_token") or "") != codigo:
            return jsonify({"error": "Código de verificación inválido."}), 400

        expira = usuario.get("reset_token_expira")
        if expira and expira < datetime.now():
            return jsonify({"error": "El código de recuperación ha expirado. Solicite uno nuevo."}), 400

        pw_hash = hash_password(nueva)
        execute(
            """
            UPDATE usuario
            SET password_hash = %s, reset_token = NULL, reset_token_expira = NULL,
                intentos_fallidos = 0, bloqueado = 0,
                estado = CASE WHEN estado = 'Bloqueado' THEN 'Activo' ELSE estado END
            WHERE ID_Usuario = %s
            """,
            (pw_hash, usuario["ID_Usuario"]),
        )
        registrar_auditoria("RESTABLECER_PASSWORD", "usuario", usuario["ID_Usuario"], "Contraseña restablecida correctamente", usuario=usuario)
        return jsonify({"mensaje": "Contraseña actualizada correctamente. Ya puede iniciar sesión."}), 200
    except Exception as e:
        return jsonify({"error": f"Error al restablecer contraseña: {str(e)}"}), 500
