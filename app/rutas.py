"""Armado de rutas de reparto.

Problema: repartir N entregas entre V carros que salen de la carnicería y regresan,
respetando la ventana de hora de cada cliente y gastando el menor tiempo posible.

Método (sin librerías externas):
1. Inserción con arrepentimiento (regret-2): en cada paso se coloca primero la
   parada que más se perjudicaría si no se pone en su mejor lugar.
2. Búsqueda local: mover una parada a otro lugar u otro carro (relocate),
   intercambiar dos paradas (swap) e invertir tramos (2-opt) mientras mejore.

Los tiempos de manejo salen de la distancia en línea recta por un factor de
calles y una velocidad promedio urbana. Con una matriz real (Google Routes u
OSRM) solo hay que pasar `matriz` con los minutos entre puntos.
"""
from dataclasses import dataclass, field

from .util import a_hhmm, haversine_km

FACTOR_CALLES = 1.35       # la calle real es ~35% más larga que la línea recta
VELOCIDAD_KMH = 24.0       # promedio en Guadalajara en horario de reparto
SERVICIO_MIN = 6.0         # minutos por entrega (bajar, cobrar, subir)
PENALIZA_TARDE = 60.0      # cada minuto tarde cuesta como 60 minutos de manejo
PESO_MAS_LARGA = 1.0       # terminar antes también cuenta: empuja a repartir entre los carros


@dataclass
class Parada:
    id: int
    lat: float
    lng: float
    inicio: float = 0.0          # minutos desde medianoche
    fin: float = 24 * 60.0
    servicio: float = SERVICIO_MIN
    etiqueta: str = ""


@dataclass
class Carro:
    id: int
    salida: float                # minutos desde medianoche
    nombre: str = ""


@dataclass
class Resultado:
    rutas: list = field(default_factory=list)   # [{carro, paradas:[{id, llegada, tarde}], km, min, regreso}]
    km_total: float = 0.0
    min_total: float = 0.0
    tarde_total: float = 0.0


def km_entre(a, b):
    return haversine_km(a, b) * FACTOR_CALLES


def minutos_entre(a, b):
    return km_entre(a, b) / VELOCIDAD_KMH * 60.0


