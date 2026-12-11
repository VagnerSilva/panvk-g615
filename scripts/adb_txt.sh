#!/usr/bin/env bash

# Verifica se o parâmetro foi passado
if [ -z "$1" ]; then
    echo "Uso: $0 \"Texto do elemento\""
    exit 1
fi

TEXTO="$1"
REMOTE_XML="/sdcard/view.xml"
MAX_SCROLLS=50

TMP_XML=$(mktemp)
PREV_XML=$(mktemp)

trap 'rm -f "$TMP_XML" "$PREV_XML"' EXIT

# Faz o dump da tela
dump_screen() {
    adb shell uiautomator dump "$REMOTE_XML" >/dev/null 2>&1 || return 1
    adb shell cat "$REMOTE_XML" > "$TMP_XML" 2>/dev/null
    [ -s "$TMP_XML" ]
}

# Analisa XML, procura elemento e identifica área rolável
analyze_screen() {
    python3 - "$TMP_XML" "$TEXTO" <<'PY'
import sys
import re
import xml.etree.ElementTree as ET

filename, query = sys.argv[1], sys.argv[2]

try:
    root = ET.parse(filename).getroot()
except Exception:
    sys.exit(1)

query = query.lower()

# Procura texto ou descrição acessível
for node in root.iter("node"):
    values = [
        node.get("text", ""),
        node.get("content-desc", "")
    ]

    if not any(query in value.lower() for value in values):
        continue

    bounds = node.get("bounds", "")
    match = re.fullmatch(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", bounds)

    if match:
        x1, y1, x2, y2 = map(int, match.groups())
        x = (x1 + x2) // 2
        y = (y1 + y2) // 2

        print("FOUND", x, y)
        sys.exit(0)

# Identifica a maior área rolável
scrollables = []

for node in root.iter("node"):
    if node.get("scrollable") != "true":
        continue

    bounds = node.get("bounds", "")
    match = re.fullmatch(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", bounds)

    if not match:
        continue

    x1, y1, x2, y2 = map(int, match.groups())
    area = (x2 - x1) * (y2 - y1)

    if area > 0:
        scrollables.append((area, x1, y1, x2, y2))

if not scrollables:
    print("NO_SCROLL")
    sys.exit(0)

_, x1, y1, x2, y2 = max(scrollables)

print("SCROLL", x1, y1, x2, y2)
PY
}

# Captura inicial
if ! dump_screen; then
    echo "Erro ao capturar a tela."
    exit 1
fi

# Pesquisa e percorre o scroll
for ((i=0; i<=MAX_SCROLLS; i++)); do

    RESULT=$(analyze_screen)

    STATUS=$(echo "$RESULT" | awk '{print $1}')

    # Elemento encontrado
    if [ "$STATUS" = "FOUND" ]; then
        X=$(echo "$RESULT" | awk '{print $2}')
        Y=$(echo "$RESULT" | awk '{print $3}')

        echo "Elemento '$TEXTO' encontrado."
        echo "Coordenadas: X=$X Y=$Y"
        echo "Tocando em '$TEXTO' ($X $Y)"

        adb shell input tap "$X" "$Y"
        exit $?
    fi

    # Não existe área rolável
    if [ "$STATUS" = "NO_SCROLL" ]; then
        echo "Elemento não encontrado. Nenhuma área rolável disponível."
        exit 1
    fi

    # Limite de segurança
    if [ "$i" -eq "$MAX_SCROLLS" ]; then
        break
    fi

    X1=$(echo "$RESULT" | awk '{print $2}')
    Y1=$(echo "$RESULT" | awk '{print $3}')
    X2=$(echo "$RESULT" | awk '{print $4}')
    Y2=$(echo "$RESULT" | awk '{print $5}')

    # Calcula o gesto dentro da área rolável
    X=$(( (X1 + X2) / 2 ))
    Y_START=$(( Y1 + (Y2 - Y1) * 80 / 100 ))
    Y_END=$(( Y1 + (Y2 - Y1) * 20 / 100 ))

    cp "$TMP_XML" "$PREV_XML"

    echo "Percorrendo scroll ($((i + 1))/$MAX_SCROLLS)..."

    adb shell input swipe "$X" "$Y_START" "$X" "$Y_END" 500

    sleep 0.4

    if ! dump_screen; then
        echo "Erro ao atualizar a tela."
        exit 1
    fi

    # Detecta o fim do scroll
    if cmp -s "$TMP_XML" "$PREV_XML"; then
        echo "Fim do scroll alcançado."
        break
    fi

done

echo "Elemento '$TEXTO' não encontrado."
exit 1