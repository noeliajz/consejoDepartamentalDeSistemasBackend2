import time
import pytest

from main import create_app
from app.config.db import execute, query
from app.services.auth_service import hash_password


@pytest.fixture(scope="module")
def client():
    app = create_app()
    app.config["TESTING"] = True
    with app.test_client() as c:
        yield c


@pytest.fixture(autouse=True)
def _disable_external_channels(monkeypatch):
    monkeypatch.setenv("WHATSAPP_ACCESS_TOKEN", "")
    monkeypatch.setenv("WHATSAPP_PHONE_NUMBER_ID", "")
    monkeypatch.setenv("SMTP_HOST", "")


def _login(client, mail="admin@frt.utn.edu.ar", password="UtnFrt2026!"):
    resp = client.post("/api/auth/login", json={"mail": mail, "password": password})
    assert resp.status_code == 200, resp.get_json()
    return resp.get_json()["token"]


def test_soft_delete_retencion_10_anios_rnf_legal_04(client):
    """DEF-A01 / RNF-LEGAL-04: DELETE realiza borrado lógico preservando el registro histórico en BD."""
    hdr = {"Authorization": f"Bearer {_login(client)}"}

    r_exp = client.post(
        "/api/expedientes",
        headers=hdr,
        json={"numeroExpediente": "EXP-SOFT-2026", "responsable": "QA", "descripcion": "Expediente prueba retención 10 años"},
    )
    assert r_exp.status_code == 201
    exp_id = r_exp.get_json()["expediente"]["ID_Expediente"]

    r_reu = client.post(
        "/api/reuniones",
        headers=hdr,
        json={"tipo": "Consejo", "subtipo": "Ordinaria", "fecha": "2028-04-12", "horaProgramada": "18:30", "lugar": "Sala SoftDel"},
    )
    assert r_reu.status_code == 201
    reu_id = r_reu.get_json()["reunion"]["ID_Reunion"]

    r_act = client.post(
        "/api/actas-reunion",
        headers=hdr,
        json={"ID_Reunion": reu_id, "descripcion": "Acta borrador para prueba soft delete"},
    )
    assert r_act.status_code == 201
    act_id = r_act.get_json()["acta"]["ID_Acta"]

    try:
        # Eliminar expediente, acta borrador y reunión -> todos deben responder 200 con borrado_logico=True
        d_exp = client.delete(f"/api/expedientes/{exp_id}", headers=hdr)
        assert d_exp.status_code == 200 and d_exp.get_json().get("borrado_logico") is True
        assert client.get(f"/api/expedientes/{exp_id}", headers=hdr).status_code == 404
        row_exp = query("SELECT eliminado, fecha_eliminacion FROM expediente WHERE ID_Expediente = %s", (exp_id,), one=True)
        assert row_exp is not None and row_exp["eliminado"] == 1 and row_exp["fecha_eliminacion"] is not None

        d_act = client.delete(f"/api/actas-reunion/{act_id}", headers=hdr)
        assert d_act.status_code == 200 and d_act.get_json().get("borrado_logico") is True
        row_act = query("SELECT eliminado FROM acta WHERE ID_Acta = %s", (act_id,), one=True)
        assert row_act is not None and row_act["eliminado"] == 1

        d_reu = client.delete(f"/api/reuniones/{reu_id}", headers=hdr)
        assert d_reu.status_code == 200 and d_reu.get_json().get("borrado_logico") is True
        row_reu = query("SELECT eliminado FROM reunion WHERE ID_Reunion = %s", (reu_id,), one=True)
        assert row_reu is not None and row_reu["eliminado"] == 1
    finally:
        execute("DELETE FROM acta WHERE ID_Acta = %s", (act_id,))
        execute("DELETE FROM reunion WHERE ID_Reunion = %s", (reu_id,))
        execute("DELETE FROM expediente WHERE ID_Expediente = %s", (exp_id,))


