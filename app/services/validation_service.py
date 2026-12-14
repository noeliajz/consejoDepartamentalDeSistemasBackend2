import json
import os
import re
from datetime import date, datetime
from flask import jsonify
from app.services.audit_service import obtener_parametro

# Expresiones regulares institucionales
EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,63}$")
NOMBRE_RE = re.compile(r"^[A-Za-zÁÉÍÓÚáéíóúÑñÜü'\-.\s]+$")
TELEFONO_RE = re.compile(r"^[0-9+\-\s()]{7,30}$")
EXP_NUM_RE = re.compile(r"^[A-Za-z0-9/\-_.\s]+$")
DNI_LEGAJO_RE = re.compile(r"^[A-Za-z0-9.\-/\s]+$")
FECHA_ISO_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
CONTROL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
SCRIPT_TAG_RE = re.compile(r"<\s*/?\s*script\b|javascript\s*:|on\w+\s*=", re.IGNORECASE)

EXTENSIONES_DEFAULT = {"pdf", "docx", "xlsx", "jpg", "jpeg", "png"}
TAMANO_MAX_MB_DEFAULT = 10


class ValidationError(Exception):
    """Error de validación con detalle por campo y mensaje en español (RNF-USAB-03/05)."""

    def __init__(self, message: str, fields: dict = None, status_code: int = 400):
        super().__init__(message)
        self.message = message
        self.fields = fields or {}
        self.status_code = status_code

    def to_response(self):
        payload = {"error": self.message}
        if self.fields:
            payload["campos"] = self.fields
        return jsonify(payload), self.status_code


