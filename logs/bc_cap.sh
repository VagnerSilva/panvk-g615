
#!/bin/bash

set -u

ADB="${ADB:-adb}"
DURATION="${1:-120}"
PACKAGE="${2:-}"
INTERVAL=1
MAX_LOG_LINES=300

if ! [[ "$DURATION" =~ ^[0-9]+$ ]] || [ "$DURATION" -lt 1 ]; then
    echo "Uso: $0 [segundos] [pacote_opcional]"
    exit 1
fi

if ! command -v "$ADB" >/dev/null 2>&1; then
    echo "ERRO: adb não encontrado."
    exit 1
fi

if ! "$ADB" get-state >/dev/null 2>&1; then
    echo "ERRO: aparelho não conectado."
    exit 1
fi

root_shell() {
    "$ADB" shell su -c "$1" 2>/dev/null | tr -d '\r'
}

echo "Validando acesso privilegiado..."

ROOT_ID=$(root_shell "id")

if ! echo "$ROOT_ID" | grep -q 'uid=0'; then
    echo "ERRO: KernelSU não concedeu acesso root."
    echo "$ROOT_ID"
    exit 1
fi

echo "Identificando aplicativo ativo..."

if [ -z "$PACKAGE" ]; then
    PACKAGE=$(
        "$ADB" shell dumpsys window 2>/dev/null |
        sed -nE 's/.* u[0-9]+ ([A-Za-z0-9_.]+)\/.*/\1/p' |
        head -n 1 |
        tr -d '\r'
    )

    if [ -z "$PACKAGE" ]; then
        PACKAGE=$(
            "$ADB" shell dumpsys activity activities 2>/dev/null |
            sed -nE 's/.* u[0-9]+ ([A-Za-z0-9_.]+)\/.*/\1/p' |
            head -n 1 |
            tr -d '\r'
        )
    fi
fi

if [ -z "$PACKAGE" ] || ! [[ "$PACKAGE" =~ ^[A-Za-z0-9_.]+$ ]]; then
    echo "ERRO: pacote ativo não identificado ou inválido."
    exit 1
fi

DEVICE=$("$ADB" shell getprop ro.product.model 2>/dev/null | tr -d '\r')
ANDROID=$("$ADB" shell getprop ro.build.version.release 2>/dev/null | tr -d '\r')
KERNEL=$("$ADB" shell uname -r 2>/dev/null | tr -d '\r')

STAMP=$(date '+%Y%m%d_%H%M%S')
OUT="bc_capture_$STAMP"

if ! mkdir -p "$OUT"; then
    echo "ERRO: não foi possível criar $OUT"
    exit 1
fi

REPORT="$OUT/bc_report.txt"
CSV="$OUT/bc_report.csv"
RAW="$OUT/bc_raw.log"

printf '%s\n' \
    "PANVK BC1-B C7 - CAPTURA PASSIVA" \
    "Device: $DEVICE" \
    "Package: $PACKAGE" > "$RAW"

echo "Localizando dispositivo GPU..."

GPU_INFO=$(root_shell '
for d in /sys/class/devfreq/*; do
    [ -r "$d/cur_freq" ] || continue

    name=$(cat "$d/name" 2>/dev/null)
    base=${d##*/}

    case "$name $base" in
        *mali*|*Mali*|*MALI*)
            freq=$(cat "$d/cur_freq" 2>/dev/null)

            case "$freq" in
                ""|*[!0-9]*) continue ;;
            esac

            printf "%s|%s|%s\n" "$d" "$freq" "$name"
            exit 0
            ;;
    esac
done

if [ -r /sys/class/devfreq/13000000.mali/cur_freq ]; then
    freq=$(cat /sys/class/devfreq/13000000.mali/cur_freq 2>/dev/null)

    case "$freq" in
        ""|*[!0-9]*) exit 1 ;;
    esac

    printf "%s|%s|%s\n" \
        "/sys/class/devfreq/13000000.mali" \
        "$freq" \
        "Mali fallback"
fi
')

