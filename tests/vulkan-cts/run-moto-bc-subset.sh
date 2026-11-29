#!/bin/sh
set -eu

if [ "$#" -ne 5 ]; then
   echo "usage: ANDROID_SERIAL=... CTS_SOURCE_REV=... $0 DEQP_VK PANVK_ICD LOADER_SO EXPECTED_ICD_SHA256 OUTPUT_DIR" >&2
   exit 2
fi

SCRIPT_DIR=$(cd "$(dirname "$0")" && pwd)
DEQP_VK=$1
PANVK_ICD=$2
LOADER_SO=$3
CASELIST=$SCRIPT_DIR/moto-bc-cases.txt
EXPECTED_ICD_SHA256=$4
OUTPUT_DIR=$5
SERIAL=${ANDROID_SERIAL:-}
CTS_SOURCE_REV=${CTS_SOURCE_REV:-}
PACKAGE=${CTS_PACKAGE:-org.panvk.presenttest}
TIME_LIMIT=${CTS_TIME_LIMIT:-600s}

for input in "$DEQP_VK" "$PANVK_ICD" "$LOADER_SO" "$CASELIST"; do
   test -s "$input" || {
      echo "missing or empty input: $input" >&2
      exit 1
   }
done
test -n "$SERIAL" || {
   echo "ANDROID_SERIAL must identify the Moto G86" >&2
   exit 1
}
test -n "$CTS_SOURCE_REV" || {
   echo "CTS_SOURCE_REV must identify the built VK-GL-CTS source" >&2
   exit 1
}
case "$SERIAL" in *[!A-Za-z0-9._:-]*)
   echo "invalid Android serial" >&2
   exit 1
esac
case "$PACKAGE" in *[!A-Za-z0-9._]*)
   echo "invalid Android package name" >&2
   exit 1
esac
case "$TIME_LIMIT" in *s) TIME_SECONDS=${TIME_LIMIT%s} ;; *)
   echo "CTS_TIME_LIMIT must be a positive duration in seconds, such as 600s" >&2
   exit 1
   ;;
esac
case "$TIME_SECONDS" in ''|*[!0-9]*|0*)
   echo "CTS_TIME_LIMIT must contain a positive integer number of seconds" >&2
   exit 1
   ;;
esac
test "$TIME_SECONDS" -le 900 || {
   echo "CTS_TIME_LIMIT may not exceed 900 seconds" >&2
   exit 1
}
case "$EXPECTED_ICD_SHA256" in
   *[!0-9a-f]*|'')
      echo "EXPECTED_ICD_SHA256 must be a lowercase SHA-256 digest" >&2
      exit 1
      ;;
esac
test "${#EXPECTED_ICD_SHA256}" -eq 64 || {
   echo "EXPECTED_ICD_SHA256 must contain 64 hexadecimal characters" >&2
   exit 1
}

readelf -h "$DEQP_VK" | grep -q 'AArch64' || {
   echo "deqp-vk must be an AArch64 executable" >&2
   exit 1
}
readelf -h "$PANVK_ICD" | grep -q 'AArch64' || {
   echo "PanVK ICD must be an AArch64 shared object" >&2
   exit 1
}
readelf -h "$LOADER_SO" | grep -q 'AArch64' || {
   echo "PanVK loader adapter must be an AArch64 shared object" >&2
   exit 1
}
awk '
   NF == 0 { invalid = 1; next }
   /^dEQP-VK\.api\.info\.format_properties\.bc/ { format_properties++; next }
   /^dEQP-VK\.api\.info\.image_format_properties\.(1d|2d|3d)\.(linear|optimal)\.bc/ { image_properties++; next }
   /^dEQP-VK\.image\.host_image_copy\.properties\.properties$/ { host_copy++; next }
   /^dEQP-VK\.image\.host_image_copy\.query\.(linear|optimal)\.bc/ { host_copy++; next }
   { printf "case outside BC CTS scope: %s\n", $0 > "/dev/stderr"; exit 1 }
   END {
      if (invalid || NR != 117 || format_properties != 16 ||
          image_properties != 96 || host_copy != 5) {
         printf "expected 16 format, 96 image-format, and 5 host-copy cases; got %d, %d, and %d\n",
                format_properties, image_properties, host_copy > "/dev/stderr"
         exit 1
      }
   }
