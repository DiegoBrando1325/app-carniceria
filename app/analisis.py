"""Inventario, pronóstico e indicadores para el tablero.

Todo sale de la base de datos: ventas importadas del punto de venta, entradas de
mercancía, merma registrada, pedidos, fiados y gastos.
"""
from collections import defaultdict
from datetime import date, timedelta

from .db import all_, scalar
from .util import hoy

SEMANAS_PRONOSTICO = 6


# ---------------------------------------------------------------- inventario
def existencias(con):
    """Existencia actual por producto: suma de entradas, ventas del corte, merma y ajustes."""
    filas = all_(con, """
        SELECT p.*, COALESCE(SUM(m.cantidad), 0) AS stock
        FROM productos p LEFT JOIN inventario_movs m ON m.producto_id = p.id
        WHERE p.activo = 1 GROUP BY p.id ORDER BY p.categoria, p.nombre""")
    return {f["id"]: f for f in filas}


# ---------------------------------------------------------------- pronóstico
def ventas_diarias(con, desde, hasta):
    """{producto_id: {fecha: cantidad}} entre dos fechas (incluidas)."""
    datos = defaultdict(dict)
    for f in all_(con, """SELECT producto_id, fecha, SUM(cantidad) AS c FROM ventas
                          WHERE producto_id IS NOT NULL AND fecha BETWEEN ? AND ?
                          GROUP BY producto_id, fecha""", (desde.isoformat(), hasta.isoformat())):
        datos[f["producto_id"]][f["fecha"]] = f["c"]
    return datos


def _estimar(historia, dia, semanas=SEMANAS_PRONOSTICO):
    """Promedio ponderado de los mismos días de la semana anteriores, ajustado por tendencia.

    Las semanas recientes pesan más (6, 5, 4...). La tendencia compara las últimas
    4 semanas contra las 4 anteriores y se limita a ±10%.
    """
    valores, pesos = [], []
    for s in range(1, semanas + 1):
        d = (dia - timedelta(weeks=s)).isoformat()
        if d in historia:
            valores.append(historia[d])
            pesos.append(semanas + 1 - s)
    if not valores:
        return 0.0
    base = sum(v * w for v, w in zip(valores, pesos)) / sum(pesos)
    recientes = sum(historia.get((dia - timedelta(days=i)).isoformat(), 0) for i in range(1, 29))
    anteriores = sum(historia.get((dia - timedelta(days=i)).isoformat(), 0) for i in range(29, 57))
    tendencia = 1.0
    if anteriores > 0:
        tendencia = max(0.9, min(1.1, recientes / anteriores))
    return base * tendencia


def pronostico(con, dia):
    """Cantidad esperada de venta por producto para un día."""
    historia = ventas_diarias(con, dia - timedelta(days=SEMANAS_PRONOSTICO * 7 + 60), dia - timedelta(days=1))
    return {pid: _estimar(h, dia) for pid, h in historia.items()}


def pronostico_pesos(con, dia):
    precios = {f["id"]: f["precio_venta"] for f in all_(con, "SELECT id, precio_venta FROM productos")}
    return sum(c * precios.get(pid, 0) for pid, c in pronostico(con, dia).items())


def precision_pronostico(con, dias=28):
    """Error promedio (en pesos) del pronóstico contra la venta real, y contra 'lo mismo que la semana pasada'."""
    fin = hoy() - timedelta(days=1)
    inicio = fin - timedelta(days=dias - 1)
    historia = ventas_diarias(con, inicio - timedelta(days=SEMANAS_PRONOSTICO * 7 + 60), fin)
    precios = {f["id"]: f["precio_venta"] for f in all_(con, "SELECT id, precio_venta FROM productos")}
    err_m = err_n = real_t = 0.0
    d = inicio
    while d <= fin:
        real = est = naive = 0.0
        for pid, h in historia.items():
            pasado = {k: v for k, v in h.items() if k < d.isoformat()}
            precio = precios.get(pid, 0)
            real += h.get(d.isoformat(), 0) * precio
            est += _estimar(pasado, d) * precio
            naive += h.get((d - timedelta(days=7)).isoformat(), 0) * precio
        if real > 0:
            err_m += abs(est - real)
            err_n += abs(naive - real)
            real_t += real
        d += timedelta(days=1)
    if real_t == 0:
        return None
    return {"modelo": err_m / real_t * 100, "semana_pasada": err_n / real_t * 100}


