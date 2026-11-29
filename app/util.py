"""Funciones de apoyo: fechas, dinero, WhatsApp y ubicación aproximada."""
import json
import math
import os
import random
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta

DIAS = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]
DIAS_CORTO = ["LUN", "MAR", "MIÉ", "JUE", "VIE", "SÁB", "DOM"]
MESES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio",
         "agosto", "septiembre", "octubre", "noviembre", "diciembre"]

# Centro aproximado de colonias de Guadalajara. Sirve cuando no hay llave de
# Google Maps: la dirección se ubica en su colonia y se marca como aproximada.
COLONIAS = {
    "Americana": (20.6740, -103.3650),
    "Arcos Vallarta": (20.6745, -103.3905),
    "Chapalita": (20.6655, -103.4005),
    "Del Fresno": (20.6560, -103.3720),
    "Italia Providencia": (20.6925, -103.3785),
    "Jardines Alcalde": (20.7050, -103.3455),
    "Jardines del Country": (20.7055, -103.3560),
    "Ladrón de Guevara": (20.6830, -103.3810),
    "Lafayette": (20.6720, -103.3820),
    "Mezquitán Country": (20.6880, -103.3530),
    "Moderna": (20.6635, -103.3475),
    "Monraz": (20.6880, -103.3960),
    "Providencia": (20.6930, -103.3880),
    "Santa Teresita": (20.6830, -103.3620),
    "Vallarta Norte": (20.6800, -103.3950),
}


def hoy():
    """Fecha de hoy. MOSTRADOR_HOY=AAAA-MM-DD permite fijarla en pruebas."""
    fijo = os.environ.get("MOSTRADOR_HOY")
    if fijo:
        return date.fromisoformat(fijo)
    return date.today()


def ahora():
    fijo = os.environ.get("MOSTRADOR_HOY")
    if fijo:
        return datetime.combine(date.fromisoformat(fijo), datetime.now().time())
    return datetime.now()


def iso(d):
    return d.isoformat()


def dinero(valor, decimales=False):
    if valor is None:
        valor = 0
    if decimales:
        return "${:,.2f}".format(valor)
    return "${:,.0f}".format(round(valor))


def cantidad(valor, unidad="kg"):
    if valor is None:
        return ""
    if unidad == "kg":
        texto = ("%.1f" % valor).rstrip("0").rstrip(".")
        return f"{texto} kg"
    abrev = {"pieza": "pza", "manojo": "man."}.get(unidad, unidad)
    return f"{round(valor):d} {abrev}"


def fecha_larga(d):
    if isinstance(d, str):
        d = date.fromisoformat(d[:10])
    return f"{DIAS[d.weekday()].capitalize()} {d.day} de {MESES[d.month - 1]}"


def fecha_corta(d):
    if isinstance(d, str):
        d = date.fromisoformat(d[:10])
    return f"{d.day} {MESES[d.month - 1][:3]}"


def a_minutos(hhmm):
    if not hhmm:
        return None
    h, m = hhmm.split(":")[:2]
    return int(h) * 60 + int(m)


def a_hhmm(minutos):
    minutos = int(round(minutos))
    return f"{minutos // 60:02d}:{minutos % 60:02d}"


def whatsapp(telefono, texto):
    """Enlace wa.me que abre WhatsApp con el mensaje escrito. No requiere API."""
    numero = "".join(c for c in (telefono or "") if c.isdigit())
    if len(numero) == 10:
        numero = "52" + numero
    base = f"https://wa.me/{numero}" if numero else "https://wa.me/"
    return base + "?text=" + urllib.parse.quote(texto)


def haversine_km(a, b):
    lat1, lon1 = map(math.radians, a)
    lat2, lon2 = map(math.radians, b)
    dlat, dlon = lat2 - lat1, lon2 - lon1
    h = math.sin(dlat / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2) ** 2
    return 2 * 6371 * math.asin(math.sqrt(h))


def ubicar(direccion, colonia):
    """Devuelve (lat, lng, aproximada).

    Con GOOGLE_MAPS_API_KEY usa la geocodificación de Google; si no hay llave o
    falla, usa el centro de la colonia con un pequeño desplazamiento.
    """
    llave = os.environ.get("GOOGLE_MAPS_API_KEY")
    if llave and direccion:
        consulta = f"{direccion}, {colonia or ''}, Guadalajara, Jalisco, México"
        url = ("https://maps.googleapis.com/maps/api/geocode/json?"
               + urllib.parse.urlencode({"address": consulta, "key": llave, "region": "mx"}))
        try:
            with urllib.request.urlopen(url, timeout=6) as resp:
                datos = json.load(resp)
            if datos.get("status") == "OK":
                loc = datos["results"][0]["geometry"]["location"]
                return loc["lat"], loc["lng"], False
        except Exception:
            pass
    centro = COLONIAS.get(colonia or "")
    if not centro:
        return None, None, True
    rnd = random.Random(hash(direccion or "") & 0xFFFF)
    return (centro[0] + rnd.uniform(-0.004, 0.004),
            centro[1] + rnd.uniform(-0.004, 0.004), True)


def semana_de(d):
    lunes = d - timedelta(days=d.weekday())
    return [lunes + timedelta(days=i) for i in range(7)]
