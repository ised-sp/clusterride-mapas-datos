#!/usr/bin/env python3
"""
Baja de la BD TOPO del IGN de Francia (Licence Ouverte 2.0, «IGN – BD TOPO®») los tramos de carretera con su número de
carriles, para cruzarlos con OpenStreetMap con espana/cruzar.py (mismo formato que los del IGN de España).

Servicio WFS de la Géoplateforme (data.geopf.fr), capa BDTOPO_V3:troncon_de_route, solo las vías de importancia 1 a 4
(autopistas, nacionales, departamentales principales y de enlace: unos 3,8 millones de tramos), por recuadros de 0,5°
y de 5.000 en 5.000 (el máximo del servicio), con varias peticiones a la vez.

Significado de los carriles (igual que en el de España):
  · «Route à 1 chaussée» de doble sentido → calzada única: «nombre_de_voies» son los de toda la vía (form
    singleCarriageway), como «lanes» de OSM en una vía de doble sentido.
  · Lo demás (2 chaussées, tipo autopista, enlaces, glorietas, calles de un sentido) → los de esa calzada.
  · Los tramos «Sens inverse» se dan la vuelta para que la geometría vaya en el sentido de la circulación.

Uso: python3 descargar_bdtopo.py salida.jsonl.gz
Cada línea: {"c": [[lon, lat], …], "lanes": n, "form": "singleCarriageway" | "otra"}
"""
import concurrent.futures as cf
import gzip, json, sys, time, urllib.parse, urllib.request

WFS = "https://data.geopf.fr/wfs/ows"
CAPA = "BDTOPO_V3:troncon_de_route"
CAJA = (-5.2, 41.3, 9.6, 51.1)   # Francia metropolitana con Córcega (oeste, sur, este, norte)
PASO = 0.5
PAGINA = 5000
HILOS = 10


def peticion(oeste, sur, este, norte, inicio):
    cql = (f"importance IN ('1','2','3','4') AND nombre_de_voies > 0 AND "
           f"BBOX(geometrie,{oeste},{sur},{este},{norte},'EPSG:4326')")
    q = {"SERVICE": "WFS", "VERSION": "2.0.0", "REQUEST": "GetFeature", "TYPENAMES": CAPA,
         "OUTPUTFORMAT": "application/json", "SRSNAME": "EPSG:4326", "COUNT": str(PAGINA), "STARTINDEX": str(inicio),
         "SORTBY": "cleabs", "PROPERTYNAME": "cleabs,geometrie,nature,nombre_de_voies,sens_de_circulation",
         "CQL_FILTER": cql}
    url = WFS + "?" + urllib.parse.urlencode(q)
    for intento in range(8):
        try:
            with urllib.request.urlopen(url, timeout=180) as r:
                return json.load(r)
        except Exception as e:  # noqa: BLE001 — el servicio a veces corta o da 5xx: se reintenta
            time.sleep(5 * (intento + 1))
            ultimo = e
    raise RuntimeError(f"No responde {oeste},{sur}: {ultimo}")


def recuadro(caja):
    """Todas las páginas de un recuadro. Un tramo que cruza el borde sale en los dos: se quita por su «cleabs»."""
    oeste, sur, este, norte = caja
    feats, inicio = [], 0
    while True:
        d = peticion(oeste, sur, este, norte, inicio)
        fs = d.get("features") or []
        feats.extend(fs)
        if len(fs) < PAGINA:
            return feats
        inicio += PAGINA


def linea(f):
    p = f["properties"]
    g = f.get("geometry") or {}
    if g.get("type") == "LineString":
        partes = [g["coordinates"]]
    elif g.get("type") == "MultiLineString":
        partes = g["coordinates"]
    else:
        return []
    sentido = p.get("sens_de_circulation") or ""
    unica = p.get("nature") == "Route à 1 chaussée" and sentido == "Double sens"
    out = []
    for c in partes:
        c = [[round(x[0], 6), round(x[1], 6)] for x in c]
        if len(c) < 2:
            continue
        if sentido == "Sens inverse":
            c = c[::-1]
        out.append({"c": c, "lanes": int(p["nombre_de_voies"]), "form": "singleCarriageway" if unica else "otra"})
    return out


def main(salida):
    cajas = []
    x = CAJA[0]
    while x < CAJA[2]:
        y = CAJA[1]
        while y < CAJA[3]:
            cajas.append((round(x, 3), round(y, 3), round(min(x + PASO, CAJA[2]), 3), round(min(y + PASO, CAJA[3]), 3)))
            y += PASO
        x += PASO
    vistos, n, t0 = set(), 0, time.time()
    with gzip.open(salida, "wt", encoding="utf-8") as out, cf.ThreadPoolExecutor(HILOS) as ex:
        for i, feats in enumerate(ex.map(recuadro, cajas), 1):
            for f in feats:
                k = f["properties"].get("cleabs") or f.get("id")
                if k in vistos:
                    continue
                vistos.add(k)
                for l in linea(f):
                    out.write(json.dumps(l, separators=(",", ":")) + "\n")
                    n += 1
            if i % 20 == 0 or i == len(cajas):
                print(f"[{i}/{len(cajas)}] {len(vistos)} tramos · {round(time.time() - t0)} s", flush=True)
    print(f"Listo: {len(vistos)} tramos de la BD TOPO, {n} líneas.")
    if len(vistos) < 1_000_000:
        sys.exit("Muy pocos tramos: el servicio no ha respondido bien.")


if __name__ == "__main__":
    main(sys.argv[1])
