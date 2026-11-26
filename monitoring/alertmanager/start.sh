#!/bin/sh
# Entry point of the alertmanager container (busybox sh). Puts the Telegram
# secrets from the environment into the config, then starts Alertmanager.
# /tmp is a tmpfs (see docker-compose.yml): the secrets never reach a volume.
set -eu

# A chat id is a non-zero integer; a group's is negative.
case "${TELEGRAM_CHAT_ID#-}" in
  '' | 0* | *[!0-9]*)
    echo "start.sh: TELEGRAM_CHAT_ID must be a number, such as 123456789 or -1001234567890" >&2
    exit 1
    ;;
esac

umask 077
printf '%s' "$TELEGRAM_BOT_TOKEN" > /tmp/telegram-token
sed "s/__TELEGRAM_CHAT_ID__/$TELEGRAM_CHAT_ID/" /etc/alertmanager/alertmanager.yml > /tmp/alertmanager.yml

# An empty cluster address turns off the gossip of an Alertmanager cluster: there is one instance.
exec /bin/alertmanager \
  --config.file=/tmp/alertmanager.yml \
  --storage.path=/alertmanager \
  --data.retention=8760h \
  --cluster.listen-address=
