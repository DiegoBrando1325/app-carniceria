"""Genera un negocio de ejemplo completo con datos ficticios (el nombre y el logo se configuran).

Crea 120 días de historia que terminan ayer, para que la demostración siempre
se vea al día: ventas cargadas con el mismo importador de CSV que usará el
cliente, entradas de mercancía, merma, pedidos, fiados, gastos y turnos.
"""
import random
from collections import defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path

from . import importador
from .db import init_schema, set_config
from .util import COLONIAS, a_hhmm, hoy

NOMBRE_NEGOCIO = "Carnicería Chapala"
DIAS_HISTORIA = 120
ESCALA = 1.8   # tamaño del negocio

PROVEEDORES = [
    # nombre, tipo, teléfono, días de crédito, nota de entrega
    ("Carnes Los Altos", "res", "3312345601", 7, "Entrega 6:30 · a crédito, pagas el jueves"),
    ("Avícola San Juan", "pollo", "3312345602", 0, "Entrega 7:00 · contado"),
    ("Porcícola El Valle", "cerdo", "3312345603", 0, "Entrega 7:15 · contado"),
    ("Bodega 14 · Mercado de Abastos", "verdura", "3312345604", 0, "Vas tú a las 5:30 · efectivo"),
]

# nombre, categoría, unidad, precio, costo, proveedor (índice), venta base diaria, merma, alias en el punto de venta, reserva
PRODUCTOS = [
    ("Bistec de res", "res", "kg", 260, 200, 0, 21, 0.006, "BISTEC RES|bistec", 0.15),
    ("Molida de res", "res", "kg", 180, 120, 0, 14, 0.012, "MOLIDA RES|carne molida", 0.15),
    ("Arrachera", "res", "kg", 350, 232, 0, 7, 0.006, "ARRACHERA", 0.15),
    ("Costilla de cerdo", "cerdo", "kg", 160, 114, 2, 6, 0.01, "COSTILLA CERDO", 0.15),
    ("Chuleta de cerdo", "cerdo", "kg", 150, 105, 2, 8, 0.01, "CHULETA", 0.15),
    ("Chorizo", "cerdo", "kg", 140, 90, 2, 4, 0.008, "CHORIZO", 0.15),
    ("Pechuga de pollo", "pollo", "kg", 125, 106, 1, 12, 0.02, "PECHUGA|pechuga pollo", 0.15),
    ("Pierna y muslo", "pollo", "kg", 75, 55, 1, 10, 0.02, "PIERNA MUSLO", 0.15),
    ("Jitomate", "verdura", "kg", 28, 20, 3, 30, 0.06, "JITOMATE|tomate rojo", 0.12),
    ("Cebolla", "verdura", "kg", 23, 15, 3, 18, 0.012, "CEBOLLA", 0.12),
    ("Aguacate", "verdura", "kg", 75, 48, 3, 10, 0.04, "AGUACATE", 0.12),
    ("Limón", "verdura", "kg", 35, 25, 3, 9, 0.03, "LIMON", 0.12),
    ("Chile serrano", "verdura", "kg", 40, 28, 3, 3, 0.05, "SERRANO", 0.12),
    ("Cilantro", "verdura", "manojo", 8, 6, 3, 25, 0.10, "CILANTRO", 0.10),
    ("Papa", "verdura", "kg", 25, 17, 3, 14, 0.02, "PAPA", 0.12),
]

FACTOR_DIA = [0.85, 0.88, 0.92, 0.98, 1.10, 1.30, 1.25]   # lunes..domingo
PARA_ASAR = {"Arrachera", "Chorizo", "Cebolla", "Aguacate", "Limón", "Chile serrano"}

EMPLEADOS = [
    # nombre, rol, color, descanso (0 = lunes)
    ("Toño", "repartidor", "#A3302A", 6),
    ("Beto", "repartidor", "#A3302A", 5),
    ("Luis", "carnicero", "#2F6B45", 6),
    ("Pepe", "carnicero", "#2F6B45", 1),
    ("Juan", "despiece", "#2F6B45", 3),
    ("Mari", "caja", "#2D4F86", 4),
    ("Sofi", "mostrador", "#2D4F86", 0),
    ("Lupita", "verdura", "#9A6408", 2),
]

NEGOCIOS = [
    # nombre, colonia, límite de crédito, días que pide (0 = lunes), productos típicos, quién deja de pedir
    ("Fonda Doña Tere", "Jardines del Country", 5000, [0, 2, 4], ["Bistec de res", "Molida de res", "Jitomate"], None),
    ("Taquería El Güero", "Americana", 3000, [1, 3, 5], ["Arrachera", "Chorizo", "Limón"], None),
    ("Cocina Económica Mary", "Ladrón de Guevara", 2500, [0, 1, 2, 3, 4], ["Pechuga de pollo", "Papa", "Jitomate"], None),
    ("Restaurante La Terraza", "Providencia", 3000, [2, 5], ["Arrachera", "Aguacate", "Limón"], None),
    ("Tacos Los Cuates", "Santa Teresita", 2000, [4, 5, 6], ["Molida de res", "Cebolla", "Cilantro"], None),
    ("Lonchería Lupe", "Moderna", 1500, [0, 2, 4], ["Pierna y muslo", "Jitomate", "Cebolla"], 16),
    ("Restaurante El Patio", "Chapalita", 3000, [0], ["Bistec de res", "Costilla de cerdo", "Papa"], 12),
    ("Birriería Don Chava", "Mezquitán Country", 2500, [5, 6], ["Costilla de cerdo", "Chile serrano", "Cebolla"], None),
]

