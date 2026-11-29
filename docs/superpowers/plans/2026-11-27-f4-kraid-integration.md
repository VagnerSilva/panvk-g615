# F4: Kraid como backend global, plano de implementação

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** deixar a seleção de compilador explícita e igual nos dois ABIs, absorver as melhorias do Kraid do upstream e retirar da série o que perdeu efeito com o Kraid como padrão.

**Architecture:** o upstream já usa o Kraid por padrão (`USE_KRAID_ALL`) para VS, FS, CS e shaders internos em arch ≥ 9; GS, TES e TCS continuam no Bifrost (`pan_use_kraid()` em `src/panfrost/compiler/pan_compiler.c`). O Android compila com `-Dpanfrost-rust=true`; o glibc (`scripts/build-glibc.sh`, chamado por `.github/workflows/build.yml:147`) não, então usa só o Bifrost. A F4 alinha isso e mede o que os patches de RA do Bifrost ainda afetam.

**Tech Stack:** C, Rust (Kraid em `src/panfrost/compiler/kraid`), Meson cross files `meson/android-aarch64.ini` e `meson/linux-aarch64-debian-cross.ini`, Python `unittest`.

**Spec:** [índice](2026-11-27-mesa27-rebase-index.md); skill `kraid-compiler` (procedimentos de teste do compilador).

## Global Constraints

- O Kraid é backend global do Mesa/Panfrost; não criar seleção específica do G615 no compilador.
- Não transferir otimizações do Bifrost para o Kraid sem evidência.
- Mudar a configuração de build do glibc exige autorização (decisão 3 do índice).
- `PAN_USE_KRAID=0` continua sendo a saída de emergência nos dois ABIs.
- Fontes protegidas: nada em `work/`.

## Review Focus

- `PAN_USE_KRAID=0` em app de terceiro, que não controla o ambiente: o padrão compilado é o que vale. Registrar o efetivo no log de decisão do driver (`118`).
- Shader interno (meta/blit/BC) com o Kraid: o bit `internal` precisa respeitar a mesma máscara nos dois ABIs.
- Pipeline com VS no Kraid e GS no Bifrost: o layout de varyings entre os dois compiladores (`236`) precisa bater.
- Build glibc com rust: cross `aarch64-unknown-linux-gnu` disponível no CI; sem ele, o build deve falhar cedo com mensagem clara, não cair em silêncio para o Bifrost.
- Cache de shaders (`170`) com troca de compilador: a chave precisa incluir a seleção, senão um binário Bifrost é reaproveitado como Kraid.

---

### Task 1: reduzir o `android/017-default-to-kraid-on-android.patch`

**Files:**
- Modify: `patches/android/017-default-to-kraid-on-android.patch`
- Test: `tests/test_g615_build_series.py` (caso novo)

- [ ] **Step 1: teste que falha.** `test_017_keeps_upstream_default`: lê o patch e confirma que ele **não** contém `#define PAN_USE_KRAID_DEFAULT 0` e que contém só a entrada `{ "1", USE_KRAID_ALL, … }`.
- [ ] **Step 2: rodar.** `python3 -m unittest tests/test_g615_build_series.py -k test_017_keeps_upstream_default -v`. Esperado: FAIL.
- [ ] **Step 3: reescrever o 017** para só acrescentar o alias `"1"`; o padrão fica o do upstream nos dois ABIs. Atualizar `Purpose` explicando que o padrão por ABI deixou de ser necessário.
- [ ] **Step 4: rodar de novo.** Esperado: PASS.

### Task 2: Kraid no glibc (gate do usuário)

**Files:**
- Modify: `scripts/build-glibc.sh` (blocos de `meson setup` nas linhas ~93 e ~122)
- Test: `tests/test_build_glibc_cross.py`

- [ ] **Step 1: teste que falha.** `test_glibc_meson_enables_panfrost_rust`: o texto de cada `meson setup` do script contém `-Dpanfrost-rust=true`.
- [ ] **Step 2: rodar.** `python3 -m unittest tests/test_build_glibc_cross.py -k test_glibc_meson_enables_panfrost_rust -v`. Esperado: FAIL.
- [ ] **Step 3: depois da autorização,** acrescentar `-Dpanfrost-rust=true` e conferir que o cross file tem `rust = ['rustc', '--target=aarch64-unknown-linux-gnu']` (já tem). No CI, instalar o target com `rustup target add aarch64-unknown-linux-gnu` no job glibc de `.github/workflows/build.yml`.
- [ ] **Step 4: rodar de novo.** Esperado: PASS. A prova binária (símbolo do Kraid presente na ICD glibc) fica na F5, tarefa 2.

### Task 3: patches de RA do Bifrost (152–154, 160–164)

**Files:**
- Modify: `docs/engineering/mesa27-rebase/upstream-overlap-decisions.md` (seção nova "Bifrost RA após Kraid padrão")

- [ ] **Step 1: escopo.** Com o Kraid padrão nos dois ABIs, esses patches só afetam GS/TES/TCS (e qualquer stage com `PAN_USE_KRAID=0`). Conferir se o rebase da F2 os aplicou limpos (no `b04ce90c`: 152, 153, 154, 160, 161, 162, 164 OK; 163 OFFSET).
- [ ] **Step 2: medição (F6, com autorização).** `tess_perf` e o caso `gs_pass` do `workload_perf`, com e sem os patches (build B sem 152–164), 5 pares A/B. Critério para manter: tempo de compilação ou de execução melhor além da dispersão, ou correção funcional.
- [ ] **Step 3: registrar a decisão** (manter ou retirar) no documento.

### Task 4: overlay `experimental-kraid-g615` (gate do usuário)

**Files:**
- Modify: `patches/experimental-kraid-g615/README.md`

- [ ] **Step 1:** comparar o `001-fau-implicit-zero` e o `002-idvs-variants` com o Kraid do `$NEWPIN` (`86582ae` ATEST, `6c8f7c5` discard, `adc14c4`/`7537a0f` RA, `f430b05` funções). Registrar o que já está coberto.
- [ ] **Step 2:** apresentar ao usuário duas opções: arquivar (README marcado como histórico, sem script) ou portar como patch `csf-v11` novo com teste de compilador conforme a skill `kraid-compiler`.

### Task 5: testes do Kraid no novo pin

- [ ] **Step 1:** rodar os testes de unidade do Kraid indicados pela skill `kraid-compiler` no build host da F5. Esperado: PASS; falhas são reportadas ao upstream, não corrigidas na série sem decisão.
- [ ] **Step 2:** verificar se o log de decisão do driver (patch `118`) registra a seleção efetiva do `PAN_USE_KRAID`. Se não registrar, acrescentar uma linha `panvk: kraid=<máscara> internal=<0|1>` no mesmo patch e conferir que ela aparece nos dois ABIs.
