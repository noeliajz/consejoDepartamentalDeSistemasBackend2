import io
import os
import pickle
import uuid
from werkzeug.utils import secure_filename
from google.auth.transport.requests import Request
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload, MediaIoBaseDownload

BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
UPLOAD_DIR = os.path.join(BASE_DIR, "uploads")
os.makedirs(UPLOAD_DIR, exist_ok=True)

SCOPES = [
    "https://www.googleapis.com/auth/drive.file",
    "https://www.googleapis.com/auth/drive.readonly",
]


def _token_path():
    rel = os.getenv("GOOGLE_TOKEN_FILE", "token.pickle")
    return rel if os.path.isabs(rel) else os.path.join(BASE_DIR, rel)


def _credentials_path():
    rel = os.getenv("GOOGLE_CREDENTIALS_FILE", "credentials.json")
    return rel if os.path.isabs(rel) else os.path.join(BASE_DIR, rel)


def get_drive_credentials():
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
            with open(tpath, "wb") as token:
                pickle.dump(creds, token)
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


def drive_status() -> dict:
    creds_exists = os.path.exists(_credentials_path())
    token_exists = os.path.exists(_token_path())
    service = get_drive_service()
    return {
        "credentials_configurado": creds_exists,
        "token_presente": token_exists,
        "conectado": service is not None,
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
    folder_id = os.getenv("GOOGLE_DRIVE_FOLDER_ID", "").strip()
    if not service:
        return {
            "storage": "local",
            "driveFileId": None,
            "driveUrl": None,
            "name": display_name,
            "localFile": os.path.basename(local_path),
        }

    metadata = {"name": display_name}
    if folder_id:
        metadata["parents"] = [folder_id]

    media = MediaFileUpload(local_path, mimetype=mime_type, resumable=True)
    created = (
        service.files()
        .create(body=metadata, media_body=media, fields="id, name, webViewLink, mimeType")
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
        folder_id = os.getenv("GOOGLE_DRIVE_FOLDER_ID", "").strip()
        q = f"trashed = false and '{folder_id}' in parents" if folder_id else "trashed = false"
        res = (
            service.files()
            .list(q=q, pageSize=50, fields="files(id, name, mimeType, size, webViewLink, modifiedTime)")
            .execute()
        )
        return {"storage": "google_drive", "files": res.get("files", [])}

    local_files = []
    for fname in sorted(os.listdir(UPLOAD_DIR)):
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
    request = service.files().get_media(fileId=file_id)
    fh = io.BytesIO()
    downloader = MediaIoBaseDownload(fh, request)
    done = False
    while not done:
        _, done = downloader.next_chunk()
    return fh.getvalue(), meta.get("name", file_id), meta.get("mimeType", "application/octet-stream")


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
