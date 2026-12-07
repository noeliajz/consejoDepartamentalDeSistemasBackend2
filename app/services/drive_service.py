import base64
import io
import os
import pickle
import time
import uuid
from urllib.parse import urlparse

from google.auth.transport.requests import Request
from google_auth_oauthlib.flow import Flow
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload, MediaIoBaseDownload
from werkzeug.utils import secure_filename

BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
UPLOAD_DIR = os.path.join(BASE_DIR, "uploads")
os.makedirs(UPLOAD_DIR, exist_ok=True)

SCOPES = [
    "https://www.googleapis.com/auth/drive.file",
    "https://www.googleapis.com/auth/drive.readonly",
]

# Estados OAuth temporales en memoria (CSRF + PKCE code_verifier)
_PENDING_OAUTH_STATES = {}
_OAUTH_STATE_TTL_SECONDS = 900  # 15 minutos
_CACHED_FOLDER = {"id": None, "name": None}


def _token_path():
    rel = os.getenv("GOOGLE_TOKEN_FILE", "token.pickle")
    return rel if os.path.isabs(rel) else os.path.join(BASE_DIR, rel)


def _credentials_path():
    rel = os.getenv("GOOGLE_CREDENTIALS_FILE", "credentials.json")
    return rel if os.path.isabs(rel) else os.path.join(BASE_DIR, rel)


def _bootstrap_drive_files_from_env():
    """En entornos cloud (Railway), materializa credentials.json y token.pickle desde variables de entorno."""
    cpath = _credentials_path()
    if not os.path.exists(cpath):
        creds_json = os.getenv("GOOGLE_CREDENTIALS_JSON", "").strip()
        if creds_json:
            try:
                with open(cpath, "w", encoding="utf-8") as f:
                    f.write(creds_json)
            except Exception:
                pass

    tpath = _token_path()
    if not os.path.exists(tpath):
        token_b64 = os.getenv("GOOGLE_TOKEN_PICKLE_B64", "").strip()
        if token_b64:
            try:
                raw = base64.b64decode(token_b64)
                with open(tpath, "wb") as f:
                    f.write(raw)
            except Exception:
                pass


def _default_account_email():
    return os.getenv("GOOGLE_DRIVE_ACCOUNT_EMAIL", "consejodepsistemas@gmail.com").strip()


def _default_folder_name():
    return os.getenv("GOOGLE_DRIVE_FOLDER_NAME", "Consejo Departamental UTN-FRT").strip()


def _default_redirect_uri():
    return os.getenv(
        "GOOGLE_OAUTH_REDIRECT_URI",
        "http://localhost:5000/api/drive/oauth/callback",
    ).strip()


def _default_frontend_url():
    return os.getenv("FRONTEND_URL", "http://localhost:5173").strip().rstrip("/")


def _cleanup_expired_states():
    now = time.time()
    expired = [
        st
        for st, data in _PENDING_OAUTH_STATES.items()
        if now - data.get("created_at", 0) > _OAUTH_STATE_TTL_SECONDS
    ]
    for st in expired:
        _PENDING_OAUTH_STATES.pop(st, None)


def _save_credentials(creds):
    tpath = _token_path()
    tmp_path = f"{tpath}.tmp"
    with open(tmp_path, "wb") as token:
        pickle.dump(creds, token)
    os.replace(tmp_path, tpath)


def get_drive_credentials():
    _bootstrap_drive_files_from_env()
    tpath = _token_path()
    creds = None
    if os.path.exists(tpath):
        try:
            with open(tpath, "rb") as token:
                creds = pickle.load(token)
        except Exception:
            creds = None
    if creds and creds.expired and creds.refresh_token:
        try:
            creds.refresh(Request())
            _save_credentials(creds)
        except Exception:
            creds = None
    if creds and creds.valid:
        return creds
    return None


def get_drive_service():
    creds = get_drive_credentials()
    if not creds:
        return None
    return build("drive", "v3", credentials=creds, cache_discovery=False)


