from flask import Blueprint
from app.controllers.auth_controller import (
    iniciar_sesion,
    perfil_actual,
    registrarse,
    restablecer_contrasena,
    solicitar_recuperacion,
)

auth_bp = Blueprint("auth_bp", __name__)

auth_bp.route("/auth/login", methods=["POST"])(iniciar_sesion)
auth_bp.route("/auth/register", methods=["POST"])(registrarse)
auth_bp.route("/auth/me", methods=["GET"])(perfil_actual)
auth_bp.route("/auth/forgot-password", methods=["POST"])(solicitar_recuperacion)
auth_bp.route("/auth/reset-password", methods=["POST"])(restablecer_contrasena)
