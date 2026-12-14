import re

PARAM_RE = re.compile(r"<(?:(?P<converter>[^:>]+):)?(?P<name>[^>]+)>")

TAG_MAP = {
    "auth": "Autenticación y Seguridad",
    "usuarios": "Usuarios y Ley 27.457",
    "consejeros": "Consejeros y Mandatos",
    "licencias": "Licencias de Consejeros",
    "constituciones": "Constitución del Consejo",
    "actas-proclamacion": "Actas de Proclamación",
    "expedientes": "Expedientes y Trazabilidad",
    "comisiones": "Comisiones",
    "comision-consejero": "Integrantes de Comisión",
    "dictamenes": "Dictámenes de Comisión",
    "reuniones": "Reuniones y Orden del Día",
    "asistencias": "Asistencia y Art. 12",
    "citaciones": "Citaciones",
    "temarios": "Temarios Provisorios",
    "temas": "Temas del Orden del Día",
    "votaciones": "Votaciones Nominales",
    "actas-reunion": "Actas de Sesión",
    "disposiciones": "Disposiciones",
    "estadisticas": "Reportes y Estadísticas",
    "notificaciones": "Notificaciones (Email / WhatsApp)",
    "drive": "Google Drive / Adjuntos",
    "upload": "Google Drive / Adjuntos",
    "parametros": "Parámetros del Sistema",
    "audit-logs": "Auditoría del Sistema",
    "dashboard": "Dashboard",
    "publico": "Portal Público",
}

PUBLIC_ENDPOINTS = {
    "/",
    "/api/publico/resumen",
    "/api/auth/login",
    "/api/auth/register",
    "/api/auth/forgot-password",
    "/api/auth/reset-password",
}


def _flask_rule_to_openapi(rule_str: str):
    params = []

    def _repl(match):
        conv = (match.group("converter") or "string").lower()
        name = match.group("name")
        p_type = "integer" if conv == "int" else "string"
        params.append({
            "name": name,
            "in": "path",
            "required": True,
            "type": p_type,
            "description": f"Identificador de ruta '{name}'",
        })
        return "{" + name + "}"

    oa_path = PARAM_RE.sub(_repl, rule_str)
    return oa_path, params


def _tag_for_path(path: str) -> str:
    parts = [p for p in path.strip("/").split("/") if p]
    if not parts:
        return "Portal Público"
    key = parts[1] if parts[0] == "api" and len(parts) > 1 else parts[0]
    return TAG_MAP.get(key, "General")


def _summary_for_endpoint(method: str, oa_path: str, view_func) -> tuple[str, str]:
    doc = (getattr(view_func, "__doc__", None) or "").strip()
    first_line = doc.splitlines()[0].strip() if doc else ""
    fn_name = getattr(view_func, "__name__", "operacion").replace("_", " ").capitalize()
    summary = first_line or f"{method.upper()} {oa_path} — {fn_name}"
    desc = doc or f"Endpoint {method.upper()} {oa_path} del Sistema de Gestión del Consejo Departamental (UTN-FRT)."
    return summary, desc


def build_openapi_template(app) -> dict:
    """RNF-COMP-05: Genera la especificación OpenAPI/Swagger completa para todos los endpoints registrados."""
    paths = {}
    tags_seen = set()

    for rule in sorted(app.url_map.iter_rules(), key=lambda r: r.rule):
        if rule.rule.startswith(("/static", "/apidocs", "/flasgger_static", "/apispec_")):
            continue
        oa_path, path_params = _flask_rule_to_openapi(rule.rule)
        view_func = app.view_functions.get(rule.endpoint)
        tag = _tag_for_path(rule.rule)
        tags_seen.add(tag)

        methods = [m for m in sorted(rule.methods or []) if m not in ("HEAD", "OPTIONS")]
        if not methods:
            continue

        path_entry = paths.setdefault(oa_path, {})
        for method in methods:
            m_low = method.lower()
            summary, desc = _summary_for_endpoint(method, oa_path, view_func)
            params = list(path_params)

            if m_low in ("post", "put", "patch") and "upload" not in oa_path and "adjuntos" not in oa_path:
                params.append({
                    "name": "body",
                    "in": "body",
                    "required": False,
                    "schema": {"type": "object"},
                    "description": "Carga útil JSON validada por FieldValidator (RNF-SEG-01).",
                })

            op = {
                "tags": [tag],
                "summary": summary,
                "description": desc,
                "produces": ["application/pdf"] if oa_path.endswith("/pdf") else ["application/json"],
                "parameters": params,
                "responses": {
                    "200": {"description": "Operación exitosa"},
                    "400": {"description": "Error de validación de entrada (campos en español)"},
                    "401": {"description": "Token JWT faltante o inválido"},
                    "403": {"description": "Rol sin permisos suficientes (RBAC)"},
                    "404": {"description": "Recurso no encontrado"},
                    "409": {"description": "Conflicto de regla de negocio ERS"},
                },
            }
            if m_low == "post":
                op["responses"]["201"] = {"description": "Recurso creado correctamente"}
            if rule.rule not in PUBLIC_ENDPOINTS:
                op["security"] = [{"BearerAuth": []}]
            path_entry[m_low] = op

    return {
        "swagger": "2.0",
        "info": {
            "title": "API Consejo Departamental de Sistemas — UTN FRT",
            "description": (
                "Especificación OpenAPI completa (RNF-COMP-05) del Sistema de Gestión del Consejo Departamental "
                "de Ingeniería en Sistemas de Información (UTN - Facultad Regional Tucumán). "
                "Incluye autenticación JWT, control de acceso por roles (RBAC), validaciones centralizadas (RNF-SEG-01), "
                "retención histórica 10 años (RNF-LEGAL-04) y cumplimiento Ley 27.457 (RNF-LEGAL-01)."
            ),
            "version": "2.1.0",
        },
        "basePath": "/",
        "schemes": ["http", "https"],
        "securityDefinitions": {
            "BearerAuth": {
                "type": "apiKey",
                "name": "Authorization",
                "in": "header",
                "description": "Token JWT con formato: Bearer <token>",
            }
        },
        "tags": [{"name": t} for t in sorted(tags_seen)],
        "paths": paths,
    }
