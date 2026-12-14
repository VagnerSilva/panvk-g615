---
name: fauxvktest-app
description: "Use to import verified PanVK drivers into FauxVulkanTest or PanProbe and to run and diagnose FauxVulkanTest on an ADB-connected Android device. Covers app package and driver identity, safe UI-controlled import, bounded logcat collection, isolated reruns, and report comparison without accessing private app databases."
---

# FauxVulkanTest on a connected device

Operate the installed `com.faux.vktest` application on the connected device
and import the same verified ICD into PanProbe (`dev.zenithblue.panvktest`)
when a targeted test uses that app. This is an execution and
evidence-collection skill, not a driver build skill. Use the PanVK
build/testing skills for provenance and source diagnosis.

## Non-negotiable boundaries

- Use the `adb` client available in the current environment. Prefer `adb` from
  `PATH`. Only when it is absent may the workflow fall back to a platform-tools
  installation already present in the environment, including an existing
  Windows `adb.exe` reachable through WSL interop.
- Do not search for, copy, inspect, or modify app databases, shared
  preferences, internal `/data/user` storage, or private package state.
- Do not use root, `run-as`, `su`, filesystem remounts, or direct writes to the
  app's private driver directory.
- Use the application's visible UI and exported Android activities only.
- Preserve the currently selected driver until the intended package is
  explicitly selected through the Drivers tab.
- Do not upload reports automatically.

## Establish the run

1. Resolve an existing client without installing or moving tools:

```sh
if command -v adb >/dev/null 2>&1; then
  ADB="$(command -v adb)"
elif test -x /mnt/c/Users/"$USER"/AppData/Local/Android/Sdk/platform-tools/adb.exe; then
  ADB=/mnt/c/Users/"$USER"/AppData/Local/Android/Sdk/platform-tools/adb.exe
else
  set -- /mnt/c/Users/*/AppData/Local/Android/Sdk/platform-tools/adb.exe
  if test "$#" -eq 1 && test -x "$1"; then
    ADB="$1"
  else
    echo "BLOCKED: no unique existing adb client available" >&2
    exit 1
  fi
fi
"$ADB" devices -l
"$ADB" shell getprop ro.product.manufacturer
"$ADB" shell getprop ro.product.model
"$ADB" shell getprop ro.build.version.sdk
"$ADB" shell getprop ro.hardware
```

2. Confirm the test app:

```sh
"$ADB" shell dumpsys package com.faux.vktest
```

Record `versionName`, `versionCode`, ABI, model, Android SDK and serial.

3. Confirm the custom-driver selection in the visible UI. Record the displayed
   package name, the ICD SHA-256 from the build handoff, and the expected
   `driverInfo`.

4. Confirm the screen is awake/unlocked before UI automation:

```sh
"$ADB" shell dumpsys window displays
```

If `mAwake=false`, `mShowingLockscreen=true`, or keyguard appears, stop and ask
the user to unlock it. Do not bypass the lockscreen.

## Drive the UI safely

Use resource IDs or freshly dumped bounds, never stale fixed coordinates:

```sh
"$ADB" shell uiautomator dump /sdcard/window.xml
"$ADB" shell cat /sdcard/window.xml
```

Map clickable nodes by their `text`, `content-desc`, `resource-id`, and
`bounds`. Tap the midpoint. Re-dump after every page transition.

Useful activities:

```sh
"$ADB" shell am start -W \
  -n com.faux.vktest/com.khronos.vulkan_samples.SampleLauncherActivity
"$ADB" shell am start -W \
  -n com.faux.vktest/com.khronos.vulkan_samples.validate.ValidateActivity \
  --ez autostart false
```

The installed UI does not expose a single-check intent. Each validation check
already runs in a separate process, so collect the whole bounded run and
analyze the focal case from it. Do not claim a single-case run when the app
ran the complete validation workflow.

## Driver file import

1. Give the package a unique, sortable destination derived from the ICD hash:
   `Pankv-<12-char-sha>-<variant>.adpkg.zip`. This capitalization matches the
   Faux importer materialized driver-list entries on the Moto. For PanProbe,
   use an equally unique raw name such as `PanVK-<12-char-sha>-<variant>.so`.
   Do not reuse a previous filename or copy a package with a generic
   `Pankv-G615-v0.1.0` name.
2. Read `meta.json` from the local ZIP before pushing it. Record:
   - `meta.json.name` (the internal package name);
   - the ZIP filename/stem (the public document name);
   - ICD SHA-256, Build ID, and expected `driverInfo`.
   PanProbe does not consume ADPKG; extract the verified `.so` and record its
   SHA-256 and Build ID before selecting it.
3. Push the uniquely named file to `/sdcard/Download` and trigger media
   discovery once:

```sh
"$ADB" shell am broadcast -a android.intent.action.MEDIA_SCANNER_SCAN_FILE \
  -d "file:///sdcard/Download/$FILE_NAME"
```