def _get_connected_user_info(service):
    try:
        about = service.about().get(fields="user(emailAddress, displayName)").execute()
        user = about.get("user", {})
        return user.get("emailAddress"), user.get("displayName")
    except Exception:
        return None, None


def get_or_create_target_folder(service):
    """Obtiene el folder_id configurado o crea/reutiliza la carpeta institucional en Drive."""
    env_folder_id = os.getenv("GOOGLE_DRIVE_FOLDER_ID", "").strip()
    if env_folder_id:
        return env_folder_id, None

    folder_name = _default_folder_name()
    if not folder_name:
        return "", None

    if _CACHED_FOLDER["id"] and _CACHED_FOLDER["name"] == folder_name:
        try:
            meta = (
                service.files()
                .get(fileId=_CACHED_FOLDER["id"], fields="id, name, trashed")
                .execute()
            )
            if meta and not meta.get("trashed"):
                return meta["id"], meta.get("name", folder_name)
        except Exception:
            _CACHED_FOLDER["id"] = None

    safe_name = folder_name.replace("'", "\\'")
    q = (
        f"mimeType = 'application/vnd.google-apps.folder' "
        f"and name = '{safe_name}' and trashed = false"
    )
    res = (
        service.files()
        .list(q=q, spaces="drive", pageSize=5, fields="files(id, name)")
        .execute()
    )
    existing = res.get("files", [])
    if existing:
        folder_id = existing[0]["id"]
        _CACHED_FOLDER["id"] = folder_id
        _CACHED_FOLDER["name"] = folder_name
        return folder_id, existing[0].get("name", folder_name)

    created = (
        service.files()
        .create(
            body={
                "name": folder_name,
                "mimeType": "application/vnd.google-apps.folder",
            },
            fields="id, name",
        )
        .execute()
    )
    folder_id = created["id"]
    _CACHED_FOLDER["id"] = folder_id
    _CACHED_FOLDER["name"] = folder_name
    return folder_id, created.get("name", folder_name)


def create_oauth_authorization_url(redirect_uri=None, frontend_url=None) -> dict:
    """Genera la URL oficial de autorización OAuth 2.0 de Google."""
    _bootstrap_drive_files_from_env()
    creds_path = _credentials_path()
    if not os.path.exists(creds_path):
        raise FileNotFoundError(
            f"No se encontró el archivo de credenciales OAuth ({os.path.basename(creds_path)})."
        )

    _cleanup_expired_states()

    effective_redirect = (redirect_uri or _default_redirect_uri()).strip()
    # Normalizar 127.0.0.1 a localhost para coincidir con redirect_uris=['http://localhost']
    parsed = urlparse(effective_redirect)
    if parsed.hostname == "127.0.0.1":
        effective_redirect = effective_redirect.replace("127.0.0.1", "localhost", 1)

    effective_frontend = (frontend_url or _default_frontend_url()).strip().rstrip("/")
    account_hint = _default_account_email()

    flow = Flow.from_client_secrets_file(
        creds_path,
        scopes=SCOPES,
        redirect_uri=effective_redirect,
    )

    auth_kwargs = {
        "access_type": "offline",
        "include_granted_scopes": "true",
        "prompt": "consent",
    }
    if account_hint:
        auth_kwargs["login_hint"] = account_hint

    auth_url, state = flow.authorization_url(**auth_kwargs)

    _PENDING_OAUTH_STATES[state] = {
        "code_verifier": getattr(flow, "code_verifier", None),
        "redirect_uri": effective_redirect,
        "frontend_url": effective_frontend,
        "created_at": time.time(),
    }

    return {
        "auth_url": auth_url,
        "state": state,
        "account_hint": account_hint,
        "redirect_uri": effective_redirect,
    }


