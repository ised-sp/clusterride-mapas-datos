#!/usr/bin/env python3
"""
Baja de Digiroad (Väylävirasto, la agencia de infraestructuras de Finlandia; CC BY 4.0, «Lähde: Väylävirasto, Digiroad»)
el número de carriles de cada tramo, para cruzarlo con OpenStreetMap con espana/cruzar.py (mismo formato que los del IGN
de España, la BD TOPO de Francia y NVDB de Noruega).

OGC API Features de Väylävirasto (gratis, sin clave): colección «digiroad:dr_kaistojen_lukumaara», por recuadros y de
10.000 en 10.000, con varias peticiones a la vez.

Significado (Digiroad guarda los carriles de UN sentido y para qué sentido valen, «vaik_suunt»):
  · 1 = los dos sentidos, «arvo» carriles en cada uno → calzada única (form singleCarriageway) con 2 × arvo.
  · 2 = en el sentido de la geometría, 3 = al revés. Si un mismo tramo tiene los dos → calzada única con la suma; si
    solo tiene uno → esa calzada (form «otra»), dando la vuelta a la geometría cuando es 3.

Uso: python3 descargar_digiroad.py salida.jsonl.gz
Cada línea: {"c": [[lon, lat], …], "lanes": n, "form": "singleCarriageway" | "otra"}
"""
import concurrent.futures as cf
import gzip, json, sys, time, urllib.parse, urllib.request

API = "https://avoinapi.vaylapilvi.fi/vaylatiedot/ogc/features/v1/collections/digiroad:dr_kaistojen_lukumaara/items"
CAJA = (19.0, 59.6, 31.7, 70.2)   # Finlandia con Åland (oeste, sur, este, norte)
PASO_X, PASO_Y = 1.0, 0.5
PAGINA = 10000
HILOS = 6


def pedir(url):
    ultimo = None
    for intento in range(8):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "ClusterRide (https://clusterride.clusterapps.es)"})
            with urllib.request.urlopen(req, timeout=240) as r:
                return json.load(r)
        except Exception as e:  # noqa: BLE001 — el servicio a veces corta o da 5xx: se reintenta
            ultimo = e
            time.sleep(5 * (intento + 1))
    raise RuntimeError(f"No responde {url}: {ultimo}")


def recuadro(caja):
    q = {"f": "json", "limit": str(PAGINA), "bbox": ",".join(f"{v:.3f}" for v in caja)}
    url = API + "?" + urllib.parse.urlencode(q)
    out, vistas = [], 0
    while url and vistas < 200:
        d = pedir(url)
        fs = d.get("features") or []
        out.extend(fs)
        vistas += 1
        nxt = [l.get("href") for l in (d.get("links") or []) if l.get("rel") == "next"]
        url = nxt[0] if nxt and fs else None
    return out


def main():
    salida = sys.argv[1]
    cajas = []
    x = CAJA[0]
    while x < CAJA[2]:
        y = CAJA[1]
        while y < CAJA[3]:
            cajas.append((x, y, min(x + PASO_X, CAJA[2]), min(y + PASO_Y, CAJA[3])))
            y += PASO_Y
        x += PASO_X
    # Por tramo (enlace + trozo): los sentidos que tiene y su geometría.
    tramos, hechos = {}, 0
    with cf.ThreadPoolExecutor(HILOS) as ex:
        for fs in ex.map(recuadro, cajas):
            hechos += 1
            for f in fs:
                p = f.get("properties") or {}
                g = f.get("geometry") or {}
                if g.get("type") != "LineString" or not p.get("arvo"):
                    continue
                clave = (p.get("link_id"), p.get("alku_m"), p.get("loppu_m"))
                t = tramos.setdefault(clave, {"c": [[round(c[0], 6), round(c[1], 6)] for c in g["coordinates"]], "s": {}})
                t["s"][int(p.get("vaik_suunt") or 1)] = int(p["arvo"])
            if hechos % 20 == 0:
                print(f"{hechos}/{len(cajas)} recuadros, {len(tramos)} tramos", flush=True)
    n = 0
    with gzip.open(salida, "wt", encoding="utf-8") as out:
        for t in tramos.values():
            s, c = t["s"], t["c"]
            if len(c) < 2:
                continue
            if 1 in s:
                r = {"c": c, "lanes": 2 * s[1], "form": "singleCarriageway"}
            elif 2 in s and 3 in s:
                r = {"c": c, "lanes": s[2] + s[3], "form": "singleCarriageway"}
            elif 2 in s:
                r = {"c": c, "lanes": s[2], "form": "otra"}
            else:
                r = {"c": c[::-1], "lanes": s[3], "form": "otra"}
            out.write(json.dumps(r, separators=(",", ":")) + "\n")
            n += 1
    print(f"Hecho: {n} tramos con carriles", flush=True)
    if n < 10000:
        raise SystemExit("Muy pocos tramos con carriles: algo ha ido mal")


if __name__ == "__main__":
    main()
