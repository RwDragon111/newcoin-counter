#!/bin/bash
set -e
cd "$(dirname "$0")/app"
case "$(uname -m)" in
  arm64) UV="$PWD/runtime/arm64/uv"; URL="https://files.pythonhosted.org/packages/de/30/b3a343893681a569cbb74f8747a1c24e5f18ca9e07de0430aceaf9389ef4/uv-0.9.17-py3-none-macosx_11_0_arm64.whl"; SUM="4b8e5513d48a267bfa180ca7fefaf6f27b1267e191573b3dba059981143e88ef" ;;
  x86_64) UV="$PWD/runtime/intel/uv"; URL="https://files.pythonhosted.org/packages/d5/40/75f1529a8bf33cc5c885048e64a014c3096db5ac7826c71e20f2b731b588/uv-0.9.17-py3-none-macosx_10_12_x86_64.whl"; SUM="233b3d90f104c59d602abf434898057876b87f64df67a37129877d6dab6e5e10" ;;
  *) echo "Нужен Mac с процессором Intel или Apple Silicon"; exit 1 ;;
esac
ROOT="$HOME/Library/Application Support/Newcoins/runtime-4"
if [ ! -f "$ROOT/ready" ] || [ ! -x "$ROOT/bin/python" ]; then
  echo "Первый запуск. Идёт подготовка камеры, нужен интернет."
  if [ ! -x "$UV" ]; then
    WHEEL="$(mktemp -t newcoins)"
    trap 'rm -f "$WHEEL"' EXIT
    curl --fail --location --proto '=https' --output "$WHEEL" "$URL"
    test "$(shasum -a 256 "$WHEEL" | cut -d ' ' -f 1)" = "$SUM" || { echo "Ошибка проверки загрузчика"; exit 1; }
    mkdir -p "$(dirname "$UV")"
    unzip -p "$WHEEL" '*/scripts/uv' > "$UV"
    test -s "$UV" && chmod +x "$UV"
    rm -f "$WHEEL"
    trap - EXIT
  fi
  "$UV" venv --python 3.12 --allow-existing "$ROOT"
  "$UV" pip install --link-mode copy --python "$ROOT/bin/python" --only-binary :all: -r requirements.txt
  touch "$ROOT/ready"
fi
if [ "${1:-}" = "--prepare" ]; then exit 0; fi
exec "$ROOT/bin/python" -X utf8 counter.py "$@"