PERSONAS = [
    ("Sra. Carmen López", "Providencia"), ("Sr. Alberto Ruiz", "Monraz"), ("Sra. Patricia Gómez", "Chapalita"),
    ("Sra. Rosa Medina", "Americana"), ("Sr. Javier Núñez", "Lafayette"), ("Sr. Ramón Ortiz", "Arcos Vallarta"),
    ("Sra. Lucía Prieto", "Italia Providencia"), ("Sra. Elena Ruiz", "Vallarta Norte"), ("Sr. Miguel Hernández", "Jardines Alcalde"),
    ("Sra. Sandra Flores", "Del Fresno"), ("Sr. Óscar Vega", "Santa Teresita"), ("Sra. Laura Castillo", "Providencia"),
    ("Sra. Diana Morales", "Monraz"), ("Sr. Ernesto Ríos", "Ladrón de Guevara"), ("Sra. Gabriela Torres", "Chapalita"),
    ("Sr. Fernando Silva", "Americana"), ("Sra. Mónica Reyes", "Jardines del Country"), ("Sra. Beatriz Navarro", "Moderna"),
    ("Sr. Hugo Delgado", "Lafayette"), ("Sra. Teresa Campos", "Italia Providencia"), ("Sr. Raúl Mendoza", "Vallarta Norte"),
    ("Sra. Adriana Ramos", "Arcos Vallarta"), ("Sr. Jorge Salas", "Mezquitán Country"), ("Sra. Verónica Luna", "Del Fresno"),
]
# personas con fiado; las de la lista MOROSOS dejan de abonar
CON_CREDITO = {"Sra. Carmen López": 1000, "Sr. Ramón Ortiz": 1000, "Sra. Lucía Prieto": 1000, "Sra. Rosa Medina": 800}
MOROSOS = {"Fonda Doña Tere": 18, "Taquería El Güero": 21, "Sr. Ramón Ortiz": 30, "Sra. Lucía Prieto": 16}
CALLES = ["Av. Patria", "Av. México", "Av. Chapultepec", "Av. Américas", "Calle Lope de Vega", "Calle Pedro Moreno",
          "Av. Hidalgo", "Calle Morelos", "Av. Unión", "Calle Marsella", "Av. Guadalupe", "Calle Libertad",
          "Av. Terranova", "Calle Colomos", "Av. Pablo Neruda", "Calle Herrera y Cairo"]


def _ventana(rnd, inicio_min=9 * 60, fin_min=19 * 60):
    ini = rnd.randrange(inicio_min, fin_min, 30)
    return a_hhmm(ini), a_hhmm(ini + 60)


