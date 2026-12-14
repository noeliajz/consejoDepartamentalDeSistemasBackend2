import os
import secrets
from datetime import datetime, timedelta
from urllib.parse import urlencode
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
from app.services.validation_service import (
    FieldValidator,
    NOMBRE_RE,
    ValidationError,
)

CLAUSTROS_VALIDOS = ("Docente", "Estudiante", "Graduado", "NoDocente")


def iniciar_sesion():
    try:
        v = FieldValidator(request.get_json(silent=True) or {})
        mail = v.email("mail", "Correo electrónico", required=True, max_len=150)
        password = v.password("password", "Contraseña", required=True, enforce_policy=False)
        v.raise_if_errors()

        usuario = query("SELECT * FROM usuario WHERE LOWER(mail) = %s", (mail,), one=True)
        if not usuario:
            registrar_auditoria("LOGIN_FALLIDO", "auth", None, f"Correo inexistente: {mail}")
            return jsonify({"error": "El correo electrónico no existe o las credenciales son inválidas."}), 401

        if usuario.get("eliminado") or usuario.get("anonimizado"):
            return jsonify({"error": "Esta cuenta se encuentra archivada o anonimizada."}), 403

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
    except ValidationError:
        raise
    except Exception as e:
        return jsonify({"error": f"Error al iniciar sesión: {str(e)}"}), 500


def registrarse():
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
        password = v.password("password", "Contraseña", required=True, enforce_policy=True)
        celular = v.phone("celular", "Celular", required=False, max_len=30)
        claustro = v.enum("claustro", "Claustro", CLAUSTROS_VALIDOS, default="Docente", case_insensitive=True)
        tipo = v.enum("tipo", "Carácter", ("titular", "suplente"), default="titular", case_insensitive=True)
        mandato_anios = v.integer("mandato_anios", "Años de mandato", min_val=1, max_val=10, default=2)
        consentimiento = v.boolean("consentimientoDatos", "Consentimiento de datos personales (Ley 27.457)", default=False)
        if not consentimiento:
            v.add_error(
                "consentimientoDatos",
                "Debe aceptar el consentimiento informado de tratamiento de datos personales (Ley 27.457 - RNF-LEGAL-01).",
            )
        v.raise_if_errors()

        existente = query("SELECT ID_Usuario FROM usuario WHERE LOWER(mail) = %s", (mail,), one=True)
        if existente:
            return jsonify({"error": "Ya existe un usuario registrado con ese correo electrónico.", "campos": {"mail": "Correo ya registrado."}}), 409

        # Seguridad: registro público siempre crea rol 'consejero' (nunca administrador/director)
        rol_seguro = "consejero"
        pw_hash = hash_password(password)
        ahora_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        uid = execute(
            """
            INSERT INTO usuario (nombre, apellido, mail, password_hash, celular, claustro, tipo, rol, estado, mandato_anios, consentimiento_datos, fecha_consentimiento)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 1, %s)
            """,
            (nombre, apellido, mail, pw_hash, celular, claustro, tipo, rol_seguro, "Activo", mandato_anios, ahora_str),
        )
        nuevo = sanitize_user(query("SELECT * FROM usuario WHERE ID_Usuario = %s", (uid,), one=True))
        token = generate_token(nuevo)
        registrar_auditoria("REGISTRO_USUARIO", "usuario", uid, f"Registro público de {mail}", usuario=nuevo)
        return jsonify({
            "mensaje": "Usuario registrado correctamente.",
            "token": token,
            "usuario": nuevo,
        }), 201
    except ValidationError:
        raise
    except Exception as e:
        return jsonify({"error": f"Error al registrar usuario: {str(e)}"}), 500


@token_required
def perfil_actual():
    return jsonify({"usuario": g.current_user}), 200


def solicitar_recuperacion():
    try:
        v = FieldValidator(request.get_json(silent=True) or {})
        mail = v.email("mail", "Correo electrónico", required=True, max_len=150)
        v.raise_if_errors()

        usuario = query("SELECT * FROM usuario WHERE LOWER(mail) = %s", (mail,), one=True)
        if not usuario:
            return jsonify({"mensaje": "Si el correo existe en el sistema, se enviaron las instrucciones de recuperación."}), 200

        codigo = f"{secrets.randbelow(900000) + 100000}"
        expira = (datetime.now() + timedelta(minutes=30)).strftime("%Y-%m-%d %H:%M:%S")
        execute(
            "UPDATE usuario SET reset_token = %s, reset_token_expira = %s WHERE ID_Usuario = %s",
            (codigo, expira, usuario["ID_Usuario"]),
        )

        frontend_url = os.getenv("FRONTEND_URL", "http://localhost:5173").strip().rstrip("/")
        reset_link = f"{frontend_url}/OlvidarContrasenia?{urlencode({'mail': mail, 'codigo': codigo})}"

        texto = (
            f"Hola {usuario['nombre']}, recibimos una solicitud para restablecer tu contraseña "
            f"en el Sistema del Consejo Departamental de Sistemas (UTN-FRT).\n"
            f"Ingresá mediante el siguiente enlace seguro (válido por 30 minutos):\n{reset_link}\n"
            f"También podés ingresar manualmente el código de verificación: {codigo}\n"
            f"Si no realizaste esta solicitud, ignorá este mensaje."
        )
        resultados = registrar_y_enviar_notificacion(
            usuario,
            "Recuperación de contraseña — Consejo Departamental UTN-FRT",
            texto,
            canales=("email", "whatsapp") if usuario.get("celular") else ("email",),
        )
        registrar_auditoria("SOLICITAR_RECUPERACION", "usuario", usuario["ID_Usuario"], "Enlace y código de recuperación generados", usuario=usuario)

        resp = {
            "mensaje": "Se envió el enlace y código de recuperación a sus canales registrados.",
            "envios": resultados,
        }
        if all(r.get("simulado") for r in resultados):
            resp["codigo_temporal_dev"] = codigo
            resp["enlace_recuperacion_dev"] = reset_link
        return jsonify(resp), 200
    except ValidationError:
        raise
    except Exception as e:
        return jsonify({"error": f"Error al solicitar recuperación: {str(e)}"}), 500


def restablecer_contrasena():
    try:
        raw = request.get_json(silent=True) or {}
        norm = dict(raw)
        if "nueva_password" not in norm and "password" in norm:
            norm["nueva_password"] = norm["password"]
        if "codigo" not in norm and "token" in norm:
            norm["codigo"] = norm["token"]

        v = FieldValidator(norm)
        mail = v.email("mail", "Correo electrónico", required=True, max_len=150)
        codigo = v.string("codigo", "Código de verificación", required=True, min_len=6, max_len=20)
        nueva = v.password("nueva_password", "Nueva contraseña", required=True, enforce_policy=True)
        v.raise_if_errors()

        usuario = query("SELECT * FROM usuario WHERE LOWER(mail) = %s", (mail,), one=True)
        if not usuario or str(usuario.get("reset_token") or "") != codigo:
            return jsonify({"error": "Código de verificación inválido.", "campos": {"codigo": "Código incorrecto."}}), 400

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
    except ValidationError:
        raise
    except Exception as e:
        return jsonify({"error": f"Error al restablecer contraseña: {str(e)}"}), 500
