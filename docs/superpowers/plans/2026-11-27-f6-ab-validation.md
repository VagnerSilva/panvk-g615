# F6: validação A/B no Moto G86, plano de execução

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** aceitar ou rejeitar o build da F5 (B) contra a referência A, com gates separados: funcional, estabilidade e desempenho/IRQ/térmico.

**Architecture:** A = ICD Android `7c180af247aeffcc28366840aa01744b3219d76cf82d554d74c3027245c3bd58` e glibc `c282993374cc08fca787c4e66e2564df3b96c977d9923d0c7e5a10f73455e51e` (pacote `Pankv-G615-v1.0.0`). B = hashes do handoff da F5. Testes funcionais pelo PanProbe com driver importado, disparados por `am start -n dev.zenithblue.panvktest/.MainActivity --es driver imported --es autorun <teste>`; jogos no Nyushu (`com.nyushu.androbench2`) e no Bachata (`com.bachatas4.android.github`), com cena posicionada e aprovada pelo usuário.

**Tech Stack:** `adb.exe` do Windows (`/mnt/c/Users/vagner.silva/AppData/Local/Android/Sdk/platform-tools/adb.exe`, a partir do WSL2), PanProbe 1.3.2, `PANVK_FPS_LOG`, `/proc/interrupts`, zonas térmicas read-only.

**Spec:** [índice](2026-11-27-mesa27-rebase-index.md); plano F0 (critérios F0.6); skill `gpu-testing-profiling`.

## Global Constraints

- Aparelho: moto g86 5G, Mali-G615 MC2, MT6878, Android 16 (SDK 36), kernel `6.1.157-android14-11-gc909b0ff5c1b`, página de 4 KiB. Nenhum valor do perfil MC6 (Poco) é usado.
- A shell adb é root (KernelSU): só leituras; nada de mudar governor, clock, SELinux ou firmware; não limpar o logcat; não reiniciar.
- IRQ medida pela linha `13000000.mali` com `GICv3 303` (o número 436 pode mudar).
- Execução só com autorização do usuário para cada bloco (funcional, sintéticos, jogos).
- Hash da ICD carregada conferido antes de cada bloco; hash diferente = parar.
- Critérios (F0.6): funcional 0 falhas e 0 SKIP nos casos exigidos; nenhum device lost, Tiler OOM ou travamento ao sair em 5/5; FPS mediano de B ≥ A − max(5 %, 2 × dispersão de A); IRQ mediano de B ≤ A × 1,2; pico de temperatura ≤ A + 2 °C; VmHWM de B ≤ A × 1,1.

## Review Focus

- O Bachata trocando sozinho de driver durante a sessão: conferir o `global.json` e o `/proc/<pid>/maps` **depois** de cada execução, não só antes.
- Primeira execução de B com o cache de shaders frio contra A quente: descartar o aquecimento de ambos.
- Temperatura inicial diferente entre A e B: comparar só execuções que começaram abaixo do mesmo limite.
- Cena aprovada diferente entre A e B: registrar a descrição aprovada; se mudar, o par é descartado.
- `workload_perf` sem `timestampValidBits > 0` na fila usada: o bloco fica BLOCKED, não PASS.

---

### Task 1: identidade e instalação

- [ ] **Step 1:** ler `sha256sum` da ICD em `com.nyushu.androbench2/files/gpu_driver/`, no PanProbe `files/imported/libimported.so` e no Bachata em `files/vulkan-drivers/installed/<id>/`, mais a seleção em `files/settings/global.json`. Registrar contra A/B.
- [ ] **Step 2:** registrar o contexto: `getprop` (modelo, build), `uname -r`, bateria (`dumpsys battery`), temperaturas iniciais, carregador.

### Task 2: gate funcional (PanProbe, A e B)

- [ ] **Step 1:** importar B no PanProbe pela tela e conferir o hash.
- [ ] **Step 2:** `--es autorun all` com B. Esperado: o mesmo conjunto da execução histórica `20261123-220556` (41 testes) com 41 PASS / 0 FAIL / 0 SKIP; `summary.json` com `driverType: "Imported .so"` e o hash de B.
- [ ] **Step 3:** os casos da F3/Task 3 (`csf-event-regression`, `vt_to_compute_in_renderpass`): 50/50 PASS.
- [ ] **Step 4:** se B falhar: registrar a primeira falha causal e encaminhar para a skill dona (PanVK, plataforma ou compilador). Não seguir para a Task 3.

### Task 3: sintéticos (A e B, 5 pares AB/BA, processos novos)

- [ ] **Step 1:** `submit_stress`, `tess_perf` (com `PT_TESS_AB=default`) e `workload_perf` (só se o timestamp estiver disponível) pelo PanProbe; guardar o JSON de cada execução.
- [ ] **Step 2:** junto de cada execução, delta de `/proc/interrupts` (linha GIC 303) por segundo e `/proc/<pid>/status` (VmRSS/VmHWM) no início e no fim.
- [ ] **Step 3:** resumo por métrica: mediana, mín/máx e dispersão de A e de B; veredito pelos critérios.

### Task 4: jogos (Nyushu Android e Bachata glibc, A e B)

- [ ] **Step 1:** fixar as condições (brilho, taxa de atualização, carregador, rede, apps em segundo plano). Resfriar até a temperatura de referência ou no máximo 10 min.
- [ ] **Step 2:** o usuário abre o jogo e posiciona a cena; a medição começa só depois da aprovação. 100 s por execução; janela de 20–80 s; `PANVK_FPS_LOG_MS=1000` quando o app permitir variáveis de ambiente (no Nyushu não há controle de ambiente: usar só IRQ, temperatura e o FPS do overlay informado pelo usuário, marcando a fonte).
- [ ] **Step 3:** 5 pares AB/BA por jogo; após cada execução, conferir a seleção e o hash carregado.
- [ ] **Step 4:** logcat filtrado por PID: `VK_ERROR_*`, device lost, Tiler OOM; encerramento do app sem travamento.

### Task 5: relatório

**Files:**
- Create: `validation/g615-v11-csf/f6-<NEWPIN8>-<AAAAMMDD>/REPORT.md`, `identity.json`, `summary.json` e os logs brutos por `run_id`.

- [ ] **Step 1:** tabela de gates `PASS/FAIL/BLOCKED/NOT EXECUTED` (proveniência, build/pacote, funcional, estabilidade, desempenho, auditoria), separando Confirmado, Observado, Hipótese e Desconhecido.
- [ ] **Step 2:** atualizar o `patches/README.md` e o `patches/experimental-kbase-sync/README.md` com o resultado, sem reescrever a evidência histórica.
- [ ] **Step 3:** entregar ao usuário a decisão de aprovação.