def generar(con, carpeta_datos=None, semilla=42):
    rnd = random.Random(semilla)
    init_schema(con)
    hoy_ = hoy()
    inicio = hoy_ - timedelta(days=DIAS_HISTORIA)

    set_config(con, "negocio", NOMBRE_NEGOCIO)
    set_config(con, "logo", "logo.png")
    set_config(con, "dueno", "Ramiro")
    set_config(con, "tienda_lat", "20.6762")
    set_config(con, "tienda_lng", "-103.3712")
    set_config(con, "plazo_fiado", "15")
    set_config(con, "contador", "C.P. Martha Ríos")
    set_config(con, "contador_correo", "contador@ejemplo.mx")
    set_config(con, "datos_de_prueba", "1")

    prov_ids = []
    for nombre, tipo, tel, credito, nota in PROVEEDORES:
        prov_ids.append(con.execute(
            "INSERT INTO proveedores (nombre, tipo, telefono, dias_credito, entrega_nota) VALUES (?,?,?,?,?)",
            (nombre, tipo, tel, credito, nota)).lastrowid)

    productos = {}
    for nombre, cat, uni, precio, costo, prov, base, merma, alias, reserva in PRODUCTOS:
        costo_inicial = 98 if nombre == "Pechuga de pollo" else costo
        pid = con.execute(
            "INSERT INTO productos (nombre, categoria, unidad, precio_venta, costo, proveedor_id, nombre_pos, reserva) "
            "VALUES (?,?,?,?,?,?,?,?)", (nombre, cat, uni, precio, costo_inicial, prov_ids[prov], alias, reserva)).lastrowid
        con.execute("INSERT INTO costos_hist (producto_id, fecha, costo, precio_venta) VALUES (?,?,?,?)",
                    (pid, inicio.isoformat(), costo_inicial, precio))
        productos[nombre] = {"id": pid, "precio": precio, "costo": costo_inicial, "costo_final": costo,
                             "base": base * ESCALA, "merma": merma, "unidad": uni, "cat": cat,
                             "alias": alias.split("|")[0], "proveedor": prov_ids[prov]}
    dia_subida = hoy_ - timedelta(days=21)   # la avícola sube la pechuga y el precio no se cambia

    emp_ids = {}
    for nombre, rol, color, _ in EMPLEADOS:
        emp_ids[nombre] = con.execute("INSERT INTO empleados (nombre, rol, color, telefono) VALUES (?,?,?,?)",
                                      (nombre, rol, color, "33" + str(rnd.randint(10000000, 99999999)))).lastrowid
    veh = [con.execute("INSERT INTO vehiculos (nombre, placas) VALUES (?,?)", n).lastrowid
           for n in (("Carro 1", "JRT-482-B"), ("Carro 2", "JKM-217-C"))]

    clientes = {}

    def nuevo_cliente(nombre, colonia, tipo, limite):
        lat0, lng0 = COLONIAS[colonia]
        direccion = f"{rnd.choice(CALLES)} {rnd.randint(100, 2999)}"
        cid = con.execute(
            "INSERT INTO clientes (nombre, telefono, direccion, colonia, lat, lng, tipo, limite_credito, creado_en) "
            "VALUES (?,?,?,?,?,?,?,?,?)",
            (nombre, "33" + str(rnd.randint(10000000, 99999999)), direccion, colonia,
             lat0 + rnd.uniform(-0.004, 0.004), lng0 + rnd.uniform(-0.004, 0.004), tipo, limite,
             inicio.isoformat() + " 08:00:00")).lastrowid
        clientes[nombre] = {"id": cid, "direccion": direccion, "colonia": colonia, "limite": limite}
        return cid

    for nombre, colonia, limite, *_ in NEGOCIOS:
        nuevo_cliente(nombre, colonia, "negocio", limite)
    for nombre, colonia in PERSONAS:
        nuevo_cliente(nombre, colonia, "persona", CON_CREDITO.get(nombre, 0))

    # ------------------------------------------------------------ historia día por día
    stock = {n: p["base"] * 2 for n, p in productos.items()}
    for n, p in productos.items():
        con.execute("INSERT INTO inventario_movs (producto_id, fecha_hora, tipo, cantidad, costo_unit, referencia) "
                    "VALUES (?,?,?,?,?,?)", (p["id"], f"{inicio.isoformat()} 06:00:00", "entrada", round(stock[n], 2),
                                              p["costo"], "inventario inicial"))
    compras_semana = defaultdict(float)
    folio_ticket = 1000
    fiado_por_cliente = defaultdict(float)
    ultimo_abono = {}

    d = inicio
    while d <= hoy_:
        es_hoy = d == hoy_
        fd = FACTOR_DIA[d.weekday()]
        if d == dia_subida:
            p = productos["Pechuga de pollo"]
            p["costo"] = p["costo_final"]
            con.execute("UPDATE productos SET costo = ? WHERE id = ?", (p["costo"], p["id"]))
            con.execute("INSERT INTO costos_hist (producto_id, fecha, costo, precio_venta) VALUES (?,?,?,?)",
                        (p["id"], d.isoformat(), p["costo"], p["precio"]))

        demanda = {}
        tendencia = 1 + 0.06 * (d - inicio).days / DIAS_HISTORIA
        for n, p in productos.items():
            f = fd
            if d.weekday() == 6 and n in PARA_ASAR:
                f *= 1.5
            demanda[n] = max(0.0, p["base"] * f * tendencia * rnd.gauss(1, 0.12))

        # entrada de mercancía de la mañana
        for n, p in productos.items():
            if es_hoy and n in ("Arrachera", "Aguacate"):
                continue   # hoy no llegó: se verá la alerta de que solo alcanza para hoy
            objetivo = demanda[n] * (1.15 if not es_hoy else 0.95) + p["base"] * 0.4
            entra = max(0.0, objetivo - stock[n])
            if entra > 0:
                if p["unidad"] != "kg":
                    entra = round(entra)
                con.execute("INSERT INTO inventario_movs (producto_id, fecha_hora, tipo, cantidad, costo_unit, referencia) "
                            "VALUES (?,?,?,?,?,?)", (p["id"], f"{d.isoformat()} 06:30:00", "entrada", round(entra, 2),
                                                      p["costo"], "compra del día"))
                stock[n] += entra
                compras_semana[(p["proveedor"], d - timedelta(days=d.weekday()))] += entra * p["costo"]

        # merma registrada durante el día
        for n, p in productos.items():
            if rnd.random() > 0.65:
                continue
            tasa = p["merma"]
            if n == "Cilantro" and d.weekday() == 1:
                tasa *= 2.2
            if n == "Cilantro" and (hoy_ - d).days < 7:
                tasa *= 2
            q = demanda[n] * tasa / 0.65 * rnd.uniform(0.6, 1.4)
            if p["unidad"] != "kg":
                q = max(1, round(q))
            else:
                q = round(q, 1)
            q = min(q, max(0, stock[n]) if p["unidad"] == "kg" else max(0, int(stock[n])))
            if q <= 0:
                continue
            if p["cat"] == "verdura":
                motivo = rnd.choices(["perder", "maltrato"], [0.7, 0.3])[0]
                quien = emp_ids["Lupita"]
            else:
                motivo = rnd.choices(["despiece", "caduco", "perder"], [0.6, 0.25, 0.15])[0]
                quien = emp_ids[rnd.choice(["Juan", "Pepe", "Luis"])]
            hora = f"{rnd.randint(8, 20):02d}:{rnd.randint(0, 59):02d}:00"
            if es_hoy and hora > datetime.now().strftime("%H:%M:%S"):
                continue
            fh = f"{d.isoformat()} {hora}"
            con.execute("INSERT INTO mermas (producto_id, fecha_hora, cantidad, motivo, empleado_id, costo) VALUES (?,?,?,?,?,?)",
                        (p["id"], fh, q, motivo, quien, round(q * p["costo"], 2)))
            con.execute("INSERT INTO inventario_movs (producto_id, fecha_hora, tipo, cantidad, costo_unit, referencia) "
                        "VALUES (?,?,?,?,?,?)", (p["id"], fh, "merma", -q, p["costo"], motivo))
            stock[n] -= q

        # ventas del punto de venta (todas menos las de hoy, que llegan en el corte de esta noche)
        filas = []
        for n, p in productos.items():
            restante = min(demanda[n], max(0.0, stock[n]))
            while restante > 0.05:
                if p["unidad"] == "kg":
                    q = round(min(restante, rnd.choice([0.5, 0.5, 1, 1, 1, 1.5, 2, 3])), 3)
                else:
                    q = min(round(restante) or 1, rnd.choice([1, 1, 2, 3]))
                restante -= q
                hora = rnd.choices(range(8, 21), [3, 6, 9, 10, 9, 6, 5, 5, 7, 9, 8, 5, 3])[0]
                folio_ticket += 1
                filas.append({"fecha": d, "hora": f"{hora:02d}:{rnd.randint(0, 59):02d}", "ticket": f"T{folio_ticket}",
                              "producto": p["alias"], "cantidad": q, "precio": p["precio"],
                              "total": round(q * p["precio"], 2),
                              "metodo": rnd.choices(["efectivo", "tarjeta", "transferencia"], [0.65, 0.2, 0.15])[0],
                              "canal": rnd.choices(["mostrador", "domicilio", "recoger"], [0.75, 0.15, 0.10])[0]})
            stock[n] -= min(demanda[n], max(0.0, stock[n]))
        if d.weekday() == 2 and (hoy_ - d).days < 9:
            # un producto escrito diferente en el punto de venta para mostrar la revisión
            filas.append({"fecha": d, "hora": "12:10", "ticket": f"T{folio_ticket + 1}", "producto": "NOPAL PICADO",
                          "cantidad": 1, "precio": 30, "total": 30, "metodo": "efectivo", "canal": "mostrador"})
        rnd.shuffle(filas)
        if es_hoy:
            if carpeta_datos:
                Path(carpeta_datos).mkdir(parents=True, exist_ok=True)
                hasta_ahora = [f for f in filas if f["hora"] <= datetime.now().strftime("%H:%M")] or filas[:40]
                (Path(carpeta_datos) / f"ventas_{d.isoformat()}.csv").write_bytes(importador.escribir_csv(hasta_ahora))
        else:
            importador.importar(con, importador.escribir_csv(filas), f"ventas_{d.isoformat()}.csv",
                                importado_en=f"{d.isoformat()} 21:40:00", commit=False)

        # pedidos de clientes (se registran en la app; la venta llega por el punto de venta)
        if not es_hoy:
            _pedidos_del_dia(con, rnd, d, hoy_, productos, clientes, emp_ids, fiado_por_cliente)
            # abonos de fiado los sábados
            if d.weekday() == 5:
                for nombre, saldo in list(fiado_por_cliente.items()):
                    if saldo <= 0:
                        continue
                    if nombre in MOROSOS and (hoy_ - d).days < MOROSOS[nombre] + 7:
                        continue
                    monto = round(saldo * 0.6, -1) if nombre in MOROSOS else round(saldo, 2)
                    if monto <= 0:
                        continue
                    con.execute("INSERT INTO fiado_movs (cliente_id, fecha, tipo, monto, nota) VALUES (?,?,?,?,?)",
                                (clientes[nombre]["id"], d.isoformat(), "abono", monto, "abono semanal"))
                    con.execute("INSERT INTO pagos (cliente_id, tipo, monto, metodo, registrado_por, fecha_hora) VALUES (?,?,?,?,?,?)",
                                (clientes[nombre]["id"], "abono_fiado", monto, rnd.choice(["efectivo", "transferencia"]),
                                 emp_ids["Mari"], f"{d.isoformat()} 13:00:00"))
                    fiado_por_cliente[nombre] -= monto
                    ultimo_abono[nombre] = d
        d += timedelta(days=1)

    _pedidos_de_hoy(con, rnd, hoy_, productos, clientes, emp_ids, veh, carpeta_datos)
    _gastos(con, rnd, inicio, hoy_, compras_semana, prov_ids, emp_ids)
    _turnos(con, hoy_, emp_ids)
    con.commit()


