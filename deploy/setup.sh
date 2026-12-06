#!/usr/bin/env bash
# Установка и запуск «Северного завоза» на чистом Ubuntu 22.04/24.04 (от root).
# Повторный запуск обновляет код до последней версии ветки и перезапускает службы.
#   curl -fsSL https://raw.githubusercontent.com/Kishe555/severny-zavoz/main/deploy/setup.sh | bash
# С доменом (HTTPS через Caddy; A-записи домена и www должны указывать на сервер, карта — на /atlas/):
#   curl -fsSL .../deploy/setup.sh | DOMAIN=example.ru bash
set -euo pipefail
BRANCH=${BRANCH:-main}
DIR=/opt/severny-zavoz
DOMAIN=${DOMAIN:-}
MAP_PORT=${MAP_PORT:-3017}
if [ -n "$DOMAIN" ]; then APP_PORT=${APP_PORT:-8501}; BIND=127.0.0.1; MAP_URL=https://$DOMAIN/atlas
else APP_PORT=${APP_PORT:-80}; BIND=0.0.0.0; MAP_URL=; fi
export DEBIAN_FRONTEND=noninteractive

echo "== 1/5 Пакеты системы"
apt-get update -q
apt-get install -y -q git python3-venv python3-pip curl >/dev/null

echo "== 2/5 Код, ветка $BRANCH"
if [ -d "$DIR/.git" ]; then
  git -C "$DIR" fetch -q --depth 1 origin "$BRANCH"
  git -C "$DIR" checkout -q -B "$BRANCH" FETCH_HEAD
else
  git clone -q --depth 1 --branch "$BRANCH" https://github.com/Kishe555/severny-zavoz "$DIR"
fi
git -C "$DIR" log --oneline -1

echo "== 3/5 Библиотеки Python ($(python3 --version))"
python3 -m venv "$DIR/.venv"
"$DIR/.venv/bin/pip" install -q --upgrade pip
"$DIR/.venv/bin/pip" install -q -r "$DIR/requirements-lena.txt" -r "$DIR/requirements-map.txt" 'openpyxl>=3.1,<4'

echo "== 4/5 Службы"
cat >/etc/systemd/system/severny-map.service <<UNIT
[Unit]
Description=Severny zavoz: map server
After=network-online.target
[Service]
WorkingDirectory=$DIR
ExecStart=$DIR/.venv/bin/python map_server.py --host $BIND --port $MAP_PORT
Restart=always
[Install]
WantedBy=multi-user.target
UNIT
cat >/etc/systemd/system/severny-app.service <<UNIT
[Unit]
Description=Severny zavoz: Streamlit app
After=network-online.target severny-map.service
[Service]
WorkingDirectory=$DIR
Environment=MAP_PORT=$MAP_PORT
Environment=MAP_URL=$MAP_URL
ExecStart=$DIR/.venv/bin/streamlit run app/northern_dashboard.py --server.address $BIND --server.port $APP_PORT --server.headless true --browser.gatherUsageStats false
Restart=always
[Install]
WantedBy=multi-user.target
UNIT
systemctl daemon-reload
systemctl enable -q severny-map severny-app
systemctl restart severny-map severny-app
if [ -n "$DOMAIN" ]; then
  apt-get install -y -q caddy >/dev/null
  cat >/etc/caddy/Caddyfile <<CADDY
$DOMAIN, www.$DOMAIN {
	# Карта на том же домене и сертификате: /atlas/ — её страница, остальные пути — её файлы и API.
	redir /atlas /atlas/
	handle_path /atlas/* {
		reverse_proxy 127.0.0.1:$MAP_PORT
	}
	@mapfiles path /api/* /assets/* /vendor/* /app.js /styles.css /route-map.js /route-map.css /winter.js /gauge-forecast.js /navigation.js /navigation.css /weather.js /weather.css /conditions.html
	handle @mapfiles {
		reverse_proxy 127.0.0.1:$MAP_PORT
	}
	handle {
		reverse_proxy 127.0.0.1:$APP_PORT
	}
}
http://$(curl -s -4 --max-time 5 ifconfig.me || echo 127.0.0.1) {
	redir https://$DOMAIN{uri}
}
CADDY
  systemctl enable -q caddy; systemctl restart caddy
  OPEN="80 443"
else OPEN="$APP_PORT $MAP_PORT"; fi
if command -v ufw >/dev/null && ufw status | grep -q "Status: active"; then for p in $OPEN; do ufw allow "$p"/tcp; done; fi

echo "== 5/5 Проверка"
ok=1
for i in $(seq 60); do
  a=$(curl -s -o /dev/null -w '%{http_code}' "http://127.0.0.1:$APP_PORT/" || true)
  m=$(curl -s -o /dev/null -w '%{http_code}' "http://127.0.0.1:$MAP_PORT/api/atlas/reach" || true)
  [ "$a" = 200 ] && [ "$m" = 200 ] && ok=0 && break
  sleep 2
done
if [ $ok = 0 ]; then
  if [ -n "$DOMAIN" ]; then
    sleep 5
    for u in "https://$DOMAIN/" "https://$DOMAIN/atlas/" "https://$DOMAIN/api/atlas/reach"; do
      echo "$u -> $(curl -s -o /dev/null -w '%{http_code}' --max-time 30 "$u" || echo нет)"
    done
    echo "ГОТОВО: приложение https://$DOMAIN · карта https://$DOMAIN/atlas/"
    echo "(если выше не 200 — сертификат ещё выпускается или DNS не обновился; повторите через пару минут)"
  else
    IP=$(curl -s -4 --max-time 5 ifconfig.me || hostname -I | awk '{print $1}')
    echo "ГОТОВО: приложение http://$IP$( [ "$APP_PORT" = 80 ] || echo ":$APP_PORT" )  · карта http://$IP:$MAP_PORT"
  fi
else
  echo "ОШИБКА: приложение=$a карта=$m"
  journalctl -u severny-map -u severny-app -n 40 --no-pager
  exit 1
fi
