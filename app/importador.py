"""Importa el archivo CSV de ventas del punto de venta y hace el corte de inventario.

Formato esperado (los nombres de columna aceptan mayúsculas, acentos y sinónimos):
    fecha, hora, ticket, producto, cantidad, precio_unitario, total, metodo_pago, canal
El separador puede ser coma o punto y coma; con punto y coma se acepta coma decimal.
"""
import csv
import hashlib
import io
import json
import unicodedata
from collections import defaultdict
from datetime import date, datetime


SINONIMOS = {
    "fecha": {"fecha", "date", "dia"},
    "hora": {"hora", "time"},
    "ticket": {"ticket", "folio", "nota", "num_ticket", "no_ticket"},
    "producto": {"producto", "articulo", "descripcion", "item"},
    "cantidad": {"cantidad", "cant", "kg", "peso", "unidades"},
    "precio_unitario": {"precio_unitario", "precio", "precio_unit", "p_unitario"},
    "total": {"total", "importe", "subtotal"},
    "metodo_pago": {"metodo_pago", "forma_pago", "pago", "metodo"},
    "canal": {"canal", "tipo_venta", "origen"},
}
OBLIGATORIAS = ("fecha", "producto", "cantidad")


class ErrorImportacion(Exception):
    pass


def normalizar(texto):
    texto = unicodedata.normalize("NFKD", (texto or "").strip().lower())
    texto = "".join(c for c in texto if not unicodedata.combining(c))
    return " ".join(texto.replace("_", " ").split())


def _clave_columna(nombre):
    n = normalizar(nombre).replace(" ", "_")
    for clave, opciones in SINONIMOS.items():
        if n in opciones:
            return clave
    return None


def _numero(texto, coma_decimal):
    t = (texto or "").strip().replace("$", "").replace(" ", "")
    if not t:
        return None
    if coma_decimal:
        t = t.replace(".", "").replace(",", ".")
    else:
        t = t.replace(",", "")
    return float(t)


def _fecha(texto):
    t = (texto or "").strip()
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%d/%m/%y"):
        try:
            return datetime.strptime(t, fmt).date()
        except ValueError:
            continue
    raise ErrorImportacion(f"No entiendo la fecha «{t}». Usa AAAA-MM-DD o DD/MM/AAAA.")


def _canal(texto):
    n = normalizar(texto)
    if n.startswith("dom") or "envio" in n or "entrega" in n:
        return "domicilio"
    if n.startswith("rec") or "pick" in n:
        return "recoger"
    return "mostrador"


def leer_csv(contenido_bytes):
    """Convierte el archivo en filas limpias. No toca la base de datos."""
    try:
        texto = contenido_bytes.decode("utf-8-sig")
    except UnicodeDecodeError:
        texto = contenido_bytes.decode("latin-1")
    if not texto.strip():
        raise ErrorImportacion("El archivo está vacío.")
    primera = texto.splitlines()[0]
    sep = ";" if primera.count(";") > primera.count(",") else ","
    coma_decimal = sep == ";"
    lector = csv.reader(io.StringIO(texto), delimiter=sep)
    encabezado = next(lector)
    columnas = {}
    for i, nombre in enumerate(encabezado):
        clave = _clave_columna(nombre)
        if clave and clave not in columnas:
            columnas[clave] = i
    faltan = [c for c in OBLIGATORIAS if c not in columnas]
    if faltan:
        raise ErrorImportacion("Al archivo le faltan columnas: " + ", ".join(faltan) + ".")

    filas = []
    for numero, fila in enumerate(lector, start=2):
        if not any(c.strip() for c in fila):
            continue

        def campo(clave):
            i = columnas.get(clave)
            return fila[i] if i is not None and i < len(fila) else ""

        try:
            cant = _numero(campo("cantidad"), coma_decimal)
            precio = _numero(campo("precio_unitario"), coma_decimal)
            total = _numero(campo("total"), coma_decimal)
        except ValueError:
            raise ErrorImportacion(f"La fila {numero} tiene un número que no se entiende.")
        if cant is None:
            raise ErrorImportacion(f"La fila {numero} no tiene cantidad.")
        if total is None and precio is not None:
            total = round(cant * precio, 2)
        if precio is None and total is not None and cant:
            precio = round(total / cant, 2)
        filas.append({
            "fecha": _fecha(campo("fecha")),
            "hora": campo("hora").strip() or None,
            "ticket": campo("ticket").strip() or None,
            "producto": campo("producto").strip(),
            "cantidad": cant,
            "precio": precio or 0.0,
            "total": total or 0.0,
            "metodo": normalizar(campo("metodo_pago")) or None,
            "canal": _canal(campo("canal")),
        })
    if not filas:
        raise ErrorImportacion("El archivo no trae ventas.")
    return filas


