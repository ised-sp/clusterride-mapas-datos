#!/bin/bash
# Noruega (Statens vegvesen, DATEX II 3.1) en el servidor Plesk: baja cada 5 minutos las incidencias (GetSituation) con el
# usuario y la contraseña de la Datex-gruppen (el acceso se pidió con la IP fija del servidor) y las deja, comprimidas, en
# una carpeta con nombre al azar de los datos de mapas (https://clusterride.clusterapps.es/mapas/no-<token>/situation.xml.gz).
# La función trafico-europa las lee de ahí (secreto NORWAY_URL). Usuario y contraseña solo en /opt/noruega (700).
# Uso: curl -fsSL https://raw.githubusercontent.com/ised-sp/clusterride-mapas-datos/main/servidor/noruega-instalar.sh | bash
set -e
D=/opt/noruega
mkdir -p "$D"; chmod 700 "$D"
if [ ! -s "$D/usuario" ] || [ ! -s "$D/clave" ]; then
  read -rp "Usuario de DATEX de Statens vegvesen: " U < /dev/tty
  read -rsp "Contraseña de DATEX (la del correo «Passord»): " C < /dev/tty; echo
  printf '%s' "$U" > "$D/usuario"; printf '%s' "$C" > "$D/clave"
fi
chmod 600 "$D/usuario" "$D/clave"
[ -s "$D/token" ] || openssl rand -hex 16 > "$D/token"
cat > "$D/bajar.sh" <<'B'
#!/bin/bash
D=/opt/noruega
O=/opt/clusterride-mapas/datos/no-$(cat $D/token)
mkdir -p "$O"
if curl -fsS --compressed --max-time 120 -u "$(cat $D/usuario):$(cat $D/clave)" -o "$O/situation.tmp" \
     "https://datex-server-get-v3-1.atlas.vegvesen.no/datexapi/GetSituation/pullsnapshotdata"; then
  gzip -9c "$O/situation.tmp" > "$O/situation.xml.gz.tmp" && mv "$O/situation.xml.gz.tmp" "$O/situation.xml.gz"
  echo "$(date -u +%FT%TZ) $(stat -c%s "$O/situation.tmp") bytes"
else
  echo "$(date -u +%FT%TZ) ERROR"
fi
rm -f "$O/situation.tmp"
B
chmod 700 "$D/bajar.sh"
echo "*/5 * * * * root /opt/noruega/bajar.sh > /opt/noruega/ultimo.log 2>&1" > /etc/cron.d/noruega
"$D/bajar.sh"
echo
echo "Secreto NORWAY_URL para Supabase (pégalo tal cual):"
echo "https://clusterride.clusterapps.es/mapas/no-$(cat $D/token)/situation.xml.gz"
