#!/usr/bin/env python3
"""
Carriles de Suecia de NVDB (Trafikverket, Lastkajen, licencia CC0 1.0) para cruzarlos con OpenStreetMap con
espana/cruzar.py (mismo formato que los del IGN de España, la BD TOPO de Francia, NVDB de Noruega y Digiroad).

Entrada: los GeoPackage de Lastkajen (uno por län o el de toda Suecia, en ZIP o sueltos; SWEREF 99 TM) con la capa
«NVDB_DK_O_105_Antal_korfalt2» (Antal körfält 2): por tramo, «Korfalt_i_vagens_framriktning» y «…_bakriktning» con los
carriles de cada sentido separados por «;» (K1;K2…), y DIRECTION («Med» o «Mot») = si el dato va en el sentido de la
geometría o al revés.
Cuentan los carriles normales y de adelantamiento (K, R, P); los de incorporación, salida o giro (A, V, H…) no.
  · Con carriles en los dos sentidos → calzada única («lanes» = todos, como en OSM).
  · Solo en un sentido → esa calzada (rampa, glorieta, calzada de una autovía); la geometría se pone en el sentido de la
    circulación.
Sentido: «framriktning» es el sentido de la geometría si DIRECTION = «Med» y el contrario si es «Mot»; con
FRAM_INVERTIDO=1 al revés (para comprobar cuál casa con OpenStreetMap).

Uso: python3 convertir_lastkajen.py salida.jsonl.gz entrada1.zip [entrada2.gpkg …]
Cada línea: {"c": [[lon, lat], …], "lanes": n, "form": "singleCarriageway" | "otra"}
"""
import gzip, json, os, sqlite3, struct, sys, tempfile, zipfile

from pyproj import Transformer

CAPA = "NVDB_DK_O_105_Antal_korfalt2"
CUENTAN = {"K", "R", "P"}
INVERTIR = os.environ.get("FRAM_INVERTIDO") == "1"
A_WGS = Transformer.from_crs("EPSG:3006", "EPSG:4326", always_xy=True)


def carriles(v):
    return sum(1 for x in (v or "").split(";") if x.strip()[:1] in CUENTAN)


def wkb_lineas(b):
    """Geometría de GeoPackage (cabecera GP + WKB) → lista de líneas [(x, y), …]; admite Z/M y multilíneas."""
    if b is None or b[:2] != b"GP":
        return []
    flags = b[3]
    env = (flags >> 1) & 7
    off = 8 + {0: 0, 1: 32, 2: 48, 3: 48, 4: 64}.get(env, 0)
    out = []

    def leer(p):
        bo = "<" if b[p] == 1 else ">"
        t = struct.unpack(bo + "I", b[p + 1:p + 5])[0]
        p += 5
        base, dims = t % 1000, 2 + (1 if t // 1000 in (1, 2) else 0) + (1 if t // 1000 == 3 else 0)
        if t & 0x80000000:
            base, dims = t & 0xFFFF, 2 + (1 if t & 0x80000000 else 0) + (1 if t & 0x40000000 else 0)
        if base == 2:
            n = struct.unpack(bo + "I", b[p:p + 4])[0]
            p += 4
            pts = []
            for _ in range(n):
                x, y = struct.unpack(bo + "dd", b[p:p + 16])
                pts.append((x, y))
                p += 8 * dims
            out.append(pts)
        elif base == 5:
            n = struct.unpack(bo + "I", b[p:p + 4])[0]
            p += 4
            for _ in range(n):
                p = leer(p)
        else:
            raise ValueError(f"tipo de geometría {t}")
        return p

    leer(off)
    return out


def tramos(gpkg):
    c = sqlite3.connect(gpkg)
    if not c.execute("select 1 from gpkg_contents where table_name = ?", (CAPA,)).fetchone():
        print(f"{gpkg}: sin la capa {CAPA}", file=sys.stderr)
        return
    for elem, shape, direction, bak, fram in c.execute(
            f'select ELEMENT_ID, SHAPE, DIRECTION, Korfalt_i_vagens_bakriktning, Korfalt_i_vagens_framriktning from "{CAPA}"'):
        f, r = carriles(fram), carriles(bak)
        if f + r == 0:
            continue
        a_favor = (direction != "Mot") != INVERTIR   # «fram» va en el sentido de la geometría
        for linea in wkb_lineas(shape):
            if len(linea) < 2:
                continue
            ll = [[round(lon, 6), round(lat, 6)] for lon, lat in A_WGS.itransform(linea)]
            if f and r:
                yield elem, {"c": ll, "lanes": f + r, "form": "singleCarriageway"}
            else:
                # Un solo sentido: la geometría, en el sentido de la circulación.
                sentido_geom = (f > 0) == a_favor
                yield elem, {"c": ll if sentido_geom else ll[::-1], "lanes": f or r, "form": "otra"}


def entradas(rutas, tmp):
    for ruta in rutas:
        if ruta.lower().endswith(".zip"):
            with zipfile.ZipFile(ruta) as z:
                for n in z.namelist():
                    if n.lower().endswith(".gpkg"):
                        z.extract(n, tmp)
                        p = os.path.join(tmp, n)
                        yield p
                        os.remove(p)
        else:
            yield ruta


def main():
    salida, rutas = sys.argv[1], sys.argv[2:]
    vistos, n = set(), 0
    with tempfile.TemporaryDirectory() as tmp, gzip.open(salida, "wt", encoding="utf-8") as out:
        for gpkg in entradas(rutas, tmp):
            for elem, t in tramos(gpkg):
                clave = (elem, t["c"][0][0], t["c"][0][1], t["c"][-1][0], t["c"][-1][1])
                if clave in vistos:   # un tramo en el borde de dos län sale en los dos
                    continue
                vistos.add(clave)
                out.write(json.dumps(t, separators=(",", ":")) + "\n")
                n += 1
            print(f"{os.path.basename(gpkg)}: {n} tramos en total", file=sys.stderr)
    print(f"{n} tramos", file=sys.stderr)


if __name__ == "__main__":
    main()
