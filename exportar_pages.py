"""Genera una demo estática de Mostrador en la carpeta docs/ para publicarla en GitHub Pages.

GitHub Pages no corre Python, así que este script abre cada pantalla de la app con los
datos de prueba y la guarda como HTML. Se puede navegar toda la demo; los formularios
muestran un aviso en lugar de guardar.

    python exportar_pages.py
Luego, en GitHub: Settings › Pages › Deploy from a branch › main › /docs › Save.
"""
import re
import shutil
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

from app import create_app, crear_demo
from app.db import connect

RAIZ = Path(__file__).parent
DESTINO = RAIZ / "docs"

AVISO = """
<div id="demo-aviso" role="status" style="position:fixed;left:12px;right:12px;top:12px;z-index:50;display:none;
 max-width:536px;margin:0 auto;padding:12px 14px;border-radius:14px;background:#1B1A18;color:#fff;font-size:14px;
 box-shadow:0 8px 24px rgba(0,0,0,.25)">Esta es una demo de solo lectura: en la app real esto se guarda.</div>
<script>
document.addEventListener('submit', function (e) {
  e.preventDefault();
  var a = document.getElementById('demo-aviso'); a.style.display = 'block';
  clearTimeout(window._t); window._t = setTimeout(function () { a.style.display = 'none'; }, 2600);
}, true);
</script>
"""


def nombre_archivo(url):
    partes = urlsplit(url)
    ruta = partes.path.strip("/").replace("/", "-") or "index"
    if partes.query:
        ruta += "-" + re.sub(r"[^a-zA-Z0-9]+", "-", partes.query).strip("-")
    return ruta + ".html"


def main():
    temporal = Path(tempfile.mkdtemp())
    app = create_app({"DATABASE": str(temporal / "demo.db"), "ARCHIVOS": str(temporal / "archivos"),
                      "DATOS_DEMO": str(temporal / "datos")})
    crear_demo(app)
    con = connect(app.config["DATABASE"])
    hoy_pedidos = [r[0] for r in con.execute("SELECT id FROM pedidos WHERE fecha = (SELECT MAX(fecha) FROM pedidos)")]
    rutas = [r[0] for r in con.execute("SELECT id FROM rutas")]
    proveedores = [r[0] for r in con.execute("SELECT id FROM proveedores")]
    dias = [r[0] for r in con.execute("SELECT DISTINCT fecha FROM turnos ORDER BY fecha")]
    clientes_fiado = [r[0] for r in con.execute("SELECT DISTINCT cliente_id FROM fiado_movs")]
    con.close()

    urls = ["/", "/registrar", "/pedidos", "/pedidos/nuevo", "/rutas/armar", "/inventario", "/ventas/importar",
            "/ventas/revisar", "/merma/nueva", "/mercancia/entrada", "/inventario/sugerido", "/negocio", "/fiados",
            "/fiados/abono", "/pagos", "/gastos/nuevo", "/turnos", "/contador"]
    urls += [f"/pedidos?f={f}" for f in ("todos", "preparar", "listos", "ruta", "entregados")]
    urls += [f"/pedidos/{i}" for i in hoy_pedidos] + [f"/rutas/{i}" for i in rutas]
    urls += [f"/inventario?tab={t}" for t in ("todo", "carnes", "verduras")]
    urls += [f"/mercancia/entrada?proveedor_id={i}" for i in proveedores]
    urls += [f"/negocio?p={p}" for p in ("dia", "semana", "mes")]
    urls += [f"/fiados?f={f}" for f in ("vencidos", "limite")]
    urls += [f"/fiados/abono?cliente_id={i}" for i in clientes_fiado]
    urls += [f"/turnos?dia={d}" for d in dias]
    exportadas = {u: nombre_archivo(u) for u in urls}

    if DESTINO.exists():
        shutil.rmtree(DESTINO)
    (DESTINO / "static").mkdir(parents=True)
    for archivo in (RAIZ / "app" / "static").iterdir():
        if archivo.is_file():
            shutil.copy(archivo, DESTINO / "static" / archivo.name)
    (DESTINO / ".nojekyll").write_text("")

    cliente = app.test_client()
    excel = cliente.get("/contador/excel")
    (DESTINO / "reporte_contador.xlsx").write_bytes(excel.data)

    def cambiar(m):
        attr, url = m.group(1), m.group(2).replace("&amp;", "&")
        if url.startswith("/static/"):
            return f'{attr}="{url.lstrip("/")}"'
        if url.startswith("/archivos/"):
            return f'{attr}="{url.lstrip("/")}"'
        if url.startswith("/contador/excel"):
            return f'{attr}="reporte_contador.xlsx"'
        if url in exportadas:
            return f'{attr}="{exportadas[url]}"'
        base = urlsplit(url).path
        if base in exportadas:
            return f'{attr}="{exportadas[base]}"'
        return f'{attr}="#"'

    for url, archivo in exportadas.items():
        resp = cliente.get(url)
        if resp.status_code != 200:
            print("omitida", url, resp.status_code)
            continue
        html = resp.get_data(as_text=True)
        html = re.sub(r'(href|src|action)="(/[^"]*)"', cambiar, html)
        html = re.sub(r'<input type="hidden" name="csrf" value="[0-9a-f]+">', "", html)
        html = html.replace("</body>", AVISO + "</body>")
        (DESTINO / archivo).write_text(html, encoding="utf-8")

    archivos = Path(app.config["ARCHIVOS"])
    if archivos.exists():
        shutil.copytree(archivos, DESTINO / "archivos", dirs_exist_ok=True)
    shutil.rmtree(temporal, ignore_errors=True)
    print(f"Listo: {len(exportadas)} pantallas en {DESTINO}")


if __name__ == "__main__":
    main()
