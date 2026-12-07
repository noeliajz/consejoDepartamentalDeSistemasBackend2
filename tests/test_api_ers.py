from datetime import date, timedelta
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
def _disable_external_channels_in_tests(monkeypatch):
    # Evita envios reales a Meta/SMTP durante pytest con datos de prueba
    monkeypatch.setenv("WHATSAPP_ACCESS_TOKEN", "")
    monkeypatch.setenv("WHATSAPP_PHONE_NUMBER_ID", "")
    monkeypatch.setenv("SMTP_HOST", "")


def _login(client, mail="admin@frt.utn.edu.ar", password="UtnFrt2026!"):
    resp = client.post("/api/auth/login", json={"mail": mail, "password": password})
    assert resp.status_code == 200, resp.get_json()
    return resp.get_json()["token"]


def test_public_endpoints_and_swagger(client):
    r_home = client.get("/")
    assert r_home.status_code == 200
    r_pub = client.get("/api/publico/resumen")
    assert r_pub.status_code == 200
    assert "metricas" in r_pub.get_json()


def test_auth_requerida_sin_token(client):
    r = client.get("/api/usuarios")
    assert r.status_code == 401


def test_login_bloqueo_tres_intentos_y_desbloqueo(client):
    admin_token = _login(client)
    test_mail = "prueba.bloqueo@frt.utn.edu.ar"
    execute("DELETE FROM usuario WHERE mail = %s", (test_mail,))
    uid = execute(
        "INSERT INTO usuario (nombre, apellido, mail, password_hash, rol, estado, tipo, claustro) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
        ("Prueba", "Bloqueo", test_mail, hash_password("ClaveCorrecta1"), "consejero", "Activo", "titular", "Docente"),
    )
    try:
        for i in range(2):
            r = client.post("/api/auth/login", json={"mail": test_mail, "password": "MalPassword"})
            assert r.status_code == 401
        r3 = client.post("/api/auth/login", json={"mail": test_mail, "password": "MalPassword"})
        assert r3.status_code == 403
        assert r3.get_json().get("bloqueado") is True

        # Desbloquear como administrador
        r_unblock = client.post(
            f"/api/usuarios/{uid}/desbloquear",
            headers={"Authorization": f"Bearer {admin_token}"},
        )
        assert r_unblock.status_code == 200

        r_ok = client.post("/api/auth/login", json={"mail": test_mail, "password": "ClaveCorrecta1"})
        assert r_ok.status_code == 200
        assert "token" in r_ok.get_json()
    finally:
        execute("DELETE FROM usuario WHERE ID_Usuario = %s", (uid,))


