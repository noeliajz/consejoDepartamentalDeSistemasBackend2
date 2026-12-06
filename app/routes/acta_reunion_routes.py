from flask import Blueprint
from app.controllers.acta_reunion_controller import (
    actualizar_acta_reunion,
    aprobar_acta_reunion,
    crear_acta_reunion,
    descargar_pdf_acta,
    eliminar_acta_drive,
    eliminar_acta_reunion,
    obtener_acta_reunion_por_id,
    obtener_actas_reunion,
    subir_acta_drive,
)

acta_reunion_bp = Blueprint("acta_reunion_bp", __name__)

acta_reunion_bp.route("/actas-reunion", methods=["POST"])(crear_acta_reunion)
acta_reunion_bp.route("/actas-reunion", methods=["GET"])(obtener_actas_reunion)
acta_reunion_bp.route("/actas-reunion/<int:id>", methods=["GET"])(obtener_acta_reunion_por_id)
acta_reunion_bp.route("/actas-reunion/<int:id>", methods=["PUT"])(actualizar_acta_reunion)
acta_reunion_bp.route("/actas-reunion/<int:id>/aprobar", methods=["POST"])(aprobar_acta_reunion)
acta_reunion_bp.route("/actas-reunion/<int:id>/pdf", methods=["GET"])(descargar_pdf_acta)
acta_reunion_bp.route("/actas-reunion/<int:id>/drive", methods=["POST"])(subir_acta_drive)
acta_reunion_bp.route("/actas-reunion/<int:id>/drive", methods=["DELETE"])(eliminar_acta_drive)
acta_reunion_bp.route("/actas-reunion/<int:id>", methods=["DELETE"])(eliminar_acta_reunion)
