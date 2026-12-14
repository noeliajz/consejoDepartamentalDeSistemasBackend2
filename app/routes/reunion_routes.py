from flask import Blueprint
from app.controllers.reunion_controller import (
    actualizar_reunion,
    cerrar_sesion_reunion,
    comparativa_convocados_presentes,
    crear_reunion,
    descargar_pdf_orden_dia,
    eliminar_reunion,
    generar_orden_del_dia,
    iniciar_sesion_reunion,
    obtener_reunion_por_id,
    obtener_reuniones,
    resumen_anual_reuniones,
)

reunion_bp = Blueprint("reunion_bp", __name__)

reunion_bp.route("/reuniones", methods=["POST"])(crear_reunion)
reunion_bp.route("/reuniones", methods=["GET"])(obtener_reuniones)
reunion_bp.route("/reuniones/resumen-anual", methods=["GET"])(resumen_anual_reuniones)
reunion_bp.route("/reuniones/<int:id>", methods=["GET"])(obtener_reunion_por_id)
reunion_bp.route("/reuniones/<int:id>", methods=["PUT"])(actualizar_reunion)
reunion_bp.route("/reuniones/<int:id>", methods=["DELETE"])(eliminar_reunion)
reunion_bp.route("/reuniones/<int:id>/iniciar", methods=["POST"])(iniciar_sesion_reunion)
reunion_bp.route("/reuniones/<int:id>/cerrar", methods=["POST"])(cerrar_sesion_reunion)
reunion_bp.route("/reuniones/<int:id>/orden-dia", methods=["POST"])(generar_orden_del_dia)
reunion_bp.route("/reuniones/<int:id>/orden-dia/pdf", methods=["GET"])(descargar_pdf_orden_dia)
reunion_bp.route("/reuniones/<int:id>/comparativa", methods=["GET"])(comparativa_convocados_presentes)
