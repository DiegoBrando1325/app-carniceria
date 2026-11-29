"""Piezas compartidas por las vistas."""
import secrets
from pathlib import Path

from flask import current_app, flash

PERMITIDOS = {
    "png": b"\x89PNG",
    "jpg": b"\xff\xd8\xff",
    "jpeg": b"\xff\xd8\xff",
    "pdf": b"%PDF",
    "webp": b"RIFF",
}


def guardar_archivo(archivo, carpeta):
    """Guarda una foto o PDF subido. Devuelve el nombre guardado o None si no venía archivo.

    Revisa la extensión y los primeros bytes del archivo, y le pone un nombre al azar
    para que nadie pueda adivinarlo ni pisar otro.
    """
    if archivo is None or not archivo.filename:
        return None
    ext = archivo.filename.rsplit(".", 1)[-1].lower() if "." in archivo.filename else ""
    firma = PERMITIDOS.get(ext)
    inicio = archivo.stream.read(12)
    archivo.stream.seek(0)
    if firma is None or not inicio.startswith(firma) or (ext == "webp" and inicio[8:12] != b"WEBP"):
        flash("El comprobante debe ser una foto (JPG, PNG, WEBP) o un PDF.", "error")
        return False
    destino = Path(current_app.config["ARCHIVOS"]) / carpeta
    destino.mkdir(parents=True, exist_ok=True)
    nombre = f"{secrets.token_urlsafe(12)}.{'jpg' if ext == 'jpeg' else ext}"
    archivo.save(destino / nombre)
    return nombre


ESTADOS = {
    "recibido": "Recibido",
    "preparando": "Preparando",
    "listo": "Listo",
    "en_ruta": "En ruta",
    "entregado": "Entregado",
    "cancelado": "Cancelado",
}
ESTADOS_PAGO = {"pagado": "Pagado", "por_cobrar": "Por cobrar", "fiado": "Fiado"}
METODOS = {"efectivo": "Efectivo", "transferencia": "Transferencia", "tarjeta": "Tarjeta"}
MOTIVOS = {
    "perder": "Se echó a perder",
    "maltrato": "Se maltrató",
    "caduco": "Caducó",
    "despiece": "Recorte de despiece",
    "otro": "Otro",
}
CATEGORIAS_GASTO = {
    "proveedores": "Proveedores",
    "sueldos": "Sueldos",
    "renta": "Renta",
    "servicios": "Servicios",
    "otros": "Otros",
}


def numero(texto, defecto=None):
    try:
        return float(str(texto).replace(",", "").replace("$", "").strip())
    except (TypeError, ValueError):
        return defecto
