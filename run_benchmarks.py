# /// script
# dependencies = [
#     "py-cpuinfo",
# ]
# ///

import argparse
import csv
import datetime
import json
import os
import platform
import re
import statistics
import subprocess
import sys

try:
    import cpuinfo
    HAVE_CPUINFO = True
except ImportError:
    HAVE_CPUINFO = False


def run_cmd_text(args, cwd=None):
    try:
        res = subprocess.run(args, cwd=cwd, capture_output=True, text=True, check=True)
        return res.stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return ""


def get_host_info(script_dir, cpu_override=None):
    system = platform.system()
    os_name = system.lower()
    arch = platform.machine() or "unknown"
    brand = ""
    cores = os.cpu_count()
    avx512 = None
    extra_lines = []

    if HAVE_CPUINFO:
        info = cpuinfo.get_cpu_info()
        brand = info.get("brand_raw") or ""
        arch = info.get("arch_string_raw") or info.get("arch") or arch
        cores = info.get("count") or cores
        flags = info.get("flags") or []
        if flags:
            avx512 = "avx512f" in flags
        bits = info.get("bits")
        extra_lines.append(f"Bits:            {bits}-bit" if bits else "Bits:            N/A")
        extra_lines.append(f"Advertised Hz:   {info.get('hz_advertised_friendly')}")
        extra_lines.append(f"Actual Hz:       {info.get('hz_actual_friendly')}")
        extra_lines.append(f"Vendor ID:       {info.get('vendor_id_raw')}")
        if flags:
            extra_lines.append(f"CPU Flags/Features: {', '.join(flags[:10])}... (and more)")
    else:
        if system == "Darwin":
            brand = run_cmd_text(["sysctl", "-n", "machdep.cpu.brand_string"])
            phys = run_cmd_text(["sysctl", "-n", "hw.physicalcpu"])
            if phys.isdigit():
                cores = int(phys)
            avx512 = False
        elif system == "Linux":
            try:
                with open("/proc/cpuinfo", "r", encoding="utf-8") as f:
                    text = f.read()
                m_brand = re.search(r"^model name\s*:\s*(.+)$", text, re.MULTILINE)
                if m_brand:
                    brand = m_brand.group(1)
                m_flags = re.search(r"^flags\s*:\s*(.+)$", text, re.MULTILINE)
                if m_flags:
                    avx512 = "avx512f" in m_flags.group(1).split()
            except OSError:
                pass
        else:
            brand = platform.processor()

    if cpu_override:
        brand = cpu_override
    brand = re.sub(r"\s+", " ", brand).strip() or "Unknown CPU"

    zig_version = run_cmd_text(["zig", "version"], cwd=script_dir) or "unknown"
    git_sha = run_cmd_text(["git", "rev-parse", "--short", "HEAD"], cwd=script_dir) or "unknown"
    if git_sha != "unknown":
        dirty = run_cmd_text(["git", "status", "--porcelain", "--untracked-files=no"], cwd=script_dir)
        if dirty:
            git_sha = f"{git_sha}-dirty"

    return {
        "cpu": brand,
        "arch": arch,
        "os": os_name,
        "cores": cores,
        "avx512": avx512,
        "zig_version": zig_version,
        "git_sha": git_sha,
        "extra_lines": extra_lines,
    }


def slugify(text):
    cleaned = re.sub(r"\((?:r|tm)\)", "", text.lower())
    slug = re.sub(r"[^a-z0-9]+", "-", cleaned).strip("-")
    return slug or "unknown"


def parse_args():
    parser = argparse.ArgumentParser(
        description="Run BST search benchmarks across all 4 tree/hit scenarios and save CSV/JSON results."
    )
    parser.add_argument(
        "--runs",
        type=int,
        default=int(os.environ.get("NUM_RUNS", "10")),
        help="Number of repetitions per scenario (default: $NUM_RUNS or 10)",
    )
    parser.add_argument(
        "--elements",
        type=int,
        default=int(os.environ.get("NUM_ELEMENTS", "5000")),
        help="Number of elements in the tree (default: $NUM_ELEMENTS or 5000)",
    )
    parser.add_argument(
        "--iterations",
        type=int,
        default=int(os.environ.get("NUM_ITERATIONS", "100000")),
        help="Number of search queries per run (default: $NUM_ITERATIONS or 100000)",
    )
    parser.add_argument(
        "--string-keys",
        action="store_true",
        default=os.environ.get("STRING_KEYS", "0") == "1",
        help="Benchmark string keys instead of f32 (default: $STRING_KEYS == 1)",
    )
    parser.add_argument(
        "--key-len",
        type=int,
        default=int(os.environ.get("KEY_LEN", "64")),
        help="String key length in bytes when --string-keys is set (default: $KEY_LEN or 64)",
    )
    parser.add_argument(
        "--shared-prefix",
        type=int,
        default=int(os.environ.get("SHARED_PREFIX", "0")),
        help="Shared prefix length in bytes when --string-keys is set (default: $SHARED_PREFIX or 0)",
    )
    parser.add_argument(
        "--out-dir",
        default=os.path.join("results-analysis", "runs"),
        help="Directory for auto-named CSV/JSON outputs (default: results-analysis/runs)",
    )
    parser.add_argument("--csv", dest="csv_path", default=None, help="Explicit path for CSV output")
    parser.add_argument("--json", dest="json_path", default=None, help="Explicit path for JSON output")
    parser.add_argument("--no-save", action="store_true", help="Do not write CSV/JSON output files")
    parser.add_argument("--tag", default="", help="Optional tag appended to output filenames and metadata")
    parser.add_argument("--cpu-name", default=None, help="Override detected CPU brand string")
    return parser.parse_args()