def _items_para(rnd, productos, tipicos, negocio):
    elegidos = list(tipicos) if negocio else rnd.sample(list(productos), rnd.randint(2, 4))
    items = []
    for n in elegidos:
        p = productos[n]
        if p["unidad"] == "kg":
            q = rnd.choice([3, 4, 5, 6, 8]) if negocio else rnd.choice([1, 1, 1.5, 2, 3])
        else:
            q = rnd.choice([5, 10]) if negocio else rnd.choice([2, 3])
        items.append((p["id"], q, p["precio"]))
    return items


def _guardar_pedido(con, cliente, fecha, tipo, estado, estado_pago, metodo, ventana, items, levantado, preparado,
                    creado, entregado=None, ruta_id=None, orden=None):
    total = round(sum(q * pr for _, q, pr in items), 2)
    c = con.execute("SELECT * FROM clientes WHERE id = ?", (cliente["id"],)).fetchone()
    pid = con.execute(
        "INSERT INTO pedidos (cliente_id, fecha, tipo, estado, estado_pago, metodo_pago, ventana_inicio, ventana_fin, "
        "direccion, lat, lng, levantado_por, preparado_por, ruta_id, orden_en_ruta, total, creado_en, entregado_en) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (cliente["id"], fecha.isoformat(), tipo, estado, estado_pago, metodo, ventana[0], ventana[1],
         f"{c['direccion']}, {c['colonia']}" if tipo == "domicilio" else None,
         c["lat"] if tipo == "domicilio" else None, c["lng"] if tipo == "domicilio" else None,
         levantado, preparado, ruta_id, orden, total, creado, entregado)).lastrowid
    con.executemany("INSERT INTO pedido_items (pedido_id, producto_id, cantidad, precio, subtotal) VALUES (?,?,?,?,?)",
                    [(pid, prod, q, pr, round(q * pr, 2)) for prod, q, pr in items])
    return pid, total


