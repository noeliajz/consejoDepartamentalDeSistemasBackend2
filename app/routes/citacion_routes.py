from flask import Blueprint
from app.controllers.citacion_controller import (
    actualizar_citacion,
    convocar_consejo_reunion,
    crear_citacion,
    eliminar_citacion,
    obtener_citacion_por_id,
    obtener_citaciones,
)

citacion_bp = Blueprint("citacion_bp", __name__)

citacion_bp.route("/citaciones", methods=["POST"])(crear_citacion)
citacion_bp.route("/citaciones/convocar", methods=["POST"])(convocar_consejo_reunion)
citacion_bp.route("/citaciones", methods=["GET"])(obtener_citaciones)
citacion_bp.route("/citaciones/<int:id>", methods=["GET"])(obtener_citacion_por_id)
citacion_bp.route("/citaciones/<int:id>", methods=["PUT"])(actualizar_citacion)
citacion_bp.route("/citaciones/<int:id>", methods=["DELETE"])(eliminar_citacion)