def mapa_productos(con):
    mapa = {}
    for p in con.execute("SELECT id, nombre, nombre_pos FROM productos"):
        mapa[normalizar(p["nombre"])] = p["id"]
        if p["nombre_pos"]:
            for alias in p["nombre_pos"].split("|"):
                mapa[normalizar(alias)] = p["id"]
    return mapa


def importar(con, contenido_bytes, nombre_archivo, importado_en=None, commit=True):
    """Guarda las ventas y descuenta del inventario. Devuelve un resumen."""
    huella = hashlib.sha256(contenido_bytes).hexdigest()
    if con.execute("SELECT 1 FROM importaciones WHERE huella = ?", (huella,)).fetchone():
        raise ErrorImportacion("Este archivo ya se había cargado antes.")
    filas = leer_csv(contenido_bytes)
    mapa = mapa_productos(con)
    importado_en = importado_en or datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    fechas = sorted({f["fecha"] for f in filas})

    sin = defaultdict(float)
    por_producto = defaultdict(float)
    registros = []
    for f in filas:
        pid = mapa.get(normalizar(f["producto"]))
        if pid is None:
            sin[f["producto"]] += f["total"]
        else:
            por_producto[pid] += f["cantidad"]
        registros.append(f | {"pid": pid})

    total = round(sum(f["total"] for f in filas), 2)
    cur = con.execute(
        "INSERT INTO importaciones (archivo, huella, importado_en, fecha_ventas, filas, filas_ok, "
        "sin_coincidencia, total) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (nombre_archivo, huella, importado_en, fechas[-1].isoformat(), len(filas),
         len(filas) - sum(1 for r in registros if r["pid"] is None),
         json.dumps(sorted(sin), ensure_ascii=False), total),
    )
    imp_id = cur.lastrowid
    con.executemany(
        "INSERT INTO ventas (fecha, hora, ticket, producto_id, producto_texto, cantidad, precio_unit, "
        "total, metodo_pago, canal, importacion_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [(r["fecha"].isoformat(), r["hora"], r["ticket"], r["pid"], r["producto"], r["cantidad"],
          r["precio"], r["total"], r["metodo"], r["canal"], imp_id) for r in registros],
    )
    con.executemany(
        "INSERT INTO inventario_movs (producto_id, fecha_hora, tipo, cantidad, referencia) "
        "VALUES (?, ?, 'venta', ?, ?)",
        [(pid, importado_en, -round(cant, 3), f"corte #{imp_id}") for pid, cant in por_producto.items()],
    )
    if commit:
        con.commit()
    return {
        "id": imp_id,
        "filas": len(filas),
        "total": total,
        "fechas": [d.isoformat() for d in fechas],
        "sin_coincidencia": sorted(sin),
        "productos": len(por_producto),
    }


def ultima_importacion(con):
    return con.execute("SELECT * FROM importaciones ORDER BY importado_en DESC, id DESC LIMIT 1").fetchone()


def escribir_csv(filas):
    """Genera un CSV con el formato esperado (lo usa el generador de datos de prueba)."""
    salida = io.StringIO()
    w = csv.writer(salida)
    w.writerow(["fecha", "hora", "ticket", "producto", "cantidad", "precio_unitario", "total",
                "metodo_pago", "canal"])
    for f in filas:
        w.writerow([f["fecha"] if isinstance(f["fecha"], str) else f["fecha"].isoformat(),
                    f["hora"], f["ticket"], f["producto"], f["cantidad"], f["precio"],
                    f["total"], f["metodo"], f["canal"]])
    return salida.getvalue().encode("utf-8")