def _pedidos_del_dia(con, rnd, d, hoy_, productos, clientes, emp, fiado_por_cliente):
    lista = []
    for nombre, _, limite, dias, tipicos, deja in NEGOCIOS:
        if d.weekday() in dias and not (deja and (hoy_ - d).days < deja):
            lista.append((nombre, True, tipicos))
    for nombre, _ in PERSONAS:
        if nombre == "Sra. Elena Ruiz":
            if d.weekday() == 5 and (hoy_ - d).days >= 21:
                lista.append((nombre, False, None))
            continue
        if rnd.random() < 0.38:
            lista.append((nombre, False, None))
    for nombre, negocio, tipicos in lista:
        cli = clientes[nombre]
        tipo = "domicilio" if negocio or rnd.random() < 0.6 else "recoger"
        items = _items_para(rnd, productos, tipicos or [], negocio)
        total_previo = round(sum(q * pr for _, q, pr in items), 2)
        credito = (cli["limite"] > 0 and fiado_por_cliente[nombre] + total_previo <= cli["limite"]
                   and (negocio and rnd.random() < 0.45 or not negocio and rnd.random() < 0.5))
        estado_pago = "fiado" if credito else "pagado"
        metodo = None if credito else rnd.choices(["efectivo", "transferencia", "tarjeta"], [0.6, 0.3, 0.1])[0]
        ventana = _ventana(rnd)
        creado = f"{d.isoformat()} {a_hhmm(max(7 * 60, int(ventana[0][:2]) * 60 - rnd.randint(60, 180)))}:00"
        pid, total = _guardar_pedido(con, cli, d, tipo, "entregado", estado_pago, metodo, ventana, items,
                                     emp["Mari"], emp[rnd.choice(["Luis", "Pepe"])], creado,
                                     entregado=f"{d.isoformat()} {ventana[0]}:00")
        if credito:
            con.execute("INSERT INTO fiado_movs (cliente_id, fecha, tipo, monto, pedido_id) VALUES (?,?,?,?,?)",
                        (cli["id"], d.isoformat(), "cargo", total, pid))
            fiado_por_cliente[nombre] += total
        else:
            con.execute("INSERT INTO pagos (pedido_id, cliente_id, tipo, monto, metodo, registrado_por, fecha_hora) VALUES (?,?,?,?,?,?,?)",
                        (pid, cli["id"], "pedido", total, metodo, emp["Mari"], f"{d.isoformat()} {ventana[0]}:00"))


