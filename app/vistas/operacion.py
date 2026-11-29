"""Día a día: inicio, registrar, pedidos, pagos y rutas de reparto."""
import json
from datetime import timedelta
from pathlib import Path

from flask import (Blueprint, abort, current_app, flash, redirect, render_template, request,
                   send_from_directory, url_for)

from .. import analisis
from .. import rutas as rutas_mod
from ..db import generico_id, all_, get_config, get_db, one, scalar
from ..util import DIAS, a_hhmm, a_minutos, ahora, hoy, ubicar
from .comun import ESTADOS, ESTADOS_PAGO, METODOS, guardar_archivo, numero

bp = Blueprint("operacion", __name__)

SIGUIENTE = {"recibido": "preparando", "preparando": "listo"}


# ------------------------------------------------------------------ inicio
@bp.route("/")
def inicio():
    con = get_db()
    h = hoy()
    ayer = h - timedelta(days=1)
    venta_ayer = scalar(con, "SELECT SUM(total) FROM ventas WHERE fecha = ?", (ayer.isoformat(),))
    tickets_ayer = scalar(con, "SELECT COUNT(DISTINCT ticket) FROM ventas WHERE fecha = ?", (ayer.isoformat(),))
    hace_semana = scalar(con, "SELECT SUM(total) FROM ventas WHERE fecha = ?", ((ayer - timedelta(days=7)).isoformat(),))
    cambio = (venta_ayer / hace_semana - 1) * 100 if hace_semana else None
    conteo = {r["estado"]: r["n"] for r in all_(con, "SELECT estado, COUNT(*) n FROM pedidos WHERE fecha = ? GROUP BY estado", (h.isoformat(),))}
    recoger_listos = scalar(con, "SELECT COUNT(*) FROM pedidos WHERE fecha = ? AND tipo = 'recoger' AND estado = 'listo'", (h.isoformat(),))
    por_rutear = scalar(con, "SELECT COUNT(*) FROM pedidos WHERE fecha = ? AND tipo = 'domicilio' AND estado = 'listo' AND ruta_id IS NULL", (h.isoformat(),))

    atencion = []
    for f in analisis.dias_que_alcanza(con)[:3]:
        if f["dias"] < 1:
            p = f["producto"]
            texto = "Se acabó" if f["stock"] <= 0.05 else "Solo alcanza para hoy"
            atencion.append({"tipo": "inventario", "titulo": f"{p['nombre']}: {texto.lower()}",
                             "detalle": "Revisa el pedido sugerido para mañana", "url": url_for("inventario.sugerido")})
    merma = analisis.merma_resumen(con, h - timedelta(days=7), h)
    previa = analisis.merma_resumen(con, h - timedelta(days=14), h - timedelta(days=8))
    if merma["por_producto"]:
        top = merma["por_producto"][0]
        antes = next((x for x in previa["por_producto"] if x["nombre"] == top["nombre"]), None)
        if antes and top["c"] > antes["c"] * 1.4:
            atencion.append({"tipo": "merma", "titulo": f"{top['nombre']}: subió la merma",
                             "detalle": f"${top['c']:,.0f} esta semana contra ${antes['c']:,.0f} la anterior",
                             "url": url_for("negocio.tablero")})
    fiados = analisis.saldos_fiado(con, int(get_config(con, "plazo_fiado", 15)))
    vencidos = [f for f in fiados if f["vencido"]]
    if vencidos:
        atencion.append({"tipo": "fiado", "titulo": f"{len(vencidos)} fiados vencidos · ${sum(f['saldo'] for f in vencidos):,.0f}",
                         "detalle": "Envía un recordatorio por WhatsApp", "url": url_for("negocio.fiados", f="vencidos")})
    proximos = all_(con, "SELECT * FROM pagos_programados WHERE pagado = 0 AND fecha_vence <= ? ORDER BY fecha_vence LIMIT 2",
                    ((h + timedelta(days=4)).isoformat(),))
    if proximos:
        atencion.append({"tipo": "pago", "titulo": "Pagos próximos: " + " y ".join(p["concepto"].split(" · ")[0].lower() for p in proximos),
                         "detalle": " + ".join(f"${p['monto']:,.0f}" for p in proximos), "url": url_for("negocio.pagos")})

    rutas_hoy = []
    for r in all_(con, """SELECT r.*, v.nombre carro, e.nombre chofer, a.nombre ayudante FROM rutas r
                          JOIN vehiculos v ON v.id = r.vehiculo_id LEFT JOIN empleados e ON e.id = r.chofer_id
                          LEFT JOIN empleados a ON a.id = r.ayudante_id WHERE r.fecha = ? AND r.estado = 'en_curso'""", (h.isoformat(),)):
        resumen = _resumen_ruta(con, r["id"])
        rutas_hoy.append({"ruta": r, **resumen})

    ultima = con.execute("SELECT * FROM importaciones ORDER BY importado_en DESC LIMIT 1").fetchone()
    return render_template("inicio.html", hoy=h, dueno=get_config(con, "dueno", ""),
                           pronostico=analisis.pronostico_pesos(con, h), venta_ayer=venta_ayer,
                           tickets_ayer=tickets_ayer, cambio=cambio, ayer=ayer, dia_ayer=DIAS[ayer.weekday()],
                           por_preparar=conteo.get("recibido", 0) + conteo.get("preparando", 0),
                           en_ruta=conteo.get("en_ruta", 0), recoger_listos=recoger_listos, por_rutear=por_rutear,
                           atencion=atencion[:4], rutas=rutas_hoy, ultima=ultima, saludo=_saludo())


