"""Pruebas de Mostrador: importador, rutas, pagos con comprobante y flujo de reparto."""
import io
import itertools
import re

import pytest

from app import create_app, crear_demo
from app import rutas as R
from app import importador, analisis
from app.db import connect, init_schema

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64


@pytest.fixture(scope="module")
def app(tmp_path_factory):
    base = tmp_path_factory.mktemp("mostrador")
    app = create_app({"TESTING": True, "DATABASE": str(base / "t.db"), "ARCHIVOS": str(base / "archivos"),
                      "DATOS_DEMO": str(base / "datos")})
    crear_demo(app)
    return app


@pytest.fixture
def cliente(app):
    c = app.test_client()
    c.get("/")
    return c


def token(c, url):
    html = c.get(url).get_data(as_text=True)
    return re.search(r'name="csrf" value="([0-9a-f]+)"', html).group(1)


def db(app):
    return connect(app.config["DATABASE"])


# ------------------------------------------------------------------ importador
def _base_vacia(tmp_path):
    con = connect(str(tmp_path / "v.db"))
    init_schema(con)
    con.execute("INSERT INTO productos (id, nombre, categoria, unidad, precio_venta, costo, nombre_pos) "
                "VALUES (1, 'Jitomate', 'verdura', 'kg', 28, 20, 'TOMATE ROJO')")
    con.execute("INSERT INTO inventario_movs (producto_id, fecha_hora, tipo, cantidad) VALUES (1, '2026-01-01', 'entrada', 50)")
    return con


def test_importa_punto_y_coma_coma_decimal_y_sinonimos(tmp_path):
    con = _base_vacia(tmp_path)
    csv = ("Fecha;Artículo;Cant;Importe;Forma_pago\n"
           "28/11/2026;tomate rojo;1,5;42,00;Efectivo\n"
           "28/11/2026;JITOMATE;2;56;tarjeta\n"
           "28/11/2026;Nopal picado;1;30;efectivo\n").encode("latin-1")
    res = importador.importar(con, csv, "corte.csv")
    assert res["filas"] == 3
    assert res["total"] == pytest.approx(128)
    assert res["sin_coincidencia"] == ["Nopal picado"]
    stock = con.execute("SELECT SUM(cantidad) FROM inventario_movs WHERE producto_id = 1").fetchone()[0]
    assert stock == pytest.approx(50 - 3.5)


def test_no_carga_dos_veces_el_mismo_archivo(tmp_path):
    con = _base_vacia(tmp_path)
    csv = b"fecha,producto,cantidad,total\n2026-11-28,Jitomate,1,28\n"
    importador.importar(con, csv, "a.csv")
    with pytest.raises(importador.ErrorImportacion):
        importador.importar(con, csv, "a.csv")


def test_avisa_columnas_faltantes(tmp_path):
    con = _base_vacia(tmp_path)
    with pytest.raises(importador.ErrorImportacion, match="faltan columnas"):
        importador.importar(con, b"fecha,total\n2026-11-28,10\n", "b.csv")


# ------------------------------------------------------------------ rutas
BASE = (20.6762, -103.3712)


def _paradas(n, ventana=(0, 24 * 60)):
    pts = [(20.69, -103.39), (20.67, -103.36), (20.705, -103.356), (20.665, -103.40), (20.688, -103.396),
           (20.663, -103.347), (20.683, -103.362), (20.692, -103.378)]
    return [R.Parada(id=i, lat=pts[i][0], lng=pts[i][1], inicio=ventana[0], fin=ventana[1]) for i in range(n)]


def test_un_carro_cerca_del_optimo_por_fuerza_bruta():
    paradas = _paradas(7)
    carro = R.Carro(id=1, salida=16 * 60)
    plan = R.Planeador(BASE, paradas, [carro])
    res = plan.optimizar()
    mejor = min(plan.costo_ruta(carro, list(o)) for o in itertools.permutations(range(7)))
    assert res.min_total <= mejor * 1.03 + 1