def _comprobante_ejemplo(carpeta, nombre):
    """Imagen sencilla de una transferencia de ejemplo (banco ficticio)."""
    try:
        from PIL import Image, ImageDraw
    except ImportError:
        return None
    img = Image.new("RGB", (480, 720), "#FFFFFF")
    dr = ImageDraw.Draw(img)
    dr.rectangle([0, 0, 480, 110], fill="#2D4F86")
    dr.text((30, 40), "BANCO EJEMPLO", fill="#FFFFFF")
    dr.text((30, 140), "Transferencia SPEI enviada", fill="#1B1A18")
    dr.text((30, 200), "Importe", fill="#5F5B53")
    dr.text((30, 225), "$1,252.00 MXN", fill="#1B1A18")
    dr.text((30, 290), f"Beneficiario: {NOMBRE_NEGOCIO}", fill="#1B1A18")
    dr.text((30, 330), "Concepto: Pedido Fonda Doña Tere", fill="#1B1A18")
    dr.text((30, 370), "Clave de rastreo: EJEMPLO0000001252", fill="#1B1A18")
    dr.text((30, 640), "IMAGEN DE EJEMPLO - NO ES UN COMPROBANTE REAL", fill="#A3302A")
    Path(carpeta).mkdir(parents=True, exist_ok=True)
    img.save(Path(carpeta) / nombre)
    return nombre