def test_regla_baja_3_consecutivas_y_suplente(client):
    token = _login(client)
    hdr = {"Authorization": f"Bearer {token}"}

    # Crear constitucion, titular y suplente del mismo claustro
    const_id = execute(
        "INSERT INTO constitucion (fechaInicio, descripcion, estado) VALUES (%s, %s, 'Activa')",
        ("2026-01-01", "Constitución Test Bajas"),
    )
    u_tit = execute(
        "INSERT INTO usuario (nombre, apellido, mail, password_hash, celular, claustro, tipo, rol, estado) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)",
        ("Titular", "Test", "titular.baja@frt.utn.edu.ar", hash_password("123456"), "3815000001", "Graduado", "titular", "consejero", "Activo"),
    )
    u_sup = execute(
        "INSERT INTO usuario (nombre, apellido, mail, password_hash, celular, claustro, tipo, rol, estado) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)",
        ("Suplente", "Test", "suplente.baja@frt.utn.edu.ar", hash_password("123456"), "3815000002", "Graduado", "suplente", "consejero", "Inactivo"),
    )
    c_tit = execute(
        "INSERT INTO consejero (ID_Usuario, ID_Constitucion, fechaInicioMandato) VALUES (%s,%s,%s)",
        (u_tit, const_id, "2026-01-01"),
    )
    c_sup = execute(
        "INSERT INTO consejero (ID_Usuario, ID_Constitucion, fechaInicioMandato) VALUES (%s,%s,%s)",
        (u_sup, const_id, "2026-01-01"),
    )
    r_ids = []
    try:
        # 3 reuniones y 3 ausencias consecutivas en 2026
        for idx, d in enumerate(["2026-03-01", "2026-04-01", "2026-05-01"], start=1):
            rid = execute(
                "INSERT INTO reunion (tipo, subtipo, estado, anioLectivo, fecha, lugar, quorumPresente, quorumRequerido) VALUES ('Consejo','Ordinaria','Convocada',2026,%s,'Sala UTN',1,1)",
                (d,),
            )
            r_ids.append(rid)
            resp_a = client.post(
                "/api/asistencias",
                headers=hdr,
                json={"ID_Reunion": rid, "ID_Consejero": c_tit, "estado": "ausente", "fecha": d},
            )
            assert resp_a.status_code == 201
            if idx == 3:
                ev = resp_a.get_json()["evaluacion_faltas"]
                assert ev["baja_automatica"] is True
                assert ev["faltasConsecutivas"] >= 3
                assert ev["suplente_activado"]["ID_Consejero"] == c_sup

        u_tit_db = query("SELECT estado FROM usuario WHERE ID_Usuario = %s", (u_tit,), one=True)
        u_sup_db = query("SELECT estado, tipo FROM usuario WHERE ID_Usuario = %s", (u_sup,), one=True)
        assert u_tit_db["estado"] == "Baja"
        assert u_sup_db["estado"] == "Activo"
        assert u_sup_db["tipo"] == "titular"
    finally:
        for rid in r_ids:
            execute("DELETE FROM reunion WHERE ID_Reunion = %s", (rid,))
        execute("DELETE FROM consejero WHERE ID_Consejero IN (%s, %s)", (c_tit, c_sup))
        execute("DELETE FROM usuario WHERE ID_Usuario IN (%s, %s)", (u_tit, u_sup))
        execute("DELETE FROM constitucion WHERE ID_Constitucion = %s", (const_id,))


def test_expediente_dictamen_votacion_acta_disposicion_pdf_y_excel(client):
    token = _login(client)
    hdr = {"Authorization": f"Bearer {token}"}

    # 1. Crear expediente
    r_exp = client.post(
        "/api/expedientes",
        headers=hdr,
        json={
            "numeroExpediente": "EXP-TEST-999/2026",
            "tipoTramite": "Equivalencias",
            "solicitante": "Alumno Test",
            "dniLegajo": "40111222",
            "descripcion": "Solicitud de equivalencia de materias",
            "categoria": "estudiante",
        },
    )
    assert r_exp.status_code == 201
    exp_id = r_exp.get_json()["expediente"]["ID_Expediente"]

    # 2. Emitir dictamen favorable -> pasa a Con Despacho y crea Tema con Despacho
    r_dict = client.post(
        "/api/dictamenes",
        headers=hdr,
        json={"ID_Expediente": exp_id, "resultado": "Favorable", "descripcion": "Cumple requisitos académicos"},
    )
    assert r_dict.status_code == 201
    tema_id = r_dict.get_json()["ID_Tema"]
    assert tema_id is not None

    # 3. Verificar bloqueo de edicion de fondo cuando esta Con Despacho (RF-EXP-05)
    r_edit_block = client.put(f"/api/expedientes/{exp_id}", headers=hdr, json={"descripcion": "Intento alterar"})
    assert r_edit_block.status_code == 409

    # 4. Consultar trazabilidad y exportar PDF/Excel
    r_traz = client.get(f"/api/expedientes/{exp_id}/trazabilidad", headers=hdr)
    assert r_traz.status_code == 200
    assert len(r_traz.get_json()["historial"]) >= 2

    r_traz_pdf = client.get(f"/api/expedientes/{exp_id}/trazabilidad/exportar?formato=pdf", headers=hdr)
    assert r_traz_pdf.status_code == 200
    assert r_traz_pdf.mimetype == "application/pdf"

    # 5. Exportar estadisticas en PDF, XLSX y CSV
    for fmt in ("pdf", "xlsx", "csv"):
        r_rep = client.get(f"/api/estadisticas/exportar?formato={fmt}&tipo=general", headers=hdr)
        assert r_rep.status_code == 200

    # 6. Limpiar datos de prueba
    execute("DELETE FROM tema WHERE ID_Tema = %s", (tema_id,))
    execute("DELETE FROM expediente WHERE ID_Expediente = %s", (exp_id,))


