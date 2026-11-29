"""Mostrador: app de gestión para carnicería y verdulería (versión de demostración)."""
import os
import secrets
from pathlib import Path

from flask import Flask, abort, request, session
from markupsafe import Markup

from . import db as dbmod
from .util import cantidad, dinero, fecha_corta, fecha_larga, whatsapp


def create_app(test_config=None):
    app = Flask(__name__, instance_relative_config=True)
    instancia = Path(app.instance_path)
    instancia.mkdir(parents=True, exist_ok=True)

    llave = os.environ.get("MOSTRADOR_SECRET_KEY")
    if not llave:
        archivo = instancia / "secret_key"
        if not archivo.exists():
            archivo.write_text(secrets.token_hex(32))
        llave = archivo.read_text().strip()

    app.config.from_mapping(
        SECRET_KEY=llave,
        DATABASE=str(instancia / "mostrador.db"),
        ARCHIVOS=str(instancia / "archivos"),
        DATOS_DEMO=str(Path(app.root_path).parent / "datos"),
        MAX_CONTENT_LENGTH=8 * 1024 * 1024,
    )
    if test_config:
        app.config.update(test_config)
    Path(app.config["ARCHIVOS"]).mkdir(parents=True, exist_ok=True)

    app.teardown_appcontext(dbmod.close_db)

    # ---------------------------------------------------------------- protección de formularios
    def token_csrf():
        if "csrf" not in session:
            session["csrf"] = secrets.token_hex(16)
        return session["csrf"]

    @app.before_request
    def revisar_csrf():
        if request.method == "POST" and not app.config.get("TESTING_SIN_CSRF"):
            enviado = request.form.get("csrf") or request.headers.get("X-CSRF")
            if not enviado or enviado != session.get("csrf"):
                abort(400, "El formulario caducó. Vuelve a intentarlo.")

    @app.context_processor
    def ayudas():
        con = dbmod.get_db()
        return {
            "csrf": lambda: Markup(f'<input type="hidden" name="csrf" value="{token_csrf()}">'),
            "negocio": dbmod.get_config(con, "negocio", "Mi negocio") if _hay_bd(app) else "Mostrador",
            "wa": whatsapp,
        }

    app.jinja_env.filters["dinero"] = dinero
    app.jinja_env.filters["cantidad"] = cantidad
    app.jinja_env.filters["fecha_larga"] = fecha_larga
    app.jinja_env.filters["fecha_corta"] = fecha_corta

    from .vistas import operacion, inventario, negocio
    app.register_blueprint(operacion.bp)
    app.register_blueprint(inventario.bp)
    app.register_blueprint(negocio.bp)

    @app.cli.command("demo")
    def comando_demo():
        """Borra la base de datos y crea el negocio de ejemplo."""
        crear_demo(app)
        print("Listo: negocio de ejemplo creado en", app.config["DATABASE"])

    return app


def _hay_bd(app):
    return Path(app.config["DATABASE"]).exists()


def crear_demo(app):
    from . import datos_prueba
    ruta = Path(app.config["DATABASE"])
    for extra in ("", "-wal", "-shm"):
        p = Path(str(ruta) + extra)
        if p.exists():
            p.unlink()
    con = dbmod.connect(str(ruta))
    try:
        datos_prueba.generar(con, carpeta_datos=app.config["DATOS_DEMO"])
    finally:
        con.close()
    # el comprobante de ejemplo se copia a la carpeta de archivos de la app
    origen = Path(app.config["DATOS_DEMO"]) / "comprobantes" / "ejemplo_transferencia.png"
    destino = Path(app.config["ARCHIVOS"]) / "comprobantes"
    destino.mkdir(parents=True, exist_ok=True)
    if origen.exists():
        (destino / origen.name).write_bytes(origen.read_bytes())