def _saludo():
    hora = ahora().hour
    return "Buenos días" if hora < 12 else "Buenas tardes" if hora < 19 else "Buenas noches"


@bp.route("/registrar")
def registrar():
    return render_template("registrar.html")


# ------------------------------------------------------------------ pedidos
def _pedidos(con, fecha, condicion="1=1", params=()):
    return all_(con, f"""
        SELECT p.*, CASE WHEN c.tipo = 'generico' THEN COALESCE(p.nombre_contacto, 'Cliente genérico') ELSE c.nombre END cliente, COALESCE(p.telefono_contacto, c.telefono) telefono, c.colonia,
               (SELECT GROUP_CONCAT(pr.nombre || ' ' || CASE WHEN pr.unidad = 'kg' THEN printf('%g kg', i.cantidad)
                       ELSE printf('%g', i.cantidad) END, ', ')
                FROM pedido_items i JOIN productos pr ON pr.id = i.producto_id WHERE i.pedido_id = p.id) resumen,
               (SELECT comprobante FROM pagos WHERE pedido_id = p.id AND comprobante IS NOT NULL LIMIT 1) comprobante
        FROM pedidos p JOIN clientes c ON c.id = p.cliente_id
        WHERE p.fecha = ? AND {condicion}
        ORDER BY COALESCE(p.ventana_inicio, '99:99'), p.id""", (fecha.isoformat(), *params))


@bp.route("/pedidos")
def pedidos():
    con = get_db()
    h = hoy()
    filtro = request.args.get("f", "todos")
    todos = _pedidos(con, h, "p.estado != 'cancelado'")
    grupos = {
        "preparar": [p for p in todos if p["estado"] in ("recibido", "preparando")],
        "listos": [p for p in todos if p["estado"] == "listo"],
        "ruta": [p for p in todos if p["estado"] == "en_ruta"],
        "entregados": [p for p in todos if p["estado"] == "entregado"],
    }
    por_rutear = [p for p in grupos["listos"] if p["tipo"] == "domicilio" and not p["ruta_id"]]
    return render_template("pedidos.html", filtro=filtro, grupos=grupos, total=len(todos),
                           domicilio=sum(1 for p in todos if p["tipo"] == "domicilio"),
                           recoger=sum(1 for p in todos if p["tipo"] == "recoger"),
                           por_rutear=por_rutear, ESTADOS_PAGO=ESTADOS_PAGO)


