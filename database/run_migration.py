import os
import sys
import bcrypt
import mysql.connector
from dotenv import load_dotenv

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
load_dotenv(os.path.join(BASE_DIR, ".env"))


def get_connection():
    return mysql.connector.connect(
        host=os.getenv("DB_HOST", "localhost"),
        port=int(os.getenv("DB_PORT", 3306)),
        user=os.getenv("DB_USER", "root"),
        password=os.getenv("DB_PASSWORD", ""),
        database=os.getenv("DB_NAME", "consejo_departamental"),
    )


def run():
    sql_path = os.path.join(BASE_DIR, "database", "migracion_ers.sql")
    with open(sql_path, "r", encoding="utf-8") as f:
        raw_sql = f.read()

    conn = get_connection()
    cur = conn.cursor(dictionary=True)

    # Ejecutar sentencias SQL separadas por ';'
    for raw_stmt in raw_sql.split(";"):
        lines = [ln for ln in raw_stmt.splitlines() if not ln.strip().startswith("--")]
        clean_stmt = "\n".join(lines).strip()
        if clean_stmt:
            cur.execute(clean_stmt)
    conn.commit()

    # Asignar hash bcrypt por defecto a usuarios existentes sin contraseña
    default_pw = os.getenv("DEFAULT_SEED_PASSWORD", "UtnFrt2026!")
    pw_hash = bcrypt.hashpw(default_pw.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")
    cur.execute("UPDATE usuario SET password_hash = %s WHERE password_hash IS NULL OR password_hash = ''", (pw_hash,))

    # Crear usuario administrador por defecto si no existe ninguno
    cur.execute("SELECT ID_Usuario FROM usuario WHERE rol = 'administrador' LIMIT 1")
    if not cur.fetchone():
        cur.execute(
            """
            INSERT INTO usuario (nombre, apellido, mail, password_hash, celular, claustro, tipo, rol, estado, mandato_anios)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            ("Admin", "Sistemas UTN", "admin@frt.utn.edu.ar", pw_hash, "5493810000000", "Docente", "titular", "administrador", "Activo", 2),
        )

    # Sembrar historial inicial para expedientes existentes sin historial
    cur.execute("SELECT ID_Expediente, estado, fechaCreacion FROM expediente")
    exps = cur.fetchall()
    for exp in exps:
        cur.execute("SELECT 1 FROM expediente_historial WHERE ID_Expediente = %s LIMIT 1", (exp["ID_Expediente"],))
        if not cur.fetchone():
            cur.execute(
                """
                INSERT INTO expediente_historial (ID_Expediente, estadoAnterior, estadoNuevo, motivo, usuarioNombre)
                VALUES (%s, NULL, %s, %s, %s)
                """,
                (exp["ID_Expediente"], exp["estado"] or "Ingresado", "Registro inicial migrado", "Sistema"),
            )

    conn.commit()
    cur.close()
    conn.close()
    print("Migracion ERS aplicada correctamente en consejo_departamental.")


if __name__ == "__main__":
    try:
        run()
    except Exception as exc:
        print("Error en migracion:", exc, file=sys.stderr)
        sys.exit(1)
