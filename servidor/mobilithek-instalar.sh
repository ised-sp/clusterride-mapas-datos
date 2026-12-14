#!/bin/bash
# Mobilithek (Alemania) en el servidor Plesk: baja cada 5 minutos las suscripciones «Pull» con el certificado de máquina
# (machine1.clusterride.clusterapps.es) y las deja, comprimidas, en una carpeta con nombre al azar de los datos de mapas
# (https://clusterride.clusterapps.es/mapas/de-<token>/<suscripción>.xml.gz). La función trafico-europa las lee de ahí
# (secreto MOBILITHEK_URLS). El certificado y su contraseña solo están en /opt/mobilithek (700), nunca en el repositorio.
# Uso: subir el .p12 del correo de Mobilithek a /var/www/vhosts/clusterapps.es/ con el Gestor de archivos de Plesk y
#   curl -fsSL https://raw.githubusercontent.com/ised-sp/clusterride-mapas-datos/main/servidor/mobilithek-instalar.sh | bash -s 1068621625296822272 [otra suscripción…]
set -e
D=/opt/mobilithek
mkdir -p "$D"; chmod 700 "$D"
P=$(find /var/www/vhosts/clusterapps.es /root /tmp -maxdepth 4 -type f \( -iname "*.p12" -o -iname "*.pfx" \) 2>/dev/null | head -1 || true)
[ -n "$P" ] && echo "Certificado encontrado: $P"
if [ -n "$P" ]; then mv "$P" "$D/certificado.p12"; fi
if [ ! -f "$D/certificado.p12" ]; then echo "No encuentro el certificado (.p12 o .pfx). Estos son los ficheros de la raíz del dominio:"; ls -la /var/www/vhosts/clusterapps.es/; exit 1; fi
if [ ! -s "$D/clave" ]; then
  read -rsp "Contraseña del certificado (la del SMS): " C < /dev/tty; echo
  printf '%s' "$C" > "$D/clave"
fi
chmod 600 "$D"/certificado.p12 "$D"/clave
[ -s "$D/token" ] || openssl rand -hex 16 > "$D/token"
for s in "$@"; do grep -qx "$s" "$D/suscripciones" 2>/dev/null || echo "$s" >> "$D/suscripciones"; done
cat > "$D/bajar.sh" <<'B'
#!/bin/bash
D=/opt/mobilithek
O=/opt/clusterride-mapas/datos/de-$(cat $D/token)
mkdir -p "$O"
while read -r s; do
  [ -z "$s" ] && continue
  if curl -fsS --compressed --max-time 90 --cert-type P12 --cert "$D/certificado.p12:$(cat $D/clave)" \
       -o "$O/$s.tmp" "https://mobilithek.info:8443/mobilithek/api/v1.0/subscription/$s/clientPullService?subscriptionID=$s"; then
    gzip -9c "$O/$s.tmp" > "$O/$s.xml.gz.tmp" && mv "$O/$s.xml.gz.tmp" "$O/$s.xml.gz"
    echo "$(date -u +%FT%TZ) $s $(stat -c%s "$O/$s.tmp") bytes"
  else
    echo "$(date -u +%FT%TZ) $s ERROR"
  fi
  rm -f "$O/$s.tmp"
done < $D/suscripciones
B
chmod 700 "$D/bajar.sh"
echo "*/5 * * * * root /opt/mobilithek/bajar.sh > /opt/mobilithek/ultimo.log 2>&1" > /etc/cron.d/mobilithek
"$D/bajar.sh"
echo
echo "Secreto MOBILITHEK_URLS para Supabase (pégalo tal cual):"
paste -sd' ' "$D/suscripciones" | tr ' ' '\n' | sed "s|^|https://clusterride.clusterapps.es/mapas/de-$(cat $D/token)/|; s|$|.xml.gz|" | paste -sd' '