@bp.route("/pedidos/nuevo", methods=["GET", "POST"])
def nuevo_pedido():
    con = get_db()
    productos = all_(con, "SELECT * FROM productos WHERE activo = 1 ORDER BY categoria, nombre")
    clientes = all_(con, "SELECT * FROM clientes WHERE tipo != 'generico' ORDER BY nombre")
    empleados = all_(con, "SELECT * FROM empleados WHERE activo = 1 ORDER BY nombre")
    generico = generico_id(con)
    if request.method == "GET":
        return render_template("pedido_nuevo.html", productos=productos, clientes=clientes, empleados=empleados,
                               saldos={c["id"]: analisis.saldo_cliente(con, c["id"]) for c in clientes},
                               generico=generico, datos={}, METODOS=METODOS)

    f = request.form
    errores = []
    tipo = f.get("tipo") if f.get("tipo") in ("domicilio", "recoger") else "domicilio"
    cliente_id = f.get("cliente_id", type=int)
    if not cliente_id:
        nombre = (f.get("nuevo_nombre") or "").strip()
        if not nombre:
            errores.append("Elige un cliente o escribe el nombre del cliente nuevo.")
        else:
            direccion = (f.get("nuevo_direccion") or "").strip()
            colonia = (f.get("nuevo_colonia") or "").strip()
            lat, lng, aprox = ubicar(direccion, colonia)
            cliente_id = con.execute(
                "INSERT INTO clientes (nombre, telefono, direccion, colonia, lat, lng, ubicacion_aproximada) VALUES (?,?,?,?,?,?,?)",
                (nombre, (f.get("nuevo_telefono") or "").strip(), direccion, colonia, lat, lng, 1 if aprox else 0)).lastrowid
    cliente = one(con, "SELECT * FROM clientes WHERE id = ?", (cliente_id,)) if cliente_id else None
    if cliente_id and cliente is None:
        errores.append("Ese cliente no existe.")
    es_generico = cliente is not None and cliente["tipo"] == "generico"
    nombre_contacto = (f.get("contacto_nombre") or "").strip() or None if es_generico else None
    telefono_contacto = (f.get("contacto_telefono") or "").strip() or None if es_generico else None
    if es_generico and tipo == "domicilio" and not (f.get("direccion") or "").strip():
        errores.append("Para llevar el pedido de un cliente genérico escribe la dirección.")

    items = []
    precios = {p["id"]: p for p in productos}
    for pid, cant in zip(f.getlist("producto_id"), f.getlist("cantidad")):
        pid = int(pid) if pid and pid.isdigit() else None
        q = numero(cant)
        if pid in precios and q and q > 0:
            items.append((pid, q, precios[pid]["precio_venta"]))
    if not items:
        errores.append("Agrega al menos un producto con su cantidad.")
    total = round(sum(q * p for _, q, p in items), 2)

    estado_pago = f.get("estado_pago") if f.get("estado_pago") in ESTADOS_PAGO else "por_cobrar"
    metodo = f.get("metodo") if f.get("metodo") in METODOS else None
    if estado_pago == "pagado" and not metodo:
        errores.append("Indica cómo pagó (efectivo, transferencia o tarjeta).")
    if estado_pago == "fiado" and es_generico:
        errores.append("Un cliente genérico no puede quedar fiado. Regístralo como cliente nuevo para darle crédito.")
    elif estado_pago == "fiado" and cliente is not None:
        saldo = analisis.saldo_cliente(con, cliente["id"])
        if cliente["limite_credito"] <= 0:
            errores.append(f"{cliente['nombre']} no tiene crédito autorizado.")
        elif saldo + total > cliente["limite_credito"] and not f.get("pasar_limite"):
            errores.append(f"Con este pedido {cliente['nombre']} debería ${saldo + total:,.0f} y su límite es "
                           f"${cliente['limite_credito']:,.0f}. Marca «pasar el límite» si lo autorizas.")
    comprobante = None
    if estado_pago == "pagado":
        comprobante = guardar_archivo(request.files.get("comprobante"), "comprobantes")
        if comprobante is False:
            errores.append("El comprobante no se pudo guardar.")

    ventana_inicio = (f.get("ventana_inicio") or "").strip() or None
    ventana_fin = (f.get("ventana_fin") or "").strip() or ventana_inicio
    if errores:
        con.rollback()
        for e in errores:
            flash(e, "error")
        return render_template("pedido_nuevo.html", productos=productos, clientes=clientes, empleados=empleados,
                               saldos={c["id"]: analisis.saldo_cliente(con, c["id"]) for c in clientes},
                               generico=generico, datos=f, METODOS=METODOS), 400

    if tipo == "domicilio" and es_generico:
        direccion = f.get("direccion").strip()
        colonia = (f.get("contacto_colonia") or "").strip()
        lat, lng, _ = ubicar(direccion, colonia)
        if colonia and colonia.lower() not in direccion.lower():
            direccion = f"{direccion}, {colonia}"
    elif tipo == "domicilio":
        direccion = (f.get("direccion") or "").strip() or f"{cliente['direccion'] or ''}, {cliente['colonia'] or ''}".strip(", ")
        lat, lng = cliente["lat"], cliente["lng"]
        if (f.get("direccion") or "").strip() and f.get("direccion").strip() not in (cliente["direccion"] or ""):
            lat, lng, _ = ubicar(f.get("direccion"), cliente["colonia"])
            lat, lng = lat or cliente["lat"], lng or cliente["lng"]
    else:
        direccion, lat, lng = None, None, None
    levantado = f.get("levantado_por", type=int)
    pid = con.execute(
        "INSERT INTO pedidos (cliente_id, fecha, tipo, estado, estado_pago, metodo_pago, ventana_inicio, ventana_fin, "
        "direccion, lat, lng, nombre_contacto, telefono_contacto, levantado_por, total, notas, creado_en) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (cliente["id"], hoy().isoformat(), tipo, "recibido", estado_pago, metodo if estado_pago == "pagado" else None,
         ventana_inicio, ventana_fin, direccion, lat, lng, nombre_contacto, telefono_contacto, levantado, total,
         (f.get("notas") or "").strip() or None, ahora().strftime("%Y-%m-%d %H:%M:%S"))).lastrowid
    con.executemany("INSERT INTO pedido_items (pedido_id, producto_id, cantidad, precio, subtotal) VALUES (?,?,?,?,?)",
                    [(pid, prod, q, pr, round(q * pr, 2)) for prod, q, pr in items])
    if estado_pago == "pagado":
        con.execute("INSERT INTO pagos (pedido_id, cliente_id, tipo, monto, metodo, comprobante, registrado_por, fecha_hora) "
                    "VALUES (?,?,?,?,?,?,?,?)", (pid, cliente["id"], "pedido", total, metodo, comprobante or None, levantado,
                                                 ahora().strftime("%Y-%m-%d %H:%M:%S")))
    elif estado_pago == "fiado":
        con.execute("INSERT INTO fiado_movs (cliente_id, fecha, tipo, monto, pedido_id) VALUES (?,?,?,?,?)",
                    (cliente["id"], hoy().isoformat(), "cargo", total, pid))
    con.commit()
    flash("Pedido guardado.", "ok")
    return redirect(url_for("operacion.pedido", pedido_id=pid))