class FieldValidator:
    """Acumula errores por campo para devolver todos los fallos de entrada juntos."""

    def __init__(self, data: dict):
        if data is None:
            data = {}
        if not isinstance(data, dict):
            raise ValidationError("El cuerpo de la solicitud debe ser un objeto JSON válido.")
        self.data = data
        self.errors = {}

    def add_error(self, field: str, msg: str):
        if field not in self.errors:
            self.errors[field] = msg

    def raise_if_errors(self):
        if self.errors:
            first_msg = next(iter(self.errors.values()))
            raise ValidationError(first_msg, fields=self.errors, status_code=400)

    def _clean_str(self, value) -> str:
        text = str(value).strip()
        text = CONTROL_CHARS_RE.sub("", text)
        return text

    def check_safe_text(self, field: str, label: str, text: str) -> str:
        if SCRIPT_TAG_RE.search(text):
            self.add_error(field, f"{label} contiene contenido potencialmente inseguro no permitido.")
        return text

    def string(
        self,
        field: str,
        label: str,
        *,
        required: bool = False,
        min_len: int = 0,
        max_len: int = 255,
        pattern=None,
        pattern_msg: str = None,
        default=None,
        lowercase: bool = False,
    ):
        raw = self.data.get(field)
        if raw is None or (isinstance(raw, str) and raw.strip() == ""):
            if required:
                self.add_error(field, f"El campo '{label}' es obligatorio.")
                return default
            return default
        if not isinstance(raw, (str, int, float)):
            self.add_error(field, f"El campo '{label}' debe ser un texto válido.")
            return default

        val = self._clean_str(raw)
        if lowercase:
            val = val.lower()

        if len(val) < min_len:
            self.add_error(field, f"El campo '{label}' debe tener al menos {min_len} caracteres.")
        elif len(val) > max_len:
            self.add_error(field, f"El campo '{label}' no puede superar los {max_len} caracteres (actual: {len(val)}).")
        elif pattern and not pattern.match(val):
            self.add_error(field, pattern_msg or f"El formato de '{label}' no es válido.")

        self.check_safe_text(field, label, val)
        return val

    def email(self, field: str = "mail", label: str = "Correo electrónico", *, required: bool = True, max_len: int = 150, default=None):
        raw = self.data.get(field)
        if raw is None and field == "mail":
            raw = self.data.get("email")
        if raw is None or (isinstance(raw, str) and raw.strip() == ""):
            if required:
                self.add_error(field, f"El campo '{label}' es obligatorio.")
            return default
        if not isinstance(raw, str):
            self.add_error(field, f"El campo '{label}' debe ser un texto válido.")
            return default

        val = self._clean_str(raw).lower()
        if len(val) > max_len:
            self.add_error(field, f"El campo '{label}' no puede superar los {max_len} caracteres.")
        elif not EMAIL_RE.match(val):
            self.add_error(field, "El correo electrónico no tiene un formato válido (ejemplo: usuario@frt.utn.edu.ar).")
        return val

    def phone(self, field: str = "celular", label: str = "Celular", *, required: bool = False, max_len: int = 30, default=None):
        raw = self.data.get(field)
        if raw is None or (isinstance(raw, str) and raw.strip() == ""):
            if required:
                self.add_error(field, f"El campo '{label}' es obligatorio.")
            return default
        val = self._clean_str(raw)
        if len(val) > max_len:
            self.add_error(field, f"El campo '{label}' no puede superar los {max_len} caracteres.")
            return val
        digits = re.sub(r"\D", "", val)
        if not TELEFONO_RE.match(val) or len(digits) < 7 or len(digits) > 15:
            self.add_error(field, "El número de teléfono debe tener entre 7 y 15 dígitos (ejemplo: 3815123456).")
        return val

    def password(self, field: str = "password", label: str = "Contraseña", *, required: bool = True, enforce_policy: bool = True):
        raw = self.data.get(field)
        if raw is None or raw == "":
            if required:
                self.add_error(field, f"El campo '{label}' es obligatorio.")
            return None
        if not isinstance(raw, str):
            self.add_error(field, f"El campo '{label}' debe ser texto.")
            return None
        if len(raw) > 128:
            self.add_error(field, f"El campo '{label}' no puede superar los 128 caracteres.")
            return raw
        if enforce_policy:
            errores_pw = validar_politica_contrasena(raw)
            if errores_pw:
                self.add_error(field, f"La contraseña no cumple la política de seguridad (RNF-SEG-01): {'; '.join(errores_pw)}.")
        return raw

    def integer(
        self,
        field: str,
        label: str,
        *,
        required: bool = False,
        min_val: int = None,
        max_val: int = None,
        default=None,
    ):
        raw = self.data.get(field)
        if raw is None or raw == "":
            if required:
                self.add_error(field, f"El campo '{label}' es obligatorio.")
            return default
        if isinstance(raw, bool):
            self.add_error(field, f"El campo '{label}' debe ser un número entero.")
            return default
        try:
            if isinstance(raw, float) and not raw.is_integer():
                raise ValueError()
            val = int(raw)
        except (ValueError, TypeError):
            self.add_error(field, f"El campo '{label}' debe ser un número entero válido.")
            return default

        if min_val is not None and val < min_val:
            self.add_error(field, f"El campo '{label}' debe ser mayor o igual a {min_val}.")
        elif max_val is not None and val > max_val:
            self.add_error(field, f"El campo '{label}' debe ser menor o igual a {max_val}.")
        return val

    def iso_date(
        self,
        field: str,
        label: str,
        *,
        required: bool = False,
        min_year: int = 1990,
        max_year: int = 2100,
        default=None,
    ):
        raw = self.data.get(field)
        if raw is None or (isinstance(raw, str) and raw.strip() == ""):
            if required:
                self.add_error(field, f"El campo '{label}' es obligatorio.")
            return default
        if isinstance(raw, datetime):
            raw = raw.date().isoformat()
        elif isinstance(raw, date):
            raw = raw.isoformat()
        else:
            raw = str(raw).strip()[:10]

        if not FECHA_ISO_RE.match(raw):
            self.add_error(field, f"El campo '{label}' debe tener formato de fecha válido (AAAA-MM-DD).")
            return default
        try:
            parsed = date.fromisoformat(raw)
        except ValueError:
            self.add_error(field, f"El campo '{label}' no corresponde a una fecha existente.")
            return default

        if parsed.year < min_year or parsed.year > max_year:
            self.add_error(field, f"El año de '{label}' debe estar entre {min_year} y {max_year}.")
        return parsed.isoformat()

    def enum(
        self,
        field: str,
        label: str,
        allowed,
        *,
        required: bool = False,
        default=None,
        case_insensitive: bool = False,
    ):
        raw = self.data.get(field)
        if raw is None or (isinstance(raw, str) and raw.strip() == ""):
            if required:
                self.add_error(field, f"Debe seleccionar un valor para '{label}'.")
            return default
        val = self._clean_str(raw)
        if case_insensitive:
            mapa = {str(a).lower(): a for a in allowed}
            if val.lower() not in mapa:
                self.add_error(field, f"Valor inválido para '{label}'. Opciones permitidas: {', '.join(map(str, allowed))}.")
                return default
            return mapa[val.lower()]
        if val not in allowed:
            self.add_error(field, f"Valor inválido para '{label}'. Opciones permitidas: {', '.join(map(str, allowed))}.")
            return default
        return val

    def boolean(self, field: str, label: str, *, default: bool = False) -> bool:
        raw = self.data.get(field)
        if raw is None:
            return default
        if isinstance(raw, bool):
            return raw
        if isinstance(raw, int) and raw in (0, 1):
            return bool(raw)
        if isinstance(raw, str):
            low = raw.strip().lower()
            if low in ("true", "1", "si", "sí", "yes"):
                return True
            if low in ("false", "0", "no"):
                return False
        self.add_error(field, f"El campo '{label}' debe ser verdadero o falso.")
        return default

    def date_order(self, start_field: str, start_val, end_field: str, end_val, msg: str = None):
        if start_val and end_val and start_val > end_val:
            self.add_error(
                end_field,
                msg or f"La fecha de fin no puede ser anterior a la fecha de inicio ({start_val}).",
            )


