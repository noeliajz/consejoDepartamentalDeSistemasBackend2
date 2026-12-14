import io
import pytest

from main import create_app
from app.config.db import execute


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


def test_security_headers_and_password_policy_rnf_seg_01(client):
    r = client.get("/")
    assert r.headers.get("X-Content-Type-Options") == "nosniff"
    assert r.headers.get("X-Frame-Options") == "DENY"

    # Contraseña débil rechazada en registro (RNF-SEG-01)
    r_weak = client.post(
        "/api/auth/register",
        json={
            "nombre": "Juan",
            "apellido": "Perez",
            "mail": "weak.pass.test@frt.utn.edu.ar",
            "password": "123456",
        },
    )
    assert r_weak.status_code == 400
    assert "campos" in r_weak.get_json()
    assert "password" in r_weak.get_json()["campos"]

    # Email mal formado y exceso de caracteres
    r_bad = client.post(
        "/api/auth/register",
        json={
            "nombre": "A" * 105,
            "apellido": "Perez123",
            "mail": "correo-invalido",
            "celular": "abc",
            "password": "UtnPassword2026!",
        },
    )
    assert r_bad.status_code == 400
    campos = r_bad.get_json()["campos"]
    assert "nombre" in campos
    assert "apellido" in campos
    assert "mail" in campos
    assert "celular" in campos


def test_validaciones_inputs_xss_y_longitudes(client):
    token = _login(client)
    hdr = {"Authorization": f"Bearer {token}"}

    # Script injection / XSS rechazado en descripción de expediente
    r_xss = client.post(
        "/api/expedientes",
        headers=hdr,
        json={
            "numeroExpediente": "EXP-XSS/2026",
            "descripcion": "<script>alert(1)</script> texto prueba",
            "responsable": "Admin",
        },
    )
    assert r_xss.status_code == 400
    assert "descripcion" in r_xss.get_json().get("campos", {})

    # Fecha inválida y exceso de longitud en reunión
    r_reu = client.post(
        "/api/reuniones",
        headers=hdr,
        json={"fecha": "2026-99-99", "lugar": "L" * 200},
    )
    assert r_reu.status_code == 400
    campos = r_reu.get_json().get("campos", {})
    assert "fecha" in campos
    assert "lugar" in campos

    # Licencia con rango invertido y motivo > 255
    r_lic = client.post(
        "/api/licencias",
        headers=hdr,
        json={
            "ID_Consejero": "no-entero",
            "fechaInicio": "2026-10-20",
            "fechaFin": "2026-10-10",
            "motivo": "M" * 300,
        },
    )
    assert r_lic.status_code == 400
    campos_l = r_lic.get_json().get("campos", {})
    assert "ID_Consejero" in campos_l
    assert "fechaFin" in campos_l
    assert "motivo" in campos_l


def test_validacion_adjunto_archivo_y_reingreso_nomenclatura_rf_exp_04_11(client):
    token = _login(client)
    hdr = {"Authorization": f"Bearer {token}"}

    r_exp = client.post(
        "/api/expedientes",
        headers=hdr,
        json={
            "numeroExpediente": "EXP-VAL-2026",
            "responsable": "Secretaría Sistemas",
            "descripcion": "Expediente de prueba para adjuntos y reingreso",
            "categoria": "estudiante",
        },
    )
    assert r_exp.status_code == 201
    exp_id = r_exp.get_json()["expediente"]["ID_Expediente"]

    try:
        # 1. Extensión peligrosa (.exe) rechazada (RF-EXP-11)
        r_exe = client.post(
            f"/api/expedientes/{exp_id}/adjuntos",
            headers=hdr,
            data={"file": (io.BytesIO(b"MZfake"), "malware.exe"), "tipo": "inicial"},
            content_type="multipart/form-data",
        )
        assert r_exe.status_code == 400

        # 2. Archivo vacío rechazado
        r_empty = client.post(
            f"/api/expedientes/{exp_id}/adjuntos",
            headers=hdr,
            data={"file": (io.BytesIO(b""), "vacio.pdf"), "tipo": "inicial"},
            content_type="multipart/form-data",
        )
        assert r_empty.status_code == 400

        # 3. Rechazar expediente y probar reingreso con nomenclatura extendida (RF-EXP-04)
        execute("UPDATE expediente SET estado = 'Rechazado' WHERE ID_Expediente = %s", (exp_id,))
        r_reing = client.post(
            f"/api/expedientes/{exp_id}/reingresar",
            headers=hdr,
            json={"motivo": "Se adjuntan certificados faltantes"},
        )
        assert r_reing.status_code == 200
        body = r_reing.get_json()
        assert body["numeroExpediente"] == "EXP-VAL-2026"
        assert body["nomenclatura_reingreso"] == "EXP-VAL-2026 - Informe N° 1"
    finally:
        execute("DELETE FROM expediente WHERE ID_Expediente = %s", (exp_id,))


def test_disposicion_inmutabilidad_y_numeracion_independiente_rf_disp_03_04_08(client):
    token = _login(client)
    hdr = {"Authorization": f"Bearer {token}"}

    # Crear dos disposiciones en 2099 (una de Consejo, una de Direccion) -> ambas deben poder numerarse desde 1 independientemente
    r_c = client.post(
        "/api/disposiciones",
        headers=hdr,
        json={"tipo": "Consejo", "anio": 2099, "descripcion": "Disposición de prueba Consejo 2099", "estado": "Borrador"},
    )
    r_d = client.post(
        "/api/disposiciones",
        headers=hdr,
        json={"tipo": "Direccion", "anio": 2099, "descripcion": "Disposición de prueba Dirección 2099", "estado": "Publicada"},
    )
    assert r_c.status_code == 201 and r_d.status_code == 201
    dc = r_c.get_json()["disposicion"]
    dd = r_d.get_json()["disposicion"]
    try:
        assert dc["numero"] == 1
        assert dd["numero"] == 1  # Numeración independiente por tipo (RF-DISP-08)

        # Publicada NO se puede editar ni eliminar (RF-DISP-03 / RF-DISP-04)
        assert client.put(f"/api/disposiciones/{dd['ID_Disposicion']}", headers=hdr, json={"descripcion": "Intentar editar"}).status_code == 409
        assert client.delete(f"/api/disposiciones/{dd['ID_Disposicion']}", headers=hdr).status_code == 409

        # Borrador SÍ se puede editar y eliminar
        assert client.put(f"/api/disposiciones/{dc['ID_Disposicion']}", headers=hdr, json={"descripcion": "Editada en borrador correctamente"}).status_code == 200
        assert client.delete(f"/api/disposiciones/{dc['ID_Disposicion']}", headers=hdr).status_code == 200
    finally:
        execute("DELETE FROM disposicion WHERE anio = 2099")


def test_parametros_operativos_formatos_adjuntos_rf_sya_03(client):
    token = _login(client)
    hdr = {"Authorization": f"Bearer {token}"}

    r = client.get("/api/parametros", headers=hdr)
    assert r.status_code == 200
    claves = {p["clave"] for p in r.get_json()}
    assert "formatos_adjuntos_permitidos" in claves
    assert "tamano_max_adjunto_mb" in claves

    # Valor inválido en parámetro entero debe devolver 400
    r_bad = client.put("/api/parametros", headers=hdr, json={"clave": "dias_habiles_citacion", "valor": "abc"})
    assert r_bad.status_code == 400