def test_notificaciones_whatsapp_y_citacion_5_dias_habiles(client):
    token = _login(client)
    hdr = {"Authorization": f"Bearer {token}"}

    fecha_futura = (date.today() + timedelta(days=12)).isoformat()
    r_reu = client.post(
        "/api/reuniones",
        headers=hdr,
        json={"tipo": "Consejo", "subtipo": "Ordinaria", "fecha": fecha_futura, "lugar": "Sala Sistemas UTN"},
    )
    assert r_reu.status_code == 201
    rid = r_reu.get_json()["reunion"]["ID_Reunion"]

    try:
        # Asegurar al menos un consejero con celular valido para validar wa.me / Meta API
        execute("UPDATE usuario SET celular = COALESCE(NULLIF(celular, ''), '3815551234') WHERE ID_Usuario = 101")

        r_conv = client.post(
            "/api/citaciones/convocar",
            headers=hdr,
            json={"ID_Reunion": rid, "canales": ["whatsapp", "email"]},
        )
        assert r_conv.status_code == 201
        data = r_conv.get_json()
        assert data["dias_habiles"] >= 5
        assert data["total_convocados"] >= 1
        envios_wsp = [
            e for d in data["detalle"] for e in d["envios"] if e.get("canal") == "WhatsApp" and e.get("ok")
        ]
        assert len(envios_wsp) >= 1
        assert "wa.me/" in envios_wsp[0].get("wa_link", "")
    finally:
        execute("DELETE FROM reunion WHERE ID_Reunion = %s", (rid,))


def test_licencia_no_suma_falta_y_cierre_sesion_genera_acta_y_disposicion(client):
    token = _login(client)
    hdr = {"Authorization": f"Bearer {token}"}

    # Crear consejero con licencia vigente para 2026-06-15
    const_id = execute(
        "INSERT INTO constitucion (fechaInicio, descripcion, estado) VALUES ('2026-01-01', 'Const Licencia Test', 'Activa')"
    )
    uid = execute(
        "INSERT INTO usuario (nombre, apellido, mail, password_hash, celular, claustro, tipo, rol, estado) VALUES ('Lic','Test','lic.test@frt.utn.edu.ar',%s,'3815111222','Docente','titular','consejero','Activo')",
        (hash_password("123456"),),
    )
    cid = execute(
        "INSERT INTO consejero (ID_Usuario, ID_Constitucion, fechaInicioMandato) VALUES (%s,%s,'2026-01-01')",
        (uid, const_id),
    )
    rid = execute(
        "INSERT INTO reunion (tipo, subtipo, estado, anioLectivo, fecha, lugar, quorumPresente, quorumRequerido) VALUES ('Consejo','Ordinaria','Convocada',2026,'2026-06-15','Sala UTN',1,1)"
    )
    try:
        # Registrar licencia que cubre el 2026-06-15
        r_lic = client.post(
            "/api/licencias",
            headers=hdr,
            json={"ID_Consejero": cid, "fechaInicio": "2026-06-10", "fechaFin": "2026-06-20", "motivo": "Congreso académico"},
        )
        assert r_lic.status_code == 201

        # Registrar ausencia en esa fecha -> debe quedar justificada y no sumar faltas
        r_as = client.post(
            "/api/asistencias",
            headers=hdr,
            json={"ID_Reunion": rid, "ID_Consejero": cid, "estado": "ausente", "fecha": "2026-06-15"},
        )
        assert r_as.status_code == 201
        assert r_as.get_json()["justificadaPorLicencia"] is True
        ev = r_as.get_json()["evaluacion_faltas"]
        assert ev["faltasConsecutivas"] == 0
        assert ev["faltasAlternadas"] == 0

        # Iniciar y cerrar sesion -> genera Acta Borrador
        assert client.post(f"/api/reuniones/{rid}/iniciar", headers=hdr, json={"quorumPresente": 1}).status_code == 200
        r_close = client.post(f"/api/reuniones/{rid}/cerrar", headers=hdr, json={})
        assert r_close.status_code == 200
        id_acta = r_close.get_json()["ID_Acta"]
        assert id_acta is not None

        # Aprobar acta y verificar inmutabilidad posterior (RF-AC-02/04)
        assert client.post(f"/api/actas-reunion/{id_acta}/aprobar", headers=hdr, json={}).status_code == 200
        r_mod_acta = client.put(f"/api/actas-reunion/{id_acta}", headers=hdr, json={"descripcion": "Alterar"})
        assert r_mod_acta.status_code == 409
    finally:
        execute("DELETE FROM acta WHERE ID_Reunion = %s", (rid,))
        execute("DELETE FROM reunion WHERE ID_Reunion = %s", (rid,))
        execute("DELETE FROM licencia WHERE ID_Consejero = %s", (cid,))
        execute("DELETE FROM consejero WHERE ID_Consejero = %s", (cid,))
        execute("DELETE FROM usuario WHERE ID_Usuario = %s", (uid,))
        execute("DELETE FROM constitucion WHERE ID_Constitucion = %s", (const_id,))