def validar_politica_contrasena(password: str) -> list:
    """RNF-SEG-01: mínimo 8 caracteres, mayúscula, minúscula, número y carácter especial."""
    errores = []
    if len(password) < 8:
        errores.append("mínimo 8 caracteres")
    if not re.search(r"[A-Z]", password):
        errores.append("al menos una letra mayúscula")
    if not re.search(r"[a-z]", password):
        errores.append("al menos una letra minúscula")
    if not re.search(r"[0-9]", password):
        errores.append("al menos un número")
    if not re.search(r"[^A-Za-z0-9\s]", password):
        errores.append("al menos un carácter especial (ej. !@#$%*)")
    return errores


def obtener_formatos_adjuntos_permitidos() -> set:
    raw = obtener_parametro("formatos_adjuntos_permitidos", "pdf,docx,xlsx,jpg,jpeg,png")
    if isinstance(raw, list):
        items = raw
    else:
        items = str(raw or "").split(",")
    cleaned = {x.strip().lower().lstrip(".") for x in items if x and x.strip()}
    return cleaned or EXTENSIONES_DEFAULT


def obtener_tamano_max_adjunto_bytes() -> int:
    mb = obtener_parametro("tamano_max_adjunto_mb", TAMANO_MAX_MB_DEFAULT)
    try:
        mb_int = max(1, min(int(mb), 50))
    except (ValueError, TypeError):
        mb_int = TAMANO_MAX_MB_DEFAULT
    return mb_int * 1024 * 1024


def validar_archivo_subido(file_storage) -> dict:
    """
    RF-EXP-11 / RF-SYA-03 / RNF-RD-06:
    Valida extensión permitida (PDF, DOCX, XLSX, JPG, PNG o parámetro del sistema),
    tamaño máximo (10 MB) y evita archivos vacíos o peligrosos.
    """
    if not file_storage or not getattr(file_storage, "filename", None):
        raise ValidationError("Debe seleccionar un archivo válido para subir.", fields={"file": "Archivo obligatorio."})

    filename = str(file_storage.filename).strip()
    if len(filename) > 255:
        raise ValidationError("El nombre del archivo no puede superar los 255 caracteres.", fields={"file": "Nombre demasiado largo."})

    ext = os.path.splitext(filename)[1].lower().lstrip(".")
    permitidos = obtener_formatos_adjuntos_permitidos()
    if not ext or ext not in permitidos:
        lista_fmt = ", ".join(sorted(permitidos)).upper()
        raise ValidationError(
            f"Formato de archivo '.{ext or 'sin extensión'}' no permitido. Formatos admitidos: {lista_fmt}.",
            fields={"file": f"Use uno de los formatos admitidos: {lista_fmt}."},
        )

    # Medir tamaño sin consumir el stream
    stream = file_storage.stream
    pos = stream.tell()
    stream.seek(0, os.SEEK_END)
    size = stream.tell()
    stream.seek(pos)

    if size <= 0:
        raise ValidationError("El archivo seleccionado está vacío (0 bytes).", fields={"file": "El archivo no puede estar vacío."})

    max_bytes = obtener_tamano_max_adjunto_bytes()
    if size > max_bytes:
        max_mb = max_bytes // (1024 * 1024)
        actual_mb = round(size / (1024 * 1024), 2)
        raise ValidationError(
            f"El archivo excede el tamaño máximo permitido de {max_mb} MB (archivo actual: {actual_mb} MB). Comprimilo o dividilo antes de volver a subirlo.",
            fields={"file": f"Máximo permitido: {max_mb} MB."},
            status_code=413,
        )

    return {"filename": filename, "extension": ext, "size": size}


