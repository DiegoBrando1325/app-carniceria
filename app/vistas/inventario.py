"""Inventario: existencias al corte, ventas del punto de venta, merma, mercancía y pedido sugerido."""
import json
from datetime import date, timedelta
from pathlib import Path

from flask import Blueprint, current_app, flash, redirect, render_template, request, url_for

from .. import analisis, importador
from ..db import all_, get_db, one, scalar
from ..util import DIAS, ahora, hoy
from .comun import MOTIVOS, guardar_archivo, numero

bp = Blueprint("inventario", __name__)


@bp.route("/inventario")
def inventario():
    con = get_db()
    tab = request.args.get("tab", "todo")
    filas = analisis.dias_que_alcanza(con)
    tasas = analisis.tasa_merma(con)
    if tab == "carnes":
        filas = [f for f in filas if f["producto"]["categoria"] != "verdura"]
    elif tab == "verduras":
        filas = [f for f in filas if f["producto"]["categoria"] == "verdura"]
    ultima = importador.ultima_importacion(con)
    sin = json.loads(ultima["sin_coincidencia"]) if ultima and ultima["sin_coincidencia"] else []
    merma_hoy = scalar(con, "SELECT COUNT(*) FROM mermas WHERE fecha_hora >= ?", (hoy().isoformat(),))
    sugerido = analisis.pedido_sugerido(con, hoy() + timedelta(days=1))
    return render_template("inventario.html", filas=filas, tab=tab, ultima=ultima, sin=sin, tasas=tasas,
                           merma_hoy=merma_hoy, sugerido_total=sum(g["total"] for g in sugerido),
                           sugerido_prov=len(sugerido))


@bp.route("/ventas/importar", methods=["GET", "POST"])
def importar():
    con = get_db()
    if request.method == "POST":
        archivo = request.files.get("archivo")
        if archivo is None or not archivo.filename:
            flash("Elige el archivo CSV de ventas.", "error")
            return redirect(url_for("inventario.importar"))
        try:
            res = importador.importar(con, archivo.read(), archivo.filename,
                                      importado_en=ahora().strftime("%Y-%m-%d %H:%M:%S"))
        except importador.ErrorImportacion as e:
            con.rollback()
            flash(str(e), "error")
            return redirect(url_for("inventario.importar"))
        msg = f"Se cargaron {res['filas']} ventas por ${res['total']:,.0f} y se descontaron del inventario."
        if res["sin_coincidencia"]:
            msg += f" {len(res['sin_coincidencia'])} productos no coinciden con tu lista."
        flash(msg, "ok")
        return redirect(url_for("inventario.inventario"))
    ejemplo = sorted(Path(current_app.config["DATOS_DEMO"]).glob("ventas_*.csv"))
    historial = all_(con, "SELECT * FROM importaciones ORDER BY importado_en DESC LIMIT 6")
    return render_template("importar.html", historial=historial,
                           ejemplo=ejemplo[-1].name if ejemplo else None)


@bp.route("/ventas/ejemplo/<nombre>")
def descargar_ejemplo(nombre):
    from flask import send_from_directory
    return send_from_directory(current_app.config["DATOS_DEMO"], nombre, as_attachment=True)


@bp.route("/ventas/revisar", methods=["GET", "POST"])
def revisar_sin_coincidencia():
    """Asigna los nombres que vienen del punto de venta a un producto de la lista."""
    con = get_db()
    productos = all_(con, "SELECT * FROM productos WHERE activo = 1 ORDER BY nombre")
    nombres = [r["producto_texto"] for r in all_(con, "SELECT DISTINCT producto_texto FROM ventas WHERE producto_id IS NULL ORDER BY 1")]
    if request.method == "POST":
        texto = request.form.get("texto")
        pid = request.form.get("producto_id", type=int)
        p = one(con, "SELECT * FROM productos WHERE id = ?", (pid,))
        if texto in nombres and p:
            alias = "|".join(filter(None, [p["nombre_pos"], texto]))
            con.execute("UPDATE productos SET nombre_pos = ? WHERE id = ?", (alias, pid))
            filas = all_(con, "SELECT importacion_id, SUM(cantidad) c FROM ventas WHERE producto_id IS NULL AND producto_texto = ? GROUP BY importacion_id", (texto,))
            con.execute("UPDATE ventas SET producto_id = ? WHERE producto_id IS NULL AND producto_texto = ?", (pid, texto))
            for f in filas:
                con.execute("INSERT INTO inventario_movs (producto_id, fecha_hora, tipo, cantidad, referencia) VALUES (?,?,?,?,?)",
                            (pid, ahora().strftime("%Y-%m-%d %H:%M:%S"), "venta", -f["c"], f"corte #{f['importacion_id']} (revisado)"))
            con.commit()
            flash(f"«{texto}» ahora cuenta como {p['nombre']}.", "ok")
        return redirect(url_for("inventario.revisar_sin_coincidencia"))
    return render_template("revisar.html", nombres=nombres, productos=productos)