def test_regla_baja_5_alternadas_art12_y_suplente(client):
    """RF-US-08 / Art. 12 Reglamento Interno UTN: 5 faltas alternadas en el año dan baja automática."""
    token = _login(client)
    hdr = {"Authorization": f"Bearer {token}"}

    const_id = execute(
        "INSERT INTO constitucion (fechaInicio, descripcion, estado) VALUES ('2026-01-01', 'Const Test 5 Alt', 'Activa')"
    )
    u_tit = execute(
        "INSERT INTO usuario (nombre, apellido, mail, password_hash, celular, claustro, tipo, rol, estado) VALUES ('TitAlt','Test','titular.alt5@frt.utn.edu.ar',%s,'3815000011','Estudiante','titular','consejero','Activo')",
        (hash_password("123456"),),
    )
    u_sup = execute(
        "INSERT INTO usuario (nombre, apellido, mail, password_hash, celular, claustro, tipo, rol, estado) VALUES ('SupAlt','Test','suplente.alt5@frt.utn.edu.ar',%s,'3815000012','Estudiante','suplente','consejero','Inactivo')",
        (hash_password("123456"),),
    )
    c_tit = execute(
        "INSERT INTO consejero (ID_Usuario, ID_Constitucion, fechaInicioMandato) VALUES (%s,%s,'2026-01-01')",
        (u_tit, const_id),
    )
    c_sup = execute(
        "INSERT INTO consejero (ID_Usuario, ID_Constitucion, fechaInicioMandato) VALUES (%s,%s,'2026-01-01')",
        (u_sup, const_id),
    )
    r_ids = []
    # 7 reuniones alternando: ausente, ausente, presente, ausente, ausente, presente, ausente -> max 2 consec., 5 alternadas
    secuencia = [
        ("2026-02-01", "ausente"),
        ("2026-03-01", "ausente"),
        ("2026-04-01", "presente"),
        ("2026-05-01", "ausente"),
        ("2026-06-01", "ausente"),
        ("2026-07-01", "presente"),
        ("2026-08-01", "ausente"),
    ]
    try:
        for idx, (f, est) in enumerate(secuencia, start=1):
            rid = execute(
                "INSERT INTO reunion (tipo, subtipo, estado, anioLectivo, fecha, lugar, quorumPresente, quorumRequerido) VALUES ('Consejo','Ordinaria','Convocada',2026,%s,'Sala UTN',1,1)",
                (f,),
            )
            r_ids.append(rid)
            resp = client.post(
                "/api/asistencias",
                headers=hdr,
                json={"ID_Reunion": rid, "ID_Consejero": c_tit, "estado": est, "fecha": f},
            )
            assert resp.status_code == 201
            ev = resp.get_json()["evaluacion_faltas"]
            if idx < len(secuencia):
                assert ev["baja_automatica"] is False
            else:
                assert ev["baja_automatica"] is True
                assert ev["faltasConsecutivas"] == 2
                assert ev["faltasAlternadas"] == 5
                assert ev["suplente_activado"]["ID_Consejero"] == c_sup
    finally:
        for rid in r_ids:
            execute("DELETE FROM reunion WHERE ID_Reunion = %s", (rid,))
        execute("DELETE FROM consejero WHERE ID_Consejero IN (%s, %s)", (c_tit, c_sup))
        execute("DELETE FROM usuario WHERE ID_Usuario IN (%s, %s)", (u_tit, u_sup))
        execute("DELETE FROM constitucion WHERE ID_Constitucion = %s", (const_id,))