def _pedidos_de_hoy(con, rnd, d, productos, clientes, emp, veh, carpeta_datos):
    """La foto de hoy: una ruta de la mañana terminada, 10 pedidos listos para la tarde y otros en preparación."""
    hd = d.isoformat()
    # ruta de la mañana, ya terminada (solo si ya pasó la mañana)
    if datetime.now().hour * 60 + datetime.now().minute < 12 * 60 + 30:
        manana = []
    else:
        manana = None
    ruta_m = None if manana == [] else con.execute("INSERT INTO rutas (fecha, vehiculo_id, chofer_id, ayudante_id, estado, salida, km_estimados, "
                         "min_estimados, efectivo_entregado, corte_en, creado_en) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                         (hd, veh[0], emp["Toño"], None, "terminada", "10:30", 14.2, 62, 0, f"{hd} 11:40:00",
                          f"{hd} 10:20:00")).lastrowid
    efectivo_m = 0.0
    manana = [] if manana == [] else [("Cocina Económica Mary", True, ["Pechuga de pollo", "Papa", "Jitomate"], "fiado"),
              ("Sra. Laura Castillo", False, None, "efectivo"),
              ("Sr. Miguel Hernández", False, None, "transferencia"),
              ("Sra. Mónica Reyes", False, None, "efectivo")]
    for orden, (nombre, neg, tip, pago) in enumerate(manana, 1):
        items = _items_para(rnd, productos, tip or [], neg)
        estado_pago = "fiado" if pago == "fiado" else "pagado"
        pid, total = _guardar_pedido(con, clientes[nombre], d, "domicilio", "entregado", estado_pago,
                                     None if pago == "fiado" else pago, ("10:30", "12:00"), items, emp["Mari"],
                                     emp["Luis"], f"{hd} 08:{10 + orden * 7}:00",
                                     entregado=f"{hd} {10 + orden // 3}:{(15 * orden) % 60:02d}:00", ruta_id=ruta_m, orden=orden)
        if pago == "fiado":
            con.execute("INSERT INTO fiado_movs (cliente_id, fecha, tipo, monto, pedido_id) VALUES (?,?,?,?,?)",
                        (clientes[nombre]["id"], hd, "cargo", total, pid))
        else:
            con.execute("INSERT INTO pagos (pedido_id, cliente_id, tipo, monto, metodo, registrado_por, fecha_hora) VALUES (?,?,?,?,?,?,?)",
                        (pid, clientes[nombre]["id"], "pedido", total, pago, emp["Toño"], f"{hd} 11:{orden * 9:02d}:00"))
            if pago == "efectivo":
                efectivo_m += total
    if ruta_m:
        con.execute("UPDATE rutas SET efectivo_entregado = ? WHERE id = ?", (round(efectivo_m, 2), ruta_m))

    # 10 entregas listas para armar las rutas: sus horarios empiezan poco después de ahora
    ahora_min = datetime.now().hour * 60 + datetime.now().minute
    base_min = max(16 * 60, (ahora_min + 29) // 30 * 30 + 30)

    def v(desde, dura):
        return a_hhmm(base_min + desde), a_hhmm(base_min + desde + dura)

    tarde = [
        ("Fonda Doña Tere", True, ["Bistec de res", "Molida de res", "Jitomate"], "transferencia", v(60, 60)),
        ("Sra. Carmen López", False, None, "efectivo_pagado", v(0, 60)),
        ("Taquería El Güero", True, ["Arrachera", "Chorizo", "Limón"], "por_cobrar", v(0, 60)),
        ("Sr. Alberto Ruiz", False, None, "por_cobrar", v(30, 60)),
        ("Sra. Patricia Gómez", False, None, "transferencia", v(30, 90)),
        ("Restaurante La Terraza", True, ["Arrachera", "Aguacate", "Limón"], "fiado", v(60, 60)),
        ("Sra. Gabriela Torres", False, None, "por_cobrar", v(0, 90)),
        ("Sr. Hugo Delgado", False, None, "tarjeta", v(30, 60)),
        ("Sra. Beatriz Navarro", False, None, "por_cobrar", v(0, 60)),
        ("Sr. Jorge Salas", False, None, "por_cobrar", v(60, 60)),
    ]
    comprobante = _comprobante_ejemplo(Path(carpeta_datos or ".") / "comprobantes", "ejemplo_transferencia.png") if carpeta_datos else None
    for i, (nombre, neg, tip, pago, ventana) in enumerate(tarde):
        items = _items_para(rnd, productos, tip or [], neg)
        if pago == "fiado":
            estado_pago, metodo = "fiado", None
        elif pago == "por_cobrar":
            estado_pago, metodo = "por_cobrar", None
        else:
            estado_pago, metodo = "pagado", ("efectivo" if pago == "efectivo_pagado" else pago)
        pid, total = _guardar_pedido(con, clientes[nombre], d, "domicilio", "listo", estado_pago, metodo, ventana, items,
                                     emp["Mari"], emp[rnd.choice(["Luis", "Pepe"])], f"{hd} {12 + i // 3}:{(i * 11) % 60:02d}:00")
        if estado_pago == "fiado":
            con.execute("INSERT INTO fiado_movs (cliente_id, fecha, tipo, monto, pedido_id) VALUES (?,?,?,?,?)",
                        (clientes[nombre]["id"], hd, "cargo", total, pid))
        elif estado_pago == "pagado":
            con.execute("INSERT INTO pagos (pedido_id, cliente_id, tipo, monto, metodo, comprobante, registrado_por, fecha_hora) "
                        "VALUES (?,?,?,?,?,?,?,?)",
                        (pid, clientes[nombre]["id"], "pedido", total, metodo,
                         comprobante if nombre == "Fonda Doña Tere" else None, emp["Mari"], f"{hd} 15:32:00"))

    # en preparación (domicilio y para recoger) y listos para recoger
    otros = [
        ("Sra. Teresa Campos", "domicilio", "preparando", "por_cobrar", ("19:00", "20:00")),
        ("Sr. Raúl Mendoza", "domicilio", "recibido", "por_cobrar", ("19:30", "20:30")),
        ("Sra. Rosa Medina", "recoger", "preparando", "pagado", ("18:15", "18:15")),
        ("Sr. Javier Núñez", "recoger", "listo", "pagado", ("17:30", "17:30")),
        ("Tacos Los Cuates", "recoger", "listo", "por_cobrar", ("17:45", "17:45")),
        ("Sra. Diana Morales", "recoger", "listo", "pagado", ("18:00", "18:00")),
        ("Sr. Ernesto Ríos", "recoger", "entregado", "pagado", ("12:00", "12:00")),
        ("Sra. Adriana Ramos", "recoger", "entregado", "pagado", ("13:30", "13:30")),
        ("Sr. Óscar Vega", "recoger", "preparando", "por_cobrar", ("18:45", "18:45")),
    ]
    for i, (nombre, tipo, estado, pago, ventana) in enumerate(otros):
        neg = nombre in {n[0] for n in NEGOCIOS}
        tip = next((n[4] for n in NEGOCIOS if n[0] == nombre), None)
        items = _items_para(rnd, productos, tip or [], neg)
        metodo = rnd.choice(["efectivo", "tarjeta", "transferencia"]) if pago == "pagado" else None
        pid, total = _guardar_pedido(con, clientes[nombre], d, tipo, estado, pago, metodo, ventana, items, emp["Mari"],
                                     emp["Pepe"] if estado != "recibido" else None, f"{hd} {11 + i // 2}:{(i * 13) % 60:02d}:00",
                                     entregado=f"{hd} {ventana[0]}:00" if estado == "entregado" else None)
        if pago == "pagado":
            con.execute("INSERT INTO pagos (pedido_id, cliente_id, tipo, monto, metodo, registrado_por, fecha_hora) VALUES (?,?,?,?,?,?,?)",
                        (pid, clientes[nombre]["id"], "pedido", total, metodo, emp["Mari"], f"{hd} {ventana[0]}:00"))


def _gastos(con, rnd, inicio, hoy_, compras_semana, prov_ids, emp):
    proveedores = {r["id"]: r for r in con.execute("SELECT * FROM proveedores")}
    # proveedores: se paga por semana; la verdura en el momento y sin factura
    for (prov_id, lunes), monto in sorted(compras_semana.items(), key=lambda x: x[0][1]):
        prov = proveedores[prov_id]
        fecha = lunes + timedelta(days=3 if prov["dias_credito"] else 6)
        if fecha >= hoy_:
            continue
        con_factura = 0 if prov["tipo"] == "verdura" else 1
        recibida = 1
        if con_factura and (hoy_ - fecha).days < 16 and prov["tipo"] in ("res", "pollo") and fecha.day % 2 == 0:
            recibida = 0
        con.execute("INSERT INTO gastos (fecha, concepto, categoria, monto, con_factura, factura_recibida, proveedor_id) "
                    "VALUES (?,?,?,?,?,?,?)", (fecha.isoformat(), f"Compras de la semana · {prov['nombre']}", "proveedores",
                                               round(monto, 2), con_factura, recibida, prov_id))
    # gastos fijos
    d = inicio
    while d < hoy_:
        siguiente = d + timedelta(days=1)
        if d.day == 15 or siguiente.month != d.month:
            con.execute("INSERT INTO gastos (fecha, concepto, categoria, monto) VALUES (?,?,?,?)",
                        (d.isoformat(), "Sueldos de la quincena · 8 empleados", "sueldos", 28400))
        if d.day == 1:
            con.execute("INSERT INTO gastos (fecha, concepto, categoria, monto, con_factura, factura_recibida) VALUES (?,?,?,?,1,1)",
                        (d.isoformat(), "Renta del local", "renta", 14000))
            con.execute("INSERT INTO gastos (fecha, concepto, categoria, monto, con_factura, factura_recibida) VALUES (?,?,?,?,1,1)",
                        (d.isoformat(), "Internet", "servicios", 599))
        if d.day == 7:
            con.execute("INSERT INTO gastos (fecha, concepto, categoria, monto) VALUES (?,?,?,?)",
                        (d.isoformat(), "Gas", "servicios", round(rnd.uniform(560, 700))))
            con.execute("INSERT INTO gastos (fecha, concepto, categoria, monto, con_factura, factura_recibida) VALUES (?,?,?,?,1,1)",
                        (d.isoformat(), "Agua", "servicios", 380))
        if d.day == 4 and d.month % 2 == 0:
            con.execute("INSERT INTO gastos (fecha, concepto, categoria, monto, con_factura, factura_recibida) VALUES (?,?,?,?,1,1)",
                        (d.isoformat(), "Luz (CFE)", "servicios", round(rnd.uniform(2700, 3200))))
        if d.weekday() == 0:
            con.execute("INSERT INTO gastos (fecha, concepto, categoria, monto) VALUES (?,?,?,?)",
                        (d.isoformat(), "Gasolina de los carros", "otros", round(rnd.uniform(1100, 1500))))
        d = siguiente

    # próximos pagos programados
    def siguiente_dia(dia_mes):
        f = hoy_.replace(day=1)
        while True:
            try:
                cand = f.replace(day=dia_mes)
            except ValueError:
                cand = (f.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
            if cand >= hoy_:
                return cand
            f = (f.replace(day=28) + timedelta(days=4)).replace(day=1)

    fin_mes = (hoy_.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
    quincena = hoy_.replace(day=15) if hoy_.day <= 15 else fin_mes
    proximo_jueves = hoy_ + timedelta(days=(3 - hoy_.weekday()) % 7 or 7)
    luz = siguiente_dia(4)
    if luz.month % 2 == 1:
        luz = (luz.replace(day=28) + timedelta(days=4)).replace(day=4)
    deuda_res = sum(m for (p, lunes), m in compras_semana.items()
                    if p == prov_ids[0] and lunes + timedelta(days=3) >= hoy_)
    pagos = [
        ("Sueldos de la quincena · 8 empleados", "sueldos", 28400, quincena, "quincenal", 0, None),
        ("Renta del local", "renta", 14000, siguiente_dia(1), "mensual", 1, None),
        ("Carnes Los Altos · crédito de la semana", "proveedores", round(deuda_res or 18600, -1), proximo_jueves, None, 1, prov_ids[0]),
        ("Luz (CFE)", "servicios", 3180, luz, "bimestral", 1, None),
        ("Gas", "servicios", 650, siguiente_dia(7), "mensual", 0, None),
        ("Agua", "servicios", 380, siguiente_dia(7), "mensual", 1, None),
        ("Internet", "servicios", 599, siguiente_dia(1), "mensual", 1, None),
    ]
    for concepto, cat, monto, fecha, rec, fac, prov in pagos:
        con.execute("INSERT INTO pagos_programados (concepto, categoria, monto, fecha_vence, recurrencia, con_factura, proveedor_id) "
                    "VALUES (?,?,?,?,?,?,?)", (concepto, cat, monto, fecha.isoformat(), rec, fac, prov))


def _turnos(con, hoy_, emp):
    lunes = hoy_ - timedelta(days=hoy_.weekday())
    for semana in range(2):
        for i in range(7):
            dia = lunes + timedelta(days=7 * semana + i)
            trabajan = []
            for nombre, _, _, descanso in EMPLEADOS:
                if dia.weekday() == descanso:
                    con.execute("INSERT INTO turnos (empleado_id, fecha, turno) VALUES (?,?,?)", (emp[nombre], dia.isoformat(), "descanso"))
                else:
                    trabajan.append(nombre)
            for j, nombre in enumerate(trabajan):
                con.execute("INSERT INTO turnos (empleado_id, fecha, turno) VALUES (?,?,?)",
                            (emp[nombre], dia.isoformat(), "manana" if j % 2 == 0 else "tarde"))
