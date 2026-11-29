"""El negocio: tablero, fiados, pagos y gastos, turnos y reporte para el contador."""
import io
from datetime import date, timedelta

from flask import Blueprint, abort, flash, redirect, render_template, request, send_file, url_for

from .. import analisis
from ..db import all_, get_config, get_db, one, scalar
from ..util import DIAS, DIAS_CORTO, MESES, ahora, hoy, semana_de
from .comun import CATEGORIAS_GASTO, METODOS, MOTIVOS, guardar_archivo, numero

bp = Blueprint("negocio", __name__)


@bp.route("/negocio")
def tablero():
    con = get_db()
    h = hoy()
    periodo = request.args.get("p", "semana")
    dias = {"dia": 1, "semana": 7, "mes": 30}.get(periodo, 7)
    fin = h - timedelta(days=1)
    ini = fin - timedelta(days=dias - 1)
    ini_prev, fin_prev = ini - timedelta(days=dias), ini - timedelta(days=1)
    ventas = analisis.ventas_por_dia(con, ini, fin)
    total = sum(ventas.values())
    total_prev = sum(analisis.ventas_por_dia(con, ini_prev, fin_prev).values())
    # barras: los últimos 7 días + el pronóstico de hoy
    barras = []
    for i in range(6, 0, -1):
        d = h - timedelta(days=i)
        barras.append({"dia": DIAS_CORTO[d.weekday()][0], "valor": analisis.ventas_por_dia(con, d, d).get(d.isoformat(), 0), "prono": False})
    pron_hoy = analisis.pronostico_pesos(con, h)
    barras.append({"dia": DIAS_CORTO[h.weekday()][0], "valor": pron_hoy, "prono": True})
    maximo = max(b["valor"] for b in barras) or 1
    for b in barras:
        b["alto"] = round(b["valor"] / maximo * 70)

    manana = h + timedelta(days=1)
    entregas_manana = _actividad_esperada(con, manana)
    margenes = analisis.margenes(con)
    destacados = margenes[:3] + [m for m in margenes[3:] if m["pct"] < 18][-2:]
    return render_template(
        "negocio.html", periodo=periodo, total=total, cambio=(total / total_prev - 1) * 100 if total_prev else None,
        barras=barras, pron_hoy=pron_hoy, equilibrio=analisis.punto_equilibrio(con),
        margenes=destacados, max_pct=max((m["pct"] for m in margenes), default=1),
        alertas=analisis.alertas_precio(con), merma=analisis.merma_resumen(con, ini, fin),
        MOTIVOS=MOTIVOS, perdidos=analisis.clientes_perdidos(con)[:3],
        ganancia=analisis.ganancia_estimada(con, ini, fin), canales=analisis.ventas_por_canal(con, ini, fin),
        manana=manana, actividad=entregas_manana, precision=analisis.precision_pronostico(con),
        fiados=analisis.saldos_fiado(con, int(get_config(con, "plazo_fiado", 15))),
        proximo_pago=one(con, "SELECT * FROM pagos_programados WHERE pagado = 0 ORDER BY fecha_vence LIMIT 1"),
        DIAS=DIAS, dias=dias)


def _actividad_esperada(con, dia):
    """Promedio de pedidos de los mismos días de la semana en las últimas 6 semanas."""
    fechas = [(dia - timedelta(weeks=s)).isoformat() for s in range(1, 7)]
    marcas = ",".join("?" * len(fechas))
    fila = one(con, f"""SELECT SUM(tipo='domicilio') dom, SUM(tipo='recoger') rec, COUNT(DISTINCT fecha) n FROM pedidos
                        WHERE fecha IN ({marcas}) AND estado != 'cancelado'""", fechas)
    n = fila["n"] or 1
    return {"domicilio": round((fila["dom"] or 0) / n), "recoger": round((fila["rec"] or 0) / n),
            "mostrador": analisis.pronostico_pesos(con, dia)}


# ------------------------------------------------------------------ fiados
@bp.route("/fiados")
def fiados():
    con = get_db()
    plazo = int(get_config(con, "plazo_fiado", 15))
    todos = analisis.saldos_fiado(con, plazo)
    filtro = request.args.get("f", "todos")
    lista = todos
    if filtro == "vencidos":
        lista = [x for x in todos if x["vencido"]]
    elif filtro == "limite":
        lista = [x for x in todos if x["uso"] >= 0.8]
    negocio = get_config(con, "negocio", "")
    return render_template("fiados.html", lista=lista, todos=todos, filtro=filtro, plazo=plazo, negocio=negocio,
                           total=sum(x["saldo"] for x in todos),
                           vencidos=[x for x in todos if x["vencido"]], cerca=[x for x in todos if x["uso"] >= 0.8])


