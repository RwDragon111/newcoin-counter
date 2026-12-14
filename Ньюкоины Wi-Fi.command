#!/bin/bash
# Finder opens this script in Terminal. Keep it compatible with macOS Bash 3.2.
set -eu
umask 077
cd "$(dirname "$0")"
export PATH="/usr/bin:/bin:/usr/sbin:/sbin:/opt/homebrew/bin:/usr/local/bin:$PATH"
case "${1:-}" in
  ""|--prepare) ;;
  *) echo "Запуск двойным щелчком. Для подготовки без запуска используйте --prepare."; exit 1 ;;
esac
if ! command -v node >/dev/null || ! node -e 'process.exit(Number(process.versions.node.split(".")[0]) >= 20 ? 0 : 1)'; then
  echo "Для телефонов нужен Node.js 20 или новее. Установите LTS с https://nodejs.org/ и повторите запуск."
  echo "Для работы на одном Mac откройте «Ньюкоины.command»."
  exit 1
fi
if ! /bin/bash "./Ньюкоины.command" --prepare; then
  echo "Не удалось подготовить Python. Проверьте интернет и распакуйте всю папку в доступное для записи место."
  exit 1
fi
export NEWCOINS_PYTHON="$HOME/Library/Application Support/Newcoins/runtime-4/bin/python"
exec node app/mac_wifi.mjs "$@"