def test_respeta_ventanas_y_reparte_entre_carros():
    paradas = _paradas(8, ventana=(17 * 60, 18 * 60))
    carros = [R.Carro(id=1, salida=16 * 60 + 40), R.Carro(id=2, salida=16 * 60 + 40)]
    optimo, captura = R.planear(BASE, paradas, carros)
    assert optimo.tarde_total == 0
    assert all(r["paradas"] for r in optimo.rutas)
    assert sorted(s["id"] for r in optimo.rutas for s in r["paradas"]) == list(range(8))
    assert optimo.min_total <= captura.min_total


# ------------------------------------------------------------------ app
def test_todas_las_pantallas_abren(cliente):
    for url in ["/", "/registrar", "/pedidos", "/pedidos/nuevo", "/rutas/armar", "/inventario", "/ventas/importar",
                "/ventas/revisar", "/merma/nueva", "/mercancia/entrada", "/inventario/sugerido", "/negocio",
                "/negocio?p=mes", "/fiados", "/fiados/abono", "/pagos", "/gastos/nuevo", "/turnos", "/contador"]:
        assert cliente.get(url).status_code == 200, url
    r = cliente.get("/contador/excel")
    assert r.status_code == 200 and r.data[:2] == b"PK"


def test_post_sin_token_se_rechaza(cliente):
    assert cliente.post("/merma/nueva", data={"producto_id": 1, "cantidad": 1, "motivo": "perder"}).status_code == 400


def test_pedido_pagado_con_comprobante(app, cliente):
    t = token(cliente, "/pedidos/nuevo")
    datos = {"csrf": t, "tipo": "domicilio", "cliente_id": "1", "producto_id": ["1", "9"], "cantidad": ["2", "3"],
             "estado_pago": "pagado", "metodo": "transferencia", "ventana_inicio": "18:00", "ventana_fin": "19:00",
             "comprobante": (io.BytesIO(PNG), "pago.png")}
    r = cliente.post("/pedidos/nuevo", data=datos, content_type="multipart/form-data")
    assert r.status_code == 302
    pid = int(r.headers["Location"].rsplit("/", 1)[1])
    con = db(app)
    p = con.execute("SELECT * FROM pedidos WHERE id = ?", (pid,)).fetchone()
    assert p["estado_pago"] == "pagado" and p["total"] == pytest.approx(2 * 260 + 3 * 28)
    pago = con.execute("SELECT * FROM pagos WHERE pedido_id = ?", (pid,)).fetchone()
    assert pago["comprobante"].endswith(".png")
    detalle = cliente.get(f"/pedidos/{pid}").get_data(as_text=True)
    assert "Ver comprobante" in detalle
    assert cliente.get(f"/archivos/comprobantes/{pago['comprobante']}").data == PNG


def test_comprobante_falso_no_se_guarda(app, cliente):
    t = token(cliente, "/pedidos/nuevo")
    datos = {"csrf": t, "tipo": "recoger", "cliente_id": "2", "producto_id": ["1"], "cantidad": ["1"],
             "estado_pago": "pagado", "metodo": "transferencia", "comprobante": (io.BytesIO(b"<script>"), "pago.png")}
    r = cliente.post("/pedidos/nuevo", data=datos, content_type="multipart/form-data")
    assert r.status_code == 400
    assert "foto" in r.get_data(as_text=True)


def test_fiado_respeta_el_limite(app, cliente):
    con = db(app)
    c = con.execute("SELECT * FROM clientes WHERE limite_credito > 0 ORDER BY limite_credito LIMIT 1").fetchone()
    t = token(cliente, "/pedidos/nuevo")
    datos = {"csrf": t, "tipo": "recoger", "cliente_id": str(c["id"]), "producto_id": ["3"], "cantidad": ["50"],
             "estado_pago": "fiado"}
    r = cliente.post("/pedidos/nuevo", data=datos)
    assert r.status_code == 400 and "límite" in r.get_data(as_text=True)


