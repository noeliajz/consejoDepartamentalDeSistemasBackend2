from flask import Blueprint
from app.controllers.usuario_controller import (
    actualizar_usuario,
    crear_usuario,
    desbloquear_usuario,
    eliminar_usuario,
    obtener_usuario_por_id,
    obtener_usuarios,
)

usuario_bp = Blueprint("usuario_bp", __name__)

usuario_bp.route("/usuarios", methods=["POST"])(crear_usuario)
usuario_bp.route("/usuarios", methods=["GET"])(obtener_usuarios)
usuario_bp.route("/usuarios/<int:id>", methods=["GET"])(obtener_usuario_por_id)
usuario_bp.route("/usuarios/<int:id>", methods=["PUT"])(actualizar_usuario)
usuario_bp.route("/usuarios/<int:id>/desbloquear", methods=["POST"])(desbloquear_usuario)
usuario_bp.route("/usuarios/<int:id>", methods=["DELETE"])(eliminar_usuario)