@bp.route("/merma/nueva", methods=["GET", "POST"])
def merma():
    con = get_db()
    productos = all_(con, "SELECT * FROM productos WHERE activo = 1 ORDER BY nombre")
    empleados = all_(con, "SELECT * FROM empleados WHERE activo = 1 ORDER BY nombre")
    frecuentes = all_(con, """SELECT p.id, p.nombre FROM mermas m JOIN productos p ON p.id = m.producto_id
                             WHERE m.fecha_hora >= ? GROUP BY p.id ORDER BY COUNT(*) DESC LIMIT 6""",
                      ((hoy() - timedelta(days=30)).isoformat(),))
    if request.method == "POST":
        f = request.form
        p = one(con, "SELECT * FROM productos WHERE id = ?", (f.get("producto_id", type=int),))
        q = numero(f.get("cantidad"))
        motivo = f.get("motivo")
        if p is None or not q or q <= 0 or motivo not in MOTIVOS:
            flash("Indica producto, cantidad y motivo.", "error")
            return redirect(url_for("inventario.merma"))
        foto = guardar_archivo(request.files.get("foto"), "merma")
        if foto is False:
            return redirect(url_for("inventario.merma"))
        fh = ahora().strftime("%Y-%m-%d %H:%M:%S")
        con.execute("INSERT INTO mermas (producto_id, fecha_hora, cantidad, motivo, empleado_id, foto, costo) VALUES (?,?,?,?,?,?,?)",
                    (p["id"], fh, q, motivo, f.get("empleado_id", type=int), foto, round(q * p["costo"], 2)))
        con.execute("INSERT INTO inventario_movs (producto_id, fecha_hora, tipo, cantidad, costo_unit, referencia) VALUES (?,?,?,?,?,?)",
                    (p["id"], fh, "merma", -q, p["costo"], motivo))
        con.commit()
        flash(f"Merma registrada: {q:g} {p['unidad']} de {p['nombre']} (${q * p['costo']:,.0f}).", "ok")
        return redirect(url_for("inventario.merma"))
    hoy_txt = hoy().isoformat()
    return render_template("merma.html", productos=productos, empleados=empleados, frecuentes_ids={f["id"] for f in frecuentes},
                           MOTIVOS=MOTIVOS, stock={k: v["stock"] for k, v in analisis.existencias(con).items()},
                           registros=scalar(con, "SELECT COUNT(*) FROM mermas WHERE fecha_hora >= ?", (hoy_txt,)),
                           costo_hoy=scalar(con, "SELECT SUM(costo) FROM mermas WHERE fecha_hora >= ?", (hoy_txt,)),
                           ultimas=all_(con, """SELECT m.*, p.nombre, p.unidad, e.nombre quien FROM mermas m
                                               JOIN productos p ON p.id = m.producto_id LEFT JOIN empleados e ON e.id = m.empleado_id
                                               WHERE m.fecha_hora >= ? ORDER BY m.fecha_hora DESC LIMIT 5""", (hoy_txt,)))


