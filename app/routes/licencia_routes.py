from flask import Blueprint
from app.controllers.licencia_controller import (
    actualizar_licencia,
    crear_licencia,
    eliminar_licencia,
    finalizar_licencia,
    obtener_licencia_por_id,
    obtener_licencias,
)

licencia_bp = Blueprint("licencia_bp", __name__)

licencia_bp.route("/licencias", methods=["POST"])(crear_licencia)
licencia_bp.route("/licencias", methods=["GET"])(obtener_licencias)
licencia_bp.route("/licencias/<int:id>", methods=["GET"])(obtener_licencia_por_id)
licencia_bp.route("/licencias/<int:id>", methods=["PUT"])(actualizar_licencia)
licencia_bp.route("/licencias/<int:id>/finalizar", methods=["POST"])(finalizar_licencia)
licencia_bp.route("/licencias/<int:id>", methods=["DELETE"])(eliminar_licencia)
