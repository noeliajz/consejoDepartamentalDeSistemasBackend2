-- Migración SQL completa para alinear la base `consejo_departamental` con la ERS (UTN - FRT)
-- Regla oficial de bajas configurada: 3 faltas injustificadas consecutivas o 5 alternadas en el año (RF-US-08).
-- Compatible con MariaDB 10.4+. Preserva todos los datos existentes.

USE `consejo_departamental`;

-- 1. USUARIO: roles ERS, estados, seguridad de acceso y auditoría de modificaciones
ALTER TABLE `usuario`
  MODIFY COLUMN `rol` ENUM('administrador','director','secretaria','consejero') NOT NULL DEFAULT 'consejero',
  MODIFY COLUMN `estado` ENUM('Activo','Inactivo','Con licencia','Bloqueado','Baja') NOT NULL DEFAULT 'Activo',
  ADD COLUMN IF NOT EXISTS `password_hash` VARCHAR(255) NULL AFTER `mail`,
  ADD COLUMN IF NOT EXISTS `intentos_fallidos` INT(11) NOT NULL DEFAULT 0 AFTER `password_hash`,
  ADD COLUMN IF NOT EXISTS `bloqueado` TINYINT(1) NOT NULL DEFAULT 0 AFTER `intentos_fallidos`,
  ADD COLUMN IF NOT EXISTS `reset_token` VARCHAR(255) NULL AFTER `bloqueado`,
  ADD COLUMN IF NOT EXISTS `reset_token_expira` DATETIME NULL AFTER `reset_token`,
  ADD COLUMN IF NOT EXISTS `modificado_por` INT(11) NULL AFTER `mandato_anios`,
  ADD COLUMN IF NOT EXISTS `fecha_actualizacion` DATETIME NULL AFTER `modificado_por`;

-- 2. CONSEJERO: baja reglamentaria y cierre de mandato
ALTER TABLE `consejero`
  ADD COLUMN IF NOT EXISTS `fechaBaja` DATE NULL AFTER `fechaFinMandato`,
  ADD COLUMN IF NOT EXISTS `motivoBaja` VARCHAR(255) NULL AFTER `fechaBaja`,
  ADD COLUMN IF NOT EXISTS `mandatoCerrado` TINYINT(1) NOT NULL DEFAULT 0 AFTER `motivoBaja`,
  ADD COLUMN IF NOT EXISTS `fechaCierreMandato` DATE NULL AFTER `mandatoCerrado`;

-- 3. CONSTITUCION: estado activo / cerrado y validación reglamentaria
ALTER TABLE `constitucion`
  ADD COLUMN IF NOT EXISTS `estado` ENUM('Activa','Cerrada') NOT NULL DEFAULT 'Activa' AFTER `descripcion`;

-- 4. ACTA DE PROCLAMACION: archivo PDF / Drive
ALTER TABLE `actadeproclamacion`
  ADD COLUMN IF NOT EXISTS `archivo_local` VARCHAR(255) NULL AFTER `aprobado`,
  ADD COLUMN IF NOT EXISTS `drive_file_id` VARCHAR(255) NULL AFTER `archivo_local`,
  ADD COLUMN IF NOT EXISTS `drive_url` VARCHAR(500) NULL AFTER `drive_file_id`;