4. Open the picker from the intended app and identify that app before and
   after the DocumentsUI transition:
   - Faux: `com.faux.vktest`, then `Drivers > Adicionar driver (ZIP)`.
   - PanProbe: `dev.zenithblue.panvktest`, then select `Imported .so` and
     `Select .so file`.

   Resolve every tap from a fresh `uiautomator dump`; never carry coordinates
   across a page transition. If DocumentsUI was opened by the other app, cancel
   it and reopen the intended app's picker. Never accept an apparent match
   shown by the wrong package.
5. In DocumentsUI, navigate explicitly to `moto g86 5G > Download`. Do not
   depend on search: MediaStore search may temporarily omit a just-pushed file
   even while the file exists in Download. Open `Mais opções > Ordenar por…`
   and select `Modificado (mais recente primeiro)`. Scroll only if needed.
   Locate the exact `android:id/title` equal to the unique ZIP or `.so`
   filename and tap the center of that node's parent
   `com.google.android.documentsui:id/item_root`. Before tapping, require the
   parent bounds to be fully inside the visible content region and above
   `android:id/navigationBarBackground`; if the row is clipped, scroll once
   more to center it. Never tap by row position, a partial name, or a visually
   similar package, and never tap a row whose midpoint lies in the navigation
   or gesture area.
6. After the Faux picker returns, require one fresh driver-list hierarchy
   containing:
   - a public row whose text equals the unique ZIP stem; and
   - the expected `meta.json.name` on the adjacent description row.
   If the import count did not increase or either text is absent, stop as
   `BLOCKED`; do not interpret a package name shown elsewhere as proof. One
   `am force-stop com.faux.vktest` and cold relaunch may be used to rebuild the
   visible driver list after an import count change. If the exact pair still
   does not materialize, keep the run `BLOCKED`; do not retry another visually
   similar entry.

   After the PanProbe picker returns, require `Imported file: <unique .so
   filename>` and the `Imported .so` driver card to be selected. If the label
   is absent or names another file, do not run; re-importing replaces the
   single `libimported.so` slot.
7. In Faux, tap the row selected by those two exact labels from the current
   dump, then re-dump. Require the new entry to carry `Em uso`; also require
   the header `Driver: <ZIP stem>` to match. If an older driver remains
   active, do not launch.
8. In Faux, navigate to `Rodar` and re-dump. Require both:
   - `Driver: <ZIP stem>` in the toolbar; and
   - the expected selected package identity before tapping validation.
9. In the resulting report, require `driver.selection == <ZIP stem>` and
   `driver.library_sha256 == <expected SHA-256>`. A run with any mismatch is
   `FAIL` evidence for driver selection, not a runtime result. PanProbe must
   instead be checked through its Info/Tests result artifacts for
   `driverType == Imported .so`, the imported filename, and the expected
   ICD SHA-256/build identity.

Never copy the package into the app's private driver directory. Do not delete,
rename, or overwrite a previously imported driver to work around duplicate
names.

## Bounded collection

Create a task-local evidence directory. Record a local start timestamp before
launch and collect by that boundary:

```sh
START="$("$ADB" shell date +%s)"
"$ADB" logcat -d -v threadtime -T "MM-DD HH:MM:SS.000"
```

Derive the logcat time from the host only after confirming the device clock
offset. Keep complete logcat, UI summaries and report JSON separately.

Before forcing a process stop, inspect:

```sh
"$ADB" shell pidof com.faux.vktest
"$ADB" shell ps -A
"$ADB" shell dumpsys activity activities
```

Stop only the isolated FauxVulkanTest process with
`am force-stop com.faux.vktest`. Do not reboot, reset GPU state, clear logcat,
or kill system processes.

## Evidence to retain

For every run retain:

- device serial/model/SoC/Android SDK;
- app version and selected driver name;
- ICD build ID and SHA-256 from the package handoff;
- first and final UI summary;
- exact check verdicts and evidence;
- complete bounded logcat;
- whether a child process or tombstone appeared;
- command exit status or UI completion state.

Search extracted evidence for the focal test, crash signal, driver load path,
Mesa/PanVK identity, Kbase failure and `VK_ERROR_DEVICE_LOST`. A PASS requires
the expected checks and completed execution; an app launch or enumeration is
not a functional PASS.

## Analysis and handoff

Classify each run:

- `PASS`: focal test and all required evidence completed.
- `FAIL`: crash, timeout, device-lost, mismatch, or unexpected verdict.
- `BLOCKED`: unavailable prerequisite such as adb, unlock, loader/package, or
  required permission.
- `NOT EXECUTED`: optional gate not run.

Compare against a baseline only when the same app version, device, workload,
package context, and check are known. Do not infer a performance result from
one run or attribute a later child-process crash to the preceding check
without evidence.

Hand source-level diagnosis to [gpu-testing-profiling](../gpu-testing-profiling/SKILL.md)
and [panfrost-panvk](../panfrost-panvk/SKILL.md). Hand build/package
provenance to [panvk-build-validation](../panvk-build-validation/SKILL.md).
