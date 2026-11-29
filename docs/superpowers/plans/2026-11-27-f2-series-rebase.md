# F2: rebase da série G615 para o novo pin, plano de implementação

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** fazer os 199 patches aplicarem sem drift no pin `$NEWPIN` escolhido na F1, removendo o que o upstream já resolve e preservando o comportamento validado no Moto G86.

**Architecture:** o rebase é feito família por família, na ordem do `apply-patches.sh`, numa árvore git descartável em `$NEWPIN`. Cada patch é aplicado com `git apply --3way`, os conflitos são resolvidos, e o patch é regenerado com `git diff --binary --full-index` contra o commit anterior da árvore, preservando o cabeçalho. Patches substituídos pelo upstream saem da série com registro em `patches/README.md`.

**Tech Stack:** git, POSIX sh, C (Mesa/PanVK), Meson/Ninja (build de checagem), Python `unittest`.

**Spec:** [índice](2026-11-27-mesa27-rebase-index.md); `patches/README.md` (cabeçalho obrigatório); `AGENTS.md`.

## Global Constraints

- Árvore de trabalho descartável `/tmp/rebase-$NEWPIN8` (ou o diretório da sessão); `work/mesa` não é tocado.
- Cabeçalho de cada patch: `Purpose`, `Source/Reference`, `Tested GPU`, `Tested Kbase UAPI`, `Mesa base range`, `Dependencies`, `Validation test`. O `Mesa base range` passa a citar `$NEWPIN`; a evidência de hardware anterior fica marcada como obtida em `13baeb70`.
- Numeração e ordem dos patches preservadas; patch removido não tem o número reutilizado.
- JM e CSF não se misturam; tudo continua em `csf/` e `csf-v11/` para PAN_ARCH 11.
- `apply-patches.sh` rejeita offset e fuzz; não relaxar essa regra.
- Nenhum patch aprovado (002–008, 241) muda de comportamento sem registro em `patches/README.md` e `patches/experimental-kbase-sync/README.md`.
- Commits só com autorização.

## Review Focus

- Patch que hoje aplica limpo mas cujo **comportamento** o upstream mudou ao redor (por exemplo, `vk_memory_budget` agora chamado em outro ponto): o build compila, mas a semântica muda. Exigir uma leitura do hunk vizinho.
- Upstream com o mesmo símbolo do patch (por exemplo, GS nativo): definição duplicada ou caminho morto. Build com `-Werror=implicit-function-declaration`, e `nm` não pode mostrar dois `panvk_*_gs_*` equivalentes.
- Tiler OOM: o FBD preservado do upstream (`141f953`) e a renovação de heap do Kbase (043/102/104/107/192/224) atuando juntos podem renovar duas vezes. Manter o teste `tess_perf`/`large_draw` na F6.
- Descriptor buffers (`1949429`, `e233d9a`) expostos por padrão em v9+: com os patches de robustez (`181`, `184`, `122`, `062`, `063`) a extensão pode aparecer sem validação. A `017-disable-unvalidated-extensions` deve ocultá-la até a F6.
- `driverInfo`/identidade (`099`): continua informando o pin e a série novos.

---

### Task 1: refresh mecânico (OK + OFFSET)

**Files:**
- Modify (somente hunks/contexto): os 41 patches marcados `OFFSET` no log da F1 para `$NEWPIN`; no `b04ce90c` são `common/` 019, `android/` 008, `kbase-common/` 001, 004, 006, 010, 014, `csf-v11/` 019, 023, 024, 032, 038, 058, 060, 064, 067–070, 083, 091, 098, 101, 106, 118, 122, 131, 163, 181, 184, 186–190, 233, 234, 237 e `experimental-kbase-sync/` 003, 004, 005, 007.

- [ ] **Step 1:** na árvore descartável, para cada patch da lista, em ordem: `git apply --recount <p> && git add -A && git diff --cached --binary --full-index HEAD > <p>.new`, depois `git commit -qm <p>`.
- [ ] **Step 2:** reescrever `<p>` com o cabeçalho original + o diff novo; atualizar só o `Mesa base range`.
- [ ] **Step 3: verificar.** `scripts/trial-apply-series.sh` numa árvore limpa em `$NEWPIN`: os patches da lista aparecem como `OK`. Nenhum que antes estava `OK` passa a `OFFSET`/`FAIL`.

### Task 2: decisões sobre funcionalidades que o upstream já entrega (gate do usuário)

**Files:**
- Create: `docs/engineering/mesa27-rebase/upstream-overlap-decisions.md`