def _cargar_pedido(con, pedido_id):
    p = one(con, """SELECT p.*, CASE WHEN c.tipo = 'generico' THEN COALESCE(p.nombre_contacto, 'Cliente genérico') ELSE c.nombre END cliente, COALESCE(p.telefono_contacto, c.telefono) telefono, c.limite_credito, c.tipo tipo_cliente, e.nombre levanto, pr.nombre preparo,
                           v.nombre carro
                    FROM pedidos p JOIN clientes c ON c.id = p.cliente_id
                    LEFT JOIN empleados e ON e.id = p.levantado_por LEFT JOIN empleados pr ON pr.id = p.preparado_por
                    LEFT JOIN rutas r ON r.id = p.ruta_id LEFT JOIN vehiculos v ON v.id = r.vehiculo_id
                    WHERE p.id = ?""", (pedido_id,))
    if p is None:
        abort(404)
    return p


@bp.route("/pedidos/<int:pedido_id>")
def pedido(pedido_id):
    con = get_db()
    p = _cargar_pedido(con, pedido_id)
    items = all_(con, """SELECT i.*, pr.nombre, pr.unidad FROM pedido_items i JOIN productos pr ON pr.id = i.producto_id
                         WHERE i.pedido_id = ?""", (pedido_id,))
    pagos = all_(con, "SELECT g.*, e.nombre registro FROM pagos g LEFT JOIN empleados e ON e.id = g.registrado_por "
                      "WHERE g.pedido_id = ? ORDER BY g.fecha_hora", (pedido_id,))
    empleados = all_(con, "SELECT * FROM empleados WHERE activo = 1 ORDER BY nombre")
    pasos = ["recibido", "preparando", "listo"] + (["en_ruta"] if p["tipo"] == "domicilio" else []) + ["entregado"]
    return render_template("pedido.html", p=p, items=items, pagos=pagos, empleados=empleados, pasos=pasos,
                           ESTADOS=ESTADOS, ESTADOS_PAGO=ESTADOS_PAGO, METODOS=METODOS,
                           siguiente=SIGUIENTE.get(p["estado"]),
                           saldo=analisis.saldo_cliente(con, p["cliente_id"]))


@bp.route("/pedidos/<int:pedido_id>/avanzar", methods=["POST"])
def avanzar(pedido_id):
    con = get_db()
    p = _cargar_pedido(con, pedido_id)
    nuevo = request.form.get("estado")
    permitido = {SIGUIENTE.get(p["estado"])}
    if p["tipo"] == "recoger" and p["estado"] == "listo":
        permitido.add("entregado")
    permitido.add("cancelado") if p["estado"] not in ("entregado", "en_ruta") else None
    if nuevo not in permitido:
        flash("Ese cambio de estado no se puede hacer ahora.", "error")
        return redirect(url_for("operacion.pedido", pedido_id=pedido_id))
    if nuevo == "entregado" and p["estado_pago"] == "por_cobrar":
        flash("Primero registra el pago (o márcalo como fiado) antes de entregarlo.", "error")
        return redirect(url_for("operacion.pedido", pedido_id=pedido_id))
    campos = {"estado": nuevo}
    if nuevo == "preparando":
        campos["preparado_por"] = request.form.get("empleado_id", type=int) or p["preparado_por"]
    if nuevo == "entregado":
        campos["entregado_en"] = ahora().strftime("%Y-%m-%d %H:%M:%S")
    if nuevo == "cancelado" and p["estado_pago"] == "fiado":
        con.execute("DELETE FROM fiado_movs WHERE pedido_id = ? AND tipo = 'cargo'", (pedido_id,))
    sets = ", ".join(f"{k} = ?" for k in campos)
    con.execute(f"UPDATE pedidos SET {sets} WHERE id = ?", (*campos.values(), pedido_id))
    con.commit()
    flash(f"Pedido marcado como {ESTADOS[nuevo].lower()}.", "ok")
    return redirect(request.form.get("volver") or url_for("operacion.pedido", pedido_id=pedido_id))