class Planeador:
    def __init__(self, base, paradas, carros, matriz=None):
        self.base = base
        self.paradas = list(paradas)
        self.carros = list(carros)
        puntos = [base] + [(p.lat, p.lng) for p in self.paradas]
        n = len(puntos)
        if matriz is None:
            self.t = [[minutos_entre(puntos[i], puntos[j]) for j in range(n)] for i in range(n)]
        else:
            self.t = matriz
        self.km = [[km_entre(puntos[i], puntos[j]) for j in range(n)] for i in range(n)]

    # índices: 0 = base, k+1 = paradas[k]
    def simular(self, carro, orden):
        """Devuelve (duración, minutos tarde, llegadas) para un carro y un orden de paradas."""
        reloj = carro.salida
        if orden:
            # si la primera entrega no se puede hacer antes de su horario, el carro sale más tarde
            p0 = self.paradas[orden[0]]
            reloj = max(carro.salida, p0.inicio - self.t[0][orden[0] + 1])
        inicio = reloj
        previo = 0
        tarde = 0.0
        llegadas = []
        for k in orden:
            p = self.paradas[k]
            reloj += self.t[previo][k + 1]
            if reloj < p.inicio:
                reloj = p.inicio            # espera a que abra su ventana
            retraso = max(0.0, reloj - p.fin)
            tarde += retraso
            llegadas.append((k, reloj, retraso))
            reloj += p.servicio
            previo = k + 1
        reloj += self.t[previo][0]
        return reloj - inicio, tarde, llegadas

    def costo_ruta(self, carro, orden):
        if not orden:
            return 0.0
        dur, tarde, _ = self.simular(carro, orden)
        return dur + PENALIZA_TARDE * tarde

    def costo_total(self, rutas):
        costos = [self.costo_ruta(c, r) for c, r in zip(self.carros, rutas)]
        return sum(costos) + PESO_MAS_LARGA * (max(costos) if costos else 0)

    def _insertar(self):
        rutas = [[] for _ in self.carros]
        pendientes = set(range(len(self.paradas)))
        while pendientes:
            mejor_eleccion = None
            for k in pendientes:
                opciones = []
                for v, carro in enumerate(self.carros):
                    base_c = self.costo_ruta(carro, rutas[v])
                    mejor_v = None
                    for pos in range(len(rutas[v]) + 1):
                        nueva = rutas[v][:pos] + [k] + rutas[v][pos:]
                        delta = self.costo_ruta(carro, nueva) - base_c
                        if mejor_v is None or delta < mejor_v[0]:
                            mejor_v = (delta, v, pos)
                    opciones.append(mejor_v)
                opciones.sort(key=lambda o: o[0])
                arrep = (opciones[1][0] - opciones[0][0]) if len(opciones) > 1 else 0.0
                # prioridad: mayor arrepentimiento; desempata la ventana más temprana
                clave = (arrep, -self.paradas[k].fin)
                if mejor_eleccion is None or clave > mejor_eleccion[0]:
                    mejor_eleccion = (clave, k, opciones[0])
            _, k, (_, v, pos) = mejor_eleccion
            rutas[v].insert(pos, k)
            pendientes.remove(k)
        return rutas

    def _mejorar(self, rutas, max_vueltas=60):
        actual = self.costo_total(rutas)
        for _ in range(max_vueltas):
            mejoro = False
            # mover una parada a otro lugar (mismo carro u otro)
            for a in range(len(rutas)):
                for i in range(len(rutas[a])):
                    k = rutas[a][i]
                    for b in range(len(rutas)):
                        for j in range(len(rutas[b]) + (0 if a == b else 1)):
                            if a == b and j == i:
                                continue
                            prueba = [r[:] for r in rutas]
                            prueba[a].pop(i)
                            prueba[b].insert(j, k)
                            c = self.costo_total(prueba)
                            if c < actual - 1e-6:
                                rutas, actual, mejoro = prueba, c, True
                                break
                        if mejoro:
                            break
                    if mejoro:
                        break
                if mejoro:
                    break
            if mejoro:
                continue
            # intercambiar dos paradas entre carros
            for a in range(len(rutas)):
                for b in range(a + 1, len(rutas)):
                    for i in range(len(rutas[a])):
                        for j in range(len(rutas[b])):
                            prueba = [r[:] for r in rutas]
                            prueba[a][i], prueba[b][j] = prueba[b][j], prueba[a][i]
                            c = self.costo_total(prueba)
                            if c < actual - 1e-6:
                                rutas, actual, mejoro = prueba, c, True
                                break
                        if mejoro:
                            break
                    if mejoro:
                        break
                if mejoro:
                    break
            if mejoro:
                continue
            # 2-opt: invertir un tramo dentro de un mismo carro
            for a in range(len(rutas)):
                r = rutas[a]
                for i in range(len(r) - 1):
                    for j in range(i + 1, len(r)):
                        prueba = [x[:] for x in rutas]
                        prueba[a][i:j + 1] = reversed(prueba[a][i:j + 1])
                        c = self.costo_total(prueba)
                        if c < actual - 1e-6:
                            rutas, actual, mejoro = prueba, c, True
                            break
                    if mejoro:
                        break
                if mejoro:
                    break
            if not mejoro:
                break
        return rutas

    def resultado(self, rutas):
        res = Resultado()
        for carro, orden in zip(self.carros, rutas):
            dur, tarde, llegadas = self.simular(carro, orden) if orden else (0.0, 0.0, [])
            km = 0.0
            previo = 0
            for k in orden:
                km += self.km[previo][k + 1]
                previo = k + 1
            if orden:
                km += self.km[previo][0]
            res.rutas.append({
                "carro": carro,
                "paradas": [{"id": self.paradas[k].id, "llegada": a_hhmm(t), "llegada_min": t,
                             "tarde": round(r)} for k, t, r in llegadas],
                "km": round(km, 1),
                "min": round(dur),
                "sale": a_hhmm(llegadas[0][1] - self.t[0][orden[0] + 1]) if orden else None,
                "regreso": a_hhmm(llegadas[0][1] - self.t[0][orden[0] + 1] + dur) if orden else None,
            })
            res.km_total += km
            res.min_total += dur
            res.tarde_total += tarde
        res.km_total = round(res.km_total, 1)
        res.min_total = round(res.min_total)
        res.tarde_total = round(res.tarde_total)
        return res

    def optimizar(self):
        if not self.paradas:
            return self.resultado([[] for _ in self.carros])
        rutas = self._insertar()
        rutas = self._mejorar(rutas)
        return self.resultado(rutas)

    def en_orden_de_captura(self):
        """Lo que pasaría sin la app: se reparten por turno y se visitan en el orden capturado."""
        rutas = [[] for _ in self.carros]
        for k in range(len(self.paradas)):
            rutas[k % len(self.carros)].append(k)
        return self.resultado(rutas)


def planear(base, paradas, carros, matriz=None):
    p = Planeador(base, paradas, carros, matriz)
    return p.optimizar(), p.en_orden_de_captura()