- [ ] **Step 1: escrever o registro de decisão com três blocos**, cada um com: commits upstream, patches nossos afetados, diferença de comportamento, teste que distingue e recomendação.
  - **Orçamento de memória:** upstream `79e7495` (`vk_memory_budget`) × 056, 229, 235, 241. Recomendação: reescrever o 241 sobre `vk_memory_budget` preservando a reserva do lmkd e o comportamento "honesto" aprovado; remover o 056 (cache de 100 ms) se o helper comum já fizer cache, o que precisa ser verificado no código.
  - **Tiler OOM:** upstream `141f953` × 043, 102, 104, 107, 192, 224. Recomendação: manter a renovação de heap do Kbase e encaixá-la sobre a preservação de FBD; não duplicar o array `ir_final_fbds`.
  - **Geometria:** upstream GS nativo (`9b55e4e`, `1dea3b3`, `7c6969f`, `b31acdb`, `8135f7b`, `abb197d` atrás de driconf, `a2de331`) × cluster `gpu_prerast` (018, 020, 021, 042, 044–048, 065, 066, 076, 078–082, 087–090, 093–097, 109, 112, 115, 119–121, 130, 132, 191, 193, 195, 196, 205, 213–216, 219, 236, 240). Opções: (A) manter o `gpu_prerast` e desligar o GS do upstream no v11; (B) adotar o GS do upstream e manter tesselação/XFB no `gpu_prerast`; (C) adotar tudo do upstream. Testes que distinguem: `device/gs-tess-primitive-id.c`, `device/gs-viewport-depth.c`, `device/tess-conditional-regression.c` e os casos do PanProbe `geometry`, `tessellation`, `xfb`, `gs_viewport_depth`, `vs_viewport_index`.
- [ ] **Step 2: apresentar ao usuário** e registrar a decisão no próprio documento. As Tasks 4 e 5 dependem dessa decisão.

### Task 3: núcleo Kbase/CSF/WSI

**Files:**
- Modify: `patches/csf/007-gpu-queue-kbase.patch` (conflito em `panvk_vX_gpu_queue.c`), `patches/csf/009-csif-helper-callsites.patch` (`panvk_vX_cmd_draw.c`), `patches/wsi/016-android-surface-swapchain.patch` (`panvk_instance.{c,h}`, `panvk_wsi.c`, `src/vulkan/wsi/wsi_common.c`), `patches/wsi/017-android-swapchain-owned-ahb.patch` (`panvk_wsi.c`).

**Interfaces:**
- Produces: árvore com `common android kbase-common app-loader wsi csf` aplicados e compilando; as tarefas seguintes partem dela.

- [ ] **Step 1:** resolver cada conflito com `git apply --3way`, lendo o commit upstream que mudou o trecho (`git log $PIN..$NEWPIN -L<linha>,+20:<arquivo>`).
- [ ] **Step 2: regenerar** os patches como na Task 1.
- [ ] **Step 3: checar o build** dessas famílias: `meson setup` mínimo + `ninja src/panfrost/vulkan/libvulkan_panfrost.so` com o cross Android (F5 define os comandos). Esperado: link sem símbolos indefinidos.
- [ ] **Step 4: testes host.** `python3 -m unittest tests/test_g615_build_series.py tests/test_g615_only_entrypoints.py tests/test_anb_dma_buf_fd.py -v`. Esperado: PASS.

### Task 4: `csf-v11`, por cluster

**Files:**
- Modify: os patches `csf-v11` marcados `FAIL`/`FAIL-CASCADE`, nesta ordem de clusters:
  1. Memória/heap Kbase: 041, 043, 100, 102, 104, 105, 107, 110, 192, 220–232, 235, 238, 241 (sobre a decisão da Task 2).
  2. Consultas: 050–054, 057, 073.
  3. Geometria `gpu_prerast` (sobre a decisão da Task 2).
  4. BC/ETC2: 022, 039, 040, 108, 150, 151, 180, 185, 197, 200–203, 206–212, 217, 218, 225.
  5. Restantes: 025, 059, 062, 071, 072, 074, 075, 077, 085, 092, 099, 103, 111, 114, 116, 204, 236.

- [ ] **Step 1:** por cluster, aplicar e resolver como na Task 3; um commit na árvore descartável por patch.
- [ ] **Step 2:** patch removido por decisão: apagar o arquivo e registrar número, motivo e commit upstream equivalente em `patches/README.md`, seção "Mesa 27 rebase (`$NEWPIN8`)".
- [ ] **Step 3: checar o build** ao fim de cada cluster (mesmo comando da Task 3).
- [ ] **Step 4: testes host** ao fim do cluster 1: `python3 -m unittest tests/test_kbase_coalesce_mem_sync.py tests/test_g615_shared_fixes.py -v`.

### Task 5: fechamento da série

**Files:**
- Modify: `sources.lock` (`patchSeriesId`), `patches/README.md`.

- [ ] **Step 1: aplicação completa.** `./scripts/apply-patches.sh --profile g615-v11-csf --mesa /tmp/mesa-clean-$NEWPIN8`. Esperado: termina sem `PATCH-DRIFT`.
- [ ] **Step 2: recalcular a série.** `python3 scripts/compute-patch-series-id.py --profile g615-v11-csf` e gravar no `sources.lock` (com autorização).
- [ ] **Step 3: suítes host.** `python3 -m unittest discover -s tests/runtime-features -p 'test_*.py'`, `python3 -m unittest discover -s tests/consumer-compat -p 'test_*.py'`, `python3 tests/validate-package-selfcheck.py`, `git diff --check`. Esperado: PASS.
- [ ] **Step 4: commit (se autorizado).** `feat(patches): rebase G615 series onto Mesa <NEWPIN8>`.
