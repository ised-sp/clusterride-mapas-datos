#!/usr/bin/env python3
"""
Todos los radares para ClusterRide en un solo fichero (radares.json), con su tipo.

Fuentes (todas abiertas):
  - DGT, Punto de Acceso Nacional: radares fijos y de tramo (DATEX II).
  - Servei Català de Trànsit: radares fijos y de tramo de Cataluña, y radares en remolque (TXT, UTM 31N ETRS89).
  - Ayuntamiento de Madrid: radares fijos y de tramo (CSV, CC BY 4.0).
  - OpenStreetMap (© colaboradores de OpenStreetMap, ODbL): highway=speed_camera y relaciones type=enforcement
    (maxspeed, average_speed = tramo, traffic_signals = semáforo) de los países de Europa, sacados de los pbf de Geofabrik
    con osmium (el flujo los deja en OSM_OPL; Overpass se probó y sus servidores públicos no daban abasto).

Salida: {"generated", "counts", "cameras": [[id, kind, lon, lat, end_lon, end_lat, road, direction, max_speed, src], …]}
  kind: fijo | tramo | semaforo | remolque.   direction: rumbo en grados (texto) si se sabe, para avisar solo en ese sentido.
Lo oficial manda: un radar de OpenStreetMap a menos de 150 m de uno oficial del mismo tipo no se repite.

Uso: python3 radares.py salida.json [carpeta-de-entrada]   (con carpeta, no baja nada: lee dgt.xml, sct.txt, sct-remolc.txt,
madrid.csv y osm.opl de ahí; para probar)
"""
import csv, io, json, math, os, re, sys, time, urllib.parse, urllib.request
import xml.etree.ElementTree as ET

UA = "ClusterRide/1.0 (https://clusterride.clusterapps.es; radares)"
DGT = "https://nap.dgt.es/datex2/dgt/PredefinedLocationsPublication/radares/content.xml"
SCT = "https://transit.gencat.cat/web/.content/documents/seguretat_viaria/radars.txt"
SCT_REMOLC = "https://transit.gencat.cat/web/.content/documents/seguretat_viaria/radars-remolc.txt"
MADRID = ("https://datos.madrid.es/dataset/300049-0-radares-fijos-moviles/resource/300049-1-radares-fijos-moviles-csv/"
          "download/300049-1-radares-fijos-moviles-csv.csv")


