#!/usr/bin/env bash

if [ -z "$1" ]; then
    echo "Uso: $0 \"[x,y]\" ou $0 \"Texto\""
    exit 1
fi

# Remove colchetes e espaços extras
LIMPO=$(echo "$1" | tr -d '[] ')

# 1. Se for coordenada no formato numero,numero
if [[ "$LIMPO" =~ ^[0-9]+,[0-9]+$ ]]; then
    X="${LIMPO%,*}"
    Y="${LIMPO#*,}"

    echo "Executando tap em: X=$X Y=$Y"
    adb shell input tap "$X" "$Y"
    exit 0
fi

# 2. Caso contrário, busca o elemento pelo texto na tela
TEXTO="$1"
adb shell uiautomator dump /sdcard/view.xml >/dev/null 2>&1
XML=$(adb shell cat /sdcard/view.xml 2>/dev/null)

COORDS=$(echo "$XML" | grep -o "<node[^>]*text=\"[^\"]*${TEXTO}[^\"]*\"[^>]*>" | head -n 1 | grep -o 'bounds="\[[0-9]*,[0-9]*\]\[[0-9]*,[0-9]*\]"' | awk -F'[][,]+' '{
    x = int(($2 + $4) / 2);
    y = int(($3 + $5) / 2);
    print x, y
}')

if [ -n "$COORDS" ]; then
    echo "Executando tap em '$TEXTO': $COORDS"
    adb shell input tap $COORDS
else
    echo "Texto '$TEXTO' não encontrado."
    exit 1
fi

