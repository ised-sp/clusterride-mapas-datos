#!/bin/bash
# Eslovaquia: tabla de localización TMC LT SK v5.0 (Slovenská správa ciest) en el servidor Plesk. Las incidencias de la
# SSC vienen casi todas solo con códigos Alert-C; la función trafico-europa las sitúa con esta tabla. La tabla tiene
# derechos de la SSC (protocolo de aceptación del 21/12/2026): se usa solo aquí y NO se cede a terceros. Este script no
# lleva datos: lee el zip que manda la SSC, que solo se queda en /opt/eslovaquia (700), y deja la tabla reducida
# (código → coordenadas y carretera) en la misma carpeta privada que las incidencias (sk-<token>/ltsk.json.gz).
# Uso: subir «ltsk50.zip» (el del correo de la SSC) a /var/www/vhosts/clusterapps.es/ con el Gestor de archivos de
# Plesk y
#   curl -fsSL https://raw.githubusercontent.com/ised-sp/clusterride-mapas-datos/main/servidor/eslovaquia-tabla.sh | bash
set -e
D=${SK_DIR:-/opt/eslovaquia}
DATOS=${SK_DATOS:-/opt/clusterride-mapas/datos}
BUSCAR=${SK_BUSCAR:-/var/www/vhosts/clusterapps.es /root /tmp}
if [ ! -s "$D/token" ]; then
  echo "Falta la instalación de las incidencias de Eslovaquia ($D/token). Lanza antes eslovaquia-instalar.sh."
  exit 1
fi
O="$DATOS/sk-$(cat "$D/token")"
mkdir -p "$D" "$O"; chmod 700 "$D"

Z=$(find $BUSCAR -maxdepth 4 -type f -iname "ltsk50*.zip" ! -iname "*contrib*" 2>/dev/null | head -1 || true)
if [ -n "$Z" ]; then
  echo "Tabla encontrada: $Z"
  mv "$Z" "$D/ltsk50.zip"
fi
# El otro zip («ltsk50_contrib», formatos ESRI/KML) no hace falta: se guarda aparte, también privado.
C=$(find $BUSCAR -maxdepth 4 -type f -iname "ltsk50_contrib*.zip" 2>/dev/null | head -1 || true)
if [ -n "$C" ]; then mv "$C" "$D/ltsk50_contrib.zip"; fi
if [ ! -f "$D/ltsk50.zip" ]; then
  echo "No encuentro la tabla. Sube «ltsk50.zip» a /var/www/vhosts/clusterapps.es/ con el Gestor de archivos de Plesk"
  echo "y vuelve a lanzar esto."
  exit 1
fi
chmod 600 "$D"/ltsk50*.zip

cat > "$D/tabla.py" <<'P'
import csv, gzip, io, json, re, sys, zipfile
d = sys.argv[1]
z = zipfile.ZipFile(d + "/ltsk50.zip")
def rd(name):
    n = [x for x in z.namelist() if x.upper().endswith("/" + name) or x.upper() == name][0]
    return list(csv.DictReader(io.TextIOWrapper(z.open(n), encoding="utf-8-sig"), delimiter=";"))
roads = {r["LCD"]: r["ROADNUMBER"] for r in rd("ROADS.DAT")}
for s in rd("SEGMENTS.DAT"): roads.setdefault(s["LCD"], s["ROADNUMBER"])
p = {}
for r in rd("POINTS.DAT"):
    try: x, y = int(r["XCOORD"]) / 1e5, int(r["YCOORD"]) / 1e5
    except ValueError: continue
    rn = roads.get(r["ROA_LCD"], "") or roads.get(r["SEG_LCD"], "")
    p[r["LCD"]] = [x, y, rn] if rn else [x, y]
ver = rd("LOCATIONDATASETS.DAT")[0]["VERSION"]
with gzip.open(sys.argv[2] + "/ltsk.json.gz.tmp", "wt", encoding="utf-8") as f:
    json.dump({"cid": 47, "tabcd": 51, "version": ver, "p": p}, f, separators=(",", ":"))
print(f"Tabla LT SK {ver}: {len(p)} puntos")
# Comprobación con las incidencias que ya hay: cuántos códigos Alert-C se encuentran en la tabla.
try:
    x = gzip.open(sys.argv[2] + "/situation.xml.gz", "rt", encoding="utf-8", errors="replace").read()
except OSError:
    x = ""
codes = re.findall(r"<(?:\w+:)?specificLocation[^>]*>\s*(\d+)\s*<", x)
recs = len(re.findall(r"<(?:\w+:)?situationRecord[\s>]", x))
hit = sum(1 for c in codes if c in p)
print(f"Incidencias de ahora: {recs} registros, {len(codes)} códigos Alert-C, {hit} encontrados en la tabla")
m = re.search(r"<(?:\w+:)?groupOfLocations.*?</(?:\w+:)?groupOfLocations>", x, re.S)
if m:
    print("Ejemplo de localización (para comprobar el formato):")
    print(re.sub(r"\s+", " ", m.group(0))[:1200])
P
if command -v python3 >/dev/null; then
  python3 -I "$D/tabla.py" "$D" "$O"
else
  docker run --rm -v "$D:$D" -v "$O:$O" python:3.12-slim python -I "$D/tabla.py" "$D" "$O"
fi
mv "$O/ltsk.json.gz.tmp" "$O/ltsk.json.gz"
chmod 644 "$O/ltsk.json.gz"
echo "Listo: la función trafico-europa la lee de la misma carpeta que las incidencias (sk-…/ltsk.json.gz)."