@bp.route("/fiados/abono", methods=["GET", "POST"])
def abono():
    con = get_db()
    plazo = int(get_config(con, "plazo_fiado", 15))
    deudores = analisis.saldos_fiado(con, plazo)
    empleados = all_(con, "SELECT * FROM empleados WHERE activo = 1 ORDER BY nombre")
    if request.method == "POST":
        cid = request.form.get("cliente_id", type=int)
        monto = numero(request.form.get("monto"))
        metodo = request.form.get("metodo")
        saldo = analisis.saldo_cliente(con, cid) if cid else 0
        if not cid or not monto or monto <= 0 or metodo not in METODOS:
            flash("Indica cliente, monto y forma de pago.", "error")
            return redirect(url_for("negocio.abono", cliente_id=cid))
        if monto > saldo + 0.5:
            flash(f"El abono es mayor a lo que debe (${saldo:,.0f}).", "error")
            return redirect(url_for("negocio.abono", cliente_id=cid))
        comp = guardar_archivo(request.files.get("comprobante"), "comprobantes")
        if comp is False:
            return redirect(url_for("negocio.abono", cliente_id=cid))
        con.execute("INSERT INTO fiado_movs (cliente_id, fecha, tipo, monto, nota) VALUES (?,?,?,?,?)",
                    (cid, hoy().isoformat(), "abono", monto, (request.form.get("nota") or "").strip() or None))
        con.execute("INSERT INTO pagos (cliente_id, tipo, monto, metodo, comprobante, registrado_por, fecha_hora) VALUES (?,?,?,?,?,?,?)",
                    (cid, "abono_fiado", monto, metodo, comp, request.form.get("empleado_id", type=int),
                     ahora().strftime("%Y-%m-%d %H:%M:%S")))
        # si el abono cubre pedidos fiados completos, esos pedidos quedan pagados
        _marcar_pedidos_cubiertos(con, cid)
        con.commit()
        flash(f"Abono de ${monto:,.0f} registrado. Ahora debe ${saldo - monto:,.0f}.", "ok")
        return redirect(url_for("negocio.fiados"))
    return render_template("abono.html", deudores=deudores, empleados=empleados, METODOS=METODOS,
                           elegido=request.args.get("cliente_id", type=int))


def _marcar_pedidos_cubiertos(con, cliente_id):
    abonos = scalar(con, "SELECT SUM(monto) FROM fiado_movs WHERE cliente_id = ? AND tipo = 'abono'", (cliente_id,))
    for c in all_(con, "SELECT * FROM fiado_movs WHERE cliente_id = ? AND tipo = 'cargo' ORDER BY fecha, id", (cliente_id,)):
        if abonos >= c["monto"] - 0.5:
            abonos -= c["monto"]
            if c["pedido_id"]:
                con.execute("UPDATE pedidos SET estado_pago = 'pagado' WHERE id = ? AND estado_pago = 'fiado'", (c["pedido_id"],))
        else:
            break


# ------------------------------------------------------------------ pagos y gastos
@bp.route("/pagos")
def pagos():
    con = get_db()
    h = hoy()
    proximos = []
    for p in all_(con, "SELECT * FROM pagos_programados WHERE pagado = 0 ORDER BY fecha_vence LIMIT 12"):
        d = date.fromisoformat(p["fecha_vence"])
        proximos.append(dict(p) | {"dia_corto": DIAS_CORTO[d.weekday()], "dia": d.day, "mes_corto": MESES[d.month - 1][:3],
                                   "vencido": d < h, "es_hoy": d == h})
    ini_mes = h.replace(day=1)
    por_cat = all_(con, "SELECT categoria, SUM(monto) t FROM gastos WHERE fecha >= ? AND fecha <= ? GROUP BY categoria ORDER BY t DESC",
                   (ini_mes.isoformat(), h.isoformat()))
    total = sum(c["t"] for c in por_cat)
    ultimos = all_(con, "SELECT * FROM gastos WHERE fecha >= ? ORDER BY fecha DESC, id DESC LIMIT 6", (ini_mes.isoformat(),))
    return render_template("pagos.html", proximos=proximos, por_cat=por_cat, total=total, ultimos=ultimos,
                           CATEGORIAS=CATEGORIAS_GASTO, DIAS_CORTO=DIAS_CORTO, hoy=h, mes=MESES[h.month - 1],
                           total_proximos=sum(p["monto"] for p in proximos if p["fecha_vence"] <= (h + timedelta(days=10)).isoformat()))


