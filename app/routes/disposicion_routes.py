from flask import Blueprint
from app.controllers.disposicion_controller import (
    actualizar_disposicion,
    crear_disposicion,
    descargar_pdf_disposicion,
    eliminar_disposicion,
    eliminar_disposicion_drive,
    obtener_disposicion_por_id,
    obtener_disposiciones,
    subir_disposicion_drive,
)

disposicion_bp = Blueprint("disposicion_bp", __name__)

disposicion_bp.route("/disposiciones", methods=["POST"])(crear_disposicion)
disposicion_bp.route("/disposiciones", methods=["GET"])(obtener_disposiciones)
disposicion_bp.route("/disposiciones/<int:id>", methods=["GET"])(obtener_disposicion_por_id)
disposicion_bp.route("/disposiciones/<int:id>", methods=["PUT"])(actualizar_disposicion)
disposicion_bp.route("/disposiciones/<int:id>", methods=["DELETE"])(eliminar_disposicion)
disposicion_bp.route("/disposiciones/<int:id>/pdf", methods=["GET"])(descargar_pdf_disposicion)
disposicion_bp.route("/disposiciones/<int:id>/drive", methods=["POST"])(subir_disposicion_drive)
disposicion_bp.route("/disposiciones/<int:id>/drive", methods=["DELETE"])(eliminar_disposicion_drive)