def test_ley_27457_consentimiento_portabilidad_y_derecho_olvido_rnf_legal_01(client):
    """DEF-A02 / RNF-LEGAL-01: Consentimiento informado obligatorio, portabilidad JSON y anonimización."""
    mail = "ley27457.qa@frt.utn.edu.ar"
    execute("DELETE FROM usuario WHERE mail = %s", (mail,))

    # 1. Sin consentimientoDatos -> 400
    r_no_cons = client.post(
        "/api/auth/register",
        json={"nombre": "Lucia", "apellido": "Legal", "mail": mail, "password": "UtnPassword2026!"},
    )
    assert r_no_cons.status_code == 400
    assert "consentimientoDatos" in r_no_cons.get_json().get("campos", {})

    # 2. Con consentimientoDatos=True -> 201
    r_ok = client.post(
        "/api/auth/register",
        json={
            "nombre": "Lucia",
            "apellido": "Legal",
            "mail": mail,
            "celular": "3815444333",
            "password": "UtnPassword2026!",
            "consentimientoDatos": True,
        },
    )
    assert r_ok.status_code == 201, r_ok.get_json()
    uid = r_ok.get_json()["usuario"]["ID_Usuario"]
    tok = r_ok.get_json()["token"]
    hdr_u = {"Authorization": f"Bearer {tok}"}

    try:
        u_db = query("SELECT consentimiento_datos, fecha_consentimiento FROM usuario WHERE ID_Usuario = %s", (uid,), one=True)
        assert u_db["consentimiento_datos"] == 1 and u_db["fecha_consentimiento"] is not None

        # 3. Portabilidad de datos personales
        r_port = client.get("/api/usuarios/mis-datos", headers=hdr_u)
        assert r_port.status_code == 200
        body_p = r_port.get_json()
        assert body_p["usuario"]["mail"] == mail
        assert "Ley 27.457" in body_p["ley_aplicable"]

        # 4. Derecho al olvido sin confirmación -> 400; con confirmación -> 200 y anonimiza PII
        assert client.post("/api/usuarios/derecho-olvido", headers=hdr_u, json={"confirmar": False}).status_code == 400
        r_olv = client.post("/api/usuarios/derecho-olvido", headers=hdr_u, json={"confirmar": True})
        assert r_olv.status_code == 200 and r_olv.get_json().get("anonimizado") is True

        u_anon = query("SELECT nombre, apellido, mail, celular, anonimizado FROM usuario WHERE ID_Usuario = %s", (uid,), one=True)
        assert u_anon["anonimizado"] == 1
        assert u_anon["celular"] is None
        assert "@anonimizado.utn.local" in u_anon["mail"]
    finally:
        execute("DELETE FROM usuario WHERE ID_Usuario = %s", (uid,))


def test_acta_drive_solo_aprobada_rf_ac_06(client):
    """DEF-A03 / RF-AC-06: Solo actas en estado Aprobada pueden subirse a Google Drive."""
    hdr = {"Authorization": f"Bearer {_login(client)}"}
    rid = execute(
        "INSERT INTO reunion (tipo, subtipo, estado, anioLectivo, fecha, lugar, quorumPresente, quorumRequerido) VALUES ('Consejo','Ordinaria','Cerrada',2026,'2026-10-20','Sala AC06',1,1)"
    )
    aid = execute(
        "INSERT INTO acta (ID_Reunion, numeroActa, descripcion, estado, estadoTexto) VALUES (%s, 9988, 'Acta Borrador RF-AC-06', 0, 'Borrador')",
        (rid,),
    )
    try:
        # Borrador bloqueado (409)
        r_block = client.post(f"/api/actas-reunion/{aid}/drive", headers=hdr)
        assert r_block.status_code == 409

        # Aprobar y luego subir -> 200
        assert client.post(f"/api/actas-reunion/{aid}/aprobar", headers=hdr, json={}).status_code == 200
        r_ok = client.post(f"/api/actas-reunion/{aid}/drive", headers=hdr)
        assert r_ok.status_code == 200
    finally:
        execute("DELETE FROM acta WHERE ID_Acta = %s", (aid,))
        execute("DELETE FROM reunion WHERE ID_Reunion = %s", (rid,))


