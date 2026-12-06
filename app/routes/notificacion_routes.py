from flask import Blueprint
from app.controllers.notificacion_controller import (
    actualizar_notificacion,
    crear_notificacion,
    eliminar_notificacion,
    enviar_notificaciones,
    estado_config_notificaciones,
    obtener_notificacion_por_id,
    obtener_notificaciones,
)

notificacion_bp = Blueprint("notificacion_bp", __name__)

notificacion_bp.route("/notificaciones/config-status", methods=["GET"])(estado_config_notificaciones)
notificacion_bp.route("/notificaciones/enviar", methods=["POST"])(enviar_notificaciones)
notificacion_bp.route("/notificaciones", methods=["POST"])(crear_notificacion)
notificacion_bp.route("/notificaciones", methods=["GET"])(obtener_notificaciones)
notificacion_bp.route("/notificaciones/<int:id>", methods=["GET"])(obtener_notificacion_por_id)
notificacion_bp.route("/notificaciones/<int:id>", methods=["PUT"])(actualizar_notificacion)
notificacion_bp.route("/notificaciones/<int:id>", methods=["DELETE"])(eliminar_notificacion)
