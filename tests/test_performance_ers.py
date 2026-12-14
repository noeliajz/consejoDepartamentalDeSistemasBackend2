import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from main import create_app
from app.config.db import execute


@pytest.fixture(scope="module")
def app_instance():
    app = create_app()
    app.config["TESTING"] = True
    return app


def _login_token(app):
    with app.test_client() as c:
        r = c.post("/api/auth/login", json={"mail": "admin@frt.utn.edu.ar", "password": "UtnFrt2026!"})
        assert r.status_code == 200
        return r.get_json()["token"]


def test_carga_10_usuarios_concurrentes_rnf_rd_01_06(app_instance):
    """DEF-A13 / RNF-RD-01..06: Simula 10 usuarios concurrentes consultando endpoints críticos dentro de SLA."""
    token = _login_token(app_instance)
    hdr = {"Authorization": f"Bearer {token}"}
    endpoints = [
        "/api/publico/resumen",
        "/api/expedientes",
        "/api/reuniones",
        "/api/estadisticas/dashboard?anio=2026",
    ]

    def worker(idx):
        ep = endpoints[idx % len(endpoints)]
        t0 = time.perf_counter()
        with app_instance.test_client() as c:
            resp = c.get(ep, headers=hdr)
        dt = time.perf_counter() - t0
        return resp.status_code, dt, ep

    with ThreadPoolExecutor(max_workers=10) as pool:
        results = list(pool.map(worker, range(10)))

    for status, dt, ep in results:
        assert status == 200, f"Error HTTP {status} en {ep}"
        assert dt < 5.0, f"SLA excedido en {ep}: {dt:.2f}s"

    avg_dt = sum(r[1] for r in results) / len(results)
    assert avg_dt < 2.0, f"Tiempo promedio concurrente excede SLA (<2s): {avg_dt:.2f}s"


def test_rendimiento_sesion_30_temas_y_pdf_odd_rnf_rd_02(app_instance):
    """DEF-A13 / RNF-RD-02..05: Consulta de reunión con 30 temas y exportación PDF de Orden del Día bajo SLA (<10s)."""
    token = _login_token(app_instance)
    hdr = {"Authorization": f"Bearer {token}"}

    rid = execute(
        "INSERT INTO reunion (tipo, subtipo, estado, anioLectivo, fecha, horaProgramada, lugar, quorumPresente, quorumRequerido) VALUES ('Consejo','Ordinaria','Convocada',2028,'2028-09-20','18:00','Sala Perf30',6,6)"
    )
    tp_id = execute(
        "INSERT INTO temarioprovisorio (ID_Reunion, estado, fechaCreacion, descripcion) VALUES (%s,'Orden del Día','2028-09-10','ODD 30 Temas Benchmark')",
        (rid,),
    )
    t_ids = []
    try:
        for i in range(1, 31):
            tid = execute(
                "INSERT INTO tema (ID_TemarioProvisorio, descripcion, categoria, despacho, estado, orden) VALUES (%s,%s,'general','Despacho','Con Despacho',%s)",
                (tp_id, f"Tema de rendimiento N° {i} - Análisis de expediente académico UTN-FRT", i),
            )
            t_ids.append(tid)

        with app_instance.test_client() as c:
            t0 = time.perf_counter()
            r_get = c.get(f"/api/reuniones/{rid}", headers=hdr)
            dt_get = time.perf_counter() - t0
            assert r_get.status_code == 200
            assert len(r_get.get_json()["temas"]) == 30
            assert dt_get < 2.0, f"GET reunión 30 temas demoró {dt_get:.2f}s"

            t1 = time.perf_counter()
            r_pdf = c.get(f"/api/reuniones/{rid}/orden-dia/pdf", headers=hdr)
            dt_pdf = time.perf_counter() - t1
            assert r_pdf.status_code == 200 and r_pdf.data.startswith(b"%PDF")
            assert dt_pdf < 10.0, f"Generación PDF ODD 30 temas demoró {dt_pdf:.2f}s"
    finally:
        for tid in t_ids:
            execute("DELETE FROM tema WHERE ID_Tema = %s", (tid,))
        execute("DELETE FROM temarioprovisorio WHERE ID_TemarioProvisorio = %s", (tp_id,))
        execute("DELETE FROM reunion WHERE ID_Reunion = %s", (rid,))