def validar_parametro_sistema(clave: str, valor, tipo_dato: str = "string"):
    """Valida tipo de dato y longitud de parámetros operativos (RF-SYA-03)."""
    if not clave or not isinstance(clave, str) or len(clave.strip()) > 100:
        raise ValidationError("La clave del parámetro es inválida o supera 100 caracteres.")
    val_str = json.dumps(valor, ensure_ascii=False) if isinstance(valor, (dict, list)) else str(valor if valor is not None else "").strip()
    if not val_str:
        raise ValidationError(f"El valor para el parámetro '{clave}' no puede estar vacío.", fields={clave: "Valor obligatorio."})
    if len(val_str) > 255:
        raise ValidationError(f"El valor de '{clave}' no puede superar los 255 caracteres.", fields={clave: "Máximo 255 caracteres."})

    if tipo_dato == "int":
        try:
            n = int(val_str)
        except ValueError:
            raise ValidationError(f"El parámetro '{clave}' debe ser un número entero.", fields={clave: "Debe ser entero."})
        if n < 1 or n > 365:
            raise ValidationError(f"El parámetro '{clave}' debe estar entre 1 y 365.", fields={clave: "Rango permitido: 1 a 365."})
    elif tipo_dato == "bool":
        if val_str.lower() not in ("0", "1", "true", "false", "si", "no"):
            raise ValidationError(f"El parámetro '{clave}' debe ser booleano (true/false).", fields={clave: "Debe ser booleano."})
    elif tipo_dato == "json":
        try:
            json.loads(val_str)
        except Exception:
            raise ValidationError(f"El parámetro '{clave}' debe contener un JSON válido.", fields={clave: "JSON inválido."})
    elif clave == "formatos_adjuntos_permitidos":
        exts = [e.strip().lower().lstrip(".") for e in val_str.split(",") if e.strip()]
        if not exts or any(not re.match(r"^[a-z0-9]{2,10}$", e) for e in exts):
            raise ValidationError(
                "Los formatos permitidos deben ser extensiones válidas separadas por coma (ej: pdf,docx,xlsx,jpg,png).",
                fields={clave: "Formato inválido."},
            )
    return val_str


def parse_query_date(value, label="fecha"):
    if not value:
        return None
    s = str(value).strip()[:10]
    if not FECHA_ISO_RE.match(s):
        raise ValidationError(f"El filtro '{label}' debe tener formato AAAA-MM-DD.")
    try:
        date.fromisoformat(s)
    except ValueError:
        raise ValidationError(f"El filtro '{label}' no es una fecha válida.")
    return s


def parse_query_int(value, label="número", min_val=None, max_val=None):
    if value is None or str(value).strip() == "":
        return None
    try:
        n = int(str(value).strip())
    except ValueError:
        raise ValidationError(f"El filtro '{label}' debe ser un número entero.")
    if min_val is not None and n < min_val:
        raise ValidationError(f"El filtro '{label}' debe ser mayor o igual a {min_val}.")
    if max_val is not None and n > max_val:
        raise ValidationError(f"El filtro '{label}' debe ser menor o igual a {max_val}.")
    return n