@bp.route("/mercancia/entrada", methods=["GET", "POST"])
def entrada():
    """Llegó mercancía: suma al inventario y actualiza el costo si cambió."""
    con = get_db()
    proveedores = all_(con, "SELECT * FROM proveedores ORDER BY nombre")
    prov_id = request.values.get("proveedor_id", type=int) or (proveedores[0]["id"] if proveedores else None)
    productos = all_(con, "SELECT * FROM productos WHERE activo = 1 AND proveedor_id = ? ORDER BY nombre", (prov_id,))
    if request.method == "POST":
        registrar_gasto = bool(request.form.get("registrar_gasto"))
        monto_gasto = numero(request.form.get("monto_gasto"))
        if registrar_gasto and (not monto_gasto or monto_gasto <= 0):
            flash("Escribe el monto exacto que se le pagó al proveedor (o quita «registrar como gasto»).", "error")
            return redirect(url_for("inventario.entrada", proveedor_id=prov_id))
        fh = ahora().strftime("%Y-%m-%d %H:%M:%S")
        total = 0.0
        cambios = []
        for p in productos:
            q = numero(request.form.get(f"cant_{p['id']}"))
            if not q or q <= 0:
                continue
            costo = numero(request.form.get(f"costo_{p['id']}"), p["costo"])
            con.execute("INSERT INTO inventario_movs (producto_id, fecha_hora, tipo, cantidad, costo_unit, referencia) VALUES (?,?,?,?,?,?)",
                        (p["id"], fh, "entrada", q, costo, "compra"))
            if abs(costo - p["costo"]) >= 0.01:
                con.execute("UPDATE productos SET costo = ? WHERE id = ?", (costo, p["id"]))
                con.execute("INSERT INTO costos_hist (producto_id, fecha, costo, precio_venta) VALUES (?,?,?,?)",
                            (p["id"], hoy().isoformat(), costo, p["precio_venta"]))
                cambios.append(p["nombre"])
            total += q * costo
        if total == 0:
            flash("Escribe al menos una cantidad.", "error")
            return redirect(url_for("inventario.entrada", proveedor_id=prov_id))
        prov = one(con, "SELECT * FROM proveedores WHERE id = ?", (prov_id,))
        if registrar_gasto:
            con.execute("INSERT INTO gastos (fecha, concepto, categoria, monto, con_factura, proveedor_id) VALUES (?,?,?,?,?,?)",
                        (hoy().isoformat(), f"Compra · {prov['nombre']}", "proveedores", round(monto_gasto, 2),
                         1 if request.form.get("con_factura") else 0, prov_id))
        con.commit()
        msg = f"Entrada de {prov['nombre']} por ${total:,.0f} sumada al inventario."
        if registrar_gasto:
            msg += f" Gasto registrado por ${monto_gasto:,.2f}"
            msg += "." if abs(monto_gasto - total) < 0.5 else f" (lo calculado era ${total:,.2f}; la diferencia queda anotada en el gasto)."
        if cambios:
            msg += " Cambió el costo de: " + ", ".join(cambios) + ". Revisa su precio de venta en el tablero."
        flash(msg, "ok")
        return redirect(url_for("inventario.inventario"))
    sugerido = {i["producto"]["id"]: i["pedir"] for g in analisis.pedido_sugerido(con, hoy() + timedelta(days=1))
                for i in g["items"]}
    return render_template("entrada.html", proveedores=proveedores, prov_id=prov_id, productos=productos, sugerido=sugerido)


@bp.route("/inventario/sugerido")
def sugerido():
    con = get_db()
    dia = hoy() + timedelta(days=1)
    grupos = analisis.pedido_sugerido(con, dia)
    pron = analisis.pronostico(con, dia)
    # explicación de un caso concreto para que el dueño entienda el cálculo
    ejemplo = None
    for g in grupos:
        for it in g["items"]:
            if ejemplo is None or it["costo"] > ejemplo["costo"]:
                ejemplo = it
    ventas_dia = analisis.ventas_por_dia(con, dia - timedelta(days=56), dia - timedelta(days=1))
    mismo_dia = [v for k, v in ventas_dia.items() if date.fromisoformat(k).weekday() == dia.weekday()]
    otros = [v for k, v in ventas_dia.items() if date.fromisoformat(k).weekday() != dia.weekday()]
    vs_promedio = (sum(mismo_dia) / len(mismo_dia)) / (sum(otros) / len(otros)) - 1 if mismo_dia and otros else None
    detalle = None
    if ejemplo:
        p = ejemplo["producto"]
        stock = analisis.existencias(con)[p["id"]]["stock"]
        hoy_pron = analisis.pronostico(con, hoy()).get(p["id"], 0)
        vendido = scalar(con, "SELECT SUM(cantidad) FROM ventas WHERE fecha = ? AND producto_id = ?", (hoy().isoformat(), p["id"]))
        detalle = {"stock": stock, "falta_hoy": max(0.0, hoy_pron - vendido), "manana": ejemplo["pronostico"],
                   "reserva": ejemplo["pronostico"] * p["reserva"], "quedara": ejemplo["quedara"], "pedir": ejemplo["pedir"]}
    return render_template("sugerido.html", grupos=grupos, dia=dia, ejemplo=ejemplo, pron=pron, vs_promedio=vs_promedio,
                           detalle=detalle, DIAS=DIAS, DIAS_PLURAL=analisis.DIAS_PLURAL)