def complete_oauth_callback(code: str, state: str) -> dict:
    """Intercambia el código OAuth de Google por tokens y guarda token.pickle."""
    _cleanup_expired_states()
    pending = _PENDING_OAUTH_STATES.pop(state, None)
    if not pending:
        raise ValueError("La sesión de autorización OAuth expiró o es inválida. Intentá conectar nuevamente.")

    creds_path = _credentials_path()
    if not os.path.exists(creds_path):
        raise FileNotFoundError("No se encontró credentials.json en el servidor.")

    os.environ["OAUTHLIB_RELAX_TOKEN_SCOPE"] = "1"
    flow = Flow.from_client_secrets_file(
        creds_path,
        scopes=SCOPES,
        state=state,
        redirect_uri=pending["redirect_uri"],
    )
    if pending.get("code_verifier"):
        flow.code_verifier = pending["code_verifier"]

    flow.fetch_token(code=code)
    creds = flow.credentials
    _save_credentials(creds)
    _CACHED_FOLDER["id"] = None

    service = build("drive", "v3", credentials=creds, cache_discovery=False)
    email, display_name = _get_connected_user_info(service)
    folder_id, folder_name = get_or_create_target_folder(service)

    return {
        "conectado": True,
        "cuenta": email,
        "nombre_cuenta": display_name,
        "folder_id": folder_id,
        "folder_name": folder_name,
        "frontend_url": pending.get("frontend_url") or _default_frontend_url(),
    }


def disconnect_drive() -> bool:
    """Elimina el token OAuth guardado y desconecta Google Drive."""
    _CACHED_FOLDER["id"] = None
    _CACHED_FOLDER["name"] = None
    tpath = _token_path()
    if os.path.exists(tpath):
        os.remove(tpath)
        return True
    return False


def drive_status() -> dict:
    _bootstrap_drive_files_from_env()
    creds_exists = os.path.exists(_credentials_path())
    token_exists = os.path.exists(_token_path())
    service = get_drive_service()
    cuenta = None
    nombre_cuenta = None
    folder_id = os.getenv("GOOGLE_DRIVE_FOLDER_ID", "").strip()
    folder_name = _default_folder_name()
    folder_url = None

    if service is not None:
        cuenta, nombre_cuenta = _get_connected_user_info(service)
        try:
            fid, fname = get_or_create_target_folder(service)
            if fid:
                folder_id = fid
                folder_url = f"https://drive.google.com/drive/folders/{fid}"
            if fname:
                folder_name = fname
        except Exception:
            pass

    return {
        "credentials_configurado": creds_exists,
        "token_presente": token_exists,
        "conectado": service is not None,
        "cuenta": cuenta,
        "nombre_cuenta": nombre_cuenta,
        "cuenta_esperada": _default_account_email(),
        "folder_id": folder_id or None,
        "folder_name": folder_name or None,
        "folder_url": folder_url,
        "modo": "google_drive" if service is not None else "almacenamiento_local_respaldo",
        "carpeta_local": UPLOAD_DIR,
    }


def save_local_file(file_storage=None, raw_bytes=None, filename="archivo.bin"):
    safe_name = secure_filename(filename or "archivo.bin") or "archivo.bin"
    unique_name = f"{uuid.uuid4().hex[:10]}_{safe_name}"
    dest = os.path.join(UPLOAD_DIR, unique_name)
    if file_storage is not None:
        file_storage.save(dest)
    elif raw_bytes is not None:
        with open(dest, "wb") as f:
            f.write(raw_bytes)
    size = os.path.getsize(dest) if os.path.exists(dest) else 0
    return {
        "nombreOriginal": filename,
        "nombreArchivo": unique_name,
        "rutaLocal": dest,
        "tamanoBytes": size,
    }


