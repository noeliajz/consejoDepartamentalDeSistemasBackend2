from flask import Blueprint
from app.controllers.consejero_controller import (
    actualizar_consejero,
    cerrar_mandato_consejero,
    crear_consejero,
    eliminar_consejero,
    obtener_consejero_por_id,
    obtener_consejeros,
    recalcular_faltas_consejero,
)

consejero_bp = Blueprint("consejero_bp", __name__)

consejero_bp.route("/consejeros", methods=["POST"])(crear_consejero)
consejero_bp.route("/consejeros", methods=["GET"])(obtener_consejeros)
consejero_bp.route("/consejeros/<int:id>", methods=["GET"])(obtener_consejero_por_id)
consejero_bp.route("/consejeros/<int:id>", methods=["PUT"])(actualizar_consejero)
consejero_bp.route("/consejeros/<int:id>/cerrar-mandato", methods=["POST"])(cerrar_mandato_consejero)
consejero_bp.route("/consejeros/<int:id>/recalcular-faltas", methods=["POST"])(recalcular_faltas_consejero)
consejero_bp.route("/consejeros/<int:id>", methods=["DELETE"])(eliminar_consejero)
