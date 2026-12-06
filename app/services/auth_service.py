import os
from datetime import datetime, timedelta, timezone
from functools import wraps
import bcrypt
import jwt
from flask import g, jsonify, request
from app.config.db import query


def _jwt_secret():
    return os.getenv("JWT_SECRET", "utn-frt-consejo-departamental-sistemas-2026-secret-key")


def _jwt_hours():
    try:
        return int(os.getenv("JWT_EXPIRES_HOURS", "12"))
    except ValueError:
        return 12


def hash_password(plain_password: str) -> str:
    return bcrypt.hashpw(plain_password.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")


def verify_password(plain_password: str, password_hash: str) -> bool:
    if not plain_password or not password_hash:
        return False
    try:
        return bcrypt.checkpw(plain_password.encode("utf-8"), password_hash.encode("utf-8"))
    except Exception:
        return False


def generate_token(usuario: dict) -> str:
    now = datetime.now(timezone.utc)
    payload = {
        "sub": str(usuario["ID_Usuario"]),
        "ID_Usuario": usuario["ID_Usuario"],
        "mail": usuario.get("mail"),
        "rol": usuario.get("rol"),
        "nombre": usuario.get("nombre"),
        "apellido": usuario.get("apellido"),
        "iat": now,
        "exp": now + timedelta(hours=_jwt_hours()),
    }
    return jwt.encode(payload, _jwt_secret(), algorithm="HS256")


def decode_token(token: str) -> dict:
    return jwt.decode(token, _jwt_secret(), algorithms=["HS256"])


def sanitize_user(row: dict) -> dict:
    if not row:
        return {}
    clean = dict(row)
    clean.pop("password_hash", None)
    clean.pop("reset_token", None)
    clean.pop("reset_token_expira", None)
    return clean


def extract_bearer_token():
    auth_header = request.headers.get("Authorization", "")
    if auth_header.startswith("Bearer "):
        return auth_header.split(" ", 1)[1].strip()
    token_q = request.args.get("token")
    if token_q:
        return token_q.strip()
    return None


def token_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        token = extract_bearer_token()
        if not token:
            return jsonify({"error": "Autenticación requerida. Debe iniciar sesión."}), 401
        try:
            payload = decode_token(token)
            user = query("SELECT * FROM usuario WHERE ID_Usuario = %s", (payload["ID_Usuario"],), one=True)
            if not user:
                return jsonify({"error": "Usuario no encontrado."}), 401
            if user.get("bloqueado") or user.get("estado") in ("Bloqueado", "Baja", "Inactivo"):
                return jsonify({"error": f"Cuenta inhabilitada ({user.get('estado')}). Contacte al administrador."}), 403
            g.current_user = sanitize_user(user)
        except jwt.ExpiredSignatureError:
            return jsonify({"error": "Su sesión ha expirado. Vuelva a iniciar sesión."}), 401
        except jwt.InvalidTokenError:
            return jsonify({"error": "Token inválido."}), 401
        return f(*args, **kwargs)

    return decorated


def roles_required(*roles_permitidos):
    roles_lower = {r.lower() for r in roles_permitidos}

    def decorator(f):
        @wraps(f)
        @token_required
        def decorated(*args, **kwargs):
            user_rol = (g.current_user.get("rol") or "").lower()
            if user_rol not in roles_lower:
                return jsonify({
                    "error": "No tiene permisos suficientes para realizar esta operación.",
                    "rol_requerido": sorted(roles_lower),
                    "rol_actual": user_rol,
                }), 403
            return f(*args, **kwargs)

        return decorated

    return decorator
