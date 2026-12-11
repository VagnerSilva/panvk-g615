
#!/bin/bash

set -u

ADB="${ADB:-adb}"
DURATION="${1:-120}"
PACKAGE="${2:-}"
INTERVAL=1

if ! [[ "$DURATION" =~ ^[0-9]+$ ]] || [ "$DURATION" -lt 1 ]; then
    echo "Uso: $0 [segundos] [pacote_android]"
    exit 1
fi

if ! command -v "$ADB" >/dev/null 2>&1; then
    echo "ERRO: adb não encontrado."
    exit 1
fi

if ! "$ADB" get-state >/dev/null 2>&1; then
    echo "ERRO: aparelho não conectado ou ADB indisponível."
    exit 1
fi

root_shell() {
    "$ADB" shell su -c "$1" 2>/dev/null | tr -d '\r'
}

echo "Validando acesso privilegiado..."

ROOT_ID=$(root_shell id)
if ! echo "$ROOT_ID" | grep -q 'uid=0'; then
    echo "ERRO: KernelSU não concedeu acesso root."
    echo "$ROOT_ID"
    exit 1
fi

if [ -z "$PACKAGE" ]; then
    echo "Identificando aplicativo ativo..."

    FOCUS=$(
        "$ADB" shell dumpsys window 2>/dev/null |
        grep -E 'mCurrentFocus|mFocusedApp' |
        grep -oE '([A-Za-z0-9_]+\.)+[A-Za-z0-9_]+/' |
        head -n 1 |
        sed 's:/$::'
    )

    if [ -z "$FOCUS" ]; then
        FOCUS=$(
            "$ADB" shell dumpsys activity activities 2>/dev/null |
            grep -E 'mResumedActivity|topResumedActivity' |
            grep -oE '([A-Za-z0-9_]+\.)+[A-Za-z0-9_]+/' |
            head -n 1 |
            sed 's:/$::'
        )
    fi

    PACKAGE="$FOCUS"
fi

if [ -n "$PACKAGE" ] && ! [[ "$PACKAGE" =~ ^[A-Za-z0-9_.]+$ ]]; then
    echo "ERRO: nome de pacote inválido: $PACKAGE"
    exit 1
fi

if [ -z "$PACKAGE" ]; then
    echo "ERRO: não foi possível identificar o aplicativo ativo."
    echo "Execute novamente informando o pacote como segundo argumento."
    exit 1
fi

DEVICE=$("$ADB" shell getprop ro.product.model 2>/dev/null | tr -d '\r')
ANDROID=$("$ADB" shell getprop ro.build.version.release 2>/dev/null | tr -d '\r')
KERNEL=$("$ADB" shell uname -r 2>/dev/null | tr -d '\r')

STAMP=$(date '+%Y%m%d_%H%M%S')
OUT="bc_capture_$STAMP"

mkdir -p "$OUT" || exit 1

CSV="$OUT/samples.csv"
RAW="$OUT/device_raw.log"
REPORT="$OUT/report.txt"
LOGCAT="$OUT/logcat.txt"
RELEVANT="$OUT/relevant_log.txt"

printf '%s\n' \
"elapsed_s,gpu_freq_hz,gpu_load,mem_available_kb,mali_irq,mali_irq_delta,app_rss_kb,app_cpu_ticks,app_pids" \
> "$CSV"

cat > "$REPORT" <<EOF
PANVK BC1-B C7 - CAPTURA DE METRICAS
====================================
Dispositivo: $DEVICE
Android: $ANDROID
Kernel: $KERNEL
Pacote: $PACKAGE
Duracao solicitada: $DURATION segundos
Intervalo nominal: $INTERVAL segundo
Root: confirmado
Inicio: $(date '+%Y-%m-%d %H:%M:%S')

EOF

echo "============================================================"
echo " PANVK BC1-B C7 - CAPTURA DE METRICAS"
echo "============================================================"
echo "Device: $DEVICE"
echo "Android: $ANDROID"
echo "Kernel: $KERNEL"
echo "Package: $PACKAGE"
echo "Duration: $DURATION seconds"
echo "Output: $OUT"
echo "Root: confirmed"
echo "============================================================"

GPU_PATH="/sys/class/devfreq/13000000.mali"

read_irq() {
    root_shell "cat /proc/interrupts" |
    awk '
    BEGIN { total=0 }
    tolower($0) ~ /mali/ {
        for (i=2; i<=NF; i++)
            if ($i ~ /^[0-9]+$/)
                total += $i
    }
    END { print total }
    '
}

read_process_metrics() {
    PIDS=$("$ADB" shell pidof "$PACKAGE" 2>/dev/null | tr -d '\r')

    if [ -z "$PIDS" ]; then
        echo "0|0|0"
        return
    fi

    REMOTE_CMD="for p in $PIDS; do
        if [ -r /proc/\$p/status ]; then
            rss=\$(awk '/VmRSS:/ {print \$2; exit}' /proc/\$p/status 2>/dev/null)
            cpu=\$(awk '{sub(/^.*\\) /, \"\"); print \$12+\$13}' /proc/\$p/stat 2>/dev/null)
            case \"\$rss\" in ''|*[!0-9]*) rss=0 ;; esac
            case \"\$cpu\" in ''|*[!0-9]*) cpu=0 ;; esac
            echo \"\$p|\$rss|\$cpu\"
        fi
    done"

    PROCESS_DATA=$(root_shell "$REMOTE_CMD")

    echo "$PROCESS_DATA" |
    awk -F'|' '
    NF >= 3 {
        rss += $2
        cpu += $3
        count++
    }
    END {
        printf \"%d|%d|%d\n\", rss, cpu, count
    }'
}

