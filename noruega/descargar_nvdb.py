#!/usr/bin/env python3
"""
Baja de la base de datos de carreteras de Noruega (NVDB, Statens vegvesen, licencia NLOD 2.0: «Inneholder data under
Norsk lisens for offentlige data (NLOD) gjort tilgjengelig av Statens vegvesen») los tramos de las carreteras europeas,
nacionales y provinciales (E, R, F) con sus carriles, para cruzarlos con OpenStreetMap con espana/cruzar.py (mismo
formato que los del IGN de España y la BD TOPO de Francia).

API de lectura de NVDB, versión 4 (gratis, sin clave; pide identificarse con la cabecera X-Client):
https://nvdbapiles.atlas.vegvesen.no/vegnett/api/v4/veglenkesekvenser/segmentert, por recuadros de 1° y de 1.000 en
1.000, con varias peticiones a la vez.

Carriles: «feltoversiktMetreringsretning» da los carriles respecto al sentido en que va la geometría: los impares van en
ese sentido y los pares al revés. Solo cuentan los carriles normales (solo número); los que llevan letra (K bus,
S bici, H/V carriles de giro, R reversibles…) no.
  · Con carriles en los dos sentidos → calzada única (form singleCarriageway): «lanes» = todos, como en OSM.
  · Solo en un sentido → esa calzada (rampa, glorieta, calzada de una autovía); si solo hay pares, se da la vuelta a la
    geometría para que vaya en el sentido de la circulación.
Se usan los niveles «Vegtrase og kjørebane» (calzada única, enlaces, glorietas) y «Kjørebane» (cada calzada de una vía
desdoblada); «Vegtrase» (el eje de una vía desdoblada) y «Kjørefelt» (cada carril) no, porque repetirían lo mismo.

Uso: python3 descargar_nvdb.py salida.jsonl.gz
Cada línea: {"c": [[lon, lat], …], "lanes": n, "form": "singleCarriageway" | "otra"}
"""
import concurrent.futures as cf
import gzip, json, re, sys, time, urllib.parse, urllib.request

API = "https://nvdbapiles.atlas.vegvesen.no/vegnett/api/v4/veglenkesekvenser/segmentert"
CAJA = (4.4, 57.9, 31.3, 71.3)   # Noruega continental (oeste, sur, este, norte)
PASO = 1.0
PAGINA = 1000
HILOS = 6
TIPOS = {"Enkel bilveg", "Kanalisert veg", "Rampe", "Rundkjøring"}
NIVELES = {"Vegtrase og kjørebane", "Kjørebane"}
CABECERAS = {"X-Client": "ClusterRide (https://clusterride.clusterapps.es)", "Accept": "application/json"}


def peticion(caja, inicio):
    q = {"vegsystemreferanse": "E,R,F", "srid": "4326", "antall": str(PAGINA),
         "kartutsnitt": ",".join(f"{v:.3f}" for v in caja)}
    if inicio:
        q["start"] = inicio
    url = API + "?" + urllib.parse.urlencode(q)
    ultimo = None
    for intento in range(8):
        try:
            req = urllib.request.Request(url, headers=CABECERAS)
            with urllib.request.urlopen(req, timeout=180) as r:
                return json.load(r)
        except Exception as e:  # noqa: BLE001 — el servicio a veces corta o da 5xx: se reintenta
            ultimo = e
            time.sleep(5 * (intento + 1))
    raise RuntimeError(f"No responde {caja}: {ultimo}")


def recuadro(caja):
    """Todos los tramos de un recuadro (un tramo que cruza el borde sale en los dos: se quita por su referencia)."""
    out, inicio = [], None
    while True:
        d = peticion(caja, inicio)
        objs = d.get("objekter") or []
        out.extend(objs)
        nxt = ((d.get("metadata") or {}).get("neste") or {}).get("start")
        # El servicio da como mucho 1.000 por página aunque se pidan más: se sigue mientras haya «neste».
        if not objs or not nxt or nxt == inicio:
            return out
        inicio = nxt


def coords(wkt):
    """«LINESTRING Z (lat lon z, …)» (con srid 4326 NVDB da primero la latitud) → [[lon, lat], …]."""
    m = re.search(r"\((.*)\)", wkt or "")
    if not m:
        return []
    out = []
    for p in m.group(1).split(","):
        v = p.split()
        if len(v) >= 2:
            out.append([round(float(v[1]), 6), round(float(v[0]), 6)])
    return out


def tramo(o):
    if o.get("typeVeg") not in TIPOS or o.get("detaljnivå") not in NIVELES:
        return None
    if (o.get("metadata") or {}).get("sluttdato"):
        return None                                   # ya no existe
    felt = o.get("feltoversiktMetreringsretning") or []
    nums = [int(f) for f in felt if re.fullmatch(r"\d+", f)]
    ida = sum(1 for n in nums if n % 2 == 1)
    vuelta = sum(1 for n in nums if n % 2 == 0)
    c = coords((o.get("geometri") or {}).get("wkt"))
    if len(c) < 2 or not (ida or vuelta):
        return None
    if ida and vuelta:
        return {"c": c, "lanes": ida + vuelta, "form": "singleCarriageway"}
    if vuelta:
        c = c[::-1]
    return {"c": c, "lanes": ida or vuelta, "form": "otra"}


def main():
    salida = sys.argv[1]
    cajas = []
    x = CAJA[0]
    while x < CAJA[2]:
        y = CAJA[1]
        while y < CAJA[3]:
            cajas.append((x, y, min(x + PASO, CAJA[2]), min(y + PASO, CAJA[3])))
            y += PASO
        x += PASO
    vistos, n, hechos = set(), 0, 0
    with gzip.open(salida, "wt", encoding="utf-8") as f, cf.ThreadPoolExecutor(HILOS) as ex:
        for objs in ex.map(recuadro, cajas):
            hechos += 1
            for o in objs:
                ref = o.get("referanse") or f"{o.get('veglenkesekvensid')}-{o.get('startposisjon')}-{o.get('sluttposisjon')}"
                if ref in vistos:
                    continue
                vistos.add(ref)
                t = tramo(o)
                if t:
                    f.write(json.dumps(t, separators=(",", ":")) + "\n")
                    n += 1
            if hechos % 20 == 0:
                print(f"{hechos}/{len(cajas)} recuadros, {len(vistos)} tramos, {n} con carriles", flush=True)
    print(f"Hecho: {len(vistos)} tramos, {n} con carriles", flush=True)
    if n < 10000:
        raise SystemExit("Muy pocos tramos con carriles: algo ha ido mal")


if __name__ == "__main__":
    main()