def pedido_sugerido(con, dia_compra):
    """Cuánto pedir a cada proveedor para cubrir `dia_compra` con su colchón de reserva.

    Lo que queda en existencia hoy se reduce con lo que falta por vender hoy.
    """
    stock = existencias(con)
    hoy_ = hoy()
    pron_hoy = pronostico(con, hoy_)
    pron = pronostico(con, dia_compra)
    vendido_hoy = defaultdict(float)
    for f in all_(con, "SELECT producto_id, SUM(cantidad) c FROM ventas WHERE fecha = ? GROUP BY producto_id",
                  (hoy_.isoformat(),)):
        vendido_hoy[f["producto_id"]] = f["c"]
    proveedores = {f["id"]: f for f in all_(con, "SELECT * FROM proveedores")}
    grupos = defaultdict(list)
    for pid, p in stock.items():
        falta_hoy = max(0.0, pron_hoy.get(pid, 0) - vendido_hoy[pid])
        quedara = max(0.0, p["stock"] - falta_hoy)
        necesita = pron.get(pid, 0) * (1 + p["reserva"])
        pedir = necesita - quedara
        if pedir <= 0.5:
            continue
        pedir = round(pedir) if p["unidad"] != "kg" or pedir >= 3 else round(pedir, 1)
        grupos[p["proveedor_id"]].append({
            "producto": p, "pedir": pedir, "pronostico": pron.get(pid, 0), "quedara": quedara,
            "costo": pedir * p["costo"],
        })
    resultado = []
    for prov_id, items in grupos.items():
        items.sort(key=lambda i: -i["costo"])
        resultado.append({"proveedor": proveedores.get(prov_id), "items": items,
                          "total": sum(i["costo"] for i in items)})
    resultado.sort(key=lambda g: -g["total"])
    return resultado


def dias_que_alcanza(con):
    """Para cada producto: existencia, venta diaria esperada y días que alcanza."""
    stock = existencias(con)
    hoy_ = hoy()
    proximos = [pronostico(con, hoy_ + timedelta(days=i)) for i in range(7)]
    filas = []
    for pid, p in stock.items():
        restante = p["stock"]
        dias = 0.0
        for pr in proximos:
            demanda = pr.get(pid, 0)
            if demanda <= 0:
                dias += 1
                continue
            if restante >= demanda:
                restante -= demanda
                dias += 1
            else:
                dias += restante / demanda
                break
        diaria = sum(pr.get(pid, 0) for pr in proximos) / 7
        filas.append({"producto": p, "stock": p["stock"], "diaria": diaria, "dias": dias})
    filas.sort(key=lambda f: f["dias"])
    return filas


# ---------------------------------------------------------------- indicadores
def ventas_por_dia(con, desde, hasta):
    return {f["fecha"]: f["t"] for f in all_(con, "SELECT fecha, SUM(total) t FROM ventas WHERE fecha BETWEEN ? AND ? GROUP BY fecha",
                                             (desde.isoformat(), hasta.isoformat()))}


def tasa_merma(con, dias=30):
    """Merma como fracción de lo que se vendió, por producto (en cantidad)."""
    desde = (hoy() - timedelta(days=dias)).isoformat()
    vendido = {f["producto_id"]: f["c"] for f in all_(con, "SELECT producto_id, SUM(cantidad) c FROM ventas WHERE fecha >= ? AND producto_id IS NOT NULL GROUP BY producto_id", (desde,))}
    merma = {f["producto_id"]: f["c"] for f in all_(con, "SELECT producto_id, SUM(cantidad) c FROM mermas WHERE fecha_hora >= ? GROUP BY producto_id", (desde,))}
    return {pid: merma.get(pid, 0) / v for pid, v in vendido.items() if v > 0}