def registrar_pago(con, p, metodo, archivo, empleado_id):
    """Marca un pedido como pagado. Si estaba fiado, el pago cuenta como abono."""
    comprobante = guardar_archivo(archivo, "comprobantes")
    if comprobante is False:
        return False
    ahora_txt = ahora().strftime("%Y-%m-%d %H:%M:%S")
    if p["estado_pago"] == "fiado":
        con.execute("INSERT INTO fiado_movs (cliente_id, fecha, tipo, monto, pedido_id, nota) VALUES (?,?,?,?,?,?)",
                    (p["cliente_id"], hoy().isoformat(), "abono", p["total"], p["id"], "pago del pedido"))
        tipo = "abono_fiado"
    else:
        tipo = "pedido"
    con.execute("INSERT INTO pagos (pedido_id, cliente_id, tipo, monto, metodo, comprobante, registrado_por, fecha_hora) "
                "VALUES (?,?,?,?,?,?,?,?)", (p["id"], p["cliente_id"], tipo, p["total"], metodo, comprobante, empleado_id, ahora_txt))
    con.execute("UPDATE pedidos SET estado_pago = 'pagado', metodo_pago = ? WHERE id = ?", (metodo, p["id"]))
    return True


@bp.route("/pedidos/<int:pedido_id>/pago", methods=["POST"])
def pago_pedido(pedido_id):
    con = get_db()
    p = _cargar_pedido(con, pedido_id)
    accion = request.form.get("accion", "pagar")
    if accion == "comprobante":
        # agregar o cambiar el comprobante de un pedido ya pagado
        nombre = guardar_archivo(request.files.get("comprobante"), "comprobantes")
        if nombre:
            ultimo = one(con, "SELECT id FROM pagos WHERE pedido_id = ? ORDER BY fecha_hora DESC LIMIT 1", (pedido_id,))
            if ultimo:
                con.execute("UPDATE pagos SET comprobante = ? WHERE id = ?", (nombre, ultimo["id"]))
                con.commit()
                flash("Comprobante guardado.", "ok")
        elif nombre is None:
            flash("Elige la foto o el PDF del comprobante.", "error")
        return redirect(url_for("operacion.pedido", pedido_id=pedido_id))
    if p["estado_pago"] == "pagado":
        flash("Este pedido ya está pagado.", "error")
        return redirect(url_for("operacion.pedido", pedido_id=pedido_id))
    if accion == "fiado":
        if p["limite_credito"] <= 0:
            flash(f"{p['cliente']} no tiene crédito autorizado.", "error")
            return redirect(url_for("operacion.pedido", pedido_id=pedido_id))
        con.execute("INSERT INTO fiado_movs (cliente_id, fecha, tipo, monto, pedido_id) VALUES (?,?,?,?,?)",
                    (p["cliente_id"], hoy().isoformat(), "cargo", p["total"], pedido_id))
        con.execute("UPDATE pedidos SET estado_pago = 'fiado' WHERE id = ?", (pedido_id,))
        con.commit()
        flash("Pedido anotado como fiado.", "ok")
        return redirect(url_for("operacion.pedido", pedido_id=pedido_id))
    metodo = request.form.get("metodo")
    if metodo not in METODOS:
        flash("Indica cómo pagó.", "error")
        return redirect(url_for("operacion.pedido", pedido_id=pedido_id))
    if registrar_pago(con, p, metodo, request.files.get("comprobante"), request.form.get("empleado_id", type=int)) is False:
        return redirect(url_for("operacion.pedido", pedido_id=pedido_id))
    con.commit()
    flash("Pago registrado.", "ok")
    return redirect(request.form.get("volver") or url_for("operacion.pedido", pedido_id=pedido_id))


