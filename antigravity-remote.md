# Antigravity Remote Session Summary (`justinhj/bst-blog`)

*Summary of the investigation, benchmarking, codegen analysis, PRs, and blog-post research conducted in the Antigravity remote session (Dec 21–24, 2026).*

---

## 1. Environment Setup & Test Verification

- Installed **Zig 0.17.0** (matching `mise.toml`) in the remote Linux VM (`Intel(R) Xeon(R) CPU @ 2.30GHz`, x86_64 Haswell `family 6 / model 63`, 4 cores).
- Verified all unit tests pass:
  - `zig build test --summary all`: **6/6 passed** (`src/root.zig` 2/2, `src/main.zig` 4/4).
  - Standalone `zig test` on unreferenced modules: **3/3 passed** (`src/binary_tree_sentinel.zig` 2/2, `src/bench.zig` 1/1).

---

## 2. Pull Requests Opened (All Merged to `master`)

- **PR #2** (`member2-node-ptr-candidate`, commit `33cfeae`): Changed `candidate` in `BinaryTreeStd.member2` (`src/binary_tree_std.zig`) from `?T` to `?*Node`, matching Andersson's Figure 3 (`VAR candidate: NodePtr`) and unlocking branchless `cmovbe` codegen on x86_64.
- **PR #3** (`structured-benchmark-output`, commit `337e0d4`): Upgraded `run_benchmarks.py` to build `-Doptimize=ReleaseFast` once up front, verify validation hash agreement across all 4 variants, support CLI flags and cross-platform CPU fallbacks (macOS/Linux/Windows), and auto-save per-run `.csv` and `.json` files under `results-analysis/runs/` with host/build/config provenance (`cpu`, `arch`, `os`, `cores`, `avx512`, `zig_version`, `git_sha`, `key_type`, `key_len`, `shared_prefix`), `mean_ns`/`median_ns`/`stddev_ns`/`min_ns`/`max_ns`, and raw `runs_ns` samples.
- **PR #5** (`update-charts-and-cleanup-runs`, commit `0f136b2`): Removed two superseded duplicate `f32` run pairs (`apple-m1-pro_f32_a945f90` with a cold-clock spike, and `amd64-family-25-model-97-stepping-2-authenticamd_f32_f3fce96`), updated `results-analysis/create-chart.py` to read directly from `runs/*.csv` using `median_ns` with consistent CPU/variant ordering and improved layout, and regenerated all 6 charts.
- **PR #6** (`f32-chart-names-and-summary`, commits `b708053`, `5031f2a`): Unified `f32` chart filenames (`f32_facet_grid.png`, `f32_heatmap.png`) to match `string_pre0_*` and `string_pre48_*`, and added `results-analysis/chart-summary.md` (produced by a chart-analyst subagent inspecting all 6 rendered PNGs directly against `blogresources/searchproc.md`).

---

## 3. Key Technical & Microarchitectural Discoveries

### A. Why `f32` Two-Way Regressed on Xeon — and How `?*Node` Fixed It (2.2×–2.4× Speedup)
- On our initial live Xeon VM run (`f32`, Zig 0.17.0 `-OReleaseFast`), `Two-Way` was the **slowest** variant across all 4 scenarios (e.g., `135.43 ns/op` vs. `58.88 ns/op` for Sentinel on balanced hits).
- **Disassembly root cause:** Storing `var candidate: ?T = null` kept an `f32` in `xmm` registers. Non-AVX-512 x86_64 CPUs have **no floating-point `cmov`** from `EFLAGS`, forcing LLVM to emit a 13-instruction loop with an unpredictable 50/50 `jbe` branch + extra `jmp` on every left turn—losing ~65–75 ns per search to pipeline flushes. Meanwhile, `Sentinel` already compiled to an 8-instruction branchless `setbe` + `[r10 + r11*8]` loop.
- **Fix (`candidate: ?*Node`):** Storing a pointer in a GPR unlocked integer `cmovbe r9, r8` (which reuses the exact same `CF || ZF` flags from `vucomiss xmm1, xmm0` as `setbe` and executes off the critical pointer-chase path), collapsing the inner loop to **8 branchless instructions**:
  ```asm
  vmovss   xmm1, DWORD PTR [r8+0x10]
  xor      r10d, r10d
  vucomiss xmm1, xmm0
  cmovbe   r9, r8                    ; branchless candidate = curr
  setbe    r10b                      ; 0 = left, 1 = right
  mov      r8, QWORD PTR [r8+r10*8]  ; branchless child step
  test     r8, r8
  jne      loop
  ```
