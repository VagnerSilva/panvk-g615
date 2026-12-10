# SDD ledger — plan: docs/superpowers/plans/2026-12-09-constant-vp0-vp-runs-fastpath.md
Task 1: complete (BASE 651a12d, tests: host vp_runs differential 10,000 cases → vp_runs ok)
Task 2: complete (BASE 651a12d, tests: viewport contract PASS, Android ELF PASS, hardware: EmulationActivity removed and all emulation/Vulkan/CPUCore threads gone; no new ANR; launcher process remains resident)
Task 3: complete (tests: NIR fail-closed structural test PASS; Android libpanvk_v11.a compile PASS)
Task 4A: complete (ABI 88 bytes identical offsets; panlib_1d(1) one workgroup; scalar KERNEL64 control restores 1024/1024 writes and focal pixels; dispatch/publication/VT handoff PASS)
Task 4B: complete by architectural reduction — generated GS triangle list/strip output is already normalized restart-filled stream; direct IDVS consumption preserves indices/topology, avoids a copy kernel, and eliminates the failed planner/emitter.
Task 5: complete (generic fallback matrix, passthrough, depth-clamp and CSF handoff preserved; direct path restricted to proved constant viewport zero triangle list/strip)
Task 6: complete (PATCH268 strict P267 replay PASS; host structural tests PASS; Android AArch64 build and ELF validation PASS; series ID sha256:1d955b94284a641fc9811716569d1b6d764c81f12cde21068a91de8e67c89d7d)
Task 7: complete (Faux 3/3 focal PASS at 1871/1873/1982 us, 1024/1024 writes, 0 wrong, 94.0% median reduction versus generic 31452 us; Nyushu R0 rendered and exited normally; no new device loss/Kbase timeout/ANR)
Task 4: Ruling: panlib_1d() is a workgroup-count grid, not a global invocation count — the diagnostic established this for the rejected kernel approach — cost if wrong: races/corruption.
Final: Ruling: the approved objective is satisfied without the speculative parallel normalizer; direct consumption of already-normalized GS indices is the smallest proven equivalent path — cost if wrong: topology/hand-off regression, covered by scalar vectors and hardware focal gates.