IFS='|' read -r GPU_PATH GPU_INITIAL GPU_NAME <<EOF
$GPU_INFO
EOF

if [ -z "${GPU_PATH:-}" ] || ! [[ "${GPU_INITIAL:-}" =~ ^[0-9]+$ ]]; then
    echo "ERRO: não foi possível localizar uma frequência Mali válida."
    echo "Dispositivos devfreq encontrados:"

    root_shell '
    for d in /sys/class/devfreq/*; do
        echo "PATH=$d NAME=$(cat "$d/name" 2>/dev/null) FREQ=$(cat "$d/cur_freq" 2>/dev/null)"
    done
    '

    exit 1
fi

echo "GPU: ${GPU_NAME:-Mali}"
echo "GPU path: $GPU_PATH"
echo "GPU initial: $GPU_INITIAL Hz"

PIDS=$(
    "$ADB" shell pidof "$PACKAGE" 2>/dev/null |
    tr -d '\r' |
    tr ' ' '\n' |
    grep -E '^[0-9]+$' |
    paste -sd ' ' -
)

if [ -z "$PIDS" ]; then
    echo "ERRO: processo de $PACKAGE não encontrado."
    echo "Mantenha o aplicativo aberto e execute novamente."
    exit 1
fi

read_irq() {
    root_shell "cat /proc/interrupts" |
    awk '
        BEGIN { total=0 }

        tolower($0) ~ /mali/ {
            for (i=2; i<=NF; i++) {
                if ($i ~ /^[0-9]+$/)
                    total += $i
            }
        }

        END {
            printf "%.0f\n", total
        }
    '
}

read_process_metrics() {
    PROCESS_ROWS=$(root_shell "
        for p in $PIDS; do
            if [ -r /proc/\$p/status ] && [ -r /proc/\$p/stat ]; then
                rss=\$(awk '/VmRSS:/ {print \$2; exit}' /proc/\$p/status)
                cpu=\$(sed 's/^.*) //' /proc/\$p/stat | awk '{print \$12+\$13}')

                case \"\$rss\" in
                    ''|*[!0-9]*) rss=0 ;;
                esac

                case \"\$cpu\" in
                    ''|*[!0-9]*) cpu=0 ;;
                esac

                echo \"\$rss|\$cpu\"
            fi
        done
    ")

    printf '%s\n' "$PROCESS_ROWS" |
    awk -F'|' '
        NF == 2 && $1 ~ /^[0-9]+$/ && $2 ~ /^[0-9]+$/ {
            rss += $1
            cpu += $2
            count++
        }

        END {
            printf "%d|%d|%d\n", rss, cpu, count
        }
    '
}

format_kb() {
    awk -v kb="$1" '
        BEGIN {
            if (kb ~ /^[0-9]+$/)
                printf "%.2f|%.3f", kb/1024, kb/1048576
            else
                printf "NA|NA"
        }
    '
}

IRQ_PREVIOUS=$(read_irq)

if ! [[ "$IRQ_PREVIOUS" =~ ^[0-9]+$ ]]; then
    IRQ_PREVIOUS=0
fi

printf '%s\n' \
'elapsed_s,gpu_freq_hz,gpu_load,mem_available_kb,mem_available_mb,mem_available_gb,mali_irq,mali_irq_delta,app_rss_kb,app_rss_mb,app_cpu_ticks,app_pids' \
> "$CSV"

echo
echo "============================================================"
echo " PANVK BC1-B C7 - DIAGNOSTIC CAPTURE"
echo "============================================================"
echo "Device: $DEVICE"
echo "Android: $ANDROID"
echo "Kernel: $KERNEL"
echo "Package: $PACKAGE"
echo "GPU: $GPU_NAME"
echo "GPU path: $GPU_PATH"
echo "Duration: $DURATION seconds"
echo "Output: $OUT"
echo "Root: confirmed"
echo "============================================================"
echo

START=$(date +%s)
SAMPLE=0

LAST_MEM_MB=NA
LAST_MEM_GB=NA
LAST_RSS_MB=NA
LAST_RSS_GB=NA

while :; do
    NOW=$(date +%s)
    ELAPSED=$((NOW - START))

    if [ "$ELAPSED" -ge "$DURATION" ]; then
        break
    fi

    CURRENT_PIDS=$(
        "$ADB" shell pidof "$PACKAGE" 2>/dev/null |
        tr -d '\r' |
        tr ' ' '\n' |
        grep -E '^[0-9]+$' |
        paste -sd ' ' -
    )

    if [ -n "$CURRENT_PIDS" ]; then
        PIDS=$CURRENT_PIDS
    fi

    GPU_FREQ=$(root_shell "cat $GPU_PATH/cur_freq")

    GPU_LOAD=$(root_shell "
        if [ -r $GPU_PATH/load ]; then
            cat $GPU_PATH/load
        elif [ -r $GPU_PATH/utilization ]; then
            cat $GPU_PATH/utilization
        else
            echo NA
        fi
    ")

    MEM_KB=$(
        root_shell "awk '/^MemAvailable:/ {print \$2; exit}' /proc/meminfo"
    )

    IRQ_TOTAL=$(read_irq)
    PROCESS_METRICS=$(read_process_metrics)

    IFS='|' read -r RSS_KB CPU_TICKS PID_COUNT <<EOF
$PROCESS_METRICS
EOF

    case "$GPU_FREQ" in
        ""|*[!0-9]*) GPU_FREQ=NA ;;
    esac

    case "$MEM_KB" in
        ""|*[!0-9]*) MEM_KB=NA ;;
    esac

    case "$IRQ_TOTAL" in
        ""|*[!0-9]*) IRQ_TOTAL=0 ;;
    esac

    case "$RSS_KB" in
        ""|*[!0-9]*) RSS_KB=0 ;;
    esac

    case "$CPU_TICKS" in
        ""|*[!0-9]*) CPU_TICKS=0 ;;
    esac

    case "$PID_COUNT" in
        ""|*[!0-9]*) PID_COUNT=0 ;;
    esac

    case "$GPU_LOAD" in
        ""|*[!0-9]*) GPU_LOAD=NA ;;
    esac

    IRQ_DELTA=$((IRQ_TOTAL - IRQ_PREVIOUS))

    if [ "$IRQ_DELTA" -lt 0 ]; then
        IRQ_DELTA=0
    fi

    MEM_FORMAT=$(format_kb "$MEM_KB")
    IFS='|' read -r MEM_MB MEM_GB <<EOF
$MEM_FORMAT
EOF

    RSS_FORMAT=$(format_kb "$RSS_KB")
    IFS='|' read -r RSS_MB RSS_GB <<EOF
$RSS_FORMAT
EOF

    LAST_MEM_MB=$MEM_MB
    LAST_MEM_GB=$MEM_GB
    LAST_RSS_MB=$RSS_MB
    LAST_RSS_GB=$RSS_GB

    SAMPLE=$((SAMPLE + 1))

    printf '%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s\n' \
        "$ELAPSED" "$GPU_FREQ" "$GPU_LOAD" \
        "$MEM_KB" "$MEM_MB" "$MEM_GB" \
        "$IRQ_TOTAL" "$IRQ_DELTA" \
        "$RSS_KB" "$RSS_MB" "$CPU_TICKS" "$PID_COUNT" \
        >> "$CSV"

    printf '[%03ds] GPU=%s Hz | Load=%s | Mem=%s MB (%s GB) | IRQ=%s (+%s) | RSS=%s MB (%s GB) | CPU=%s ticks | PIDs=%s\n' \
        "$ELAPSED" "$GPU_FREQ" "$GPU_LOAD" \
        "$MEM_MB" "$MEM_GB" \
        "$IRQ_TOTAL" "$IRQ_DELTA" \
        "$RSS_MB" "$RSS_GB" "$CPU_TICKS" "$PID_COUNT"

    printf '%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s\n' \
        "$ELAPSED" "$GPU_FREQ" "$GPU_LOAD" \
        "$MEM_KB" "$MEM_MB" "$MEM_GB" \
        "$IRQ_TOTAL" "$IRQ_DELTA" \
        "$RSS_KB" "$RSS_MB" "$CPU_TICKS" "$PID_COUNT" \
        >> "$RAW"

    IRQ_PREVIOUS=$IRQ_TOTAL

    sleep "$INTERVAL"
done

END=$(date +%s)
ACTUAL=$((END - START))

echo
echo "Capturando somente mensagens relevantes do logcat..."

LOG_LINES=$(
    "$ADB" logcat -d -t 2000 -v threadtime 2>/dev/null |
    grep -Ei \
    'BC[1-7]|Formats tested|Data mismatches|Total input|Total staging|Total GPU submits|Total copies|PanVK|Vulkan|Mali|staging|upload|submit|mismatch|PASS|FAIL|SKIP|out of memory|fault' |
    tail -n "$MAX_LOG_LINES"
)

if [ -n "$LOG_LINES" ]; then
    printf '%s\n' "$LOG_LINES" >> "$RAW"
fi

extract_value() {
    awk -v key="$1" '
        BEGIN {
            pattern="(^|[^a-z])" tolower(key) "[[:space:]]*:"
        }

        {
            line=tolower($0)

            if (match(line, pattern)) {
                value=substr($0, RSTART + RLENGTH)
                sub(/^[[:space:]]+/, "", value)
                sub(/[[:space:]]+$/, "", value)
            }
        }

        END {
            if (value == "")
                print "NOT_EXPOSED"
            else
                print value
        }
    ' "$RAW"
}

FORMATS=$(extract_value "Formats tested")
PASS=$(extract_value "PASS")
FAIL=$(extract_value "FAIL")
SKIP=$(extract_value "SKIP")
MISMATCH=$(extract_value "Data mismatches")
INPUT=$(extract_value "Total input")
STAGING=$(extract_value "Total staging")
SUBMITS=$(extract_value "Total GPU submits")
COPIES=$(extract_value "Total copies")

cat > "$REPORT" <<EOF
================ DIAGNOSTIC SUMMARY =======================

Device               : $DEVICE
Android              : $ANDROID
Kernel               : $KERNEL
Package              : $PACKAGE
Capture duration     : $ACTUAL seconds
Samples              : $SAMPLE

Formats tested       : $FORMATS
PASS                 : $PASS
FAIL                 : $FAIL
SKIP                 : $SKIP
Data mismatches      : $MISMATCH

Total input          : $INPUT
Total staging        : $STAGING
Total GPU submits    : $SUBMITS
Total copies         : $COPIES

System metrics:
GPU initial          : $GPU_INITIAL Hz
GPU path             : $GPU_PATH
MemAvailable final   : $LAST_MEM_MB MB ($LAST_MEM_GB GB)
RSS final            : $LAST_RSS_MB MB ($LAST_RSS_GB GB)
Memory conversion    : 1 MB = 1024 KB; 1 GB = 1024 MB

Potential bottleneck:
 - Staging overhead: requires upload/staging counters
 - GPU synchronization: requires wait/sync counters
 - Upload submission fragmentation: requires submit/copy counters

============================================================
EOF

if [ "$FORMATS" = "7" ] &&
   [ "$PASS" = "7" ] &&
   [ "$FAIL" = "0" ] &&
   [ "$SKIP" = "0" ] &&
   [ "$MISMATCH" = "0" ]; then

    echo "RESULT: ALL FORMATS PASSED" >> "$REPORT"
else
    echo "RESULT: INCOMPLETE - TEST COUNTERS NOT CONFIRMED" >> "$REPORT"
fi

cat >> "$REPORT" <<EOF

============================================================
Reports:
  bc_report.txt
  bc_report.csv
  bc_raw.log
============================================================
EOF

echo
cat "$REPORT"

echo
echo "Amostras: $SAMPLE"
echo "Linhas relevantes em bc_raw.log: $(wc -l < "$RAW" | tr -d ' ')"
echo "Diretório: $OUT"