@bp.route("/archivos/<carpeta>/<nombre>")
def archivo(carpeta, nombre):
    if carpeta not in ("comprobantes", "merma"):
        abort(404)
    return send_from_directory(Path(current_app.config["ARCHIVOS"]) / carpeta, nombre)


# ------------------------------------------------------------------ rutas
def _base(con):
    return (float(get_config(con, "tienda_lat")), float(get_config(con, "tienda_lng")))


def _salida_sugerida(pedidos_listos):
    redondeo = (ahora().hour * 60 + ahora().minute + 9) // 10 * 10
    primera = min((a_minutos(p["ventana_inicio"]) for p in pedidos_listos if p["ventana_inicio"]), default=redondeo)
    return max(redondeo, primera - 25)


def _plan(con, pedidos_listos, carros, salida):
    paradas = [rutas_mod.Parada(id=p["id"], lat=p["lat"], lng=p["lng"],
                                inicio=a_minutos(p["ventana_inicio"]) or 0,
                                fin=a_minutos(p["ventana_fin"]) or 24 * 60, etiqueta=p["cliente"])
               for p in pedidos_listos if p["lat"] is not None]
    autos = [rutas_mod.Carro(id=c["id"], salida=salida, nombre=c["nombre"]) for c in carros]
    return rutas_mod.planear(_base(con), paradas, autos)


def _mapa(base, pedidos, plan, ancho=358, alto=230, margen=18, abajo=40):
    """Proyecta las coordenadas a un dibujo SVG simple (sin mapa de fondo)."""
    puntos = [base] + [(p["lat"], p["lng"]) for p in pedidos.values()]
    lats = [p[0] for p in puntos]
    lngs = [p[1] for p in puntos]
    dlat = (max(lats) - min(lats)) or 0.01
    dlng = (max(lngs) - min(lngs)) or 0.01
    escala = min((ancho - 2 * margen) / dlng, (alto - margen - abajo) / dlat)

    def xy(lat, lng):
        x = margen + (lng - min(lngs)) * escala + (ancho - 2 * margen - dlng * escala) / 2
        y = margen + (max(lats) - lat) * escala + (alto - margen - abajo - dlat * escala) / 2
        return round(x, 1), round(y, 1)

    colores = ["#A3302A", "#2D4F86", "#2F6B45", "#9A6408"]
    lineas, marcas = [], []
    bx, by = xy(*base)
    for i, r in enumerate(plan.rutas):
        coords = [(bx, by)] + [xy(pedidos[s["id"]]["lat"], pedidos[s["id"]]["lng"]) for s in r["paradas"]] + [(bx, by)]
        lineas.append({"puntos": " ".join(f"{x},{y}" for x, y in coords), "color": colores[i % 4], "punteada": i % 2 == 1})
        for n, s in enumerate(r["paradas"], 1):
            x, y = xy(pedidos[s["id"]]["lat"], pedidos[s["id"]]["lng"])
            marcas.append({"x": x, "y": y, "n": n, "color": colores[i % 4], "tarde": s["tarde"] > 0})
    return {"ancho": ancho, "alto": alto, "lineas": lineas, "marcas": marcas, "base": (bx, by)}


def _equipo_de_hoy(con):
    """Repartidores y ayudantes que trabajan hoy según los turnos."""
    trabajan = all_(con, """SELECT e.* FROM turnos t JOIN empleados e ON e.id = t.empleado_id
                            WHERE t.fecha = ? AND t.turno != 'descanso' ORDER BY e.rol != 'repartidor', e.nombre""",
                    (hoy().isoformat(),))
    if not trabajan:
        trabajan = all_(con, "SELECT * FROM empleados WHERE activo = 1 ORDER BY rol != 'repartidor', nombre")
    return trabajan