' "$CASELIST" || {
   echo "case list must contain only BC format-properties and host-image-copy cases" >&2
   exit 1
}
test -z "$(sort "$CASELIST" | uniq -d)" || {
   echo "case list contains duplicates" >&2
   exit 1
}
test ! -e "$OUTPUT_DIR" || {
   echo "output directory already exists: $OUTPUT_DIR" >&2
   exit 1
}
mkdir -p "$OUTPUT_DIR"

ICD_SHA256=$(sha256sum "$PANVK_ICD" | awk '{print $1}')
test "$ICD_SHA256" = "$EXPECTED_ICD_SHA256" || {
   echo "PanVK ICD SHA-256 mismatch: expected $EXPECTED_ICD_SHA256, got $ICD_SHA256" >&2
   exit 1
}
DEQP_SHA256=$(sha256sum "$DEQP_VK" | awk '{print $1}')
LOADER_SHA256=$(sha256sum "$LOADER_SO" | awk '{print $1}')
CASELIST_SHA256=$(sha256sum "$CASELIST" | awk '{print $1}')
ICD_BUILD_ID=$(readelf -n "$PANVK_ICD" | awk '/Build ID/ {print $3; exit}')
DEQP_BUILD_ID=$(readelf -n "$DEQP_VK" | awk '/Build ID/ {print $3; exit}')
CASE_COUNT=$(awk 'END {print NR}' "$CASELIST")

adb -s "$SERIAL" get-state | grep -qx device || {
   echo "Android device unavailable: $SERIAL" >&2
   exit 1
}
DEVICE=$(adb -s "$SERIAL" shell getprop ro.product.device | tr -d '\r')
MODEL=$(adb -s "$SERIAL" shell getprop ro.product.model | tr -d '\r')
ABI=$(adb -s "$SERIAL" shell getprop ro.product.cpu.abi | tr -d '\r')
ANDROID_RELEASE=$(adb -s "$SERIAL" shell getprop ro.build.version.release | tr -d '\r')
ANDROID_SDK=$(adb -s "$SERIAL" shell getprop ro.build.version.sdk | tr -d '\r')
SOC=$(adb -s "$SERIAL" shell getprop ro.soc.model | tr -d '\r')
KERNEL=$(adb -s "$SERIAL" shell uname -r | tr -d '\r')
test "$DEVICE" = nice && test "$MODEL" = "moto g86 5G" && test "$ABI" = arm64-v8a || {
   echo "refusing unexpected target: device=$DEVICE model=$MODEL abi=$ABI" >&2
   exit 1
}

APP_UID=$(adb -s "$SERIAL" shell run-as "$PACKAGE" id | tr -d '\r')
case "$APP_UID" in uid=0*) echo "refusing to execute as root" >&2; exit 1 ;; esac
adb -s "$SERIAL" shell run-as "$PACKAGE" test -r /dev/mali0 || {
   echo "test app UID cannot access /dev/mali0" >&2
   exit 1
}

RUN_ID=$(date -u +%Y%m%dT%H%M%SZ)-$$
STAGE="/data/local/tmp/panvk-cts-$RUN_ID"
APP_DIR="/data/user/0/$PACKAGE/files/panvk-cts-$RUN_ID"
adb -s "$SERIAL" shell mkdir "$STAGE"
adb -s "$SERIAL" push "$DEQP_VK" "$STAGE/deqp-vk" >/dev/null
adb -s "$SERIAL" push "$PANVK_ICD" "$STAGE/panvk-icd.so" >/dev/null
adb -s "$SERIAL" push "$LOADER_SO" "$STAGE/panvk-loader.so" >/dev/null
adb -s "$SERIAL" push "$CASELIST" "$STAGE/cases.txt" >/dev/null

adb -s "$SERIAL" shell run-as "$PACKAGE" mkdir "$APP_DIR"
for file in deqp-vk panvk-icd.so panvk-loader.so cases.txt; do
   adb -s "$SERIAL" shell run-as "$PACKAGE" cp "$STAGE/$file" "$APP_DIR/$file"