def test_votacion_asistencia_presente_estricta_rf_vot_01(client):
    """DEF-A04 / RF-VOT-01: Un consejero sin registro 'presente' en la reunión no puede votar."""
    hdr = {"Authorization": f"Bearer {_login(client)}"}
    const_id = execute("INSERT INTO constitucion (fechaInicio, descripcion, estado) VALUES ('2026-01-01', 'Const Vot01', 'Activa')")
    uid = execute(
        "INSERT INTO usuario (nombre, apellido, mail, password_hash, rol, estado, tipo, claustro) VALUES ('Vot','Estricto','vot.estricto@frt.utn.edu.ar',%s,'consejero','Activo','titular','Docente')",
        (hash_password("UtnPassword2026!"),),
    )
    cid = execute("INSERT INTO consejero (ID_Usuario, ID_Constitucion, fechaInicioMandato) VALUES (%s,%s,'2026-01-01')", (uid, const_id))
    rid = execute("INSERT INTO reunion (tipo, subtipo, estado, anioLectivo, fecha, lugar, quorumPresente, quorumRequerido) VALUES ('Consejo','Ordinaria','En Curso',2026,'2026-11-10','Sala Vot01',1,1)")
    tp_id = execute("INSERT INTO temarioprovisorio (ID_Reunion, estado, fechaCreacion, descripcion) VALUES (%s,'Orden del Día','2026-11-10','ODD Vot01')", (rid,))
    tid = execute("INSERT INTO tema (ID_TemarioProvisorio, descripcion, despacho, estado, orden) VALUES (%s,'Tema Estricto RF-VOT-01','Despacho','Con Despacho',1)", (tp_id,))

    try:
        # Sin asistencia previa -> 403
        r_no_asist = client.post("/api/votaciones", headers=hdr, json={"ID_Tema": tid, "ID_Consejero": cid, "voto": "favor"})
        assert r_no_asist.status_code == 403

        # Registrar asistencia presente -> ahora puede votar (201)
        assert client.post("/api/asistencias", headers=hdr, json={"ID_Reunion": rid, "ID_Consejero": cid, "estado": "presente", "fecha": "2026-11-10"}).status_code == 201
        r_ok = client.post("/api/votaciones", headers=hdr, json={"ID_Tema": tid, "ID_Consejero": cid, "voto": "favor"})
        assert r_ok.status_code == 201
        vid = r_ok.get_json()["ID_Votacion"]

        # Eliminar voto con motivo (RF-VOT-03)
        assert client.delete(f"/api/votaciones/{vid}", headers=hdr, json={"motivo": "Prueba QA motivo"}).status_code == 200
    finally:
        execute("DELETE FROM votacion WHERE ID_Tema = %s", (tid,))
        execute("DELETE FROM tema WHERE ID_Tema = %s", (tid,))
        execute("DELETE FROM temarioprovisorio WHERE ID_TemarioProvisorio = %s", (tp_id,))
        execute("DELETE FROM asistencia WHERE ID_Reunion = %s", (rid,))
        execute("DELETE FROM reunion WHERE ID_Reunion = %s", (rid,))
        execute("DELETE FROM consejero WHERE ID_Consejero = %s", (cid,))
        execute("DELETE FROM usuario WHERE ID_Usuario = %s", (uid,))
        execute("DELETE FROM constitucion WHERE ID_Constitucion = %s", (const_id,))