def test_armar_rutas_entregar_cobrar_y_corte(app, cliente):
    html = cliente.get("/rutas/armar").get_data(as_text=True)
    plan = re.search(r'name="plan" value="([^"]+)"', html).group(1).replace("&#34;", '"').replace("&quot;", '"')
    salida = re.search(r'name="salida_min" value="(\d+)"', html).group(1)
    t = re.search(r'name="csrf" value="([0-9a-f]+)"', html).group(1)
    import json
    rutas = json.loads(plan)
    datos = {"csrf": t, "plan": plan, "salida_min": salida}
    for r in rutas:
        datos[f"chofer_{r['carro']}"] = "1"
    assert cliente.post("/rutas/armar", data=datos).status_code == 302
    con = db(app)
    ruta = con.execute("SELECT * FROM rutas WHERE estado = 'en_curso' ORDER BY id DESC LIMIT 1").fetchone()
    pend = con.execute("SELECT * FROM pedidos WHERE ruta_id = ? AND estado_pago = 'por_cobrar' LIMIT 1", (ruta["id"],)).fetchone()
    t = token(cliente, f"/rutas/{ruta['id']}")
    r = cliente.post(f"/rutas/{ruta['id']}/entregar/{pend['id']}", data={"csrf": t, "metodo": "efectivo"})
    assert r.status_code == 302
    p = db(app).execute("SELECT * FROM pedidos WHERE id = ?", (pend["id"],)).fetchone()
    assert p["estado"] == "entregado" and p["estado_pago"] == "pagado"
    # cerrar con pedidos pendientes requiere confirmarlo
    t = token(cliente, f"/rutas/{ruta['id']}")
    cliente.post(f"/rutas/{ruta['id']}/corte", data={"csrf": t, "efectivo": str(pend["total"])})
    assert db(app).execute("SELECT estado FROM rutas WHERE id = ?", (ruta["id"],)).fetchone()[0] == "en_curso"
    cliente.post(f"/rutas/{ruta['id']}/corte", data={"csrf": t, "efectivo": str(pend["total"]), "regresan": "1"})
    con = db(app)
    assert con.execute("SELECT estado FROM rutas WHERE id = ?", (ruta["id"],)).fetchone()[0] == "terminada"
    assert con.execute("SELECT COUNT(*) FROM pedidos WHERE ruta_id = ? AND estado = 'en_ruta'", (ruta["id"],)).fetchone()[0] == 0


def test_merma_descuenta_inventario(app, cliente):
    con = db(app)
    antes = analisis.existencias(con)[1]["stock"]
    t = token(cliente, "/merma/nueva")
    assert cliente.post("/merma/nueva", data={"csrf": t, "producto_id": "1", "cantidad": "1.5", "motivo": "despiece",
                                              "empleado_id": "3"}).status_code == 302
    assert analisis.existencias(db(app))[1]["stock"] == pytest.approx(antes - 1.5)


def test_abono_reduce_el_saldo(app, cliente):
    con = db(app)
    deudor = analisis.saldos_fiado(con)[0]
    t = token(cliente, "/fiados/abono")
    cliente.post("/fiados/abono", data={"csrf": t, "cliente_id": deudor["cliente"]["id"], "monto": "100", "metodo": "efectivo"})
    assert analisis.saldo_cliente(db(app), deudor["cliente"]["id"]) == pytest.approx(deudor["saldo"] - 100)


def test_indicadores(app):
    con = db(app)
    eq = analisis.punto_equilibrio(con)
    assert eq["necesaria"] > 0 and eq["promedio"] > eq["necesaria"]
    assert any(a["producto"]["nombre"] == "Pechuga de pollo" for a in analisis.alertas_precio(con))
    nombres = {c["cliente"]["nombre"] for c in analisis.clientes_perdidos(con)}
    assert {"Lonchería Lupe", "Restaurante El Patio"} <= nombres
    for g in analisis.pedido_sugerido(con, __import__("datetime").date.today()):
        assert all(i["pedir"] > 0 for i in g["items"])