def margenes(con):
    """Lo que deja cada producto por unidad después de costo y merma."""
    tasas = tasa_merma(con)
    filas = []
    for p in all_(con, "SELECT * FROM productos WHERE activo = 1"):
        costo_real = p["costo"] * (1 + tasas.get(p["id"], 0))
        margen = p["precio_venta"] - costo_real
        filas.append({"producto": p, "margen": margen, "pct": margen / p["precio_venta"] * 100 if p["precio_venta"] else 0})
    filas.sort(key=lambda f: -f["pct"])
    return filas


def alertas_precio(con):
    """Productos cuyo costo subió en los últimos 60 días sin que subiera el precio de venta."""
    alertas = []
    limite = (hoy() - timedelta(days=60)).isoformat()
    for p in all_(con, "SELECT * FROM productos WHERE activo = 1"):
        hist = all_(con, "SELECT * FROM costos_hist WHERE producto_id = ? ORDER BY fecha", (p["id"],))
        if len(hist) < 2:
            continue
        ultimo, previo = hist[-1], hist[-2]
        if ultimo["fecha"] >= limite and ultimo["costo"] > previo["costo"] and ultimo["precio_venta"] <= previo["precio_venta"]:
            sube = ultimo["costo"] - previo["costo"]
            margen_previo = previo["precio_venta"] - previo["costo"]
            sugerido = round((ultimo["costo"] + margen_previo) / 5) * 5
            dias = (hoy() - date.fromisoformat(ultimo["fecha"])).days
            alertas.append({"producto": p, "sube": sube, "dias": dias, "sugerido": sugerido})
    return alertas


def merma_resumen(con, desde, hasta):
    d, h = desde.isoformat(), (hasta + timedelta(days=1)).isoformat()
    total = scalar(con, "SELECT SUM(costo) FROM mermas WHERE fecha_hora >= ? AND fecha_hora < ?", (d, h))
    por_motivo = all_(con, "SELECT motivo, SUM(costo) c FROM mermas WHERE fecha_hora >= ? AND fecha_hora < ? GROUP BY motivo ORDER BY c DESC", (d, h))
    por_producto = all_(con, """SELECT p.nombre, SUM(m.costo) c, SUM(m.cantidad) q, p.unidad FROM mermas m
                               JOIN productos p ON p.id = m.producto_id
                               WHERE m.fecha_hora >= ? AND m.fecha_hora < ? GROUP BY p.id ORDER BY c DESC LIMIT 4""", (d, h))
    ventas = scalar(con, "SELECT SUM(total) FROM ventas WHERE fecha BETWEEN ? AND ?", (desde.isoformat(), hasta.isoformat()))
    dia_pico = None
    for prod in por_producto:
        dia_pico = dia_pico_merma(con, prod["nombre"])
        if dia_pico:
            break
    return {"total": total, "pct": (total / ventas * 100) if ventas else 0, "por_motivo": por_motivo,
            "por_producto": por_producto, "dia_pico": dia_pico}


DIAS_PLURAL = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábados", "domingos"]


