from flask import Blueprint
from app.controllers.estadistica_controller import (
    actualizar_estadistica,
    crear_estadistica,
    dashboard_estadisticas,
    eliminar_estadistica,
    exportar_reporte_estadisticas,
    obtener_estadistica_por_id,
    obtener_estadisticas,
    subir_reporte_drive,
)

estadistica_bp = Blueprint("estadistica_bp", __name__)

estadistica_bp.route("/estadisticas/dashboard", methods=["GET"])(dashboard_estadisticas)
estadistica_bp.route("/estadisticas/exportar", methods=["GET"])(exportar_reporte_estadisticas)
estadistica_bp.route("/estadisticas/drive", methods=["POST"])(subir_reporte_drive)
estadistica_bp.route("/estadisticas", methods=["POST"])(crear_estadistica)
estadistica_bp.route("/estadisticas", methods=["GET"])(obtener_estadisticas)
estadistica_bp.route("/estadisticas/<int:id>", methods=["GET"])(obtener_estadistica_por_id)
estadistica_bp.route("/estadisticas/<int:id>", methods=["PUT"])(actualizar_estadistica)
estadistica_bp.route("/estadisticas/<int:id>", methods=["DELETE"])(eliminar_estadistica)
