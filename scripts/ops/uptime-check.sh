#!/usr/bin/env bash
# External probes; dry-run never reads credentials or sends messages.
set -euo pipefail
set +x

usage() { echo 'Usage: uptime-check.sh [--dry-run] [--host HOST] [--previous-state ok|failed|unknown] [--last-alert-at UNIX_SECONDS]'; }
dry_run=false
host=anvost.ru
previous=unknown
last_alert=0
while (($#)); do
	case "$1" in
	--dry-run)
		dry_run=true
		shift
		;;
	--host)
		host=${2:?missing host}
		shift 2
		;;
	--previous-state)
		previous=${2:?missing previous state}
		shift 2
		;;
	--last-alert-at)
		last_alert=${2:?missing last alert timestamp}
		shift 2
		;;
	--help)
		usage
		exit 0
		;;
	*)
		usage >&2
		exit 2
		;;
	esac
done
[[ "$host" =~ ^[a-zA-Z0-9.-]+$ && "$host" != -* ]] || {
	echo 'Invalid host' >&2
	exit 2
}
[[ "$previous" =~ ^(ok|failed|unknown)$ ]] || {
	echo 'Invalid previous state' >&2
	exit 2
}
[[ "$last_alert" =~ ^(0|[1-9][0-9]{0,10})$ ]] || {
	echo "Invalid last alert timestamp" >&2
	exit 2
}
if [[ -n "${GITHUB_OUTPUT:-}" ]]; then echo "alert_sent=false" >>"$GITHUB_OUTPUT"; fi
if ! "$dry_run"; then
	: "${TELEGRAM_BOT_TOKEN:?Missing repo secret TELEGRAM_BOT_TOKEN}"
	: "${TELEGRAM_CHAT_ID:?Missing repo secret TELEGRAM_CHAT_ID}"
fi
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
problems=()
agent=Local
if [[ ${GITHUB_ACTIONS:-} == true ]]; then agent=GitHub; fi
transport_error() {
	local reason
	case "$1" in
	5|6) reason=DNS ;;
	7) reason=TCP ;;
	28) reason=таймаут ;;
	35) reason="TLS handshake" ;;
	60) reason="проверка сертификата" ;;
	77) reason="локальное хранилище CA" ;;
	*) reason="ошибка запроса" ;;
	esac
	printf '%s (curl %s)' "$reason" "$1"
}
probe_http() {
	local path=$1 status
	status=$(curl --silent --show-error --connect-timeout 10 --max-time 15 \
		--user-agent "Anvost-Uptime/$agent" \
		--dump-header "$work/headers" --output /dev/null --write-out '%{http_code}' "https://$host$path" 2>"$work/curl-error") || {
		problems+=("HTTPS $path: $(transport_error "$?")")
		return
	}
	if [[ "$status" != 200 ]]; then
		problems+=("HTTPS $path: HTTP $status, ожидался 200")
	elif [[ "$path" != / ]] && ! tr -d '\r' <"$work/headers" | grep -Eiq '^X-Anvost-Reference-Route:[[:blank:]]*go[[:blank:]]*$'; then
		problems+=("HTTPS $path: отсутствует X-Anvost-Reference-Route: go")
	else
		echo "OK HTTPS $path: 200"
	fi
}
probe_tls() {
	# curl bounds the TLS handshake on Linux and macOS without GNU timeout.
	curl --silent --show-error --connect-timeout 10 --max-time 15 \
		--output /dev/null --write-out '%{certs}' "https://$host/" >"$work/certs" 2>"$work/tls-error" || {
		problems+=("Проверка срока TLS: $(transport_error "$?")")
		return
	}
	if ! openssl x509 -in "$work/certs" -noout -checkend 604800 >/dev/null 2>&1; then
		problems+=("TLS: сертификат истекает через 7 дней или раньше либо не читается")
	else
		echo 'OK TLS: certificate expires in > 7 days'
	fi
}
probe() {
	problems=()
	probe_http /
	probe_http /api/v1/dict/category
	probe_tls
	((${#problems[@]} == 0))
}
notify() {
	local message=$1
	if "$dry_run"; then
		printf 'DRY RUN – Telegram message:\n%s\n' "$message"
		return
	fi
	# URL with token goes through stdin config, never argv or logs. Suppress
	# curl diagnostics and response body because they may contain credentials.
	if ! printf 'url = "https://api.telegram.org/bot%s/sendMessage"\n' "$TELEGRAM_BOT_TOKEN" |
		curl --config - --silent --fail --connect-timeout 10 --max-time 15 \
			--data-urlencode "chat_id=$TELEGRAM_CHAT_ID" --data-urlencode "text=$message" \
			--data-urlencode 'disable_web_page_preview=true' --output "$work/telegram.json"; then
		echo 'ERROR: Telegram delivery failed' >&2
		return 2
	fi
	# Telegram can report an application error in an HTTP 200 response.
	if ! grep -Eq '"ok"[[:space:]]*:[[:space:]]*true' "$work/telegram.json"; then
		echo 'ERROR: Telegram rejected message' >&2
		return 2
	fi
}
if ! probe; then
	printf 'First attempt failed:\n'
	printf '  %s\n' "${problems[@]}"
	echo 'Retrying in 30 seconds'
	sleep 30
	if ! probe; then
		printf 'FAIL:\n'
		printf '  %s\n' "${problems[@]}"
		message=$(
			printf '%s\n🔴 Внешняя доступность: обнаружены проблемы\n' "$host · GitHub"
			printf '%s\n' "${problems[@]}"
		)
		if [[ "$previous" != failed ]] || (($(date +%s) - last_alert >= 3600)); then
			notify "$message"
			if [[ -n "${GITHUB_OUTPUT:-}" ]]; then echo "alert_sent=true" >>"$GITHUB_OUTPUT"; fi
		else
			echo 'Alert suppressed – last outage notification was less than one hour ago'
		fi
		exit 1
	fi
fi
echo 'OK: all external uptime checks passed'
if [[ "$previous" == failed ]]; then
	notify "$(printf '%s\n✅ Внешняя доступность: восстановлено' "$host · GitHub")"
fi
