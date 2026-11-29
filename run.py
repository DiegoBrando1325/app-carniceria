"""Arranca Mostrador. La primera vez crea el negocio de ejemplo.

    python run.py            -> http://localhost:5000
    python run.py --demo     -> borra todo y vuelve a crear los datos de prueba
"""
import os
import sys
from pathlib import Path

from app import create_app, crear_demo

app = create_app()

if __name__ == "__main__":
    if "--demo" in sys.argv or not Path(app.config["DATABASE"]).exists():
        print("Creando el negocio de ejemplo…")
        crear_demo(app)
    puerto = int(os.environ.get("PORT", 5000))
    app.run(host=os.environ.get("HOST", "127.0.0.1"), port=puerto, debug=os.environ.get("FLASK_DEBUG") == "1")
