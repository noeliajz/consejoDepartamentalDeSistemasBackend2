from flask import Blueprint
from app.controllers.votacion_controller import (
    actualizar_votacion,
    cerrar_votacion_tema,
    crear_votacion,
    eliminar_votacion,
    obtener_resultados_por_tema,
    obtener_votacion_por_id,
    obtener_votaciones,
)

votacion_bp = Blueprint("votacion_bp", __name__)

votacion_bp.route("/votaciones", methods=["POST"])(crear_votacion)
votacion_bp.route("/votaciones", methods=["GET"])(obtener_votaciones)
votacion_bp.route("/votaciones/<int:id>", methods=["GET"])(obtener_votacion_por_id)
votacion_bp.route("/votaciones/<int:id>", methods=["PUT"])(actualizar_votacion)
votacion_bp.route("/votaciones/<int:id>", methods=["DELETE"])(eliminar_votacion)
votacion_bp.route("/votaciones/resultado-tema/<int:id_tema>", methods=["GET"])(obtener_resultados_por_tema)
votacion_bp.route("/votaciones/cerrar/<int:id_tema>", methods=["POST"])(cerrar_votacion_tema)