- **Cross-target codegen impact (verified via Zig 0.17.0 cross-compilation):**
  - **Intel non-AVX-512 (`haswell`, `skylake`/i5-7500T, `alderlake`, `raptorlake`, `arrowlake`):** 13 insns with 50/50 `jbe` + `jmp` → **8 insns, 100% branchless (`cmovbe`)**. (Note: Broadwell+ halved `cmovbe` from 2 µops/2 cycles to 1 µop/1 cycle.)
  - **AVX-512 x86_64 (`znver4`/Ryzen 7700X, `icelake_client`, `sapphirerapids`, `graniterapids`):** 10 insns (branchless via `kmovd` + `vmovss {k1}`) → **8 insns (`cmovbe`)**.
  - **Apple Silicon (`apple_m1`, ARM64):** 8 insns (`fcsel` + `cset` + `orr`) → **6 insns (`csel` + `csel`)** plus one final L1-hot `ldr`.
- **Measured `f32` speedup from `?T` → `?*Node`:**
  - Intel Xeon Haswell VM: **2.20×–2.41× faster** on balanced trees (`135.4 → 61.7 ns` hits, `145.0 → 60.2 ns` misses); **1.43×–1.44×** on random trees.
  - Intel Core i5-7500T: **-12.3% to -12.9%** on balanced trees (`52.8 → 46.0 ns`, closing the gap with Sentinel's `44.6–45.7 ns`).
  - AMD Ryzen 7 7700X: **-5.4% to -10.4%** across all 4 scenarios (`28.9 → 26.6 ns` balanced hits; Two-Way overtook Three-Way on random misses).
  - Apple M1 Pro: **-3.5% to -6.2%** on balanced trees (`30.3 → 29.2 ns`).

### B. `STRING_KEYS=1` Codegen & Haswell 64-Byte Code-Alignment Artifact
- In `STRING_KEYS=1`, `std.mem.eql` (used in `Sentinel`) calls a SIMD AVX/SSE implementation (`vmovdqu` + `vpxor` + `vptest`), whereas `std.mem.order` inlines as a **10-instruction, 34-byte scalar byte-by-byte loop**.
- On our Xeon VM at `SHARED_PREFIX=48` and `240`, `Three-Way` initially ran **1.50× slower** than `Two-Way` despite executing the exact same 10-instruction scalar loop once per node.
- An isolated assembly microbenchmark proved this was purely a **Haswell 64-byte alignment artifact**: the exact same 10 instructions ran at **`1.13–1.16 ns/byte`** when starting at `addr % 64 == 32` (`Two-Way` at `0x1022ae0`) vs. **`1.66–1.68 ns/byte` (+43–49%)** when starting at `addr % 64 == 0` (`Three-Way` at `0x1022f80`). When the `?*Node` edit shifted `Three-Way`'s code address, `Three-Way` immediately dropped from `976 ns` to `638 ns`.

### C. Random Tree Determinism, Balance, & the "+1.00 Node" Identity
- **Determinism confirmed:** Within each workload (`f32`, `string_pre0`, `string_pre48`), every search variant on every OS/CPU searches the exact same tree (`std.Random.DefaultPrng.init(0x1287ab29)` = `Xoshiro256++` + `SplitMix64` with explicit bitwise byte filling). Each workload produces its own fixed tree because they consume different PRNG byte counts per key.
- **Balance measurements ($N = 5{,}000$, all 5,000 nodes unique):**

  | Tree | Height | Min/Max Null Exit | Avg Visits (Std/3-Way Hit) | Avg Visits (Two-Way Hit) | Avg Visits (Miss) | AVL-Imbalanced Nodes |
  | :--- | :---: | :---: | :---: | :---: | :---: | :---: |
  | Balanced (all 3) | 13 | 12 / 13 | 11.36 | 12.36 | 12.36 | 0 (0.0%) |
  | `f32` Random | 27 | 5 / 27 | 14.53 | 15.53 | 15.53 | 1,652 (33.0%) |
  | `string_pre0` Random | 31 | 5 / 31 | 15.81 | 16.81 | 16.81 | 1,686 (33.7%) |
  | `string_pre48` Random | 28 | 6 / 28 | 15.06 | 16.06 | 16.05 | 1,659 (33.2%) |
  | *Theoretical Random BST* | *~32.5* | — | *15.19* | *16.19* | *16.19* | — |

- **Myth-buster vs. earlier notes (`results-analysis/results1.md` / `results2.md`):** On uniform hits in *any* BST, Two-Way does **not** visit twice as many nodes as Standard ($h$ vs. $h/2$)—it visits **exactly +1.00 extra node on average** (`11.36 → 12.36` balanced; `14.53 → 15.53` `f32` random), because most nodes live near the leaves.

### D. Hardware Loop Predictors & Cross-Query Out-of-Order Overlap
- Sweeping `BALANCED=1` across power-of-2-minus-1 tree sizes on Xeon proved the CPU's hardware **loop predictor** learns exact tree depth and unlocks cross-query Reorder Buffer overlap:

  | Tree Size ($N$) | Leaf Exit Depth(s) | Two-Way (Hits) | Sentinel (Hits) | Two-Way (Misses) | Sentinel (Misses) | Standard (Hits) |
  | :--- | :--- | ---: | ---: | ---: | ---: | ---: |
  | `4,095` ($2^{12}-1$) | 100% depth 12 | **40.11 ns** | 55.54 ns | **40.54 ns** | **39.16 ns** | 102.81 ns |
  | `5,000` | 64% depth 12, 36% depth 13 | 58.18 ns | 56.48 ns | 58.46 ns | 57.63 ns | 103.54 ns |
  | `6,000` | 37% depth 12, 63% depth 13 | 60.70 ns | 60.40 ns | 61.77 ns | 59.34 ns | 104.50 ns |
  | `8,191` ($2^{13}-1$) | 100% depth 13 | **48.20 ns** | 65.76 ns | **49.24 ns** | **47.40 ns** | 116.57 ns |

- A **larger, deeper 8,191-node tree ran 17–21% faster** than a 5,000- or 6,000-node tree for Two-Way (hits & misses) and Sentinel (misses only)—while Sentinel hits scaled monotonically (`55.5 → 65.8 ns`) because early exit prevents a constant trip count.

---

## 4. Complete 4-CPU Benchmark Results (Zig 0.17.0, `?*Node`, Median ns/op)

All canonical runs live in `results-analysis/runs/` ($N = 5{,}000$, $M = 100{,}000$, 10 runs, median ns/op; fastest per row in **bold**).

### `f32` Keys
| CPU | Tree | Search | Standard | Sentinel | Two-Way | Three-Way | Two-Way vs. Std |
| :--- | :--- | :--- | ---: | ---: | ---: | ---: | ---: |
| **Apple M4 Pro** | Balanced | Hits / Misses | 48.68 / 52.75 | 26.24 / 23.30 | **22.45 / 23.20** | 45.23 / 53.92 | -53.9% / -56.0% |
| | Random | Hits / Misses | 45.75 / **49.53** | 52.09 / 57.94 | 56.40 / 56.10 | **45.00** / 50.42 | +23.3% / +13.3% |
| **AMD Ryzen 7 7700X** | Balanced | Hits / Misses | 52.98 / 56.55 | 29.57 / 27.77 | **26.61 / 26.69** | 49.64 / 54.38 | -49.8% / -52.8% |
| | Random | Hits / Misses | 57.10 / 61.45 | 55.11 / 62.48 | 57.20 / **57.34** | **51.64** / 58.93 | +0.2% / -6.7% |
| **Apple M1 Pro** | Balanced | Hits / Misses | 60.97 / 65.47 | 37.27 / 33.25 | **29.18 / 29.41** | 58.12 / 64.97 | -52.1% / -55.1% |
| | Random | Hits / Misses | 56.50 / **62.45** | 70.93 / 79.81 | 71.75 / 71.79 | **55.41** / 63.82 | +27.0% / +15.0% |
| **Intel i5-7500T** | Balanced | Hits / Misses | 81.93 / 88.38 | **44.56 / 45.66** | 46.02 / 45.89 | 79.01 / 87.84 | -43.8% / -48.1% |
| | Random | Hits / Misses | 93.61 / 102.39 | **79.64** / 92.05 | 84.43 / **84.70** | 91.57 / 103.41 | -9.8% / -17.3% |

### 64-Byte String Keys (`SHARED_PREFIX=0` and `SHARED_PREFIX=48`)
- **`SHARED_PREFIX=0`:** Native **Three-Way** (`std.mem.order`) won **14 of 16 cells** (trailing Two-Way only on Intel i5-7500T misses: `240.5`/`265.9` vs. `211.5`/`232.8 ns`).
- **`SHARED_PREFIX=48`:**
  - **Two-Way beat Standard in all 16 cells by 18.6%–48.5%** and **Random Two-Way beat Balanced Standard on misses on all 4 CPUs** (vindicating Andersson's 1991 expensive-comparison premise).
  - **Modern twist:** Native **Three-Way** swept all 12 cells on **M4 Pro** (`235.8–371.9 ns`), **M1 Pro** (`377.3–595.2 ns`), and **Ryzen 7700X** (`219.8–348.3 ns`), while **Two-Way** swept all 4 cells on **Intel i5-7500T** (`542.5–779.3 ns`, -41% to -49% vs. Standard).
  - **Hardware flip:** Apple M4 Pro led all `f32` runs, whereas **AMD Ryzen 7 7700X** beat M4 Pro across every string-key scenario (`pre0` and `pre48`).
  - **Sentinel overturned Andersson (1991):** Both on balanced `f32` (-39% to -56%) and `pre48` strings (-25% to -42% via SIMD `std.mem.eql`), Sentinel delivered large gains rather than "no particular speedup."

---

## 5. Blog Post Framing & Technical Tangents

- **Why Andersson (1991) compared floats normally (not as integers):** His premise was generic `Data` comparisons in portable high-level languages (`Modula-2`, `Ada`, `Turbo Pascal`); VAX/780 didn't even use IEEE-754 (Ada `DIGITS(18)` used 128-bit middle-endian VAX `H_floating`); and floats made midpoint miss generation `(a[i] + a[i+1]) / 2` trivial. (As a side tangent, IEEE-754 floats *can* be mapped bijectively to sortable `u32` via `bits ^ (sign_mask | 0x8000_0000)`—great for radix sort or pre-converted tree keys.)
- **Hash Sets vs. B-Trees vs. Balanced BSTs:**
  - Pointer-chasing BSTs yield 1 bit of progress per dependent cache fetch, losing 3×–6×+ to open-addressing hash sets on exact lookup (and 2×–5× to cache-friendly B-trees on general ordered maps).
  - Traditional balanced BSTs remain the right tool for **intrusive zero-allocation structures** (Linux kernel EEVDF/CFS `rbtree`), **pointer/iterator stability** (C++ `std::map`), **persistent functional structures** (Haskell `Data.Map`, OCaml `Map`), and **simple augmented trees** (interval trees, VS Code's red-black piece tree).
- **Conclusion tie-in to C++ `std::set::find`:** Both `libstdc++` and `libc++` implement Andersson's deferred-equality two-way search (`lower_bound` with a trailing `Node*` candidate + 1 final check) because `std::set` only has a two-way `<` comparator (`std::less`) and its balanced Red-Black tree keeps lookups squarely in Two-Way's sweet spot.

---

## 6. Repo Optimization & Bug-Fix History Audited

- **Optimizations:** Removed per-iteration clock calls (`results-analysis/results1.md`), recursive → iterative `member2` (`results-analysis/results2.md`, -50% on M1), recursive → iterative `member` (`results-analysis/results3.md`, ~0% due to LLVM TCO), `?T` → `?*Node` in `member2` (`33cfeae`, PR #2), single ReleaseFast build in `run_benchmarks.py` (`337e0d4`, PR #3).
- **Bug & Build Fixes:** Fixed stale 3-arg `member2` call in `src/root.zig` (`c2dcdad`), deduplicated random `f32` keys via `AutoHashMap` (`087b445`), moved 64-byte string verification out of the timed loop (`6b7f4d2`), Zig 0.17 `addPassthruArgs()` + `mise.toml` pinning (`c2dcdad`, `cb15d3d`), cross-platform CPU info fallbacks (`c2dcdad`, `337e0d4`), renamed `vax 11:780.jpg` (`7d8aa48`).
- **Methodology & Analysis Fixes:** Isolated `METHOD=...` runs for `xctrace` (`c2dcdad`), exact Andersson probe generation in `generateSearchKeys` (`087b445`), prefix-grouped `vs std` ratios in `run_mac_benchmarks.py` (`18fe828`), median reporting + raw `runs_ns` + duplicate run cleanup (`337e0d4`, `0f136b2`, `b708053`).