def get(url, data=None, tries=3, timeout=300):
    for i in range(tries):
        try:
            req = urllib.request.Request(url, data=data, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read()
        except Exception as e:  # noqa: BLE001
            print(f"  {url[:70]}… intento {i + 1}: {e}", flush=True)
            time.sleep(10 * (i + 1))
    return None


def bearing(lon1, lat1, lon2, lat2):
    y = math.sin(math.radians(lon2 - lon1)) * math.cos(math.radians(lat2))
    x = (math.cos(math.radians(lat1)) * math.sin(math.radians(lat2))
         - math.sin(math.radians(lat1)) * math.cos(math.radians(lat2)) * math.cos(math.radians(lon2 - lon1)))
    return (math.degrees(math.atan2(y, x)) + 360) % 360


def meters(lon1, lat1, lon2, lat2):
    k = math.cos(math.radians((lat1 + lat2) / 2))
    return math.hypot((lon2 - lon1) * 111320 * k, (lat2 - lat1) * 110540)


def cam(id_, kind, lon, lat, src, elon=None, elat=None, road=None, direction=None, vmax=None):
    return {"id": id_, "kind": kind, "lon": round(lon, 6), "lat": round(lat, 6),
            "elon": None if elon is None else round(elon, 6), "elat": None if elat is None else round(elat, 6),
            "road": (road or None) and str(road)[:80], "dir": direction, "vmax": vmax, "src": src}


# ---------------------------------------------------------------- DGT
def dgt(raw):
    out = []
    root = ET.fromstring(raw)
    ns = {"d": "http://datex2.eu/schema/1_0/1_0"}
    xsi = "{http://www.w3.org/2001/XMLSchema-instance}type"
    for loc in root.iter("{http://datex2.eu/schema/1_0/1_0}predefinedLocation"):
        lid = loc.get("id")
        inner = loc.find("d:predefinedLocation", ns)
        if not lid or inner is None:
            continue

        def pt(path):
            p = inner.find(path, ns)
            if p is None:
                return None
            try:
                return float(p.find("d:longitude", ns).text), float(p.find("d:latitude", ns).text)
            except (AttributeError, TypeError, ValueError):
                return None

        road = None
        for n in inner.iter("{http://datex2.eu/schema/1_0/1_0}name"):
            if (n.findtext("d:tpegDescriptorType", "", ns) or "") == "linkName":
                road = n.findtext("d:descriptor/d:value", None, ns)
                break
        road = inner.findtext(".//d:roadNumber", None, ns) or road
        if "Linear" in (inner.get(xsi) or ""):
            a = pt("d:tpeglinearLocation/d:from/d:pointCoordinates")
            b = pt("d:tpeglinearLocation/d:to/d:pointCoordinates")
            if a and b:
                out.append(cam("dgt:" + lid, "tramo", a[0], a[1], "dgt", b[0], b[1], road,
                               str(round(bearing(a[0], a[1], b[0], b[1])))))
            elif a or b:
                p = a or b
                out.append(cam("dgt:" + lid, "fijo", p[0], p[1], "dgt", road=road))
        else:
            p = pt("d:tpegpointLocation/d:point/d:pointCoordinates")
            if p:
                out.append(cam("dgt:" + lid, "fijo", p[0], p[1], "dgt", road=road))
    return out


# ---------------------------------------------------------------- Cataluña (SCT)
def utm31(x, y):
    from pyproj import Transformer
    t = utm31.t = getattr(utm31, "t", None) or Transformer.from_crs("EPSG:25831", "EPSG:4326", always_xy=True)
    return t.transform(x, y)


def num(s):
    return float(s.replace(",", "."))


def fit(v, lo, hi):
    """Coordenada con la coma perdida en el fichero (460110597 = 460110,597): se divide por 10 hasta que cae en su rango."""
    while v > hi:
        v /= 10
    return v if lo < v < hi else None


def sct_rows(raw):
    text = raw.decode("latin-1")
    rows = []
    for line in text.splitlines():
        if "\t" in line:
            p = [x.strip() for x in line.split("\t")]
        else:
            m = re.match(r"^\s*(\S+)\s+(.+?)\s+(\d{2,3})\s+([\d.,]+)\s+([\d.,]+)\s*$", line)
            p = list(m.groups()) if m else []
        if len(p) < 5 or p[0].lower() == "via":
            continue
        if not re.search(r"[.,]", p[3]) and len(p[3]) != 8 and len(p[3]) > 6:
            # X sin coma: con 8 cifras es 123456,78; con 9 son dos Y sin la X (C-59, N-2): no se puede situar
            print("  SCT sin coordenadas válidas, se salta:", line.strip(), flush=True)
            continue
        try:
            x, y, v = num(p[3]), num(p[4]), int(num(p[2]))
        except ValueError:
            continue
        if not re.search(r"[.,]", p[3]) and len(p[3]) == 8:
            x /= 100
        if 3_200_000 < x < 3_600_000:  # errata del fichero: 3401992 en vez de 401992
            x -= 3_000_000
        x, y = fit(x, 250_000, 560_000), fit(y, 4_480_000, 4_760_000)
        if x is None or y is None:
            print("  SCT fuera de Cataluña, se salta:", line.strip(), flush=True)
            continue
        lon, lat = utm31(x, y)
        rows.append((p[0], re.sub(r"\s+", "", p[1]), v, lon, lat))
    return rows


def pk_range(pk):
    m = re.match(r"^([\d.,]+)-([\d.,]+)$", pk)
    return (num(m.group(1)), num(m.group(2))) if m else None


def sct(raw, remolc):
    out = []
    rows = sct_rows(raw)
    tramos = [(road, pk_range(pk), lon, lat) for road, pk, v, lon, lat in rows if pk_range(pk)]
    for road, pk, v, lon, lat in rows:
        r = pk_range(pk)
        if r:
            a, b = r
            # el de vuelta empieza más o menos donde acaba este (los PK no siempre cuadran: 501,5-506,5 y 506,3-501,5)
            back = sorted((abs(t[1][0] - b) + abs(t[1][1] - a), i) for i, t in enumerate(tramos)
                          if t[0] == road and t[1] != (a, b) and abs(t[1][0] - b) < 1.5 and abs(t[1][1] - a) < 1.5)
            if back:
                e = tramos[back[0][1]]
                out.append(cam(f"sct:{road}:{pk}", "tramo", lon, lat, "sct", e[2], e[3], road,
                               str(round(bearing(lon, lat, e[2], e[3]))), v))
            else:
                out.append(cam(f"sct:{road}:{pk}", "tramo", lon, lat, "sct", road=road, vmax=v))
        else:
            out.append(cam(f"sct:{road}:{pk}", "fijo", lon, lat, "sct", road=road, vmax=v))
    for road, pk, v, lon, lat in sct_rows(remolc):
        out.append(cam(f"sct-remolc:{road}:{pk}", "remolque", lon, lat, "sct", road=road, vmax=v))
    return out


# ---------------------------------------------------------------- Madrid
def madrid(raw):
    out = []
    text = raw.decode("utf-8-sig", errors="replace")
    rd = csv.reader(io.StringIO(text), delimiter=";")
    head = None
    for r in rd:
        if head is None:
            head = [h.strip().lower() for h in r]
            continue
        if len(r) < len(head) - 1:
            continue
        d = dict(zip(head, r))

        def f(k):
            try:
                return float(d.get(k, "").replace(",", "."))
            except ValueError:
                return None

        lon, lat = f("longitud"), f("latitud")
        slon, slat = f("longitud inicio tramo"), f("latitud inicio tramo")
        tipo = (d.get("tipo") or "").lower()
        try:
            v = int(float((d.get("velocidad límite") or d.get("velocidad limite") or "").replace(",", ".")))
        except ValueError:
            v = None
        road = d.get("carretara o vial") or d.get("carretera o vial")
        n = (d.get(head[0]) or "").strip()
        if "tramo" in tipo:
            if slon and slat and lon and lat:
                out.append(cam(f"madrid:{n}", "tramo", slon, slat, "madrid", lon, lat, road,
                               str(round(bearing(slon, slat, lon, lat))), v))
            elif lon and lat:
                out.append(cam(f"madrid:{n}", "fijo", lon, lat, "madrid", road=road, vmax=v))
        elif lon and lat:
            out.append(cam(f"madrid:{n}", "fijo", lon, lat, "madrid", road=road, vmax=v))
    return out


# ---------------------------------------------------------------- OpenStreetMap
CARD = {"N": 0, "NNE": 22.5, "NE": 45, "ENE": 67.5, "E": 90, "ESE": 112.5, "SE": 135, "SSE": 157.5, "S": 180,
        "SSW": 202.5, "SW": 225, "WSW": 247.5, "W": 270, "WNW": 292.5, "NW": 315, "NNW": 337.5}


def osm_dir(v):
    if not v:
        return None
    v = v.strip().upper()
    if re.match(r"^\d{1,3}(\.\d+)?$", v):
        return str(round(float(v)) % 360)
    if v in CARD:
        return str(round(CARD[v]))
    return None


def speed(v):
    if v and re.match(r"^\d{1,3}$", v.strip()) and 5 <= int(v) <= 200:
        return int(v)
    return None


def opl_tags(t):
    def un(v):  # %XX% de OPL
        return re.sub(r"%([0-9a-fA-F]+)%", lambda m: chr(int(m.group(1), 16)), v)
    out = {}
    for kv in t.split(","):
        if "=" in kv:
            k, v = kv.split("=", 1)
            out[un(k)] = un(v)
    return out


def read_opl(path):
    """Lo filtrado de los pbf de Geofabrik (osmium tags-filter … -f opl): nodos y relaciones como los da Overpass."""
    elements = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            parts = line.rstrip("\n").split(" ")
            if not parts or not parts[0]:
                continue
            kind, oid = parts[0][0], int(parts[0][1:])
            fields = {p[0]: p[1:] for p in parts[1:] if p}
            tags = opl_tags(fields.get("T", "")) if fields.get("T") else {}
            if kind == "n":
                try:
                    elements.append({"type": "node", "id": oid, "lon": float(fields["x"]), "lat": float(fields["y"]), "tags": tags})
                except (KeyError, ValueError):
                    pass
            elif kind == "r":
                mem = []
                for m in (fields.get("M") or "").split(","):
                    if not m or "@" not in m:
                        continue
                    ref, role = m.split("@", 1)
                    mem.append({"type": {"n": "node", "w": "way", "r": "relation"}[ref[0]], "ref": int(ref[1:]), "role": role})
                elements.append({"type": "relation", "id": oid, "tags": tags, "members": mem})
    return {"elements": elements}


def osm(data):
    nodes, rels = {}, []
    for e in data.get("elements", []):
        if e["type"] == "node":
            nodes[e["id"]] = e
        elif e["type"] == "relation":
            rels.append(e)
    out, used = [], set()
    for r in rels:
        t = r.get("tags", {})
        enf = (t.get("enforcement") or "").lower()
        kind = {"maxspeed": "fijo", "average_speed": "tramo", "traffic_signals": "semaforo"}.get(enf)
        if not kind:
            continue
        mem = r.get("members", [])
        dev = [nodes[m["ref"]] for m in mem if m["type"] == "node" and m.get("role") == "device" and m["ref"] in nodes]
        frm = [nodes[m["ref"]] for m in mem if m["type"] == "node" and m.get("role") == "from" and m["ref"] in nodes]
        to = [nodes[m["ref"]] for m in mem if m["type"] == "node" and m.get("role") == "to" and m["ref"] in nodes]
        vmax = speed(t.get("maxspeed"))
        road = t.get("ref") or t.get("name")
        if kind == "tramo" and frm and to:
            a, b = frm[0], to[0]
            out.append(cam(f"osm:r{r['id']}", "tramo", a["lon"], a["lat"], "osm", b["lon"], b["lat"], road,
                           str(round(bearing(a["lon"], a["lat"], b["lon"], b["lat"]))), vmax))
            for d in dev:
                used.add(d["id"])
            continue
        for d in dev:
            dt = d.get("tags", {})
            dirn = osm_dir(dt.get("direction") or dt.get("camera:direction"))
            if not dirn and to:
                dirn = str(round(bearing(d["lon"], d["lat"], to[0]["lon"], to[0]["lat"])))
            k = "fijo" if kind == "tramo" else kind
            out.append(cam(f"osm:{d['id']}", k, d["lon"], d["lat"], "osm", road=road or dt.get("ref"), direction=dirn,
                           vmax=None if k == "semaforo" else (vmax or speed(dt.get("maxspeed")))))
            used.add(d["id"])
    for n in nodes.values():
        t = n.get("tags", {})
        if n["id"] in used or t.get("highway") != "speed_camera":
            continue
        out.append(cam(f"osm:{n['id']}", "fijo", n["lon"], n["lat"], "osm", road=t.get("ref"),
                       direction=osm_dir(t.get("direction") or t.get("camera:direction")), vmax=speed(t.get("maxspeed"))))
    return out


# ---------------------------------------------------------------- sentido por la carretera
ROUTER = os.environ.get("ROUTER", "https://clusterride.clusterapps.es/navegacion")


def orient(cams, batch=100):
    """Pone `dir` (rumbo de la calzada) solo a los radares que están en una calzada de un sentido; None en las de dos."""
    done = oneway = twoway = far = 0
    # Por zonas pequeñas: el servidor de rutas manda cada petición a la zona de Europa que contiene todos sus puntos.
    cams = sorted(cams, key=lambda c: (round(c["lat"] * 2), round(c["lon"] * 2)))
    for i in range(0, len(cams), batch):
        part = cams[i:i + batch]
        body = json.dumps({"locations": [{"lat": c["lat"], "lon": c["lon"]} for c in part], "costing": "motorcycle",
                           "verbose": True}).encode()
        res = None
        for k in range(3):
            try:
                req = urllib.request.Request(ROUTER + "/locate", data=body, headers={"Content-Type": "application/json", "User-Agent": UA})
                with urllib.request.urlopen(req, timeout=120) as r:
                    res = json.loads(r.read())
                break
            except Exception as e:  # noqa: BLE001
                print("  locate:", e, flush=True)
                time.sleep(5 * (k + 1))
        if not isinstance(res, list):
            for c in part:
                c["dir"] = None
            continue
        for c, loc in zip(part, res):
            c["dir"] = None
            edges = [e for e in (loc or {}).get("edges") or [] if (e.get("edge") or {}).get("access", {}).get("motorcycle")]
            if not edges:
                far += 1
                continue
            dmin = min(e.get("distance", 1e9) for e in edges)
            if dmin > 40:
                far += 1
                continue
            near = [e for e in edges if e.get("distance", 1e9) <= dmin + 1]
            way = (near[0].get("edge_info") or {}).get("way_id")
            same = [e for e in near if (e.get("edge_info") or {}).get("way_id") == way]
            hs = [e.get("heading") for e in same if e.get("heading") is not None]
            two = any(abs(((a - b + 540) % 360) - 180) > 150 for a in hs for b in hs)
            if two or not hs:
                twoway += 1
            else:
                oneway += 1
                c["dir"] = str(round(hs[0]) % 360)
            done += 1
        time.sleep(0.2)
    print(f"  sentido: {oneway} en calzada de un sentido, {twoway} en doble sentido, {far} lejos de una carretera", flush=True)


# ---------------------------------------------------------------- juntar
def dedupe(official, others):
    """Quita de «others» lo que ya está en lo oficial (mismo tipo, o fijo/tramo, a menos de 150 m)."""
    grid = {}
    for c in official:
        grid.setdefault((round(c["lat"] * 200), round(c["lon"] * 150)), []).append(c)
    keep = []
    for c in others:
        gy, gx = round(c["lat"] * 200), round(c["lon"] * 150)
        dup = False
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                for o in grid.get((gy + dy, gx + dx), []):
                    same = o["kind"] == c["kind"] or {o["kind"], c["kind"]} <= {"fijo", "tramo", "remolque"}
                    if same and meters(o["lon"], o["lat"], c["lon"], c["lat"]) < 150:
                        dup = True
        if not dup:
            keep.append(c)
    return keep


# ---------------------------------------------------------------- Lufop (12/12/2026)
# Fichero «Zones de danger Europe CSV» de lufop.net (ODbL 1.0, citar «© Lufop»), guardado a mano una vez al mes en
# radares/lufop/lufop.zip (la descarga pide cuenta del foro). Solo complementa: entra si no hay radar oficial ni de
# OpenStreetMap a menos de 150 m. Los «móviles» (sitios donde suele ponerse la policía) van como kind «movil»: las apps
# dicen «posible radar móvil», nunca «radar».
LUFOP_CC = {"FR": "france", "MC": "monaco", "CH": "switzerland", "LI": "liechtenstein", "CY": "cyprus", "MK": "macedonia",
            "DE": "germany", "ES": "spain", "PT": "portugal", "AD": "andorra", "IT": "italy", "GB": "great-britain"}


def lufop(path):
    import zipfile, hashlib
    out = []
    with zipfile.ZipFile(path) as z:
        for name in z.namelist():
            if not name.lower().endswith(".csv"):
                continue
            for line in z.read(name).decode("latin-1").splitlines():
                m = re.match(r'\s*(-?[\d.]+),\s*(-?[\d.]+),\s*"([A-Z]{2}) Radar ([^"]*)"', line)
                if not m:
                    continue
                lon, lat, cc, t = float(m[1]), float(m[2]), m[3], m[4]
                if not (-30 < lon < 45 and 27 < lat < 72):
                    continue
                if "Mobile" in t:
                    kind = "movil"
                elif "Feu Rouge" in t:
                    kind = "semaforo"
                elif "Troncon" in t:
                    kind = "tramo"          # solo el principio: las apps lo tratan como un punto
                else:
                    kind = "fijo"
                vm = re.search(r"(\d{2,3})\s*$", t)
                hid = hashlib.sha256(f"{lon:.5f},{lat:.5f},{kind}".encode()).hexdigest()[:12]
                c = cam(f"lufop:{hid}", kind, lon, lat, "lufop", vmax=int(vm[1]) if vm else None)
                c["cc"] = LUFOP_CC.get(cc, cc.lower())
                out.append(c)
    return out


# ---------------------------------------------------------------- normas de cada país (12/12/2026)
# Suiza, Liechtenstein, Chipre y Macedonia del Norte prohíben los avisos de radares: fuera.
# Francia (Code de la route, R413-15) prohíbe dar el sitio exacto: solo «zonas de peligro» (como Coyote, Waze o TomTom),
# de 300 m en ciudad, 2 km en carretera y 4 km en autopista. Aquí cada zona es un círculo cuyo centro NO es el radar
# (se mueve al azar hasta el 60 % del radio, siempre igual para el mismo radar), así el sitio del radar no sale de los datos.
# Alemania: la norma prohíbe al conductor usarlos (§ 23 1c StVO); se quedan, como en TomTom.
BANNED = {"switzerland", "liechtenstein", "cyprus", "macedonia"}
ZONES = {"france", "monaco"}


def zone_of(c):
    import hashlib
    road = (c.get("road") or "").upper().replace(" ", "")
    vmax = c.get("vmax")
    if c["kind"] == "tramo" and c.get("elon") is not None:
        half = meters(c["lon"], c["lat"], c["elon"], c["elat"]) / 2
        lon, lat, r = (c["lon"] + c["elon"]) / 2, (c["lat"] + c["elat"]) / 2, max(1000, half + 500)
        h = int(hashlib.sha256(c["id"].encode()).hexdigest()[:8], 16)
        ang, frac = (h % 3600) / 10.0, 0.3
    else:
        if road.startswith("A") and road[1:2].isdigit() or (vmax or 0) >= 110:
            r = 2000
        elif vmax is not None and vmax <= 50:
            r = 150
        else:
            r = 1000
        lon, lat = c["lon"], c["lat"]
        h = int(hashlib.sha256(c["id"].encode()).hexdigest()[:8], 16)
        ang, frac = (h % 3600) / 10.0, 0.6 * ((h >> 12) % 1000) / 1000.0
    d = r * frac
    dlat = d * math.cos(math.radians(ang)) / 111320.0
    dlon = d * math.sin(math.radians(ang)) / (111320.0 * math.cos(math.radians(lat)))
    return {"id": "zona:" + hashlib.sha256(c["id"].encode()).hexdigest()[:12], "kind": "zona",
            "lon": round(lon + dlon, 5), "lat": round(lat + dlat, 5), "elon": None, "elat": None,
            "road": c.get("road"), "dir": None, "vmax": None, "src": c["src"], "zone_m": int(r)}


def country_rules(cams):
    out, banned, zones = [], 0, 0
    for c in cams:
        cc = c.get("cc")
        if cc in BANNED:
            banned += 1
            continue
        if cc in ZONES:
            out.append(zone_of(c))
            zones += 1
            continue
        out.append(c)
    # zonas que se tapan casi del todo (varios radares juntos): una sola
    keep, grid = [], {}
    for c in out:
        if c["kind"] != "zona":
            keep.append(c)
            continue
        gy, gx = round(c["lat"] * 50), round(c["lon"] * 35)
        near = [o for dy in (-1, 0, 1) for dx in (-1, 0, 1) for o in grid.get((gy + dy, gx + dx), [])
                if meters(o["lon"], o["lat"], c["lon"], c["lat"]) < 0.5 * min(o["zone_m"], c["zone_m"])]
        if near:
            near[0]["zone_m"] = max(near[0]["zone_m"], c["zone_m"])
            continue
        grid.setdefault((gy, gx), []).append(c)
        keep.append(c)
    print(f"  normas: {banned} quitados (países que lo prohíben), {zones} pasados a zona de peligro", flush=True)
    return keep, {"prohibidos": banned, "zonas": sum(1 for c in keep if c["kind"] == "zona")}


def main():
    outp = sys.argv[1]
    local = sys.argv[2] if len(sys.argv) > 2 else None

    def src(name, url):
        if local:
            p = os.path.join(local, name)
            return open(p, "rb").read() if os.path.exists(p) else None
        return get(url)

    counts, official = {}, []
    raw = src("dgt.xml", DGT)
    if raw:
        a = dgt(raw)
        official += a
        counts["dgt"] = len(a)
    raw, rem = src("sct.txt", SCT), src("sct-remolc.txt", SCT_REMOLC)
    if raw:
        a = sct(raw, rem or b"")
        official += a
        counts["sct"] = len(a)
    raw = src("madrid.csv", MADRID)
    if raw:
        a = madrid(raw)
        official += a
        counts["madrid"] = len(a)
    # entre oficiales: Madrid y Cataluña frente a la DGT
    dg = [c for c in official if c["src"] == "dgt"]
    official = dg + dedupe(dg, [c for c in official if c["src"] != "dgt"])

    allosm, failed = [], []
    opl_dir = os.environ.get("OSM_OPL_DIR") or (os.path.join(local, "opl") if local else None)
    opl = os.environ.get("OSM_OPL") or (os.path.join(local, "osm.opl") if local else None)
    if opl_dir and os.path.isdir(opl_dir):
        # Un fichero por país (el de Geofabrik): así cada radar sabe en qué país está (normas de cada país, abajo).
        for fn in sorted(os.listdir(opl_dir)):
            if not fn.endswith(".opl"):
                continue
            cc = fn[:-4]
            part = osm(read_opl(os.path.join(opl_dir, fn)))
            for c in part:
                c["cc"] = cc
            allosm += part
        print(f"  OSM (Geofabrik, por países): {len(allosm)}", flush=True)
    elif opl and os.path.exists(opl):
        allosm = osm(read_opl(opl))
        print(f"  OSM (Geofabrik): {len(allosm)}", flush=True)
    else:
        failed = ["todo"]
    for cc in (os.environ.get("OSM_FALTAN") or "").split():
        failed.append(cc)
    seen, uniq = set(), []
    for c in allosm:
        if c["id"] not in seen:
            seen.add(c["id"])
            uniq.append(c)
    # dentro de OpenStreetMap: varias cámaras del mismo cruce o el mismo poste (mismo tipo a menos de 30 m) → una
    own, grid = [], {}
    for c in uniq:
        gy, gx = round(c["lat"] * 2000), round(c["lon"] * 1500)
        near = [o for dy in (-1, 0, 1) for dx in (-1, 0, 1) for o in grid.get((gy + dy, gx + dx), [])
                if o["kind"] == c["kind"] and o["dir"] == c["dir"] and meters(o["lon"], o["lat"], c["lon"], c["lat"]) < 30]
        if near:
            continue
        grid.setdefault((gy, gx), []).append(c)
        own.append(c)
    osm_keep = dedupe(official, own)
    counts["osm"] = len(osm_keep)
    lpath = os.environ.get("LUFOP_ZIP") or os.path.join(os.path.dirname(os.path.abspath(__file__)), "lufop", "lufop.zip")
    lufop_keep = []
    if os.path.exists(lpath):
        allf = lufop(lpath)
        # lo de Lufop solo donde no hay nada (oficial ni OpenStreetMap) a menos de 150 m, sea del tipo que sea
        base = official + osm_keep
        grid = {}
        for c in base:
            grid.setdefault((round(c["lat"] * 200), round(c["lon"] * 150)), []).append(c)
        seen = set()
        for c in allf:
            if c["id"] in seen:
                continue
            seen.add(c["id"])
            gy, gx = round(c["lat"] * 200), round(c["lon"] * 150)
            if any(meters(o["lon"], o["lat"], c["lon"], c["lat"]) < 150
                   for dy in (-1, 0, 1) for dx in (-1, 0, 1) for o in grid.get((gy + dy, gx + dx), [])):
                continue
            lufop_keep.append(c)
        print(f"  Lufop: {len(allf)} en el fichero, {len(lufop_keep)} nuevos", flush=True)
    counts["lufop"] = len(lufop_keep)
    cams, ids = [], set()
    for c in official + osm_keep + lufop_keep:
        if c["id"] not in ids:
            ids.add(c["id"])
            cams.append(c)
    # Sentido de los radares de punto (28/11/2026), por la carretera en la que están (nuestro motor de rutas, /locate):
    # en una carretera de doble sentido (M-601 bajando a Villalba) avisan en los dos sentidos; en una calzada de un solo
    # sentido (autovía, autopista) solo en el suyo, así no se avisa del de la otra calzada. El sentido de OpenStreetMap no
    # vale: los «to» de las relaciones dicen solo uno de los sentidos en que multa.
    orient([c for c in cams if c["kind"] != "tramo"])
    cams, legal = country_rules(cams)
    counts.update(legal)
    kinds = {}
    for c in cams:
        kinds[c["kind"]] = kinds.get(c["kind"], 0) + 1
    res = {"generated": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "counts": counts, "kinds": kinds,
           "osm_failed": failed,
           "cameras": [[c["id"], c["kind"], c["lon"], c["lat"], c["elon"], c["elat"], c["road"], c["dir"], c["vmax"], c["src"],
                        c.get("zone_m")] for c in cams]}
    with open(outp, "w") as f:
        json.dump(res, f, ensure_ascii=False, separators=(",", ":"))
    print(json.dumps({k: res[k] for k in ("counts", "kinds", "osm_failed")}, ensure_ascii=False))
    if failed:
        print("Países de OpenStreetMap que no han respondido:", " ".join(failed))


if __name__ == "__main__":
    main()