def test_permisos_por_rol_ers(client):
    """Verifica permisos estrictos ERS para administrador, director, secretaria y consejero."""
    admin_tok = _login(client)
    hdr_admin = {"Authorization": f"Bearer {admin_tok}"}

    creados = []
    tokens = {}
    for rol_name in ("director", "secretaria", "consejero"):
        mail = f"test.{rol_name}.permisos@frt.utn.edu.ar"
        execute("DELETE FROM usuario WHERE mail = %s", (mail,))
        uid = execute(
            "INSERT INTO usuario (nombre, apellido, mail, password_hash, rol, estado, tipo, claustro) VALUES (%s,'Perm',%s,%s,%s,'Activo','titular','Docente')",
            (rol_name.capitalize(), mail, hash_password("ClavePerm123!"), rol_name),
        )
        creados.append(uid)
        tokens[rol_name] = _login(client, mail=mail, password="ClavePerm123!")

    hdr_dir = {"Authorization": f"Bearer {tokens['director']}"}
    hdr_sec = {"Authorization": f"Bearer {tokens['secretaria']}"}
    hdr_cons = {"Authorization": f"Bearer {tokens['consejero']}"}

    rid = execute(
        "INSERT INTO reunion (tipo, subtipo, estado, anioLectivo, fecha, lugar, quorumPresente, quorumRequerido) VALUES ('Consejo','Ordinaria','Cerrada',2026,'2026-09-10','Sala UTN',1,1)"
    )
    aid = execute(
        "INSERT INTO acta (ID_Reunion, numeroActa, descripcion, estado, estadoTexto) VALUES (%s, 9999, 'Acta prueba roles', 0, 'Borrador')",
        (rid,),
    )
    try:
        # 1. GET /api/usuarios: solo administrador
        assert client.get("/api/usuarios", headers=hdr_admin).status_code == 200
        assert client.get("/api/usuarios", headers=hdr_dir).status_code == 403
        assert client.get("/api/usuarios", headers=hdr_sec).status_code == 403
        assert client.get("/api/usuarios", headers=hdr_cons).status_code == 403

        # 2. Módulo Consejeros (CU-09): Admin todo, Director/Secretaria solo lectura, Consejero sin acceso
        assert client.get("/api/consejeros", headers=hdr_admin).status_code == 200
        assert client.get("/api/consejeros", headers=hdr_dir).status_code == 200
        assert client.get("/api/consejeros", headers=hdr_sec).status_code == 200
        assert client.get("/api/consejeros", headers=hdr_cons).status_code == 403
        assert client.get("/api/licencias", headers=hdr_cons).status_code == 403
        assert client.post("/api/consejeros", headers=hdr_dir, json={}).status_code == 403
        assert client.post("/api/consejeros", headers=hdr_sec, json={}).status_code == 403
        assert client.post("/api/licencias", headers=hdr_dir, json={}).status_code == 403
        assert client.post("/api/licencias", headers=hdr_sec, json={}).status_code == 403

        # 3. Aprobación de actas (RF-AC-04): solo director o administrador (NO secretaria ni consejero)
        assert client.post(f"/api/actas-reunion/{aid}/aprobar", headers=hdr_cons, json={}).status_code == 403
        assert client.post(f"/api/actas-reunion/{aid}/aprobar", headers=hdr_sec, json={}).status_code == 403
        assert client.post(f"/api/actas-reunion/{aid}/aprobar", headers=hdr_dir, json={}).status_code == 200
    finally:
        execute("DELETE FROM acta WHERE ID_Acta = %s", (aid,))
        execute("DELETE FROM reunion WHERE ID_Reunion = %s", (rid,))
        for uid in creados:
            execute("DELETE FROM usuario WHERE ID_Usuario = %s", (uid,))
