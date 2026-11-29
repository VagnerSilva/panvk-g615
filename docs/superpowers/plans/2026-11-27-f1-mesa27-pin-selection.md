# F1: escolha do novo pin do Mesa 27, plano de implementação

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** escolher, com evidência reproduzível, o commit do Mesa `main` que substitui `13baeb70` no `sources.lock`.

**Architecture:** um script de teste de aplicação reutilizável reproduz as regras do `apply-patches.sh` (famílias, `--recount`, cópia de `files/`), mas classifica cada patch como OK/OFFSET/FAIL em vez de parar na primeira divergência. Ele roda em árvores descartáveis de cada candidato, e a decisão final é do usuário.

**Tech Stack:** POSIX sh, git, Python `unittest`.

**Spec:** [índice](2026-11-27-mesa27-rebase-index.md); `AGENTS.md` (Repository Integrity, Patch Engineering).

## Global Constraints

- Não rodar `fetch-mesa.sh` nem nenhuma escrita em `work/mesa`; candidatos só em `/tmp` ou no diretório da sessão.
- Mudar o `sources.lock` exige autorização explícita do usuário.
- O candidato precisa estar no `main` oficial (`https://gitlab.freedesktop.org/mesa/mesa.git`), com `VERSION` = `27.0.0-devel`, e ter o pin atual como ancestral.
- Perfil único `g615-v11-csf`; série idêntica à do `scripts/apply-patches.sh` (inclui `experimental-kbase-sync` 002, 003, 004, 005, 007, 008).
- Sem commits sem autorização.

## Review Focus

- Patch que cria um arquivo e falha: os seguintes que dependem dele devem sair como `FAIL-CASCADE`, não como conflito real.
- Família com diretório `files/`: a cópia precisa acontecer depois dos patches da família, como no `apply-patches.sh`.
- Patch aplicado com `--recount` e offset: classificar como `OFFSET`, nunca como `OK`.
- Candidato raso (shallow) sem o pin na história: o script deve recusar e explicar, não comparar.
- Árvore de destino suja ou fora de `/tmp`/sessão: recusar.

---

### Task 1: script `scripts/trial-apply-series.sh`

**Files:**
- Create: `scripts/trial-apply-series.sh`
- Test: `tests/test_trial_apply_series.py`

**Interfaces:**
- Produces: `scripts/trial-apply-series.sh --mesa <árvore-git-descartável> --log <arquivo>`. Grava uma linha por patch, `OK|OFFSET|FAIL|FAIL-CASCADE <família>/<patch> [:: <arquivo:linha>]`, e no final `SUMMARY ok=<n> offset=<n> fail=<n> cascade=<n>`. Sai com 0 quando a classificação termina e 2 em erro de uso ou de árvore.

- [ ] **Step 1: escrever os testes que falham.** Em `tests/test_trial_apply_series.py`, crie um repositório git temporário com um arquivo `a.c` e uma série falsa via `PANVK_PATCH_ROOT=<tmp>/patches` (variável que o script deve honrar para testes). Casos:
  - `test_classifies_ok_offset_fail`: patch limpo → `OK`, patch com hunk deslocado em 3 linhas → `OFFSET`, patch com contexto ausente → `FAIL`; `SUMMARY ok=1 offset=1 fail=1 cascade=0`.
  - `test_cascade_when_created_file_missing`: o patch 1 cria `b.c` e falha; o patch 2 altera `b.c` → `FAIL-CASCADE`.
  - `test_copies_family_files_after_patches`: `patches/fam/files/x.h` aparece na árvore no final.
  - `test_refuses_dirty_tree`: arquivo não rastreado → saída 2.
- [ ] **Step 2: rodar e ver falhar.** `python3 -m unittest tests/test_trial_apply_series.py -v`. Esperado: FAIL (script inexistente).
- [ ] **Step 3: implementar `scripts/trial-apply-series.sh`.** Leia a lista de famílias e o filtro de `experimental-kbase-sync` do próprio `apply-patches.sh` (extrair `SERIES=` e o `case`, não duplicar a lista). `--recount` só quando o `--check` simples falha, como no original. `FAIL-CASCADE` = a mensagem de erro contém `No such file or directory` para um caminho criado (`new file mode`) por um patch anterior que falhou.
- [ ] **Step 4: rodar e ver passar.** Mesmo comando. Esperado: 4 testes OK.
- [ ] **Step 5: verificação na linha de base.** Numa cópia `git archive` do pin em `/tmp/mesa-pin`: `scripts/trial-apply-series.sh --mesa /tmp/mesa-pin --log /tmp/pin.log`. Esperado: `SUMMARY ok=199 offset=0 fail=0 cascade=0`.
- [ ] **Step 6: commit (se autorizado).** `feat(scripts): add series trial-apply classifier`.

### Task 2: avaliação dos candidatos

**Files:**
- Create: `worklogs/mesa27-rebase/pin-candidates.md`

**Interfaces:**
- Consumes: `scripts/trial-apply-series.sh` (Task 1).
- Produces: tabela por candidato com hash, data, número de commits desde o pin, commits em `src/panfrost/{vulkan,compiler/kraid,compiler/bifrost,lib}` e `ok/offset/fail/cascade`.

- [ ] **Step 1: listar os candidatos.** `git ls-remote … refs/heads/main` (ponta atual), `b04ce90c…` (já medido) e, opcionalmente, o último commit do `main` que não altera `src/panfrost/vulkan/csf/` depois da ponta. Para cada um, verificar com `git merge-base --is-ancestor 13baeb70… <C>` e `git show <C>:VERSION`.
- [ ] **Step 2: medir.** Para cada candidato: fetch raso em `/tmp/mesa-<C8>` (`--depth=1`), depois o script da Task 1. Guardar os logs junto do worklog.
- [ ] **Step 3: registrar** a tabela e os conflitos reais por arquivo (top 15) no worklog. Marcar o que é decisão (F2, tarefa 2) e o que é rebase mecânico.

### Task 3: decisão e atualização do `sources.lock` (gate do usuário)

**Files:**
- Modify: `sources.lock` (`mesaCommit`, `pinnedOn`, `mesaVersion`; o `patchSeriesId` só no fim da F2)

- [ ] **Step 1: apresentar a tabela da Task 2 ao usuário** e obter a escolha e a autorização por escrito.
- [ ] **Step 2: atualizar o `sources.lock`.** O `patchSeriesId` antigo fica até a F2 terminar; anotar em `notes` que a série ainda não foi rebaseada.
- [ ] **Step 3: verificar.** `python3 -c "import json;print(json.load(open('sources.lock'))['mesaCommit'])"` imprime o hash escolhido; `python3 -m unittest tests/test_g615_build_series.py` continua PASS.
- [ ] **Step 4: commit (se autorizado).** `chore(sources): pin Mesa 27 to <C8>`.
