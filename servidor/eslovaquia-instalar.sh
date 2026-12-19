#!/bin/bash
# Eslovaquia (Slovenská správa ciest, incidencias de tráfico en DATEX II 2.3) en el servidor Plesk. El servicio es «Client
# Pull» con certificado de cliente (el .p12 que manda la SSC con el contrato de datos): cada 5 minutos se piden las
# incidencias y se dejan, comprimidas, en una carpeta con nombre al azar de los datos de mapas
# (https://clusterride.clusterapps.es/mapas/sk-<token>/situation.xml.gz). La función trafico-europa las lee de ahí (secreto
# SLOVAKIA_URL). El certificado y su contraseña solo están en /opt/eslovaquia (700), nunca en el repositorio.
# Uso: subir el .p12 del correo de la SSC a /var/www/vhosts/clusterapps.es/ con el Gestor de archivos de Plesk y
#   curl -fsSL https://raw.githubusercontent.com/ised-sp/clusterride-mapas-datos/main/servidor/eslovaquia-instalar.sh | bash
set -e
D=${SK_DIR:-/opt/eslovaquia}
DATOS=${SK_DATOS:-/opt/clusterride-mapas/datos}
URL=${SK_URL:-https://datex.dic.ssc.sk/exchange/2.3/PullService}
BUSCAR=${SK_BUSCAR:-/var/www/vhosts/clusterapps.es /root /tmp}
mkdir -p "$D"; chmod 700 "$D"

# 1. El certificado (.p12) y su contraseña: solo aquí, en el servidor.
P=$(find $BUSCAR -maxdepth 4 -type f -iname "*clusterapps.es*.p12" 2>/dev/null | head -1 || true)
if [ -n "$P" ]; then
  echo "Certificado encontrado: $P"
  mv "$P" "$D/certificado.p12"
  rm -f "$D/clave" "$D/cert.pem" "$D/key.pem" "$D/ca.pem" "$D/metodo" "$D/ca-propia"
fi
if [ ! -f "$D/certificado.p12" ]; then
  echo "No encuentro el certificado. Sube «clusterapps.es-20261218.p12» a /var/www/vhosts/clusterapps.es/ con el Gestor de"
  echo "archivos de Plesk y vuelve a lanzar esto. Lo que hay ahora en esa carpeta:"
  ls -la /var/www/vhosts/clusterapps.es/ 2>/dev/null || true
  exit 1
fi
abrir() { openssl pkcs12 -in "$D/certificado.p12" -passin "file:$D/clave" "$@" 2>/dev/null; }
LEG=""
for intento in 1 2 3; do
  if [ ! -s "$D/clave" ]; then
    read -rsp "Contraseña del certificado (la del correo de la SSC): " C < /dev/tty; echo
    printf '%s' "$C" > "$D/clave"; chmod 600 "$D/clave"; unset C
  fi
  # (Los .p12 antiguos piden «-legacy» con OpenSSL 3.)
  if abrir -nokeys -clcerts -out "$D/cert.pem" && [ -s "$D/cert.pem" ]; then LEG=""; break; fi
  if abrir -legacy -nokeys -clcerts -out "$D/cert.pem" && [ -s "$D/cert.pem" ]; then LEG="-legacy"; break; fi
  echo "No se puede abrir el certificado con esa contraseña."
  rm -f "$D/clave" "$D/cert.pem"
  if [ "$intento" = 3 ]; then exit 1; fi
done
abrir $LEG -nocerts -nodes -out "$D/key.pem"
abrir $LEG -nokeys -cacerts -out "$D/ca.pem" || true
chmod 600 "$D/certificado.p12" "$D/clave" "$D/cert.pem" "$D/key.pem"
echo "Certificado de cliente:"
openssl x509 -in "$D/cert.pem" -noout -subject -enddate -nameopt utf8,sep_comma_plus_space 2>/dev/null | sed 's/^/  /' || true

# 2. La conexión: su servidor puede llevar un certificado de su propia autoridad (la que viene en el .p12).
probar_tls() { curl -sS --max-time 60 "$@" --cert "$D/cert.pem" --key "$D/key.pem" -o "$D/wsdl.xml" -w '%{http_code}' "$URL.wsdl" 2>"$D/error.txt"; }
rm -f "$D/ca-propia"
code=$(probar_tls) && rc=0 || rc=$?
if [ "$rc" != 0 ] && grep -q "BEGIN CERTIFICATE" "$D/ca.pem" 2>/dev/null; then
  code=$(probar_tls --cacert "$D/ca.pem") && rc=0 || rc=$?
  if [ "$rc" = 0 ]; then touch "$D/ca-propia"; fi
fi
if [ "$rc" != 0 ]; then
  echo "No se puede conectar con el servidor de la SSC (curl $rc): $(cat "$D/error.txt" 2>/dev/null)"
  exit 1
fi
echo "Conexión con la SSC: HTTP $code$( [ -f "$D/ca-propia" ] && echo ' (con su autoridad de certificación, la del .p12)' || true)"
A=$(grep -o 'soapAction="[^"]*"' "$D/wsdl.xml" 2>/dev/null | head -1 | sed 's/^soapAction="//; s/"$//' || true)
if [ -n "$A" ]; then printf '%s' "$A" > "$D/soapaction"; fi

# 3. La bajada (cada 5 minutos) y la primera prueba: SOAP 1.1, SOAP 1.2 o GET, lo que conteste con datos.
[ -s "$D/token" ] || openssl rand -hex 16 > "$D/token"
cat > "$D/bajar.sh" <<'B'
#!/bin/bash
# Pide las incidencias a la SSC y las deja comprimidas para la función trafico-europa. Con «probar» vuelve a elegir el método.
D=__D__
O=__DATOS__/sk-$(cat "$D/token")
URL=__URL__
mkdir -p "$O"
CA=(); [ -f "$D/ca-propia" ] && CA=(--cacert "$D/ca.pem")
ACC=$(cat "$D/soapaction" 2>/dev/null || echo "http://datex2.eu/wsdl/clientPull/2_0/getDatex2Data")
pedir() {
  local c=(curl -sS --compressed --max-time 120 "${CA[@]}" --cert "$D/cert.pem" --key "$D/key.pem" -o "$O/situation.tmp" -w '%{http_code}')
  case "$1" in
    soap11) "${c[@]}" -H 'Content-Type: text/xml; charset=utf-8' -H "SOAPAction: \"$ACC\"" --data '<?xml version="1.0" encoding="UTF-8"?><soapenv:Envelope xmlns:soapenv="http://schemas.xmlsoap.org/soap/envelope/"><soapenv:Header/><soapenv:Body/></soapenv:Envelope>' "$URL" ;;
    soap12) "${c[@]}" -H "Content-Type: application/soap+xml; charset=utf-8; action=\"$ACC\"" --data '<?xml version="1.0" encoding="UTF-8"?><soap:Envelope xmlns:soap="http://www.w3.org/2003/05/soap-envelope"><soap:Header/><soap:Body/></soap:Envelope>' "$URL" ;;
    get) "${c[@]}" "$URL" ;;
  esac
}
vale() { grep -q "d2LogicalModel" "$O/situation.tmp" 2>/dev/null && grep -q "ayloadPublication" "$O/situation.tmp" 2>/dev/null; }
M=$(cat "$D/metodo" 2>/dev/null)
if [ "$1" = probar ] || [ -z "$M" ]; then
  M=""
  for m in soap11 soap12 get; do
    rm -f "$O/situation.tmp"
    code=$(pedir "$m" 2>"$D/error.txt" || true)
    if vale; then M=$m; echo "$m" > "$D/metodo"; break; fi
    echo "  $m: HTTP ${code:-sin respuesta} $(head -c 200 "$D/error.txt" 2>/dev/null) $(head -c 200 "$O/situation.tmp" 2>/dev/null | tr '\n' ' ')"
  done
  if [ -z "$M" ]; then echo "$(date -u +%FT%TZ) ERROR: ningún método ha dado datos"; rm -f "$O/situation.tmp"; exit 1; fi
