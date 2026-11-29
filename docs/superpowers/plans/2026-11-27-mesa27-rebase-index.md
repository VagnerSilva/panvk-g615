# Rebase da série G615 para o Mesa 27 atual e integração do Kraid: índice dos planos

> **Estado:** planos apenas, nenhum executado. Cada fase tem gate próprio e só começa
> depois da aprovação da anterior. Nenhum plano autoriza aplicar patches em `work/`,
> mudar o `sources.lock`, criar commits ou publicar: cada uma dessas ações exige
> autorização explícita no momento.

## Contexto (evidência de 2026-11-27)

- Pin atual: Mesa `13baeb70c066a9f82d2bcfb29f06e4865212affa` (27.0.0-devel), série
  `sha256:f0122de7c697cad131fb567344c5088d6531059254472e695c358f210f84c544`, 199 patches
  (`common android kbase-common app-loader wsi csf csf-v11 experimental-kbase-sync`).
- Upstream `main` em `b04ce90cac2825fc528c6b9f876746919d8e068a`: 978 commits à frente,
  88 em `src/panfrost` (49 `vulkan`, 12 `kraid`, 10 `bifrost`).
- Teste de aplicação em árvore descartável: pin 199/199 OK; `b04ce90c` com 40 OK,
  41 OFFSET e 118 FAIL (27 em cascata, 91 conflitos reais). Log:
  `~/.copilot/session-state/38d34752-…/files/trial-apply-upstream-b04ce90c.log`.
- Referência A (F0): Nyushu com ICD Android `7c180af247aeffcc28366840aa01744b3219d76cf82d554d74c3027245c3bd58`
  (pacote `Pankv-G615-v1.0.0`, projeto `44095aca`); glibc no Bachata `c282993374cc08fca787c4e66e2564df3b96c977d9923d0c7e5a10f73455e51e`.
  Plano F0: `~/.copilot/session-state/38d34752-…/files/plan-F0-baseline.md` (encerrado
  com evidência existente, sem novas execuções).

## Fases

| Fase | Plano | Skill responsável | Gate de saída |
|---|---|---|---|
| F1 | [Escolha do novo pin](2026-11-27-f1-mesa27-pin-selection.md) | mesa3d-mali-expert + panvk-build-validation | `sources.lock` atualizado com aprovação |
| F2 | [Rebase da série](2026-11-27-f2-series-rebase.md) | panfrost-panvk, mali-kernel-platform | `apply-patches.sh` sem drift no novo pin |
| F3 | [Sync/IRQ após o 008](2026-11-27-f3-sync-irq.md) | mali-kernel-platform + panfrost-panvk | 002–008 portados, contrato revisado |
| F4 | [Kraid como backend global](2026-11-27-f4-kraid-integration.md) | kraid-compiler | seleção de compilador definida nos dois ABIs |
| F5 | [Build e pacotes](2026-11-27-f5-build-package.md) | panvk-build-validation | ICDs Android/glibc validadas; Bachata reconhece PanVK |
| F6 | [Validação A/B no Moto G86](2026-11-27-f6-ab-validation.md) | gpu-testing-profiling | gates funcional/estabilidade/desempenho |

Dependências: F1 → F2 → (F3, F4 em paralelo, arquivos distintos) → F5 → F6.
O ajuste do pacote glibc para o Bachata (F5, tarefa 1) não depende do rebase e pode
ser feito antes, sobre o pin atual.

## Decisões que só o usuário pode tomar

1. Commit do novo pin (F1, tarefa 3).
2. Caminho de geometria: manter o `gpu_prerast` próprio ou migrar para o GS nativo do
   upstream (F2, tarefa 2).
3. Ativar o Kraid no glibc (`-Dpanfrost-rust=true`), o que muda a configuração de build (F4, tarefa 2).
4. Destino do overlay `experimental-kraid-g615` (F4, tarefa 4).
