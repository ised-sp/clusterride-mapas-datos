#!/usr/bin/env python3
"""
Carriles de Austria de la GIP (Graphenintegrations-Plattform, gip.gv.at, OGD, CC BY 4.0: «Datenquelle: gip.gv.at»)
para cruzarlos con OpenStreetMap con espana/cruzar.py (mismo formato que España, Francia, Noruega, Finlandia y Suecia).

Entrada: el GeoPackage de la red básica (B_gip_network_ogd.zip → gip_network_ogd.gpkg, formato GIP2.0, WGS 84), capa
LINK: «lanes_tow_max» (carriles en el sentido de la geometría), «lanes_bkw_max» (en contra; -1 = no se sabe, 0 =
ninguno) y «oneway_car» (1 = solo a favor de la geometría, 0 = solo en contra, 2 = los dos, -1 = sin coches).
  · Con carriles en los dos sentidos → calzada única («lanes» = todos, como en OSM).
  · Solo en un sentido → esa calzada (rampa, glorieta, calzada de una autovía); la geometría se pone en el sentido de
    la circulación.

Uso: python3 convertir_gip.py salida.jsonl.gz gip_network_ogd.gpkg
Cada línea: {"c": [[lon, lat], …], "lanes": n, "form": "singleCarriageway" | "otra"}
"""
import gzip, json, os, sqlite3, sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "suecia"))
from convertir_lastkajen import wkb_lineas  # noqa: E402  (misma lectura de geometrías de GeoPackage)


def main():
    salida, gpkg = sys.argv[1], sys.argv[2]
    c = sqlite3.connect(gpkg)
    n = saltados = 0
    with gzip.open(salida, "wt", encoding="utf-8") as out:
        for geom, tow, bkw, ow in c.execute(
                'select geom, lanes_tow_max, lanes_bkw_max, oneway_car from "LINK" '
                "where oneway_car >= 0 and (lanes_tow_max > 0 or lanes_bkw_max > 0)"):
            tow = tow if (tow or 0) > 0 and ow in (1, 2) else 0
            bkw = bkw if (bkw or 0) > 0 and ow in (0, 2) else 0
            if tow + bkw == 0:
                saltados += 1
                continue
            for linea in wkb_lineas(geom):
                if len(linea) < 2:
                    continue
                ll = [[round(x, 6), round(y, 6)] for x, y in linea]
                if tow and bkw:
                    t = {"c": ll, "lanes": tow + bkw, "form": "singleCarriageway"}
                elif tow:
                    t = {"c": ll, "lanes": tow, "form": "otra"}
                else:
                    t = {"c": ll[::-1], "lanes": bkw, "form": "otra"}
                out.write(json.dumps(t, separators=(",", ":")) + "\n")
                n += 1
    print(f"{n} tramos con carriles ({saltados} sin sentido válido)")


if __name__ == "__main__":
    main()
