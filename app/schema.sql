-- Mostrador: esquema de la base de datos (SQLite)
PRAGMA foreign_keys = ON;

CREATE TABLE config (
  clave TEXT PRIMARY KEY,
  valor TEXT NOT NULL
);

CREATE TABLE proveedores (
  id INTEGER PRIMARY KEY,
  nombre TEXT NOT NULL,
  tipo TEXT NOT NULL,              -- res, pollo, cerdo, verdura
  telefono TEXT,
  dias_credito INTEGER NOT NULL DEFAULT 0,
  entrega_nota TEXT
);

CREATE TABLE productos (
  id INTEGER PRIMARY KEY,
  nombre TEXT NOT NULL UNIQUE,
  categoria TEXT NOT NULL,         -- res, cerdo, pollo, verdura, otro
  unidad TEXT NOT NULL DEFAULT 'kg',  -- kg, pieza, manojo
  precio_venta REAL NOT NULL,
  costo REAL NOT NULL,
  proveedor_id INTEGER REFERENCES proveedores(id),
  nombre_pos TEXT,                 -- como aparece en el archivo del punto de venta
  reserva REAL NOT NULL DEFAULT 0.15, -- colchón para el pedido sugerido
  activo INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE costos_hist (
  id INTEGER PRIMARY KEY,
  producto_id INTEGER NOT NULL REFERENCES productos(id),
  fecha TEXT NOT NULL,
  costo REAL NOT NULL,
  precio_venta REAL NOT NULL
);

CREATE TABLE clientes (
  id INTEGER PRIMARY KEY,
  nombre TEXT NOT NULL,
  telefono TEXT,
  direccion TEXT,
  colonia TEXT,
  lat REAL,
  lng REAL,
  ubicacion_aproximada INTEGER NOT NULL DEFAULT 0,
  tipo TEXT NOT NULL DEFAULT 'persona',   -- persona, negocio
  limite_credito REAL NOT NULL DEFAULT 0,
  creado_en TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);

CREATE TABLE empleados (
  id INTEGER PRIMARY KEY,
  nombre TEXT NOT NULL,
  rol TEXT NOT NULL,               -- repartidor, carnicero, despiece, caja, mostrador, verdura
  color TEXT NOT NULL DEFAULT '#5F5B53',
  telefono TEXT,
  activo INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE vehiculos (
  id INTEGER PRIMARY KEY,
  nombre TEXT NOT NULL,
  placas TEXT
);

CREATE TABLE rutas (
  id INTEGER PRIMARY KEY,
  fecha TEXT NOT NULL,
  vehiculo_id INTEGER NOT NULL REFERENCES vehiculos(id),
  chofer_id INTEGER REFERENCES empleados(id),
  ayudante_id INTEGER REFERENCES empleados(id),
  estado TEXT NOT NULL DEFAULT 'planeada',  -- planeada, en_curso, terminada
  salida TEXT,                     -- HH:MM
  km_estimados REAL,
  min_estimados REAL,
  efectivo_entregado REAL,
  corte_en TEXT,
  creado_en TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);

CREATE TABLE pedidos (
  id INTEGER PRIMARY KEY,
  cliente_id INTEGER NOT NULL REFERENCES clientes(id),
  fecha TEXT NOT NULL,
  tipo TEXT NOT NULL,              -- domicilio, recoger
  estado TEXT NOT NULL DEFAULT 'recibido', -- recibido, preparando, listo, en_ruta, entregado, cancelado
  estado_pago TEXT NOT NULL DEFAULT 'por_cobrar', -- pagado, por_cobrar, fiado
  metodo_pago TEXT,                -- efectivo, transferencia, tarjeta
  ventana_inicio TEXT,             -- HH:MM
  ventana_fin TEXT,
  direccion TEXT,
  lat REAL,
  lng REAL,
  nombre_contacto TEXT,            -- para clientes genéricos: a nombre de quién va el pedido
  telefono_contacto TEXT,
  levantado_por INTEGER REFERENCES empleados(id),
  preparado_por INTEGER REFERENCES empleados(id),
  ruta_id INTEGER REFERENCES rutas(id),
  orden_en_ruta INTEGER,
  eta TEXT,
  total REAL NOT NULL DEFAULT 0,
  notas TEXT,
  creado_en TEXT NOT NULL DEFAULT (datetime('now','localtime')),
  entregado_en TEXT
);

CREATE TABLE pedido_items (
  id INTEGER PRIMARY KEY,
  pedido_id INTEGER NOT NULL REFERENCES pedidos(id) ON DELETE CASCADE,
  producto_id INTEGER NOT NULL REFERENCES productos(id),
  cantidad REAL NOT NULL,
  precio REAL NOT NULL,
  subtotal REAL NOT NULL
);

CREATE TABLE pagos (
  id INTEGER PRIMARY KEY,
  pedido_id INTEGER REFERENCES pedidos(id),
  cliente_id INTEGER REFERENCES clientes(id),
  tipo TEXT NOT NULL,              -- pedido, abono_fiado
  monto REAL NOT NULL,
  metodo TEXT NOT NULL,            -- efectivo, transferencia, tarjeta
  comprobante TEXT,                -- nombre del archivo guardado
  registrado_por INTEGER REFERENCES empleados(id),
  fecha_hora TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);

CREATE TABLE fiado_movs (
  id INTEGER PRIMARY KEY,
  cliente_id INTEGER NOT NULL REFERENCES clientes(id),
  fecha TEXT NOT NULL,
  tipo TEXT NOT NULL,              -- cargo, abono
  monto REAL NOT NULL,
  pedido_id INTEGER REFERENCES pedidos(id),
  nota TEXT
);

CREATE TABLE importaciones (
  id INTEGER PRIMARY KEY,
  archivo TEXT NOT NULL,
  huella TEXT UNIQUE,              -- sha256 del archivo, evita cargarlo dos veces
  importado_en TEXT NOT NULL,
  fecha_ventas TEXT,
  filas INTEGER NOT NULL,
  filas_ok INTEGER NOT NULL,
  sin_coincidencia TEXT,           -- JSON con los nombres que no se reconocieron
  total REAL NOT NULL
);

CREATE TABLE ventas (
  id INTEGER PRIMARY KEY,
  fecha TEXT NOT NULL,
  hora TEXT,
  ticket TEXT,
  producto_id INTEGER REFERENCES productos(id),
  producto_texto TEXT NOT NULL,
  cantidad REAL NOT NULL,
  precio_unit REAL NOT NULL,
  total REAL NOT NULL,
  metodo_pago TEXT,
  canal TEXT NOT NULL DEFAULT 'mostrador',  -- mostrador, domicilio, recoger
  importacion_id INTEGER REFERENCES importaciones(id)
);
CREATE INDEX ventas_fecha ON ventas(fecha);
CREATE INDEX ventas_producto_fecha ON ventas(producto_id, fecha);

CREATE TABLE inventario_movs (
  id INTEGER PRIMARY KEY,
  producto_id INTEGER NOT NULL REFERENCES productos(id),
  fecha_hora TEXT NOT NULL,
  tipo TEXT NOT NULL,              -- entrada, venta, merma, ajuste
  cantidad REAL NOT NULL,          -- positiva entra, negativa sale
  costo_unit REAL,
  referencia TEXT
);
CREATE INDEX inv_producto ON inventario_movs(producto_id);

CREATE TABLE mermas (
  id INTEGER PRIMARY KEY,
  producto_id INTEGER NOT NULL REFERENCES productos(id),
  fecha_hora TEXT NOT NULL,
  cantidad REAL NOT NULL,
  motivo TEXT NOT NULL,            -- perder, maltrato, caduco, despiece, otro
  empleado_id INTEGER REFERENCES empleados(id),
  foto TEXT,
  costo REAL NOT NULL
);
CREATE INDEX mermas_fecha ON mermas(fecha_hora);

CREATE TABLE gastos (
  id INTEGER PRIMARY KEY,
  fecha TEXT NOT NULL,
  concepto TEXT NOT NULL,
  categoria TEXT NOT NULL,         -- proveedores, sueldos, renta, servicios, otros
  monto REAL NOT NULL,
  con_factura INTEGER NOT NULL DEFAULT 0,
  factura_recibida INTEGER NOT NULL DEFAULT 0,
  proveedor_id INTEGER REFERENCES proveedores(id),
  notas TEXT
);
CREATE INDEX gastos_fecha ON gastos(fecha);

CREATE TABLE pagos_programados (
  id INTEGER PRIMARY KEY,
  concepto TEXT NOT NULL,
  categoria TEXT NOT NULL,
  monto REAL NOT NULL,
  fecha_vence TEXT NOT NULL,
  recurrencia TEXT,                -- semanal, quincenal, mensual, bimestral o NULL
  con_factura INTEGER NOT NULL DEFAULT 0,
  proveedor_id INTEGER REFERENCES proveedores(id),
  nota TEXT,
  pagado INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE turnos (
  id INTEGER PRIMARY KEY,
  empleado_id INTEGER NOT NULL REFERENCES empleados(id),
  fecha TEXT NOT NULL,
  turno TEXT NOT NULL,             -- manana, tarde, descanso
  UNIQUE (empleado_id, fecha)
);
