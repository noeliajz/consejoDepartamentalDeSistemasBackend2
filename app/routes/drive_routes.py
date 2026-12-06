from flask import Blueprint, Response, jsonify, request
from app.services.audit_service import registrar_auditoria
from app.services.auth_service import roles_required, token_required
from app.services.drive_service import (
    delete_drive_or_local,
    download_file_bytes,
    drive_status,
    get_drive_service,
    list_drive_and_local_files,
    save_local_file,
    upload_to_drive_or_local,
)

drive_bp = Blueprint("drive_bp", __name__)


@drive_bp.route("/drive/status", methods=["GET"])
@token_required
def get_drive_status():
    return jsonify(drive_status()), 200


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
        if not f or not f.filename:
            return jsonify({"error": "Nombre de archivo inválido"}), 400
        saved = save_local_file(file_storage=f, filename=f.filename)
        res = upload_to_drive_or_local(saved["rutaLocal"], f.filename, f.mimetype or "application/octet-stream")
        registrar_auditoria("SUBIR_ARCHIVO_DRIVE", "drive", res.get("driveFileId") or saved["nombreArchivo"], f.filename)
        return jsonify({"mensaje": "Archivo subido correctamente", **res}), 201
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
            headers={"Content-Disposition": f"attachment; filename={name}"},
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
    data = request.get_json(silent=True) or {}
    title = data.get("title") or "Documento Consejo Departamental UTN-FRT"
    service = get_drive_service()
    if not service:
        return jsonify({"error": "Google Drive no está autenticado (falta token.pickle). Use la subida de archivos local o autentique OAuth."}), 400
    meta = {"name": title, "mimeType": "application/vnd.google-apps.document"}
    created = service.files().create(body=meta, fields="id, name").execute()
    return jsonify({"documentId": created["id"], "title": created["name"]}), 201


@drive_bp.route("/create-sheet", methods=["POST"])
@roles_required("administrador", "director", "secretaria")
def create_sheet_route():
    data = request.get_json(silent=True) or {}
    title = data.get("title") or "Planilla Consejo Departamental UTN-FRT"
    service = get_drive_service()
    if not service:
        return jsonify({"error": "Google Drive no está autenticado (falta token.pickle)."}), 400
    meta = {"name": title, "mimeType": "application/vnd.google-apps.spreadsheet"}
    created = service.files().create(body=meta, fields="id, name").execute()
    return jsonify({"spreadsheetId": created["id"], "title": created["name"]}), 201