def dia_pico_merma(con, nombre, semanas=8, factor=2.0, minimo_dias=4):
    """Día de la semana en que un producto se tira mucho más que el resto, en proporción a lo que se vende.

    Se compara la merma contra la venta de cada día de la semana (no en pesos), para no confundir
    "se tira más" con "se vende más". Solo se reporta si la proporción de ese día es al menos
    `factor` veces la de los demás días y hubo merma ese día en al menos `minimo_dias` semanas.
    """
    desde = (hoy() - timedelta(weeks=semanas)).isoformat()
    merma = all_(con, """SELECT date(m.fecha_hora) d, SUM(m.cantidad) q FROM mermas m JOIN productos p ON p.id = m.producto_id
                        WHERE p.nombre = ? AND m.fecha_hora >= ? GROUP BY d""", (nombre, desde))
    venta = all_(con, """SELECT v.fecha d, SUM(v.cantidad) q FROM ventas v JOIN productos p ON p.id = v.producto_id
                        WHERE p.nombre = ? AND v.fecha >= ? GROUP BY d""", (nombre, desde))
    m_dia, v_dia, veces_con_merma = defaultdict(float), defaultdict(float), defaultdict(int)
    for f in merma:
        wd = date.fromisoformat(f["d"]).weekday()
        m_dia[wd] += f["q"]
        veces_con_merma[wd] += 1
    for f in venta:
        v_dia[date.fromisoformat(f["d"]).weekday()] += f["q"]
    tasas = {d: m_dia[d] / v_dia[d] for d in range(7) if v_dia[d] > 0}
    if not tasas:
        return None
    pico = max(tasas, key=tasas.get)
    resto = [t for d, t in tasas.items() if d != pico]
    promedio = sum(resto) / len(resto) if resto else 0
    if veces_con_merma[pico] < minimo_dias or promedio <= 0 or tasas[pico] < factor * promedio:
        return None
    veces = tasas[pico] / promedio
    anterior = DIAS_PLURAL[(pico - 1) % 7]
    return {"dia": pico, "veces": veces,
            "texto": f"Los {DIAS_PLURAL[pico]} se tira {veces:.1f} veces más {nombre.lower()} (en proporción a lo que vendes) "
                     f"que el resto de la semana: compra menos los {anterior}."}


def gastos_fijos_mensuales(con):
    """Sueldos, renta y servicios llevados a un mes, a partir de los pagos programados recurrentes."""
    factor = {"semanal": 52 / 12, "quincenal": 2, "mensual": 1, "bimestral": 0.5}
    total = 0.0
    vistos = set()
    for p in all_(con, "SELECT * FROM pagos_programados WHERE recurrencia IS NOT NULL AND categoria IN ('sueldos','renta','servicios') ORDER BY fecha_vence"):
        clave = (p["concepto"], p["recurrencia"])
        if clave in vistos:
            continue
        vistos.add(clave)
        total += p["monto"] * factor.get(p["recurrencia"], 1)
    return total


def punto_equilibrio(con):
    """Venta diaria necesaria para cubrir los gastos fijos con el margen real de los últimos 30 días."""
    desde = (hoy() - timedelta(days=30)).isoformat()
    filas = all_(con, """SELECT SUM(v.total) venta, SUM(v.cantidad * p.costo) costo FROM ventas v
                         JOIN productos p ON p.id = v.producto_id WHERE v.fecha >= ?""", (desde,))
    venta = filas[0]["venta"] or 0
    costo = filas[0]["costo"] or 0
    merma = scalar(con, "SELECT SUM(costo) FROM mermas WHERE fecha_hora >= ?", (desde,))
    dias_venta = scalar(con, "SELECT COUNT(DISTINCT fecha) FROM ventas WHERE fecha >= ?", (desde,)) or 1
    if venta <= 0:
        return None
    margen = (venta - costo - merma) / venta
    fijos = gastos_fijos_mensuales(con)
    diaria_necesaria = fijos / 30 / margen if margen > 0 else None
    promedio = venta / dias_venta
    # hora aproximada en que se cubre: usando la distribución horaria de las ventas
    hora_cubre = None
    if diaria_necesaria:
        horas = all_(con, "SELECT substr(hora,1,2) h, SUM(total) t FROM ventas WHERE fecha >= ? AND hora IS NOT NULL GROUP BY h ORDER BY h", (desde,))
        acumulado = 0.0
        total_h = sum(h["t"] for h in horas) or 1
        for h in horas:
            acumulado += h["t"] / total_h * promedio
            if acumulado >= diaria_necesaria:
                hora_cubre = int(h["h"]) + 1
                break
    return {"margen_pct": margen * 100, "fijos_mes": fijos, "necesaria": diaria_necesaria,
            "promedio": promedio, "hora_cubre": hora_cubre}


