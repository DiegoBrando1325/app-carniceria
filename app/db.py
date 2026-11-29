"""Conexión a SQLite y utilidades pequeñas de acceso a datos."""
import sqlite3
from pathlib import Path

from flask import current_app, g


def connect(path):
    con = sqlite3.connect(path, detect_types=0)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    con.execute("PRAGMA journal_mode = WAL")
    return con


_migradas = set()


def get_db():
    if "db" not in g:
        g.db = connect(current_app.config["DATABASE"])
        ruta = current_app.config["DATABASE"]
        if ruta not in _migradas and g.db.execute("SELECT 1 FROM sqlite_master WHERE name = 'pedidos'").fetchone():
            migrar(g.db)
            _migradas.add(ruta)
    return g.db


def close_db(_exc=None):
    con = g.pop("db", None)
    if con is not None:
        con.close()


def init_schema(con):
    schema = (Path(__file__).parent / "schema.sql").read_text(encoding="utf-8")
    con.executescript(schema)
    con.commit()


def migrar(con):
    """Pone al día una base de datos creada con una versión anterior. Se puede correr varias veces."""
    columnas = {r["name"] for r in con.execute("PRAGMA table_info(pedidos)")}
    for nombre in ("nombre_contacto", "telefono_contacto"):
        if nombre not in columnas:
            con.execute(f"ALTER TABLE pedidos ADD COLUMN {nombre} TEXT")
    if not con.execute("SELECT 1 FROM clientes WHERE tipo = 'generico'").fetchone():
        con.execute("INSERT INTO clientes (nombre, tipo) VALUES ('Cliente genérico', 'generico')")
    con.commit()


def generico_id(con):
    migrar(con)
    return con.execute("SELECT id FROM clientes WHERE tipo = 'generico' ORDER BY id LIMIT 1").fetchone()["id"]


def get_config(con, clave, default=None):
    row = con.execute("SELECT valor FROM config WHERE clave = ?", (clave,)).fetchone()
    return row["valor"] if row else default


def set_config(con, clave, valor):
    con.execute(
        "INSERT INTO config (clave, valor) VALUES (?, ?) "
        "ON CONFLICT(clave) DO UPDATE SET valor = excluded.valor",
        (clave, str(valor)),
    )


def one(con, sql, params=()):
    return con.execute(sql, params).fetchone()


def all_(con, sql, params=()):
    return con.execute(sql, params).fetchall()


def scalar(con, sql, params=(), default=0):
    row = con.execute(sql, params).fetchone()
    if row is None or row[0] is None:
        return default
    return row[0]