def test_dia_pico_de_merma_no_confunde_vender_mas_con_tirar_mas(app):
    con = db(app)
    # el jitomate se tira más los sábados solo porque se vende más: no debe salir aviso
    assert analisis.dia_pico_merma(con, "Jitomate") is None
    # el cilantro sí se tira de más los martes (así se generaron los datos de prueba)
    pico = analisis.dia_pico_merma(con, "Cilantro")
    assert pico and pico["dia"] == 1


def test_cliente_generico(app, cliente):
    con = db(app)
    gen = con.execute("SELECT id FROM clientes WHERE tipo = 'generico'").fetchone()["id"]
    n_clientes = con.execute("SELECT COUNT(*) FROM clientes").fetchone()[0]
    t = token(cliente, "/pedidos/nuevo")
    base = {"csrf": t, "cliente_id": str(gen), "producto_id": ["1"], "cantidad": ["1"]}
    # a domicilio sin dirección no se acepta
    r = cliente.post("/pedidos/nuevo", data={**base, "tipo": "domicilio", "estado_pago": "por_cobrar"})
    assert r.status_code == 400 and "dirección" in r.get_data(as_text=True)
    # no puede quedar fiado
    r = cliente.post("/pedidos/nuevo", data={**base, "tipo": "recoger", "estado_pago": "fiado"})
    assert r.status_code == 400 and "genérico no puede quedar fiado" in r.get_data(as_text=True)
    r = cliente.post("/pedidos/nuevo", data={**base, "tipo": "domicilio", "estado_pago": "por_cobrar",
                                              "contacto_nombre": "Señora del portón azul", "contacto_telefono": "3312345678",
                                              "direccion": "Av. Chapultepec 120", "contacto_colonia": "Americana"})
    assert r.status_code == 302
    pid = int(r.headers["Location"].rsplit("/", 1)[1])
    p = con.execute("SELECT * FROM pedidos WHERE id = ?", (pid,)).fetchone()
    assert p["cliente_id"] == gen and p["lat"] and p["direccion"].endswith("Americana")
    assert con.execute("SELECT COUNT(*) FROM clientes").fetchone()[0] == n_clientes
    html = cliente.get(f"/pedidos/{pid}").get_data(as_text=True)
    assert "Señora del portón azul" in html and "Anotar como fiado" not in html
    assert "Señora del portón azul" in cliente.get("/pedidos").get_data(as_text=True)


def test_merma_tiene_buscador(cliente):
    html = cliente.get("/merma/nueva").get_data(as_text=True)
    assert 'id="buscar"' in html and 'name="producto_id" id="producto"' in html
    assert html.count('data-nombre=') == 15


def test_entrada_registra_el_monto_exacto_del_gasto(app, cliente):
    con = db(app)
    prov = con.execute("SELECT id FROM proveedores ORDER BY id LIMIT 1").fetchone()["id"]
    prod = con.execute("SELECT * FROM productos WHERE proveedor_id = ? LIMIT 1", (prov,)).fetchone()
    t = token(cliente, f"/mercancia/entrada?proveedor_id={prov}")
    datos = {"csrf": t, "proveedor_id": str(prov), f"cant_{prod['id']}": "10", f"costo_{prod['id']}": str(prod["costo"]),
             "registrar_gasto": "1"}
    # sin monto no deja guardar y no suma nada
    antes = con.execute("SELECT COUNT(*) FROM inventario_movs").fetchone()[0]
    r = cliente.post("/mercancia/entrada", data=datos)
    assert r.status_code == 302 and con.execute("SELECT COUNT(*) FROM inventario_movs").fetchone()[0] == antes
    r = cliente.post("/mercancia/entrada", data={**datos, "monto_gasto": "1234.50"})
    assert r.status_code == 302
    g = con.execute("SELECT * FROM gastos ORDER BY id DESC LIMIT 1").fetchone()
    assert g["monto"] == pytest.approx(1234.50) and g["proveedor_id"] == prov
