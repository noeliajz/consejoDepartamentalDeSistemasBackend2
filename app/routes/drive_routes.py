from urllib.parse import urlencode

from flask import Blueprint, Response, jsonify, redirect, request

from app.services.audit_service import registrar_auditoria
from app.services.auth_service import roles_required, token_required
from app.services.validation_service import FieldValidator, ValidationError, validar_archivo_subido
from app.services.drive_service import (
    _default_frontend_url,
    complete_oauth_callback,
    create_oauth_authorization_url,
    delete_drive_or_local,
    disconnect_drive,
    download_file_bytes,
    drive_status,
    get_drive_service,
    get_or_create_target_folder,
    list_drive_and_local_files,
    save_local_file,
    upload_to_drive_or_local,
)

drive_bp = Blueprint("drive_bp", __name__)


@drive_bp.route("/drive/status", methods=["GET"])
@token_required
def get_drive_status():
    return jsonify(drive_status()), 200


@drive_bp.route("/drive/auth-url", methods=["GET"])
@roles_required("administrador", "director", "secretaria")
def get_drive_auth_url():
    try:
        origin = request.headers.get("Origin") or request.args.get("frontend_url") or _default_frontend_url()
        callback_url = f"{request.url_root.rstrip('/')}/api/drive/oauth/callback"
        data = create_oauth_authorization_url(
            redirect_uri=None,  # usa GOOGLE_OAUTH_REDIRECT_URI (http://localhost:5000/api/drive/oauth/callback)
            frontend_url=origin,
        )
        return jsonify(data), 200
    except Exception as e:
        return jsonify({"error": f"No se pudo iniciar la conexión con Google Drive: {str(e)}"}), 500


@drive_bp.route("/drive/oauth/callback", methods=["GET"])
def drive_oauth_callback():
    frontend_base = _default_frontend_url()
    error = request.args.get("error")
    if error:
        params = urlencode({"drive": "error", "detail": error})
        return redirect(f"{frontend_base}/PythonDrive?{params}")

    code = request.args.get("code")
    state = request.args.get("state")
    if not code or not state:
        params = urlencode({"drive": "error", "detail": "Faltan parámetros de autorización de Google."})
        return redirect(f"{frontend_base}/PythonDrive?{params}")

    try:
        res = complete_oauth_callback(code=code, state=state)
        target_frontend = res.get("frontend_url") or frontend_base
        params = urlencode({
            "drive": "connected",
            "cuenta": res.get("cuenta") or "",
        })
        return redirect(f"{target_frontend}/PythonDrive?{params}")
    except Exception as e:
        params = urlencode({"drive": "error", "detail": str(e)})
        return redirect(f"{frontend_base}/PythonDrive?{params}")


@drive_bp.route("/drive/disconnect", methods=["POST"])
@roles_required("administrador", "director", "secretaria")
def disconnect_drive_route():
    try:
        removed = disconnect_drive()
        registrar_auditoria("DESCONECTAR_DRIVE", "drive", "oauth", "Token de Google Drive eliminado")
        return jsonify({
            "mensaje": "Google Drive desconectado correctamente." if removed else "Google Drive ya estaba desconectado.",
            "conectado": False,
        }), 200
    except Exception as e:
        return jsonify({"error": f"Error al desconectar Google Drive: {str(e)}"}), 500


@drive_bp.route("/files", methods=["GET"])
@token_required
def list_files_route():
    try:
        res = list_drive_and_local_files()
        return jsonify(res["files"]), 200
    except Exception as e:
        return jsonify({"error": f"Error al listar archivos: {str(e)}"}), 500


@drive_bp.route("/upload", methods=["POST"])
@roles_required("administrador", "director", "secretaria")
def upload_file_route():
    try:
        if "file" not in request.files:
            return jsonify({"error": "No se recibió archivo ('file')"}), 400
        f = request.files["file"]
        validar_archivo_subido(f)
        saved = save_local_file(file_storage=f, filename=f.filename)
        res = upload_to_drive_or_local(saved["rutaLocal"], f.filename, f.mimetype or "application/octet-stream")
        registrar_auditoria("SUBIR_ARCHIVO_DRIVE", "drive", res.get("driveFileId") or saved["nombreArchivo"], f.filename)
        msg = (
            "Archivo subido correctamente a Google Drive."
            if res.get("storage") == "google_drive"
            else "Archivo guardado en respaldo local (conectá Google Drive para subirlo a la nube)."
        )
        return jsonify({"mensaje": msg, **res}), 201
    except ValidationError:
        raise
    except Exception as e:
        return jsonify({"error": f"Error al subir archivo: {str(e)}"}), 500


@drive_bp.route("/download/<path:file_id>", methods=["GET"])
@token_required
def download_file_route(file_id):
    try:
        data, name, mime = download_file_bytes(file_id)
        if data is None:
            return jsonify({"error": "Archivo no encontrado o Drive no autenticado"}), 404
        return Response(
            data,
            mimetype=mime or "application/octet-stream",
            headers={"Content-Disposition": f'attachment; filename="{name}"'},
        )
    except Exception as e:
        return jsonify({"error": f"Error al descargar archivo: {str(e)}"}), 500


@drive_bp.route("/delete/<path:file_id>", methods=["DELETE"])
@roles_required("administrador", "director", "secretaria")
def delete_file_route(file_id):
    try:
        ok = delete_drive_or_local(file_id)
        if not ok:
            return jsonify({"error": "Archivo no encontrado"}), 404
        registrar_auditoria("ELIMINAR_ARCHIVO_DRIVE", "drive", file_id, "Archivo eliminado")
        return jsonify({"mensaje": "Archivo eliminado correctamente"}), 200
    except Exception as e:
        return jsonify({"error": f"Error al eliminar archivo: {str(e)}"}), 500


@drive_bp.route("/create-doc", methods=["POST"])
@roles_required("administrador", "director", "secretaria")
def create_doc_route():
    v = FieldValidator(request.get_json(silent=True) or {})
    title = v.string("title", "Título del documento", min_len=2, max_len=150, default="Documento Consejo Departamental UTN-FRT")
    v.raise_if_errors()
    service = get_drive_service()
    if not service:
        return jsonify({"error": "Google Drive no está autenticado. Conectá Google Drive primero."}), 400
    folder_id, _ = get_or_create_target_folder(service)
    meta = {"name": title, "mimeType": "application/vnd.google-apps.document"}
    if folder_id:
        meta["parents"] = [folder_id]
    created = service.files().create(body=meta, fields="id, name, webViewLink").execute()
    return jsonify({
        "documentId": created["id"],
        "title": created["name"],
        "webViewLink": created.get("webViewLink"),
    }), 201


@drive_bp.route("/create-sheet", methods=["POST"])
@roles_required("administrador", "director", "secretaria")
def create_sheet_route():
    v = FieldValidator(request.get_json(silent=True) or {})
    title = v.string("title", "Título de la planilla", min_len=2, max_len=150, default="Planilla Consejo Departamental UTN-FRT")
    v.raise_if_errors()
    service = get_drive_service()
    if not service:
        return jsonify({"error": "Google Drive no está autenticado. Conectá Google Drive primero."}), 400
    folder_id, _ = get_or_create_target_folder(service)
    meta = {"name": title, "mimeType": "application/vnd.google-apps.spreadsheet"}
    if folder_id:
        meta["parents"] = [folder_id]
    created = service.files().create(body=meta, fields="id, name, webViewLink").execute()
    return jsonify({
        "spreadsheetId": created["id"],
        "title": created["name"],
        "webViewLink": created.get("webViewLink"),
    }), 201
