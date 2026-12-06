from flask import Blueprint
from app.controllers.expediente_controller import (
    actualizar_expediente,
    asignar_comision_expediente,
    crear_expediente,
    eliminar_expediente,
    eliminar_expediente_drive,
    exportar_trazabilidad_expediente,
    obtener_expediente_por_id,
    obtener_expedientes,
    obtener_trazabilidad_expediente,
    reingresar_expediente,
    subir_adjunto_expediente,
    subir_expediente_drive,
)

expediente_bp = Blueprint("expediente_bp", __name__)

expediente_bp.route("/expedientes", methods=["POST"])(crear_expediente)
expediente_bp.route("/expedientes", methods=["GET"])(obtener_expedientes)
expediente_bp.route("/expedientes/<int:id>", methods=["GET"])(obtener_expediente_por_id)
expediente_bp.route("/expedientes/<int:id>", methods=["PUT"])(actualizar_expediente)
expediente_bp.route("/expedientes/<int:id>", methods=["DELETE"])(eliminar_expediente)
expediente_bp.route("/expedientes/<int:id>/asignar-comision", methods=["POST"])(asignar_comision_expediente)
expediente_bp.route("/expedientes/<int:id>/reingresar", methods=["POST"])(reingresar_expediente)
expediente_bp.route("/expedientes/<int:id>/adjuntos", methods=["POST"])(subir_adjunto_expediente)
expediente_bp.route("/expedientes/<int:id>/drive", methods=["POST"])(subir_expediente_drive)
expediente_bp.route("/expedientes/<int:id>/drive", methods=["DELETE"])(eliminar_expediente_drive)
expediente_bp.route("/expedientes/<int:id>/trazabilidad", methods=["GET"])(obtener_trazabilidad_expediente)
expediente_bp.route("/expedientes/<int:id>/trazabilidad/exportar", methods=["GET"])(exportar_trazabilidad_expediente)