GPU_INITIAL=$(root_shell "cat $GPU_PATH/cur_freq")
IRQ_PREVIOUS=$(read_irq)

START=$(date +%s)
SAMPLE=0

echo "Iniciando coleta..."
echo

while :; do
    NOW=$(date +%s)
    ELAPSED=$((NOW - START))

    if [ "$ELAPSED" -ge "$DURATION" ]; then
        break
    fi

    GPU_FREQ=$(root_shell "cat $GPU_PATH/cur_freq")
    GPU_LOAD=$(root_shell "cat $GPU_PATH/load")

    if [ -z "$GPU_LOAD" ]; then
        GPU_LOAD=$(root_shell "cat $GPU_PATH/utilization")
    fi

    MEM_AVAILABLE=$(
        root_shell "cat /proc/meminfo" |
        awk '/^MemAvailable:/ {print $2; exit}'
    )

    IRQ_TOTAL=$(read_irq)

    case "$GPU_FREQ" in
        ''|*[!0-9]*) GPU_FREQ="NA" ;;
    esac

    case "$GPU_LOAD" in
        ''|*[!0-9]*) GPU_LOAD="NA" ;;
    esac

    case "$MEM_AVAILABLE" in
        ''|*[!0-9]*) MEM_AVAILABLE="NA" ;;
    esac

    case "$IRQ_TOTAL" in
        ''|*[!0-9]*) IRQ_TOTAL=0 ;;
    esac

    IRQ_DELTA=$((IRQ_TOTAL - IRQ_PREVIOUS))
    if [ "$IRQ_DELTA" -lt 0 ]; then
        IRQ_DELTA=0
    fi

    PROCESS_METRICS=$(read_process_metrics)

    IFS='|' read -r RSS CPU_TICKS PID_COUNT <<EOF
$PROCESS_METRICS
EOF

    case "$RSS" in
        ''|*[!0-9]*) RSS=0 ;;
    esac

    case "$CPU_TICKS" in
        ''|*[!0-9]*) CPU_TICKS=0 ;;
    esac

    case "$PID_COUNT" in
        ''|*[!0-9]*) PID_COUNT=0 ;;
    esac

    SAMPLE=$((SAMPLE + 1))

    printf '%s,%s,%s,%s,%s,%s,%s,%s,%s\n' \
        "$ELAPSED" "$GPU_FREQ" "$GPU_LOAD" "$MEM_AVAILABLE" \
        "$IRQ_TOTAL" "$IRQ_DELTA" "$RSS" "$CPU_TICKS" "$PID_COUNT" \
        >> "$CSV"

    printf '[%03ds] GPU=%s | Load=%s | Mem=%s KiB | IRQ=%s (+%s) | RSS=%s KiB | CPU=%s | PIDs=%s\n' \
        "$ELAPSED" "$GPU_FREQ" "$GPU_LOAD" "$MEM_AVAILABLE" \
        "$IRQ_TOTAL" "$IRQ_DELTA" "$RSS" "$CPU_TICKS" "$PID_COUNT"

    {
        echo "=== SAMPLE $SAMPLE / ${ELAPSED}s ==="
        echo "GPU_FREQ=$GPU_FREQ"
        echo "GPU_LOAD=$GPU_LOAD"
        echo "MEM_AVAILABLE=$MEM_AVAILABLE"
        echo "IRQ_TOTAL=$IRQ_TOTAL"
        echo "IRQ_DELTA=$IRQ_DELTA"
        echo "RSS=$RSS"
        echo "CPU_TICKS=$CPU_TICKS"
        echo "PID_COUNT=$PID_COUNT"
        echo "PIDS=$("$ADB" shell pidof "$PACKAGE" 2>/dev/null | tr -d '\r')"
        echo
    } >> "$RAW"

    IRQ_PREVIOUS=$IRQ_TOTAL
    sleep "$INTERVAL"
done

echo
echo "Coletando logcat sem limpar o buffer..."

"$ADB" logcat -d -v threadtime > "$LOGCAT" 2>/dev/null

grep -Ei \
'panvk|vulkan|mali|kbase|gpu|memory|alloc|out of memory|oom|fault|error|fatal|crash' \
"$LOGCAT" > "$RELEVANT" 2>/dev/null || true

END=$(date +%s)
ACTUAL=$((END - START))

{
    echo "Fim: $(date '+%Y-%m-%d %H:%M:%S')"
    echo "Duracao real: $ACTUAL segundos"
    echo "Total de amostras: $SAMPLE"
    echo "Frequencia GPU inicial: $GPU_INITIAL"
    echo "Arquivos:"
    echo "  samples.csv"
    echo "  device_raw.log"
    echo "  logcat.txt"
    echo "  relevant_log.txt"
} >> "$REPORT"

echo "============================================================"
echo " COLETA CONCLUIDA"
echo "============================================================"
echo "Amostras: $SAMPLE"
echo "Duracao real: $ACTUAL segundos"
echo "Diretorio: $OUT"
echo "Relatorio: $REPORT"
echo "CSV: $CSV"
echo "Logcat: $LOGCAT"
echo "============================================================"
