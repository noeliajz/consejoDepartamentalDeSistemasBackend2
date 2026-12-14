import csv
import io
from datetime import date, datetime
from fpdf import FPDF
from fpdf.enums import XPos, YPos
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill


def _safe_text(val) -> str:
    if val is None:
        return "-"
    s = str(val)
    return s.encode("latin-1", errors="replace").decode("latin-1")


class UTNPDF(FPDF):
    def __init__(self, titulo="Documento Institucional"):
        super().__init__()
        self.titulo_doc = titulo
        self.set_auto_page_break(auto=True, margin=18)

    def header(self):
        self.set_fill_color(10, 37, 88)  # Azul institucional UTN #0a2558
        self.rect(0, 0, 210, 22, "F")
        self.set_text_color(255, 255, 255)
        self.set_font("Helvetica", "B", 11)
        self.set_xy(10, 5)
        self.cell(
            0,
            5,
            _safe_text("UTN - Facultad Regional Tucumán | Consejo Departamental de Sistemas"),
            new_x=XPos.LMARGIN,
            new_y=YPos.NEXT,
        )
        self.set_font("Helvetica", "", 9)
        self.set_x(10)
        self.cell(0, 5, _safe_text(self.titulo_doc), new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        self.set_text_color(20, 30, 50)
        self.set_xy(self.l_margin, 26)

    def footer(self):
        self.set_y(-14)
        self.set_font("Helvetica", "I", 8)
        self.set_text_color(100, 116, 139)
        self.cell(
            0,
            8,
            _safe_text(f"Generado el {datetime.now().strftime('%d/%m/%Y %H:%M')} - Página {self.page_no()}"),
            align="C",
        )

    def line_cell(self, h, txt, border=0):
        self.set_x(self.l_margin)
        self.cell(0, h, _safe_text(txt), border=border, new_x=XPos.LMARGIN, new_y=YPos.NEXT)

    def body_multi(self, h, txt):
        self.set_x(self.l_margin)
        w = self.w - self.l_margin - self.r_margin
        self.multi_cell(w, h, _safe_text(txt), new_x=XPos.LMARGIN, new_y=YPos.NEXT)


def generar_pdf_acta(acta: dict, temas=None, asistencias=None) -> bytes:
    pdf = UTNPDF(f"Acta de Sesión N° {acta.get('numeroActa', '-')}")
    pdf.add_page()
    pdf.set_font("Helvetica", "B", 13)
    pdf.line_cell(8, f"ACTA N° {acta.get('numeroActa', '-')}")
    pdf.set_font("Helvetica", "", 10)
    estado_txt = acta.get("estadoTexto") or ("Aprobada" if acta.get("estado") in (1, True, "Aprobada") else "Borrador")
    pdf.line_cell(6, f"Estado: {estado_txt}   |   Fecha de aprobación: {acta.get('fechaAprobacion') or 'Pendiente'}")
    pdf.line_cell(6, f"Reunión ID: {acta.get('ID_Reunion')}   |   Fecha reunión: {acta.get('fecha_reunion') or '-'}")
    pdf.ln(4)

    if asistencias:
        pdf.set_font("Helvetica", "B", 11)
        pdf.line_cell(7, "Asistencia registrada")
        pdf.set_font("Helvetica", "", 9)
        for a in asistencias:
            pdf.line_cell(5, f"- {a.get('consejero_nombre', '')} ({a.get('claustro', '')}): {a.get('estado', '')}")
        pdf.ln(3)

    pdf.set_font("Helvetica", "B", 11)
    pdf.line_cell(7, "Desarrollo y Resoluciones")
    pdf.set_font("Helvetica", "", 10)
    pdf.body_multi(5.5, acta.get("descripcion") or "Sin descripción registrada.")
    pdf.ln(3)

    if acta.get("informeDireccion"):
        pdf.set_font("Helvetica", "B", 11)
        pdf.line_cell(7, "Informe de Dirección")
        pdf.set_font("Helvetica", "", 10)
        pdf.body_multi(5.5, acta.get("informeDireccion"))
        pdf.ln(3)

    if acta.get("observaciones"):
        pdf.set_font("Helvetica", "B", 11)
        pdf.line_cell(7, "Observaciones")
        pdf.set_font("Helvetica", "", 10)
        pdf.body_multi(5.5, acta.get("observaciones"))
        pdf.ln(3)

    if temas:
        pdf.set_font("Helvetica", "B", 11)
        pdf.line_cell(7, "Temas tratados y votaciones")
        pdf.set_font("Helvetica", "", 9)
        for t in temas:
            linea = f"{t.get('orden', '-')}. [{t.get('estado', '-')}] {t.get('descripcion', '')}"
            if t.get("resultadoVotacion"):
                linea += f" -> Resultado: {t.get('resultadoVotacion')}"
            pdf.body_multi(5, linea)

    return bytes(pdf.output())


def generar_pdf_disposicion(disp: dict) -> bytes:
    pdf = UTNPDF(f"Disposición N° {disp.get('numero', '-')}/{disp.get('anio', date.today().year)}")
    pdf.add_page()
    pdf.set_font("Helvetica", "B", 14)
    pdf.line_cell(8, f"DISPOSICIÓN DE {str(disp.get('tipo', 'Consejo')).upper()} N° {disp.get('numero', '-')}/{disp.get('anio', '-')}")
    pdf.set_font("Helvetica", "", 10)
    pdf.line_cell(6, f"Estado: {disp.get('estado') or 'Borrador'}   |   Fecha: {disp.get('fecha') or '-'}")
    if disp.get("numeroActa"):
        pdf.line_cell(6, f"Acta de referencia N°: {disp.get('numeroActa')}")
    pdf.ln(4)
    if disp.get("resumen"):
        pdf.set_font("Helvetica", "B", 11)
        pdf.line_cell(7, "Resumen")
        pdf.set_font("Helvetica", "", 10)
        pdf.body_multi(5.5, disp.get("resumen"))
        pdf.ln(3)
    pdf.set_font("Helvetica", "B", 11)
    pdf.line_cell(7, "Texto Dispositivo")
    pdf.set_font("Helvetica", "", 10)
    pdf.body_multi(6, disp.get("descripcion") or "Sin contenido.")
    return bytes(pdf.output())


def generar_pdf_orden_dia(reunion: dict, temario: dict = None, temas: list = None) -> bytes:
    """CU-05: Genera el documento PDF oficial del Orden del Día de una reunión."""
    fecha_str = str(reunion.get("fecha") or "-")
    hora_str = reunion.get("horaProgramada") or "-"
    pdf = UTNPDF(f"Orden del Día — Sesión {reunion.get('subtipo') or 'Ordinaria'} ({fecha_str})")
    pdf.add_page()

    pdf.set_font("Helvetica", "B", 14)
    pdf.line_cell(8, f"ORDEN DEL DÍA — REUNIÓN DE {str(reunion.get('tipo') or 'Consejo').upper()}")
    pdf.set_font("Helvetica", "", 10)
    pdf.line_cell(6, f"Subtipo: {reunion.get('subtipo') or 'Ordinaria'}   |   Estado: {reunion.get('estado') or 'Convocada'}")
    pdf.line_cell(6, f"Fecha: {fecha_str}   |   Hora programada: {hora_str}   |   Lugar: {reunion.get('lugar') or '-'}")
    if reunion.get("comision_nombre"):
        pdf.line_cell(6, f"Comisión: {reunion.get('comision_nombre')}")
    if temario and temario.get("descripcion"):
        pdf.line_cell(6, f"Temario: {temario.get('descripcion')} ({temario.get('estado') or 'Orden del Día'})")
    pdf.ln(4)

    pdf.set_font("Helvetica", "B", 11)
    pdf.line_cell(7, f"Puntos del Orden del Día ({len(temas or [])})")
    pdf.set_font("Helvetica", "", 9.5)
    if not temas:
        pdf.body_multi(5.5, "No se registran temas cargados en el Orden del Día para esta reunión.")
    else:
        for idx, t in enumerate(temas, start=1):
            orden = t.get("orden") or idx
            cat = str(t.get("categoria") or "general").capitalize()
            desp = t.get("despacho") or "Pendiente"
            exp_txt = f" | Exp: {t.get('numeroExpediente')}" if t.get("numeroExpediente") else ""
            linea = f"{orden}. [{cat} | {desp}{exp_txt}] {t.get('descripcion') or '-'}"
            pdf.body_multi(5.5, linea)
            pdf.ln(1)

    if reunion.get("observaciones"):
        pdf.ln(3)
        pdf.set_font("Helvetica", "B", 10.5)
        pdf.line_cell(6, "Observaciones")
        pdf.set_font("Helvetica", "", 9.5)
        pdf.body_multi(5.5, reunion.get("observaciones"))

    return bytes(pdf.output())


def generar_pdf_trazabilidad(expediente: dict, historial: list, dictamenes: list, adjuntos: list) -> bytes:
    pdf = UTNPDF(f"Trazabilidad de Expediente {expediente.get('numeroExpediente') or expediente.get('ID_Expediente')}")
    pdf.add_page()
    pdf.set_font("Helvetica", "B", 13)
    pdf.line_cell(8, f"Expediente #{expediente.get('ID_Expediente')} - {expediente.get('numeroExpediente') or 'S/N'}")
    pdf.set_font("Helvetica", "", 10)
    pdf.line_cell(6, f"Estado actual: {expediente.get('estado')} | Categoría: {expediente.get('categoria')} | Solicitante: {expediente.get('solicitante') or '-'}")
    pdf.body_multi(5.5, f"Descripción: {expediente.get('descripcion') or '-'}")
    pdf.ln(4)

    pdf.set_font("Helvetica", "B", 11)
    pdf.line_cell(7, "Historial de Estados y Movimientos")
    pdf.set_font("Helvetica", "", 9)
    for h in historial:
        pdf.body_multi(
            5,
            f"[{h.get('fecha')}] {h.get('estadoAnterior') or 'Inicio'} -> {h.get('estadoNuevo')} | Usuario: {h.get('usuarioNombre') or 'Sistema'} | {h.get('motivo') or ''}",
        )
    pdf.ln(3)

    if dictamenes:
        pdf.set_font("Helvetica", "B", 11)
        pdf.line_cell(7, "Dictámenes de Comisión")
        pdf.set_font("Helvetica", "", 9)
        for d in dictamenes:
            pdf.body_multi(5, f"[{d.get('fecha')}] {d.get('resultado')}: {d.get('descripcion')}")
        pdf.ln(3)

    if adjuntos:
        pdf.set_font("Helvetica", "B", 11)
        pdf.line_cell(7, "Archivos Adjuntos")
        pdf.set_font("Helvetica", "", 9)
        for a in adjuntos:
            pdf.line_cell(5, f"- {a.get('nombreOriginal')} ({a.get('tipo')})")

    return bytes(pdf.output())


def generar_pdf_reporte(titulo: str, resumen: dict, filas: list, columnas: list) -> bytes:
    pdf = UTNPDF(titulo)
    pdf.add_page()
    pdf.set_font("Helvetica", "B", 12)
    pdf.line_cell(8, titulo)
    if resumen:
        pdf.set_font("Helvetica", "", 9.5)
        for k, v in resumen.items():
            pdf.line_cell(5, f"- {k}: {v}")
        pdf.ln(3)

    if filas and columnas:
        pdf.set_font("Helvetica", "B", 8.5)
        pdf.set_x(pdf.l_margin)
        usable_w = pdf.w - pdf.l_margin - pdf.r_margin
        col_w = usable_w / max(1, len(columnas))
        for c in columnas:
            pdf.cell(col_w, 6, _safe_text(str(c)[:16]), border=1)
        pdf.ln()
        pdf.set_font("Helvetica", "", 8)
        for row in filas[:80]:
            pdf.set_x(pdf.l_margin)
            for c in columnas:
                pdf.cell(col_w, 6, _safe_text(str(row.get(c, ""))[:18]), border=1)
            pdf.ln()

    return bytes(pdf.output())


def generar_excel_bytes(titulo: str, hojas: dict) -> bytes:
    wb = Workbook()
    default_ws = wb.active
    first = True

    header_fill = PatternFill(start_color="0A2558", end_color="0A2558", fill_type="solid")
    header_font = Font(color="FFFFFF", bold=True)

    for sheet_name, (columnas, filas) in hojas.items():
        ws = default_ws if first else wb.create_sheet()
        first = False
        ws.title = sheet_name[:31]
        ws.append([titulo])
        ws["A1"].font = Font(bold=True, size=12, color="0A2558")
        ws.append([])
        ws.append(columnas)
        for col_idx in range(1, len(columnas) + 1):
            cell = ws.cell(row=3, column=col_idx)
            cell.fill = header_fill
            cell.font = header_font
            cell.alignment = Alignment(horizontal="center")

        for row in filas:
            ws.append([row.get(c, "") for c in columnas])

        for col in ws.columns:
            max_len = max((len(str(cell.value or "")) for cell in col), default=10)
            ws.column_dimensions[col[0].column_letter].width = min(45, max(12, max_len + 3))

    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def generar_csv_bytes(columnas: list, filas: list) -> bytes:
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=columnas, extrasaction="ignore")
    writer.writeheader()
    for row in filas:
        writer.writerow({c: row.get(c, "") for c in columnas})
    return buf.getvalue().encode("utf-8-sig")