done
adb -s "$SERIAL" shell run-as "$PACKAGE" chmod 700 "$APP_DIR/deqp-vk" "$APP_DIR/panvk-loader.so"
adb -s "$SERIAL" shell run-as "$PACKAGE" chmod 600 "$APP_DIR/panvk-icd.so" "$APP_DIR/cases.txt"
REMOTE_ICD_SHA256=$(adb -s "$SERIAL" shell run-as "$PACKAGE" sha256sum "$APP_DIR/panvk-icd.so" | awk '{print $1}' | tr -d '\r')
test "$REMOTE_ICD_SHA256" = "$EXPECTED_ICD_SHA256" || {
   echo "staged PanVK ICD SHA-256 mismatch: $REMOTE_ICD_SHA256" >&2
   exit 1
}

adb -s "$SERIAL" shell run-as "$PACKAGE" /system/bin/timeout -k 5s "$TIME_LIMIT" \
   /system/bin/env \
   "PANVK_CTS_ICD=$APP_DIR/panvk-icd.so" \
   "$APP_DIR/deqp-vk" \
   "--deqp-vk-library-path=$APP_DIR/panvk-loader.so" \
   "--deqp-caselist-file=$APP_DIR/cases.txt" \
   "--deqp-log-filename=$APP_DIR/results.qpa" \
   --deqp-log-images=disable >"$OUTPUT_DIR/console.log" 2>&1 || RUN_STATUS=$?
RUN_STATUS=${RUN_STATUS:-0}

if adb -s "$SERIAL" shell run-as "$PACKAGE" test -s "$APP_DIR/results.qpa"; then
   adb -s "$SERIAL" exec-out run-as "$PACKAGE" cat "$APP_DIR/results.qpa" >"$OUTPUT_DIR/results.qpa"
else
   echo "CTS produced no non-empty QPA log" >&2
fi

{
   printf 'run_id=%s\n' "$RUN_ID"
   printf 'device_model=%s\n' "$MODEL"
   printf 'device_codename=%s\n' "$DEVICE"
   printf 'android_abi=%s\n' "$ABI"
   printf 'android_release=%s\n' "$ANDROID_RELEASE"
   printf 'android_sdk=%s\n' "$ANDROID_SDK"
   printf 'soc=%s\n' "$SOC"
   printf 'kernel=%s\n' "$KERNEL"
   printf 'app_uid=%s\n' "$APP_UID"
   printf 'cts_source_revision=%s\n' "$CTS_SOURCE_REV"
   printf 'deqp_vk_sha256=%s\n' "$DEQP_SHA256"
   printf 'deqp_vk_build_id=%s\n' "$DEQP_BUILD_ID"
   printf 'panvk_icd_sha256=%s\n' "$ICD_SHA256"
   printf 'panvk_icd_build_id=%s\n' "$ICD_BUILD_ID"
   printf 'panvk_loader_sha256=%s\n' "$LOADER_SHA256"
   printf 'caselist_sha256=%s\n' "$CASELIST_SHA256"
   printf 'case_count=%s\n' "$CASE_COUNT"
   printf 'timeout=%s\n' "$TIME_LIMIT"
   printf 'exit_status=%s\n' "$RUN_STATUS"
} >"$OUTPUT_DIR/metadata.txt"

adb -s "$SERIAL" shell rm -f "$STAGE/deqp-vk" "$STAGE/panvk-icd.so" "$STAGE/panvk-loader.so" "$STAGE/cases.txt"
adb -s "$SERIAL" shell rmdir "$STAGE"
if test -f "$OUTPUT_DIR/results.qpa"; then
   adb -s "$SERIAL" shell run-as "$PACKAGE" rm -f "$APP_DIR/results.qpa"
fi
adb -s "$SERIAL" shell run-as "$PACKAGE" rm -f "$APP_DIR/deqp-vk" "$APP_DIR/panvk-icd.so" "$APP_DIR/panvk-loader.so" "$APP_DIR/cases.txt"
adb -s "$SERIAL" shell run-as "$PACKAGE" rmdir "$APP_DIR"

echo "CTS exit status: $RUN_STATUS"
echo "Evidence: $OUTPUT_DIR"
exit "$RUN_STATUS"