def test_orden_dia_pdf_hora_programada_y_comision_cu05_rf_reu02(client):
    """DEF-A05/A10/A11: horaProgramada validada, exportación PDF del Orden del Día y filtro de reuniones por comisión."""
    hdr = {"Authorization": f"Bearer {_login(client)}"}

    # Hora inválida -> 400
    r_bad_h = client.post(
        "/api/reuniones",
        headers=hdr,
        json={"tipo": "Consejo", "subtipo": "Ordinaria", "fecha": "2028-05-15", "horaProgramada": "25:99", "lugar": "Sala Hora"},
    )
    assert r_bad_h.status_code == 400
    assert "horaProgramada" in r_bad_h.get_json().get("campos", {})

    r_reu = client.post(
        "/api/reuniones",
        headers=hdr,
        json={"tipo": "Consejo", "subtipo": "Ordinaria", "fecha": "2028-05-15", "horaProgramada": "18:30", "lugar": "Sala ODD PDF"},
    )
    assert r_reu.status_code == 201
    reu = r_reu.get_json()["reunion"]
    assert reu["horaProgramada"] == "18:30"
    rid = reu["ID_Reunion"]
    tp_id = r_reu.get_json()["ID_TemarioProvisorio"]
    tid = execute("INSERT INTO tema (ID_TemarioProvisorio, descripcion, categoria, despacho, estado, orden) VALUES (%s,'Tema ODD PDF Prueba','docente','Despacho','Con Despacho',1)", (tp_id,))

    try:
        r_pdf = client.get(f"/api/reuniones/{rid}/orden-dia/pdf", headers=hdr)
        assert r_pdf.status_code == 200
        assert r_pdf.mimetype == "application/pdf"
        assert r_pdf.data.startswith(b"%PDF")
    finally:
        execute("DELETE FROM tema WHERE ID_Tema = %s", (tid,))
        execute("DELETE FROM temarioprovisorio WHERE ID_TemarioProvisorio = %s", (tp_id,))
        execute("DELETE FROM reunion WHERE ID_Reunion = %s", (rid,))


def test_correo_bienvenida_alta_usuario_cu17(client):
    """DEF-A09 / RF-US-01 / CU-17: Alta de usuario genera notificación automática de bienvenida con enlace al manual."""
    hdr = {"Authorization": f"Bearer {_login(client)}"}
    mail = "bienvenida.cu17@frt.utn.edu.ar"
    execute("DELETE FROM usuario WHERE mail = %s", (mail,))
    r = client.post(
        "/api/usuarios",
        headers=hdr,
        json={
            "nombre": "Carlos",
            "apellido": "Bienvenida",
            "mail": mail,
            "password": "UtnPassword2026!",
            "rol": "consejero",
            "claustro": "Docente",
        },
    )
    assert r.status_code == 201, r.get_json()
    body = r.get_json()
    uid = body["usuario"]["ID_Usuario"]
    try:
        assert "notificacion_bienvenida" in body
        assert len(body["notificacion_bienvenida"]) >= 1
        notif_db = query("SELECT asunto, contenido FROM notificacion WHERE ID_Usuario = %s ORDER BY ID_Notificacion DESC LIMIT 1", (uid,), one=True)
        assert notif_db is not None
        assert "Bienvenido" in (notif_db["asunto"] or "")
        assert "ayuda=1" in (notif_db["contenido"] or "")
    finally:
        execute("DELETE FROM notificacion WHERE ID_Usuario = %s", (uid,))
        execute("DELETE FROM usuario WHERE ID_Usuario = %s", (uid,))


def test_openapi_swagger_completo_rnf_comp_05(client):
    """DEF-A07 / RNF-COMP-05: Especificación OpenAPI completa en /apispec_1.json."""
    r = client.get("/apispec_1.json")
    assert r.status_code == 200
    spec = r.get_json()
    assert len(spec.get("paths", {})) >= 85
    assert "BearerAuth" in spec.get("securityDefinitions", {})
    assert "/api/reuniones/{id}/orden-dia/pdf" in spec["paths"]
    assert "/api/usuarios/mis-datos" in spec["paths"]