def clientes_perdidos(con):
    """Clientes con compra frecuente que llevan mucho más tiempo del normal sin pedir."""
    hoy_ = hoy()
    desde = (hoy_ - timedelta(days=120)).isoformat()
    resultado = []
    for c in all_(con, "SELECT * FROM clientes WHERE tipo != 'generico'"):
        fechas = [date.fromisoformat(f["fecha"]) for f in all_(con,
                  "SELECT DISTINCT fecha FROM pedidos WHERE cliente_id = ? AND fecha >= ? AND estado != 'cancelado' ORDER BY fecha",
                  (c["id"], desde))]
        if len(fechas) < 5:
            continue
        intervalos = [(b - a).days for a, b in zip(fechas, fechas[1:])]
        normal = sum(intervalos) / len(intervalos)
        sin_pedir = (hoy_ - fechas[-1]).days
        if sin_pedir >= max(10, normal * 1.7):
            gasto = scalar(con, "SELECT SUM(total) FROM pedidos WHERE cliente_id = ? AND fecha >= ?",
                           (c["id"], (fechas[-1] - timedelta(days=60)).isoformat()))
            resultado.append({"cliente": c, "sin_pedir": sin_pedir, "cada": normal,
                              "mensual": gasto / 2, "ultima": fechas[-1]})
    resultado.sort(key=lambda r: -r["mensual"])
    return resultado


def saldos_fiado(con, plazo=15):
    """Saldo por cliente y antigüedad del cargo más viejo sin cubrir (primero se pagan los más viejos)."""
    hoy_ = hoy()
    resultado = []
    for c in all_(con, "SELECT * FROM clientes"):
        movs = all_(con, "SELECT * FROM fiado_movs WHERE cliente_id = ? ORDER BY fecha, id", (c["id"],))
        if not movs:
            continue
        abonos = sum(m["monto"] for m in movs if m["tipo"] == "abono")
        cargos = [m for m in movs if m["tipo"] == "cargo"]
        saldo = sum(m["monto"] for m in cargos) - abonos
        if saldo <= 0.5:
            continue
        restante = abonos
        mas_viejo = None
        for m in cargos:
            if restante >= m["monto"]:
                restante -= m["monto"]
                continue
            mas_viejo = date.fromisoformat(m["fecha"])
            break
        dias = (hoy_ - mas_viejo).days if mas_viejo else 0
        resultado.append({"cliente": c, "saldo": saldo, "dias": dias, "vencido": dias > plazo,
                          "uso": saldo / c["limite_credito"] if c["limite_credito"] else 0})
    resultado.sort(key=lambda r: (-r["vencido"], -r["saldo"]))
    return resultado


def saldo_cliente(con, cliente_id):
    return scalar(con, "SELECT SUM(CASE WHEN tipo='cargo' THEN monto ELSE -monto END) FROM fiado_movs WHERE cliente_id = ?", (cliente_id,))


def ganancia_estimada(con, desde, hasta):
    fila = all_(con, """SELECT SUM(v.total) venta, SUM(v.cantidad * p.costo) costo FROM ventas v
                        JOIN productos p ON p.id = v.producto_id WHERE v.fecha BETWEEN ? AND ?""",
                (desde.isoformat(), hasta.isoformat()))[0]
    merma = scalar(con, "SELECT SUM(costo) FROM mermas WHERE fecha_hora >= ? AND fecha_hora < ?",
                   (desde.isoformat(), (hasta + timedelta(days=1)).isoformat()))
    venta = fila["venta"] or 0
    g = venta - (fila["costo"] or 0) - merma
    return {"ganancia": g, "pct": g / venta * 100 if venta else 0}


def ventas_por_canal(con, desde, hasta):
    return all_(con, """SELECT canal, SUM(total) t, COUNT(DISTINCT fecha || ticket) tickets FROM ventas
                        WHERE fecha BETWEEN ? AND ? GROUP BY canal ORDER BY t DESC""",
                (desde.isoformat(), hasta.isoformat()))