-- 5. LICENCIA: control de vigencia
ALTER TABLE `licencia`
  ADD COLUMN IF NOT EXISTS `estado` ENUM('Activa','Finalizada','Anulada') NOT NULL DEFAULT 'Activa' AFTER `motivo`,
  ADD COLUMN IF NOT EXISTS `created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP AFTER `estado`;

-- 6. REUNION: subtipo Ordinaria/Extraordinaria, ciclo de vida e inmutabilidad
ALTER TABLE `reunion`
  ADD COLUMN IF NOT EXISTS `subtipo` ENUM('Ordinaria','Extraordinaria') NOT NULL DEFAULT 'Ordinaria' AFTER `tipo`,
  ADD COLUMN IF NOT EXISTS `estado` ENUM('Borrador','Convocada','En Curso','Cerrada') NOT NULL DEFAULT 'Convocada' AFTER `subtipo`,
  ADD COLUMN IF NOT EXISTS `anioLectivo` INT(11) NULL AFTER `estado`,
  ADD COLUMN IF NOT EXISTS `iniciadaPor` INT(11) NULL AFTER `horaCierre`,
  ADD COLUMN IF NOT EXISTS `cerradaPor` INT(11) NULL AFTER `iniciadaPor`,
  ADD COLUMN IF NOT EXISTS `observaciones` TEXT NULL AFTER `cerradaPor`;

UPDATE `reunion` SET `anioLectivo` = YEAR(`fecha`) WHERE `anioLectivo` IS NULL AND `fecha` IS NOT NULL;
UPDATE `reunion` SET `estado` = 'Cerrada' WHERE `horaCierre` IS NOT NULL AND `estado` = 'Convocada';

-- 7. CITACION Y NOTIFICACION: WhatsApp Business API, SMTP y notificaciones administrativas
ALTER TABLE `citacion`
  ADD COLUMN IF NOT EXISTS `estado` ENUM('Pendiente','Enviada','Parcial','Error') NOT NULL DEFAULT 'Enviada' AFTER `diasAnticipacion`,
  ADD COLUMN IF NOT EXISTS `mensaje` TEXT NULL AFTER `estado`,
  ADD COLUMN IF NOT EXISTS `enviadoPor` INT(11) NULL AFTER `mensaje`;

ALTER TABLE `notificacion`
  MODIFY COLUMN `ID_Citacion` INT(11) NULL,
  MODIFY COLUMN `contenido` TEXT NULL,
  ADD COLUMN IF NOT EXISTS `ID_Usuario` INT(11) NULL AFTER `ID_Citacion`,
  ADD COLUMN IF NOT EXISTS `destinatario` VARCHAR(150) NULL AFTER `ID_Usuario`,
  ADD COLUMN IF NOT EXISTS `asunto` VARCHAR(200) NULL AFTER `destinatario`,
  ADD COLUMN IF NOT EXISTS `proveedor` VARCHAR(50) NULL AFTER `canal`,
  ADD COLUMN IF NOT EXISTS `referenciaExterna` VARCHAR(150) NULL AFTER `proveedor`,
  ADD COLUMN IF NOT EXISTS `errorDetalle` VARCHAR(255) NULL AFTER `estado`;

-- 8. EXPEDIENTE: numeración, reingreso, Drive e historial/adjuntos
ALTER TABLE `expediente`
  MODIFY COLUMN `ID_Comision` INT(11) NULL,
  MODIFY COLUMN `descripcion` TEXT NULL,
  ADD COLUMN IF NOT EXISTS `numeroExpediente` VARCHAR(50) NOT NULL DEFAULT 'S/N' AFTER `ID_Comision`,
  ADD COLUMN IF NOT EXISTS `tipoTramite` VARCHAR(120) NULL AFTER `numeroExpediente`,
  ADD COLUMN IF NOT EXISTS `solicitante` VARCHAR(150) NULL AFTER `tipoTramite`,
  ADD COLUMN IF NOT EXISTS `dniLegajo` VARCHAR(50) NULL AFTER `solicitante`,
  ADD COLUMN IF NOT EXISTS `motivoRechazo` VARCHAR(255) NULL AFTER `destinoSalida`,
  ADD COLUMN IF NOT EXISTS `esReingreso` TINYINT(1) NOT NULL DEFAULT 0 AFTER `motivoRechazo`,
  ADD COLUMN IF NOT EXISTS `expedienteOrigenId` INT(11) NULL AFTER `esReingreso`,
  ADD COLUMN IF NOT EXISTS `drive_file_id` VARCHAR(255) NULL AFTER `expedienteOrigenId`,
  ADD COLUMN IF NOT EXISTS `drive_url` VARCHAR(500) NULL AFTER `drive_file_id`;

CREATE TABLE IF NOT EXISTS `expediente_historial` (
  `ID_Historial` INT(11) NOT NULL AUTO_INCREMENT,
  `ID_Expediente` INT(11) NOT NULL,
  `estadoAnterior` VARCHAR(50) NULL,
  `estadoNuevo` VARCHAR(50) NOT NULL,
  `motivo` TEXT NULL,
  `usuarioId` INT(11) NULL,
  `usuarioNombre` VARCHAR(150) NULL,
  `fecha` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`ID_Historial`),
  KEY `idx_hist_exp` (`ID_Expediente`),
  CONSTRAINT `fk_hist_expediente` FOREIGN KEY (`ID_Expediente`) REFERENCES `expediente` (`ID_Expediente`) ON DELETE CASCADE ON UPDATE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_general_ci;

CREATE TABLE IF NOT EXISTS `expediente_adjunto` (
  `ID_Adjunto` INT(11) NOT NULL AUTO_INCREMENT,
  `ID_Expediente` INT(11) NOT NULL,
  `nombreOriginal` VARCHAR(255) NOT NULL,
  `nombreArchivo` VARCHAR(255) NOT NULL,
  `mimeType` VARCHAR(120) NULL,
  `tamanoBytes` BIGINT NULL,
  `rutaLocal` VARCHAR(500) NULL,
  `driveFileId` VARCHAR(255) NULL,
  `driveUrl` VARCHAR(500) NULL,
  `tipo` ENUM('inicial','anexo_reingreso','informe','dictamen') NOT NULL DEFAULT 'inicial',
  `subidoPor` INT(11) NULL,
  `fechaSubida` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`ID_Adjunto`),
  KEY `idx_adj_exp` (`ID_Expediente`),
  CONSTRAINT `fk_adj_expediente` FOREIGN KEY (`ID_Expediente`) REFERENCES `expediente` (`ID_Expediente`) ON DELETE CASCADE ON UPDATE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_general_ci;

-- 9. TEMARIO Y TEMAS: vinculación con expedientes y categoría
ALTER TABLE `temarioprovisorio`
  ADD COLUMN IF NOT EXISTS `modificadoAntesInicio` TINYINT(1) NOT NULL DEFAULT 0 AFTER `descripcion`;

ALTER TABLE `tema`
  MODIFY COLUMN `ID_TemarioProvisorio` INT(11) NULL,
  MODIFY COLUMN `descripcion` TEXT NULL,
  ADD COLUMN IF NOT EXISTS `ID_Expediente` INT(11) NULL AFTER `ID_TemarioProvisorio`,
  ADD COLUMN IF NOT EXISTS `categoria` ENUM('docente','estudiante','otros','general') NOT NULL DEFAULT 'general' AFTER `descripcion`,
  ADD COLUMN IF NOT EXISTS `despacho` ENUM('Pendiente','Despacho') NOT NULL DEFAULT 'Pendiente' AFTER `categoria`,
  ADD COLUMN IF NOT EXISTS `resultadoVotacion` VARCHAR(50) NULL AFTER `despacho`;

-- 10. VOTACION: trazabilidad de cierre y modificación
ALTER TABLE `votacion`
  ADD COLUMN IF NOT EXISTS `ID_Reunion` INT(11) NULL AFTER `ID_Tema`,
  ADD COLUMN IF NOT EXISTS `cerrada` TINYINT(1) NOT NULL DEFAULT 0 AFTER `fecha`,
  ADD COLUMN IF NOT EXISTS `modificadaPor` INT(11) NULL AFTER `cerrada`,
  ADD COLUMN IF NOT EXISTS `fechaModificacion` DATETIME NULL AFTER `modificadaPor`;

-- 11. ACTA: texto completo, estado textual, informe, observaciones y Google Drive
ALTER TABLE `acta`
  MODIFY COLUMN `descripcion` TEXT NULL,
  ADD COLUMN IF NOT EXISTS `informeDireccion` TEXT NULL AFTER `descripcion`,
  ADD COLUMN IF NOT EXISTS `observaciones` TEXT NULL AFTER `informeDireccion`,
  ADD COLUMN IF NOT EXISTS `estadoTexto` ENUM('Borrador','Aprobada') NOT NULL DEFAULT 'Borrador' AFTER `estado`,
  ADD COLUMN IF NOT EXISTS `aprobadaPor` INT(11) NULL AFTER `estadoTexto`,
  ADD COLUMN IF NOT EXISTS `drive_file_id` VARCHAR(255) NULL AFTER `aprobadaPor`,
  ADD COLUMN IF NOT EXISTS `drive_url` VARCHAR(500) NULL AFTER `drive_file_id`;

UPDATE `acta` SET `estadoTexto` = IF(`estado` = 1, 'Aprobada', 'Borrador');

-- 12. DISPOSICION: ID_Acta opcional (para Dirección), tipo, fecha y Drive
ALTER TABLE `disposicion`
  MODIFY COLUMN `ID_Acta` INT(11) NULL,
  MODIFY COLUMN `descripcion` TEXT NULL,
  ADD COLUMN IF NOT EXISTS `ID_Tema` INT(11) NULL AFTER `ID_Acta`,
  ADD COLUMN IF NOT EXISTS `tipo` ENUM('Consejo','Direccion') NOT NULL DEFAULT 'Consejo' AFTER `anio`,
  ADD COLUMN IF NOT EXISTS `fecha` DATE NULL AFTER `tipo`,
  ADD COLUMN IF NOT EXISTS `resumen` VARCHAR(255) NULL AFTER `fecha`,
  ADD COLUMN IF NOT EXISTS `drive_file_id` VARCHAR(255) NULL AFTER `estado`,
  ADD COLUMN IF NOT EXISTS `drive_url` VARCHAR(500) NULL AFTER `drive_file_id`;

UPDATE `disposicion` SET `estado` = 'Borrador' WHERE `estado` IS NULL OR `estado` = '';

-- 13. AUDITORIA Y PARAMETROS OPERATIVOS (RF-SYA-01, RF-SYA-03, RF-US-05)
CREATE TABLE IF NOT EXISTS `audit_log` (
  `ID_Log` BIGINT NOT NULL AUTO_INCREMENT,
  `ID_Usuario` INT(11) NULL,
  `usuarioNombre` VARCHAR(150) NULL,
  `rol` VARCHAR(50) NULL,
  `accion` VARCHAR(100) NOT NULL,
  `entidad` VARCHAR(80) NOT NULL,
  `entidadId` VARCHAR(80) NULL,
  `detalle` TEXT NULL,
  `ip` VARCHAR(64) NULL,
  `fecha` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`ID_Log`),
  KEY `idx_audit_fecha` (`fecha`),
  KEY `idx_audit_entidad` (`entidad`, `entidadId`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_general_ci;

CREATE TABLE IF NOT EXISTS `parametros_sistema` (
  `clave` VARCHAR(100) NOT NULL,
  `valor` VARCHAR(255) NOT NULL,
  `descripcion` VARCHAR(255) NULL,
  `tipoDato` ENUM('int','string','bool','json') NOT NULL DEFAULT 'string',
  `actualizadoPor` INT(11) NULL,
  `actualizadoEn` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`clave`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_general_ci;

INSERT INTO `parametros_sistema` (`clave`, `valor`, `descripcion`, `tipoDato`) VALUES
  ('faltas_consecutivas_baja', '3', 'Cantidad de faltas injustificadas consecutivas para baja automática (RF-US-08)', 'int'),
  ('faltas_alternadas_baja', '5', 'Cantidad de faltas injustificadas alternadas en el año para baja automática (RF-US-08)', 'int'),
  ('faltas_consecutivas_aviso', '2', 'Umbral preventivo consecutivo para notificar al Director y Secretaría', 'int'),
  ('faltas_alternadas_aviso', '4', 'Umbral preventivo alternado para notificar al Director y Secretaría', 'int'),
  ('dias_habiles_citacion', '5', 'Anticipación mínima en días hábiles para citaciones (art. 18 inc. e)', 'int'),
  ('limite_reuniones_ordinarias_anio', '8', 'Límite anual de reuniones ordinarias del Consejo (RF-REU-03/04)', 'int'),
  ('max_intentos_login', '3', 'Intentos fallidos consecutivos antes de bloquear la cuenta (RF-US-04)', 'int'),
  ('formatos_adjuntos_permitidos', 'pdf,docx,xlsx,jpg,jpeg,png', 'Formatos admitidos para archivos adjuntos de expedientes y Drive (RF-EXP-11 / RF-SYA-03)', 'string'),
  ('tamano_max_adjunto_mb', '10', 'Tamaño máximo por archivo adjunto en MB (RF-EXP-11)', 'int'),
  ('constitucion_composicion', '{"total":11,"director":1,"docente":5,"estudiante":3,"graduado":2}', 'Composición reglamentaria del Consejo Departamental (RF-CONS-06)', 'json')
ON DUPLICATE KEY UPDATE `valor` = VALUES(`valor`), `descripcion` = VALUES(`descripcion`);

-- 14. RETENCION 10 ANIOS (SOFT DELETE — RNF-LEGAL-04), LEY 27.457 (RNF-LEGAL-01) Y HORA PROGRAMADA (RF-REU-02)
ALTER TABLE `usuario`
  ADD COLUMN IF NOT EXISTS `consentimiento_datos` TINYINT(1) NOT NULL DEFAULT 0 AFTER `fecha_actualizacion`,
  ADD COLUMN IF NOT EXISTS `fecha_consentimiento` DATETIME NULL AFTER `consentimiento_datos`,
  ADD COLUMN IF NOT EXISTS `anonimizado` TINYINT(1) NOT NULL DEFAULT 0 AFTER `fecha_consentimiento`,
  ADD COLUMN IF NOT EXISTS `eliminado` TINYINT(1) NOT NULL DEFAULT 0 AFTER `anonimizado`,
  ADD COLUMN IF NOT EXISTS `fecha_eliminacion` DATETIME NULL AFTER `eliminado`,
  ADD COLUMN IF NOT EXISTS `eliminado_por` INT(11) NULL AFTER `fecha_eliminacion`;

ALTER TABLE `consejero`
  ADD COLUMN IF NOT EXISTS `eliminado` TINYINT(1) NOT NULL DEFAULT 0 AFTER `fechaCierreMandato`,
  ADD COLUMN IF NOT EXISTS `fecha_eliminacion` DATETIME NULL AFTER `eliminado`,
  ADD COLUMN IF NOT EXISTS `eliminado_por` INT(11) NULL AFTER `fecha_eliminacion`;

ALTER TABLE `reunion`
  ADD COLUMN IF NOT EXISTS `horaProgramada` VARCHAR(10) NULL AFTER `fecha`,
  ADD COLUMN IF NOT EXISTS `eliminado` TINYINT(1) NOT NULL DEFAULT 0 AFTER `observaciones`,
  ADD COLUMN IF NOT EXISTS `fecha_eliminacion` DATETIME NULL AFTER `eliminado`,
  ADD COLUMN IF NOT EXISTS `eliminado_por` INT(11) NULL AFTER `fecha_eliminacion`;

ALTER TABLE `expediente`
  ADD COLUMN IF NOT EXISTS `eliminado` TINYINT(1) NOT NULL DEFAULT 0 AFTER `drive_url`,
  ADD COLUMN IF NOT EXISTS `fecha_eliminacion` DATETIME NULL AFTER `eliminado`,
  ADD COLUMN IF NOT EXISTS `eliminado_por` INT(11) NULL AFTER `fecha_eliminacion`;

ALTER TABLE `acta`
  ADD COLUMN IF NOT EXISTS `eliminado` TINYINT(1) NOT NULL DEFAULT 0 AFTER `drive_url`,
  ADD COLUMN IF NOT EXISTS `fecha_eliminacion` DATETIME NULL AFTER `eliminado`,
  ADD COLUMN IF NOT EXISTS `eliminado_por` INT(11) NULL AFTER `fecha_eliminacion`;

ALTER TABLE `disposicion`
  ADD COLUMN IF NOT EXISTS `eliminado` TINYINT(1) NOT NULL DEFAULT 0 AFTER `drive_url`,
  ADD COLUMN IF NOT EXISTS `fecha_eliminacion` DATETIME NULL AFTER `eliminado`,
  ADD COLUMN IF NOT EXISTS `eliminado_por` INT(11) NULL AFTER `fecha_eliminacion`;