@bp.route("/rutas/armar", methods=["GET", "POST"])
def armar_rutas():
    con = get_db()
    h = hoy()
    listos = {p["id"]: p for p in _pedidos(con, h, "p.tipo = 'domicilio' AND p.estado = 'listo' AND p.ruta_id IS NULL")}
    sin_ubicacion = [p for p in listos.values() if p["lat"] is None]
    listos_ok = {k: v for k, v in listos.items() if v["lat"] is not None}
    carros = all_(con, "SELECT * FROM vehiculos ORDER BY id")
    equipo = _equipo_de_hoy(con)

    if request.method == "POST":
        try:
            plan = json.loads(request.form.get("plan", "[]"))
            salida = int(request.form.get("salida_min"))
        except (ValueError, TypeError):
            abort(400)
        ids = [i for r in plan for i in r["ids"]]
        if not ids or any(i not in listos_ok for i in ids) or len(set(ids)) != len(ids):
            flash("Los pedidos cambiaron mientras armabas las rutas. Vuelve a armarlas.", "error")
            return redirect(url_for("operacion.armar_rutas"))
        for r in plan:
            if not r["ids"]:
                continue
            chofer = request.form.get(f"chofer_{r['carro']}", type=int)
            ayudante = request.form.get(f"ayudante_{r['carro']}", type=int) or None
            ruta_id = con.execute(
                "INSERT INTO rutas (fecha, vehiculo_id, chofer_id, ayudante_id, estado, salida, km_estimados, min_estimados, creado_en) "
                "VALUES (?,?,?,?,?,?,?,?,?)", (h.isoformat(), r["carro"], chofer, ayudante, "en_curso", a_hhmm(salida),
                                               r["km"], r["min"], ahora().strftime("%Y-%m-%d %H:%M:%S"))).lastrowid
            for orden, (pid, eta) in enumerate(zip(r["ids"], r["etas"]), 1):
                con.execute("UPDATE pedidos SET ruta_id = ?, orden_en_ruta = ?, eta = ?, estado = 'en_ruta' WHERE id = ?",
                            (ruta_id, orden, eta, pid))
        con.commit()
        flash("Rutas confirmadas. Ya puedes avisar a los repartidores.", "ok")
        return redirect(url_for("operacion.pedidos", f="ruta"))

    salida = request.args.get("salida")
    salida_min = a_minutos(salida) if salida else _salida_sugerida(listos_ok.values())
    usar = request.args.getlist("carro", type=int) or [c["id"] for c in carros]
    carros_usar = [c for c in carros if c["id"] in usar] or carros[:1]
    plan = optimo = base = None
    if listos_ok:
        optimo, base = _plan(con, list(listos_ok.values()), carros_usar, salida_min)
        plan = optimo
        for r in plan.rutas:
            r["venta"] = sum(listos_ok[s["id"]]["total"] for s in r["paradas"])
    repartidores = [e for e in equipo if e["rol"] == "repartidor"]
    otros = [e for e in equipo if e["rol"] != "repartidor"]
    choferes = repartidores + otros          # si falta un repartidor, maneja otra persona
    sugerido = {}
    for i, c in enumerate(carros_usar):
        ayudante = None
        if i == 0 and len(listos_ok) >= 8 and len(otros) > len(carros_usar):
            ayudante = otros[-1]["id"]
        sugerido[c["id"]] = {"chofer": choferes[i]["id"] if i < len(choferes) else None, "ayudante": ayudante}
    plan_json = json.dumps([{"carro": r["carro"].id, "ids": [s["id"] for s in r["paradas"]],
                             "etas": [s["llegada"] for s in r["paradas"]], "km": r["km"], "min": r["min"]}
                            for r in plan.rutas]) if plan else "[]"
    return render_template("rutas_armar.html", plan=plan, comparacion=base, pedidos=listos_ok,
                           sin_ubicacion=sin_ubicacion, carros=carros, carros_usar=carros_usar, equipo=equipo,
                           sugerido=sugerido, salida=a_hhmm(salida_min), salida_min=salida_min, plan_json=plan_json,
                           mapa=_mapa(_base(con), listos_ok, plan) if plan else None,
                           ESTADOS_PAGO=ESTADOS_PAGO, solo_un_repartidor=len(repartidores) < len(carros))


def _resumen_ruta(con, ruta_id):
    paradas = all_(con, "SELECT * FROM pedidos WHERE ruta_id = ? ORDER BY orden_en_ruta", (ruta_id,))
    entregados = [p for p in paradas if p["estado"] == "entregado"]
    cobrado = scalar(con, """SELECT SUM(g.monto) FROM pagos g JOIN pedidos p ON p.id = g.pedido_id
                             WHERE p.ruta_id = ? AND g.metodo = 'efectivo' AND g.fecha_hora >= (SELECT creado_en FROM rutas WHERE id = ?)""",
                     (ruta_id, ruta_id))
    por_cobrar = sum(p["total"] for p in paradas if p["estado"] != "entregado" and p["estado_pago"] == "por_cobrar")
    return {"paradas": paradas, "entregados": len(entregados), "total_paradas": len(paradas), "cobrado": cobrado,
            "por_cobrar": por_cobrar, "venta": sum(p["total"] for p in paradas)}


