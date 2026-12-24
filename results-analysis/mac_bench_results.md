# macOS Hardware Instrumentation & Benchmark Suite Results

Automated hardware performance counter tracing on macOS Apple Silicon using `xcrun xctrace` and Apple Instruments CPU Counters template, replicating the methodology from [`bench_mac.md`](file:///Users/justinhj/projects/bst-blog/bench_mac.md) across all 4 benchmark scenarios and 4 BST search variants.

---

## Changes Implemented

### 1. Toolchain & Build Configuration
- [**`mise.toml`**](file:///Users/justinhj/projects/bst-blog/mise.toml): Pinned Zig version to `0.17.0` to match the exact environment from [`musenotes.txt`](file:///Users/justinhj/projects/bst-blog/musenotes.txt).
- [**`build.zig`**](file:///Users/justinhj/projects/bst-blog/build.zig): Updated CLI argument handling from `b.args` to `run_cmd.addPassthruArgs()` for compatibility with Zig 0.17.0.
- [**`src/root.zig`**](file:///Users/justinhj/projects/bst-blog/src/root.zig): Updated unit test invocation for `IntTreeStd.member2` to reflect its 2-argument signature.

### 2. Search Method Isolation
- [**`src/main.zig`**](file:///Users/justinhj/projects/bst-blog/src/main.zig):
  - Added support for the `METHOD` environment variable (`standard`, `sentinel`, `twoway`, `threeway`, or default `all`).
  - Isolated tree generation and lookup loops so that when a single algorithm is selected, `xctrace` records performance counters exclusively for that algorithm.
  - Retained exact sanity check hashes (`std_hash`) to guarantee all implementations traverse and match identical results.

### 3. macOS Instrumentation & Benchmark Runner
- [**`run_mac_benchmarks.py`**](file:///Users/justinhj/projects/bst-blog/run_mac_benchmarks.py):
  - Standalone runner with PEP 723 metadata (`py-cpuinfo`).
  - Host hardware profiling (Apple Silicon M1 Pro / cores).
  - Orchestrates isolated runs across the 4-axis matrix:
    - `Random Tree, Hits` (`BALANCED=0`, `SUCCESSFUL_SEARCH=100`)
    - `Random Tree, Misses` (`BALANCED=0`, `SUCCESSFUL_SEARCH=0`)
    - `Balanced Tree, Hits` (`BALANCED=1`, `SUCCESSFUL_SEARCH=100`)
    - `Balanced Tree, Misses` (`BALANCED=1`, `SUCCESSFUL_SEARCH=0`)
  - Automates `xcrun xctrace record --template 'CPU Counters' --target-stdout ...`.
  - Exports XML table `MetricAggregationForThread`.
  - Implemented reference-resolving XML parser (`id`/`ref` table resolution) filtering for precise 1ms sample intervals (`is_precise = 1`).
  - Aggregates and reports:
    - `ns/op` and relative speedup vs Standard
    - CPU Cycles
    - Useful instructions ratio
    - Discarded work ratio (branch misprediction / pipeline flushes)
    - Delivery bottleneck ratio
    - Verification hash
  - Outputs structured data to [`traces/mac_results.json`](file:///Users/justinhj/projects/bst-blog/traces/mac_results.json) and [`traces/mac_results.csv`](file:///Users/justinhj/projects/bst-blog/traces/mac_results.csv).

---

## Verification & Results

### Automated Tests
- `mise exec -- zig version`: verified `0.17.0`.
- `zig build test`: all module and root test suites pass.
- `zig build -Doptimize=ReleaseFast`: compiled clean `./zig-out/bin/zigtree`.

### Full Benchmark Suite Output (M1 Pro, N=5000, M=500,000)

```
================================================================================
                 macOS BST HARDWARE INSTRUMENTATION SUMMARY
                 N=5000 elements, M=500000 lookups
================================================================================

--- Random Tree, Hits ---
Variant             ns/op   vs std       Cycles   Useful  Discarded  Delivery        Hash
-----------------------------------------------------------------------------------------
Standard Search     57.46    1.00x  102,575,043    0.315      0.776     0.991  0xee1ad4ee
Sentinel Search     79.66    0.72x  125,623,824    0.198      0.324     0.086  0xee1ad4ee
Two-Way Search      82.23    0.70x  130,999,554    0.236      0.438     0.062  0xee1ad4ee
Three-Way Search    66.32    0.87x  102,106,201    0.262      0.730     0.956  0xee1ad4ee

--- Random Tree, Misses ---
Variant             ns/op   vs std       Cycles   Useful  Discarded  Delivery        Hash
-----------------------------------------------------------------------------------------
Standard Search     64.73    1.00x  107,577,861    0.265      0.723     0.992  0x41d10203
Sentinel Search     82.43    0.79x  141,399,889    0.197      0.308     0.088  0x41d10203
Two-Way Search      78.12    0.83x  131,655,363    0.306      0.555     0.143  0x41d10203
Three-Way Search    75.88    0.85x  111,263,533    0.276      0.750     0.947  0x41d10203

--- Balanced Tree, Hits ---
Variant             ns/op   vs std       Cycles   Useful  Discarded  Delivery        Hash
-----------------------------------------------------------------------------------------
Standard Search     73.32    1.00x  108,229,789    0.266      0.753     0.928  0x69eceaa6
Sentinel Search     40.40    1.81x   72,198,396    0.283      0.417     0.089  0x69eceaa6
Two-Way Search      31.06    2.36x   61,246,945    0.413      0.391     0.132  0x69eceaa6
Three-Way Search    64.59    1.14x  106,209,375    0.274      0.849     0.948  0x69eceaa6

--- Balanced Tree, Misses ---
Variant             ns/op   vs std       Cycles   Useful  Discarded  Delivery        Hash
-----------------------------------------------------------------------------------------
Standard Search     78.78    1.00x  113,347,368    0.229      0.785     0.998  0x41d10203
Sentinel Search     38.20    2.06x   69,086,894    0.494      0.521     0.223  0x41d10203
Two-Way Search      41.73    1.89x   63,354,532    0.436      0.442     0.256  0x41d10203
Three-Way Search    65.47    1.20x  115,891,890    0.377      0.869     1.115  0x41d10203
```

### Key Insights
1. **Balanced Trees**:
   - **Two-Way Search** is dominant on hits (**31.06 ns/op**, 2.36× speedup over standard, 61.2M cycles). Its single branch and candidate tracking maximize out-of-order execution efficiency on the shallow tree.
   - **Sentinel Search** excels on misses (**38.20 ns/op**, 2.06× speedup over standard, 69.1M cycles), showing exceptionally low delivery bottleneck (0.089–0.223).
2. **Random Trees**:
   - **Standard Search** leads (**57.46 ns/op** on hits) because early termination avoids deep branch traversal down unbalanced leaves.
3. **Correctness**:
   - All validation hashes match across variants for each scenario (`0xee1ad4ee`, `0x41d10203`, `0x69eceaa6`, `0x41d10203`).