def main():
    args = parse_args()
    script_dir = os.path.dirname(os.path.abspath(__file__))
    host = get_host_info(script_dir, cpu_override=args.cpu_name)
    timestamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    key_type = "string" if args.string_keys else "f32"
    key_len = args.key_len if args.string_keys else None
    shared_prefix = args.shared_prefix if args.string_keys else None

    print("--- Host CPU & Architecture Information ---")
    print(f"Brand/Model:     {host['cpu']}")
    print(f"Architecture:    {host['arch']}")
    print(f"OS:              {host['os']}")
    print(f"Cores:           {host['cores']}")
    print(f"AVX-512:         {host['avx512']}")
    print(f"Zig Version:     {host['zig_version']}")
    print(f"Git Commit:      {host['git_sha']}")
    for line in host["extra_lines"]:
        print(line)
    print()

    # Build once with ReleaseFast before running timed iterations
    print("Building ReleaseFast binary...")
    build_res = subprocess.run(
        ["zig", "build", "-Doptimize=ReleaseFast"],
        cwd=script_dir,
        capture_output=True,
        text=True,
    )
    if build_res.returncode != 0:
        print("Build failed:\n" + build_res.stdout + build_res.stderr, file=sys.stderr)
        sys.exit(build_res.returncode)

    bin_name = "zigtree.exe" if platform.system() == "Windows" else "zigtree"
    bin_path = os.path.join(script_dir, "zig-out", "bin", bin_name)

    combinations = [
        {"balanced": 0, "tree_type": "random", "success": 100, "search_type": "Successful", "label": "Random Tree, Successful Search"},
        {"balanced": 0, "tree_type": "random", "success": 0, "search_type": "Unsuccessful", "label": "Random Tree, Unsuccessful Search"},
        {"balanced": 1, "tree_type": "balanced", "success": 100, "search_type": "Successful", "label": "Balanced Tree, Successful Search"},
        {"balanced": 1, "tree_type": "balanced", "success": 0, "search_type": "Unsuccessful", "label": "Balanced Tree, Unsuccessful Search"},
    ]
    methods = ["Standard", "Sentinel", "Two-Way", "Three-Way"]
    patterns = {
        method: re.compile(rf"{re.escape(method)}\s+Search:\s*([\d.]+)\s*ns/op.*?\(Hash:\s*(0x[0-9a-fA-F]+)\)")
        for method in methods
    }

    results = {}
    for combo in combinations:
        label = combo["label"]
        results[label] = {m: [] for m in methods}

        print(f"Running: {label}...")
        for run in range(args.runs):
            env = os.environ.copy()
            env["BALANCED"] = str(combo["balanced"])
            env["SUCCESSFUL_SEARCH"] = str(combo["success"])
            env["NUM_ELEMENTS"] = str(args.elements)
            env["NUM_ITERATIONS"] = str(args.iterations)
            env["METHOD"] = "all"
            if args.string_keys:
                env["STRING_KEYS"] = "1"
                env["KEY_LEN"] = str(args.key_len)
                env["SHARED_PREFIX"] = str(args.shared_prefix)
            else:
                env["STRING_KEYS"] = "0"

            res = subprocess.run(
                [bin_path],
                cwd=script_dir,
                capture_output=True,
                text=True,
                env=env,
            )
            output_text = res.stdout + res.stderr
            if res.returncode != 0:
                print(f"Run {run + 1} failed for {label} (exit {res.returncode}): {output_text}", file=sys.stderr)
                continue

            matches = {m: patterns[m].search(output_text) for m in methods}
            if all(matches.values()):
                hashes = {matches[m].group(2) for m in methods}
                if len(hashes) != 1:
                    print(f"Warning: Hash mismatch on run {run + 1} for {label}: {hashes}", file=sys.stderr)
                for m in methods:
                    results[label][m].append(float(matches[m].group(1)))
            else:
                print(f"Failed to parse run {run + 1} for {label}: {output_text}", file=sys.stderr)

    key_desc = f"string(len={key_len}, prefix={shared_prefix})" if args.string_keys else "f32"
    print(f"\n=== BENCHMARK SUMMARY ({args.runs} runs, N={args.elements}, M={args.iterations}, keys={key_desc}) ===\n")

    csv_rows = []
    json_records = []

    for combo in combinations:
        label = combo["label"]
        print(f"--- {label} ---")
        for method in methods:
            times = results[label][method]
            if not times:
                print(f"  {method:9} Search: No data")
                continue

            mean_val = statistics.mean(times)
            median_val = statistics.median(times)
            stddev_val = statistics.stdev(times) if len(times) > 1 else 0.0
            min_val = min(times)
            max_val = max(times)
            pct_stddev = (stddev_val / mean_val) * 100.0 if mean_val > 0 else 0.0

            print(
                f"  {method:9} Search: Mean = {mean_val:8.2f} ns/op, "
                f"StdDev = {stddev_val:6.2f} ns/op ({pct_stddev:.1f}%), "
                f"Median = {median_val:8.2f} ns/op, Min = {min_val:8.2f} ns/op"
            )

            csv_rows.append({
                "timestamp": timestamp,
                "cpu": host["cpu"],
                "arch": host["arch"],
                "os": host["os"],
                "cores": host["cores"] if host["cores"] is not None else "",
                "avx512": "" if host["avx512"] is None else str(host["avx512"]).lower(),
                "zig_version": host["zig_version"],
                "git_sha": host["git_sha"],
                "tag": args.tag,
                "key_type": key_type,
                "key_len": "" if key_len is None else key_len,
                "shared_prefix": "" if shared_prefix is None else shared_prefix,
                "num_elements": args.elements,
                "num_iterations": args.iterations,
                "num_runs": len(times),
                "tree_type": combo["tree_type"],
                "search_type": combo["search_type"],
                "test": method,
                "mean_ns": round(mean_val, 2),
                "median_ns": round(median_val, 2),
                "stddev_ns": round(stddev_val, 2),
                "min_ns": round(min_val, 2),
                "max_ns": round(max_val, 2),
            })

            json_records.append({
                "tree_type": combo["tree_type"],
                "search_type": combo["search_type"],
                "test": method,
                "mean_ns": round(mean_val, 4),
                "median_ns": round(median_val, 4),
                "stddev_ns": round(stddev_val, 4),
                "min_ns": round(min_val, 4),
                "max_ns": round(max_val, 4),
                "runs_ns": times,
            })

    if not args.no_save and csv_rows:
        cpu_slug = slugify(host["cpu"])
        key_slug = f"string-len{key_len}-pre{shared_prefix}" if args.string_keys else "f32"
        tag_part = f"_{slugify(args.tag)}" if args.tag else ""
        base_name = f"{cpu_slug}_{key_slug}_{slugify(host['git_sha'])}{tag_part}"

        out_dir = args.out_dir if os.path.isabs(args.out_dir) else os.path.join(script_dir, args.out_dir)
        csv_path = args.csv_path or os.path.join(out_dir, f"{base_name}.csv")
        json_path = args.json_path or os.path.join(out_dir, f"{base_name}.json")

        for path in (csv_path, json_path):
            parent = os.path.dirname(os.path.abspath(path))
            if parent:
                os.makedirs(parent, exist_ok=True)

        fieldnames = list(csv_rows[0].keys())
        with open(csv_path, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(csv_rows)

        json_payload = {
            "timestamp": timestamp,
            "host": {
                "cpu": host["cpu"],
                "arch": host["arch"],
                "os": host["os"],
                "cores": host["cores"],
                "avx512": host["avx512"],
                "zig_version": host["zig_version"],
                "git_sha": host["git_sha"],
            },
            "config": {
                "tag": args.tag or None,
                "key_type": key_type,
                "key_len": key_len,
                "shared_prefix": shared_prefix,
                "num_elements": args.elements,
                "num_iterations": args.iterations,
                "num_runs": args.runs,
            },
            "results": json_records,
        }
        with open(json_path, "w", encoding="utf-8") as f:
            json.dump(json_payload, f, indent=2)
            f.write("\n")

        print(f"\nSaved CSV:  {os.path.relpath(csv_path, script_dir)}")
        print(f"Saved JSON: {os.path.relpath(json_path, script_dir)}")


if __name__ == "__main__":
    main()