@bp.route("/rutas/<int:ruta_id>")
def ruta(ruta_id):
    con = get_db()
    r = one(con, """SELECT r.*, v.nombre carro, v.placas, e.nombre chofer, a.nombre ayudante FROM rutas r
                    JOIN vehiculos v ON v.id = r.vehiculo_id LEFT JOIN empleados e ON e.id = r.chofer_id
                    LEFT JOIN empleados a ON a.id = r.ayudante_id WHERE r.id = ?""", (ruta_id,))
    if r is None:
        abort(404)
    otras = all_(con, "SELECT r.id, v.nombre carro FROM rutas r JOIN vehiculos v ON v.id = r.vehiculo_id WHERE r.fecha = ? ORDER BY r.id",
                 (r["fecha"],))
    resumen = _resumen_ruta(con, ruta_id)
    paradas = all_(con, """SELECT p.*, CASE WHEN c.tipo = 'generico' THEN COALESCE(p.nombre_contacto, 'Cliente genérico') ELSE c.nombre END cliente, COALESCE(p.telefono_contacto, c.telefono) telefono, c.colonia,
                           (SELECT comprobante FROM pagos WHERE pedido_id = p.id AND comprobante IS NOT NULL LIMIT 1) comprobante
                           FROM pedidos p JOIN clientes c ON c.id = p.cliente_id WHERE p.ruta_id = ? ORDER BY p.orden_en_ruta""",
                   (ruta_id,))
    levantaron = sorted({x["nombre"] for x in all_(con, "SELECT DISTINCT e.nombre FROM pedidos p JOIN empleados e ON e.id = p.levantado_por WHERE p.ruta_id = ?", (ruta_id,))})
    return render_template("ruta.html", r=r, otras=otras, paradas=paradas, levantaron=levantaron, METODOS=METODOS,
                           ESTADOS_PAGO=ESTADOS_PAGO, **{k: v for k, v in resumen.items() if k != "paradas"})


@bp.route("/rutas/<int:ruta_id>/entregar/<int:pedido_id>", methods=["POST"])
def entregar(ruta_id, pedido_id):
    con = get_db()
    p = _cargar_pedido(con, pedido_id)
    if p["ruta_id"] != ruta_id or p["estado"] != "en_ruta":
        flash("Ese pedido ya no está pendiente en esta ruta.", "error")
        return redirect(url_for("operacion.ruta", ruta_id=ruta_id))
    r = one(con, "SELECT * FROM rutas WHERE id = ?", (ruta_id,))
    if p["estado_pago"] == "por_cobrar":
        metodo = request.form.get("metodo")
        if metodo not in METODOS:
            flash("Indica cómo pagó el cliente.", "error")
            return redirect(url_for("operacion.ruta", ruta_id=ruta_id))
        if registrar_pago(con, p, metodo, request.files.get("comprobante"), r["chofer_id"]) is False:
            return redirect(url_for("operacion.ruta", ruta_id=ruta_id))
    con.execute("UPDATE pedidos SET estado = 'entregado', entregado_en = ? WHERE id = ?",
                (ahora().strftime("%Y-%m-%d %H:%M:%S"), pedido_id))
    con.commit()
    flash(f"Entregado a {p['cliente']}.", "ok")
    return redirect(url_for("operacion.ruta", ruta_id=ruta_id))


@bp.route("/rutas/<int:ruta_id>/corte", methods=["POST"])
def corte_ruta(ruta_id):
    con = get_db()
    r = one(con, "SELECT * FROM rutas WHERE id = ?", (ruta_id,))
    if r is None or r["estado"] == "terminada":
        abort(404)
    pendientes = scalar(con, "SELECT COUNT(*) FROM pedidos WHERE ruta_id = ? AND estado = 'en_ruta'", (ruta_id,))
    if pendientes and not request.form.get("regresan"):
        flash(f"Quedan {pendientes} paradas sin entregar. Marca «regresan sin entregar» para cerrar la ruta.", "error")
        return redirect(url_for("operacion.ruta", ruta_id=ruta_id))
    con.execute("UPDATE pedidos SET estado = 'listo', ruta_id = NULL, orden_en_ruta = NULL, eta = NULL "
                "WHERE ruta_id = ? AND estado = 'en_ruta'", (ruta_id,))
    entregado = numero(request.form.get("efectivo"), 0)
    con.execute("UPDATE rutas SET estado = 'terminada', efectivo_entregado = ?, corte_en = ? WHERE id = ?",
                (entregado, ahora().strftime("%Y-%m-%d %H:%M:%S"), ruta_id))
    con.commit()
    esperado = _resumen_ruta(con, ruta_id)["cobrado"]
    diferencia = entregado - esperado
    if abs(diferencia) < 1:
        flash("Corte cerrado: el efectivo cuadra.", "ok")
    else:
        flash(f"Corte cerrado con diferencia de ${diferencia:,.0f} ({'sobra' if diferencia > 0 else 'falta'}).", "error")
    return redirect(url_for("operacion.inicio"))