def upload_to_drive_or_local(local_path: str, display_name: str, mime_type: str = "application/octet-stream"):
    service = get_drive_service()
    if not service:
        return {
            "storage": "local",
            "driveFileId": None,
            "driveUrl": None,
            "name": display_name,
            "localFile": os.path.basename(local_path),
        }

    folder_id, _ = get_or_create_target_folder(service)
    metadata = {"name": display_name}
    if folder_id:
        metadata["parents"] = [folder_id]

    media = MediaFileUpload(local_path, mimetype=mime_type, resumable=True)
    created = (
        service.files()
        .create(body=metadata, media_body=media, fields="id, name, webViewLink, mimeType, size")
        .execute()
    )
    return {
        "storage": "google_drive",
        "driveFileId": created.get("id"),
        "driveUrl": created.get("webViewLink") or f"https://drive.google.com/file/d/{created.get('id')}/view",
        "name": created.get("name"),
        "localFile": os.path.basename(local_path),
    }


def list_drive_and_local_files():
    service = get_drive_service()
    if service:
        folder_id, _ = get_or_create_target_folder(service)
        base_q = "trashed = false and mimeType != 'application/vnd.google-apps.folder'"
        q = f"{base_q} and '{folder_id}' in parents" if folder_id else base_q
        res = (
            service.files()
            .list(
                q=q,
                orderBy="modifiedTime desc",
                pageSize=100,
                fields="files(id, name, mimeType, size, webViewLink, modifiedTime)",
            )
            .execute()
        )
        files = []
        for item in res.get("files", []):
            item["storage"] = "google_drive"
            if not item.get("webViewLink") and item.get("id"):
                item["webViewLink"] = f"https://drive.google.com/file/d/{item['id']}/view"
            files.append(item)
        return {"storage": "google_drive", "files": files}

    local_files = []
    for fname in sorted(os.listdir(UPLOAD_DIR), reverse=True):
        fpath = os.path.join(UPLOAD_DIR, fname)
        if os.path.isfile(fpath):
            local_files.append({
                "id": fname,
                "name": fname,
                "size": os.path.getsize(fpath),
                "storage": "local",
            })
    return {"storage": "local", "files": local_files}


def download_file_bytes(file_id: str):
    """Descarga bytes desde Google Drive o desde uploads/ local."""
    local_candidate = os.path.join(UPLOAD_DIR, os.path.basename(file_id))
    if os.path.isfile(local_candidate):
        with open(local_candidate, "rb") as f:
            return f.read(), os.path.basename(local_candidate), "application/octet-stream"

    service = get_drive_service()
    if not service:
        return None, None, None

    meta = service.files().get(fileId=file_id, fields="id, name, mimeType").execute()
    mime = meta.get("mimeType", "application/octet-stream")
    name = meta.get("name", file_id)

    if mime == "application/vnd.google-apps.document":
        request = service.files().export_media(fileId=file_id, mimeType="application/pdf")
        mime = "application/pdf"
        if not name.lower().endswith(".pdf"):
            name = f"{name}.pdf"
    elif mime == "application/vnd.google-apps.spreadsheet":
        request = service.files().export_media(
            fileId=file_id,
            mimeType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
        mime = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        if not name.lower().endswith(".xlsx"):
            name = f"{name}.xlsx"
    elif mime.startswith("application/vnd.google-apps."):
        request = service.files().export_media(fileId=file_id, mimeType="application/pdf")
        mime = "application/pdf"
        if not name.lower().endswith(".pdf"):
            name = f"{name}.pdf"
    else:
        request = service.files().get_media(fileId=file_id)

    fh = io.BytesIO()
    downloader = MediaIoBaseDownload(fh, request)
    done = False
    while not done:
        _, done = downloader.next_chunk()
    return fh.getvalue(), name, mime


def delete_drive_or_local(file_id: str) -> bool:
    if not file_id:
        return False
    local_candidate = os.path.join(UPLOAD_DIR, os.path.basename(file_id))
    if os.path.isfile(local_candidate):
        os.remove(local_candidate)
        return True
    service = get_drive_service()
    if not service:
        return False
    service.files().delete(fileId=file_id).execute()
    return True
