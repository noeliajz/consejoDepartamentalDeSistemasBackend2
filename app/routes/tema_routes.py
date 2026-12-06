from flask import Blueprint
from app.controllers.tema_controller import (
    actualizar_tema,
    crear_tema,
    eliminar_tema,
    obtener_tema_por_id,
    obtener_temas,
    reordenar_temas,
)

tema_bp = Blueprint("tema_bp", __name__)

tema_bp.route("/temas", methods=["POST"])(crear_tema)
tema_bp.route("/temas", methods=["GET"])(obtener_temas)
tema_bp.route("/temas/<int:id>", methods=["GET"])(obtener_tema_por_id)
tema_bp.route("/temas/<int:id>", methods=["PUT"])(actualizar_tema)
tema_bp.route("/temas/reordenar", methods=["PUT"])(reordenar_temas)
tema_bp.route("/temas/<int:id>", methods=["DELETE"])(eliminar_tema)
