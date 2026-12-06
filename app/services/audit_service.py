import json
from flask import g, has_request_context, request
from app.config.db import query, execute


def registrar_auditoria(accion, entidad, entidad_id=None, detalle=None, usuario=None):
    """Registra una operacion en la tabla audit_log (RF-SYA-01 / RF-US-05)."""
    try:
        user = usuario
        ip = None
        if has_request_context():
            if user is None:
                user = getattr(g, "current_user", None)
            ip = request.headers.get("X-Forwarded-For", request.remote_addr)

        uid = user.get("ID_Usuario") if isinstance(user, dict) else None
        uname = (
            f"{user.get('nombre', '')} {user.get('apellido', '')}".strip()
            if isinstance(user, dict)
            else "Sistema"
        )
        rol = user.get("rol") if isinstance(user, dict) else "sistema"

        if isinstance(detalle, (dict, list)):
            detalle_str = json.dumps(detalle, ensure_ascii=False, default=str)
        elif detalle is not None:
            detalle_str = str(detalle)
        else:
            detalle_str = None

        execute(
            """
            INSERT INTO audit_log (ID_Usuario, usuarioNombre, rol, accion, entidad, entidadId, detalle, ip)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (uid, uname, rol, accion, entidad, str(entidad_id) if entidad_id is not None else None, detalle_str, ip),
        )
    except Exception:
        # La auditoria no debe tumbar un endpoint si ya se confirmo el cambio principal,
        # pero en tests / desarrollo podemos inspeccionar fallos aparte.
        pass


def obtener_parametro(clave, default=None):
    row = query("SELECT valor, tipoDato FROM parametros_sistema WHERE clave = %s", (clave,), one=True)
    if not row:
        return default
    val = row["valor"]
    tipo = row.get("tipoDato", "string")
    if tipo == "int":
        try:
            return int(val)
        except ValueError:
            return default
    if tipo == "bool":
        return str(val).lower() in ("1", "true", "si", "yes")
    if tipo == "json":
        try:
            return json.loads(val)
        except Exception:
            return default
    return val


def listar_parametros():
    return query("SELECT * FROM parametros_sistema ORDER BY clave ASC")


def actualizar_parametro(clave, valor, usuario_id=None, descripcion=None, tipo_dato=None):
    existente = query("SELECT * FROM parametros_sistema WHERE clave = %s", (clave,), one=True)
    val_str = json.dumps(valor, ensure_ascii=False) if isinstance(valor, (dict, list)) else str(valor)
    if existente:
        execute(
            "UPDATE parametros_sistema SET valor = %s, actualizadoPor = %s WHERE clave = %s",
            (val_str, usuario_id, clave),
        )
    else:
        execute(
            """
            INSERT INTO parametros_sistema (clave, valor, descripcion, tipoDato, actualizadoPor)
            VALUES (%s, %s, %s, %s, %s)
            """,
            (clave, val_str, descripcion or clave, tipo_dato or "string", usuario_id),
        )
    return query("SELECT * FROM parametros_sistema WHERE clave = %s", (clave,), one=True)