else
  rm -f "$O/situation.tmp"
  code=$(pedir "$M" 2>"$D/error.txt" || true)
fi
if vale; then
  gzip -9c "$O/situation.tmp" > "$O/situation.xml.gz.tmp" && mv "$O/situation.xml.gz.tmp" "$O/situation.xml.gz"
  chmod 644 "$O/situation.xml.gz"
  echo "$(date -u +%FT%TZ) $M $(stat -c%s "$O/situation.tmp") bytes"
else
  echo "$(date -u +%FT%TZ) ERROR HTTP ${code:-?} $(head -c 200 "$D/error.txt" 2>/dev/null)"
fi
rm -f "$O/situation.tmp"
B
sed -i "s|__D__|$D|; s|__DATOS__|$DATOS|; s|__URL__|$URL|" "$D/bajar.sh"
chmod 700 "$D/bajar.sh"
echo "Primera petición:"
"$D/bajar.sh" probar
if [ -z "$SK_SIN_CRON" ]; then
  echo "2-59/5 * * * * root $D/bajar.sh > $D/ultimo.log 2>&1" > /etc/cron.d/eslovaquia
fi

# 4. Qué trae (solo recuentos y un ejemplo de localización: son datos públicos de tráfico, sin claves).
F="$DATOS/sk-$(cat "$D/token")/situation.xml.gz"
n() { zcat "$F" | grep -o "$1" | wc -l; }
echo
echo "===== RESUMEN (esto sí se puede copiar y enviar) ====="
echo "método: $(cat "$D/metodo") · tamaño: $(zcat "$F" | wc -c) bytes · registros (situationRecord): $(n '<[A-Za-z0-9_]*:\?situationRecord[ >]')"
for t in pointCoordinates locationForDisplay coordinatesForDisplay alertCPoint alertCLinear alertCLocation tpegPointLocation tpegLinearLocation linearExtension posList openlr; do
  echo "  $t: $(n "<[A-Za-z0-9_]*:\?$t[ >]")"
done
echo "  tipos: $(zcat "$F" | grep -o 'situationRecord[^>]*type="[^"]*"' | sed 's/.*type="//; s/"$//; s/^[^:]*://' | sort | uniq -c | sort -rn | head -12 | awk '{printf "%s %s, ", $2, $1}')"
echo "  ejemplo de localización:"
zcat "$F" | tr -d '\n\r' | grep -o '<[A-Za-z0-9_:]*groupOfLocations.\{0,1400\}' | head -1 | sed 's/^/    /' || true
echo "===== FIN DEL RESUMEN ====="
echo
echo "Secreto SLOVAKIA_URL para Supabase (pégalo tal cual en Edge Functions › Secrets; este NO lo envíes por chat):"
echo "https://clusterride.clusterapps.es/mapas/sk-$(cat "$D/token")/situation.xml.gz"
