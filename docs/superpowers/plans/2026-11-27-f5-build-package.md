# F5: build e pacotes no novo pin, plano de implementação

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** gerar ICDs Android/Bionic e glibc a partir de `$NEWPIN` + a série rebaseada, com proveniência completa, e um pacote glibc que o Bachata importe como PanVK (não como Turnip).

**Architecture:** reaproveita `build-android.sh`, `build-glibc.sh`, `package-android-adpkg.sh`, `package-glibc.sh`, `validate-binary.sh` e o workflow `.github/workflows/build.yml`. A correção do Bachata fica isolada no `package-glibc.sh` e pode ser entregue antes do rebase, sobre o pin atual.

**Tech Stack:** Meson/Ninja, NDK r30 (`30.0.16248370`, API 35 no CI), rustc 1.85.1, gcc aarch64 13.3, Python `unittest`.

**Spec:** [índice](2026-11-27-mesa27-rebase-index.md); `docs/RELEASE.md`; skill `panvk-build-validation`.

## Global Constraints

- Build só em área descartável ou no CI; `BDIR` novo depois de trocar o cross file.
- Geradores de código no host; dependências Android do prefixo NDK, nunca do pkg-config do host.
- O `work/ndk/30.0.16248370/toolchains/llvm/prebuilt/linux-x86_64/bin` local está **vazio** (verificado em 2026-11-27): builds locais precisam de `./scripts/fetch-ndk.sh` (autorização) ou do CI.
- Um build PASS não é validação de comportamento; os gates de execução ficam na F6.
- Pacotes de desenvolvimento não são release; seguir `docs/RELEASE.md` para release.

## Review Focus

- Bachata importa o zip glibc como `backend: TURNIP_ADRENOTOOLS` com `freedreno_icd.aarch64.json` e às vezes volta sozinho para outro driver (observado em 2026-11-27). O pacote precisa ser reconhecido como `PANVK_KBASE`.
- ICD glibc sem o Kraid quando a F4/Task 2 foi aprovada: o build passa, mas o compilador é outro. Checar o binário.
- `series-manifest.json` com um patch a mais ou a menos que a árvore aplicada: proveniência falsa. Comparar com o log do `apply-patches.sh`.
- `driverInfo` ainda com `git-13baeb70c0` depois do rebase: a identidade está errada.
- Nome do pacote igual ao de um build anterior com hash diferente: os apps guardam pelo nome. O nome inclui `$NEWPIN8` e os 8 primeiros dígitos do hash da ICD.

---

### Task 1: pacote glibc reconhecido pelo Bachata (pode ser feito antes do rebase)

**Files:**
- Modify: `scripts/package-glibc.sh`
- Test: `tests/test_package_glibc_bachata.py` (novo)

**Interfaces:**
- Produces: zip com `meta.json`, `libvulkan_panfrost.so`, `panvk_icd.aarch64.json`, `SHA256SUMS.txt`, `VALIDATION.json`, `CI-BUILD.json`, `series-manifest.json` e os campos de perfil que o Bachata lê (`vendorId`, `gpuId`, `panArch`, `frontend`, `kbaseUapi`, `mesaCommit`, `patchSeriesId`).

- [ ] **Step 1: levantar o formato aceito (leitura no aparelho, com autorização).** Comparar `files/vulkan-drivers/installed/panvk-244793347e1d591f/` (importado como `PANVK_KBASE`) com `turnip-0df97a36c2787b43/` (o nosso, importado como Turnip): nomes de arquivo e campos de `meta.json`, `BACHATA-DISTRIBUTION.json`, `SOURCE.json`. Registrar no `tests/bachata/README.md` qual campo ou nome decide o `backend`.
- [ ] **Step 2: teste que falha.** `test_glibc_zip_is_panvk_for_bachata`: gera o zip com uma ICD falsa e verifica que existe `panvk_icd.aarch64.json` (e não `freedreno_icd*`), que o manifesto aponta para `libvulkan_panfrost.so` e que os campos do Step 1 estão presentes com `panArch: 11`, `frontend: "CSF"`, `kbaseUapi: "1.21"`.
- [ ] **Step 3: rodar.** `python3 -m unittest tests/test_package_glibc_bachata.py -v`. Esperado: FAIL.
- [ ] **Step 4: ajustar o `package-glibc.sh`** para emitir o nome de manifesto e os campos do Step 1. O `gpuId` vem do log de execução do Moto, não do perfil MC6; sem esse valor confirmado, omitir o campo.
- [ ] **Step 5: rodar.** Esperado: PASS.
- [ ] **Step 6: execução no aparelho (com autorização).** Importar no Bachata; `installed-driver.json` deve mostrar `"backend": "PANVK_KBASE"`; o `global.json` deve manter a seleção depois de abrir e fechar um jogo; `/proc/<pid>/maps` do processo do jogo deve carregar a ICD do pacote.

### Task 2: build Android e glibc em `$NEWPIN`

- [ ] **Step 1: Android.** No CI (ou localmente com NDK): `./scripts/apply-patches.sh --profile g615-v11-csf --series-manifest <novo>`, `./scripts/build-android.sh --profile g615-v11-csf`. Esperado: `libvulkan_panfrost.so` em `dist/android-g615-v11-csf/`.
- [ ] **Step 2: glibc.** `./scripts/build-glibc.sh --profile g615-v11-csf`. Esperado: ICD + `panvk_icd.aarch64.json`.
- [ ] **Step 3: validação estática.** `./scripts/validate-binary.sh --abi android dist/android-g615-v11-csf/libvulkan_panfrost.so` e o equivalente glibc. Esperado: PASS. Se a F4/Task 2 foi aprovada, a ICD glibc contém símbolos do Kraid (`nm -D`/`strings` com o prefixo do módulo Rust); se não foi, registrar "glibc = Bifrost".
- [ ] **Step 4: identidade.** O `driverInfo` contém `git-$NEWPIN10`; o `CI-BUILD.json` tem o `patchSeriesId` do `sources.lock`; o hash do `series-manifest.json` bate.

### Task 3: pacotes

- [ ] **Step 1:** `./scripts/package-android-adpkg.sh` e `./scripts/package-glibc.sh`; nomes com `$NEWPIN8` e o prefixo do hash da ICD.
- [ ] **Step 2:** `python3 tests/validate-package-selfcheck.py` e `python3 -m unittest tests/test_package_prebuilt.py tests/test_ci_binary.py tests/test_ci_record.py -v`. Esperado: PASS.
- [ ] **Step 3: handoff para a F6.** Registrar os hashes do zip e da ICD de cada ABI, o Build ID, o `patchSeriesId` e o run do CI.