def _siguiente(fecha, recurrencia):
    d = date.fromisoformat(fecha)
    if recurrencia == "semanal":
        return d + timedelta(days=7)
    if recurrencia == "quincenal":
        if d.day <= 15:
            return (d.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
        return (d + timedelta(days=1)).replace(day=15)
    meses = {"mensual": 1, "bimestral": 2}.get(recurrencia)
    if not meses:
        return None
    m = d.month - 1 + meses
    anio, mes = d.year + m // 12, m % 12 + 1
    for dia in (d.day, 30, 29, 28):
        try:
            return date(anio, mes, dia)
        except ValueError:
            continue


@bp.route("/pagos/<int:pago_id>/pagado", methods=["POST"])
def marcar_pagado(pago_id):
    con = get_db()
    p = one(con, "SELECT * FROM pagos_programados WHERE id = ?", (pago_id,))
    if p is None or p["pagado"]:
        abort(404)
    monto = numero(request.form.get("monto"), p["monto"])
    con.execute("INSERT INTO gastos (fecha, concepto, categoria, monto, con_factura, proveedor_id) VALUES (?,?,?,?,?,?)",
                (hoy().isoformat(), p["concepto"], p["categoria"], monto, p["con_factura"], p["proveedor_id"]))
    con.execute("UPDATE pagos_programados SET pagado = 1 WHERE id = ?", (pago_id,))
    sig = _siguiente(p["fecha_vence"], p["recurrencia"]) if p["recurrencia"] else None
    if sig:
        con.execute("INSERT INTO pagos_programados (concepto, categoria, monto, fecha_vence, recurrencia, con_factura, proveedor_id) "
                    "VALUES (?,?,?,?,?,?,?)", (p["concepto"], p["categoria"], p["monto"], sig.isoformat(), p["recurrencia"],
                                               p["con_factura"], p["proveedor_id"]))
    con.commit()
    flash(f"Pagado: {p['concepto']}." + (f" El siguiente queda para el {sig.day}/{sig.month}." if sig else ""), "ok")
    return redirect(url_for("negocio.pagos"))


@bp.route("/gastos/nuevo", methods=["GET", "POST"])
def nuevo_gasto():
    con = get_db()
    if request.method == "POST":
        f = request.form
        monto = numero(f.get("monto"))
        concepto = (f.get("concepto") or "").strip()
        cat = f.get("categoria")
        if not concepto or not monto or monto <= 0 or cat not in CATEGORIAS_GASTO:
            flash("Escribe concepto, monto y categoría.", "error")
            return redirect(url_for("negocio.nuevo_gasto"))
        if f.get("cuando") == "despues":
            fecha = f.get("fecha") or hoy().isoformat()
            rec = f.get("recurrencia") if f.get("recurrencia") in ("semanal", "quincenal", "mensual", "bimestral") else None
            con.execute("INSERT INTO pagos_programados (concepto, categoria, monto, fecha_vence, recurrencia, con_factura) VALUES (?,?,?,?,?,?)",
                        (concepto, cat, monto, fecha, rec, 1 if f.get("con_factura") else 0))
            flash("Pago programado. Te aparecerá un aviso antes de la fecha.", "ok")
        else:
            con.execute("INSERT INTO gastos (fecha, concepto, categoria, monto, con_factura, factura_recibida) VALUES (?,?,?,?,?,?)",
                        (hoy().isoformat(), concepto, cat, monto, 1 if f.get("con_factura") else 0, 1 if f.get("factura_recibida") else 0))
            flash("Gasto registrado.", "ok")
        con.commit()
        return redirect(url_for("negocio.pagos"))
    return render_template("gasto_nuevo.html", CATEGORIAS=CATEGORIAS_GASTO, hoy=hoy())


# ------------------------------------------------------------------ turnos
@bp.route("/turnos")
def turnos():
    con = get_db()
    h = hoy()
    try:
        dia = date.fromisoformat(request.args.get("dia", ""))
    except ValueError:
        dia = h
    semana = semana_de(dia)
    vehiculos = scalar(con, "SELECT COUNT(*) FROM vehiculos")
    resumen = []
    for d in semana:
        rep = scalar(con, """SELECT COUNT(*) FROM turnos t JOIN empleados e ON e.id = t.empleado_id
                             WHERE t.fecha = ? AND t.turno != 'descanso' AND e.rol = 'repartidor'""", (d.isoformat(),))
        hay = scalar(con, "SELECT COUNT(*) FROM turnos WHERE fecha = ?", (d.isoformat(),))
        resumen.append({"fecha": d, "corto": DIAS_CORTO[d.weekday()], "alerta": hay and rep < vehiculos, "repartidores": rep})
    filas = all_(con, """SELECT t.*, e.nombre, e.rol, e.color FROM turnos t JOIN empleados e ON e.id = t.empleado_id
                         WHERE t.fecha = ? ORDER BY e.nombre""", (dia.isoformat(),))
    grupos = {"manana": [f for f in filas if f["turno"] == "manana"], "tarde": [f for f in filas if f["turno"] == "tarde"],
              "descanso": [f for f in filas if f["turno"] == "descanso"]}
    empleados = all_(con, "SELECT * FROM empleados WHERE activo = 1 ORDER BY nombre")
    sel = next(r for r in resumen if r["fecha"] == dia)
    texto = f"Turnos del {DIAS[dia.weekday()]} {dia.day}:\n" + "\n".join(
        f"{n}: " + ", ".join(x["nombre"] for x in grupos[k]) for k, n in
        (("manana", "Mañana 7:00 a 15:00"), ("tarde", "Tarde 13:00 a 21:00"), ("descanso", "Descansa")) if grupos[k])
    return render_template("turnos.html", semana=resumen, dia=dia, grupos=grupos, empleados=empleados, sel=sel,
                           vehiculos=vehiculos, texto_wa=texto)


@bp.route("/turnos/cambiar", methods=["POST"])
def cambiar_turno():
    con = get_db()
    emp = request.form.get("empleado_id", type=int)
    turno = request.form.get("turno")
    try:
        dia = date.fromisoformat(request.form.get("dia", ""))
    except ValueError:
        abort(400)
    if turno not in ("manana", "tarde", "descanso") or not one(con, "SELECT 1 FROM empleados WHERE id = ?", (emp,)):
        abort(400)
    con.execute("INSERT INTO turnos (empleado_id, fecha, turno) VALUES (?,?,?) "
                "ON CONFLICT(empleado_id, fecha) DO UPDATE SET turno = excluded.turno", (emp, dia.isoformat(), turno))
    con.commit()
    flash("Turno actualizado.", "ok")
    return redirect(url_for("negocio.turnos", dia=dia.isoformat()))


# ------------------------------------------------------------------ contador
def _mes(arg):
    h = hoy()
    try:
        anio, mes = map(int, (arg or "").split("-"))
        ini = date(anio, mes, 1)
    except ValueError:
        ini = h.replace(day=1)
    fin = (ini.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
    return ini, min(fin, h)


def _reporte(con, ini, fin):
    d, f = ini.isoformat(), fin.isoformat()
    ventas = scalar(con, "SELECT SUM(total) FROM ventas WHERE fecha BETWEEN ? AND ?", (d, f))
    por_metodo = all_(con, "SELECT COALESCE(metodo_pago,'sin dato') m, SUM(total) t FROM ventas WHERE fecha BETWEEN ? AND ? GROUP BY m ORDER BY t DESC", (d, f))
    con_fac = scalar(con, "SELECT SUM(monto) FROM gastos WHERE fecha BETWEEN ? AND ? AND con_factura = 1 AND categoria != 'sueldos'", (d, f))
    sin_fac = scalar(con, "SELECT SUM(monto) FROM gastos WHERE fecha BETWEEN ? AND ? AND con_factura = 0 AND categoria != 'sueldos'", (d, f))
    sueldos = scalar(con, "SELECT SUM(monto) FROM gastos WHERE fecha BETWEEN ? AND ? AND categoria = 'sueldos'", (d, f))
    faltan = all_(con, """SELECT g.*, p.nombre proveedor, p.telefono FROM gastos g LEFT JOIN proveedores p ON p.id = g.proveedor_id
                          WHERE g.fecha BETWEEN ? AND ? AND g.con_factura = 1 AND g.factura_recibida = 0 ORDER BY g.fecha""", (d, f))
    total_fac = scalar(con, "SELECT COUNT(*) FROM gastos WHERE fecha BETWEEN ? AND ? AND con_factura = 1", (d, f))
    merma = scalar(con, "SELECT SUM(costo) FROM mermas WHERE fecha_hora >= ? AND fecha_hora < ?", (d, (fin + timedelta(days=1)).isoformat()))
    return {"ventas": ventas, "por_metodo": por_metodo, "con_factura": con_fac, "sin_factura": sin_fac, "sueldos": sueldos,
            "faltan": faltan, "total_facturas": total_fac, "merma": merma}


@bp.route("/contador")
def contador():
    con = get_db()
    ini, fin = _mes(request.args.get("mes"))
    rep = _reporte(con, ini, fin)
    fiado = sum(x["saldo"] for x in analisis.saldos_fiado(con))
    prev = (ini - timedelta(days=1)).replace(day=1)
    return render_template("contador.html", ini=ini, fin=fin, rep=rep, fiado=fiado, mes=MESES[ini.month - 1],
                           anterior=prev.strftime("%Y-%m"), contador=get_config(con, "contador", "tu contador"),
                           correo=get_config(con, "contador_correo", ""), es_actual=ini.month == hoy().month)


@bp.route("/contador/facturas/<int:gasto_id>", methods=["POST"])
def factura_recibida(gasto_id):
    con = get_db()
    con.execute("UPDATE gastos SET factura_recibida = 1 WHERE id = ?", (gasto_id,))
    con.commit()
    flash("Factura marcada como recibida.", "ok")
    return redirect(request.form.get("volver") or url_for("negocio.contador"))


@bp.route("/contador/excel")
def contador_excel():
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill
    con = get_db()
    ini, fin = _mes(request.args.get("mes"))
    rep = _reporte(con, ini, fin)
    wb = Workbook()
    negrita = Font(bold=True)
    relleno = PatternFill("solid", fgColor="F3F1EC")

    def hoja(ws, encabezado, filas, formatos=None):
        ws.append(encabezado)
        for c in ws[1]:
            c.font, c.fill = negrita, relleno
        for f in filas:
            ws.append(list(f))
        for i, col in enumerate(ws.columns, 1):
            ancho = max(len(str(c.value or "")) for c in col) + 2
            ws.column_dimensions[col[0].column_letter].width = min(48, max(10, ancho))
            if formatos and i in formatos:
                for c in col[1:]:
                    c.number_format = formatos[i]

    ws = wb.active
    ws.title = "Resumen"
    negocio = get_config(con, "negocio", "")
    hoja(ws, ["Concepto", "Monto"], [
        ("Negocio", negocio), ("Periodo", f"{ini.isoformat()} a {fin.isoformat()}"),
        ("Ventas del punto de venta", rep["ventas"]), ("Gastos con factura", rep["con_factura"]),
        ("Gastos sin factura", rep["sin_factura"]), ("Sueldos pagados", rep["sueldos"]),
        ("Merma (costo)", rep["merma"]), ("Facturas de proveedores pendientes", len(rep["faltan"])),
    ], {2: '"$"#,##0.00'})
    hoja(wb.create_sheet("Ventas por día"), ["Fecha", "Total", "Tickets"],
         [(r["fecha"], r["t"], r["n"]) for r in all_(con, """SELECT fecha, SUM(total) t, COUNT(DISTINCT ticket) n FROM ventas
                                                             WHERE fecha BETWEEN ? AND ? GROUP BY fecha ORDER BY fecha""",
                                                    (ini.isoformat(), fin.isoformat()))], {2: '"$"#,##0.00'})
    hoja(wb.create_sheet("Ventas por forma de pago"), ["Forma de pago", "Total"],
         [(r["m"], r["t"]) for r in rep["por_metodo"]], {2: '"$"#,##0.00'})
    hoja(wb.create_sheet("Gastos"), ["Fecha", "Concepto", "Categoría", "Monto", "Con factura", "Factura recibida"],
         [(g["fecha"], g["concepto"], CATEGORIAS_GASTO.get(g["categoria"], g["categoria"]), g["monto"],
           "sí" if g["con_factura"] else "no", "sí" if g["factura_recibida"] else ("no" if g["con_factura"] else ""))
          for g in all_(con, "SELECT * FROM gastos WHERE fecha BETWEEN ? AND ? ORDER BY fecha", (ini.isoformat(), fin.isoformat()))],
         {4: '"$"#,##0.00'})
    hoja(wb.create_sheet("Fiados por cobrar"), ["Cliente", "Saldo", "Días"],
         [(x["cliente"]["nombre"], x["saldo"], x["dias"]) for x in analisis.saldos_fiado(con)], {2: '"$"#,##0.00'})
    salida = io.BytesIO()
    wb.save(salida)
    salida.seek(0)
    return send_file(salida, as_attachment=True, download_name=f"reporte_{ini.strftime('%Y-%m')}.xlsx",
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
