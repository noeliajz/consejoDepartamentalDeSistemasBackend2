from flask import Blueprint
from app.controllers.acta_proclamacion_controller import (
    actualizar_acta_proclamacion,
    crear_acta_proclamacion,
    descargar_pdf_proclamacion,
    eliminar_acta_proclamacion,
    obtener_acta_proclamacion_por_id,
    obtener_actas_proclamacion,
)

acta_proclamacion_bp = Blueprint("acta_proclamacion_bp", __name__)

acta_proclamacion_bp.route("/actas-proclamacion", methods=["POST"])(crear_acta_proclamacion)
acta_proclamacion_bp.route("/actas-proclamacion", methods=["GET"])(obtener_actas_proclamacion)
acta_proclamacion_bp.route("/actas-proclamacion/<int:id>", methods=["GET"])(obtener_acta_proclamacion_por_id)
acta_proclamacion_bp.route("/actas-proclamacion/<int:id>", methods=["PUT"])(actualizar_acta_proclamacion)
acta_proclamacion_bp.route("/actas-proclamacion/<int:id>", methods=["DELETE"])(eliminar_acta_proclamacion)
acta_proclamacion_bp.route("/actas-proclamacion/<int:id>/pdf", methods=["GET"])(descargar_pdf_proclamacion)
