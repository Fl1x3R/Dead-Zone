"""
tools/soak.py - тривалий прогін Dead Zone (сценарій T-9 і вимога NF-2 з ТЗ).

Раз на інтервал записує CPU (%) і пам'ять (МБ) процесу програми в CSV, а наприкінці - підсумок:
середнє й максимум CPU, оперативна пам'ять і приріст виділеної. Критерії ТЗ: CPU < 10 %,
RAM < 300 МБ, пам'ять не росте (приріст не більше 10 % за прогін).

Приріст рахується за виділеною (private) пам'яттю, а не за оперативною: Windows сама вивантажує
й повертає сторінки, тож RAM гуляє вдвічі й без витоку. Порівнюються медіани першої та останньої
десятини вимірів - поодинокі стрибки під час сканування на вердикт не впливають.

Запуск (вікно програми відкриває сам користувач або цей скрипт):
    .venv\\Scripts\\python.exe tools\\soak.py --hours 8                 # запустити python -m netops і стежити
    .venv\\Scripts\\python.exe tools\\soak.py --pid 1234 --hours 8      # стежити за вже запущеною програмою
    .venv\\Scripts\\python.exe tools\\soak.py --exe "dist\\Dead Zone\\Dead Zone.exe" --hours 8

Перші 2 хвилини (запуск, перший скан) у підсумок не входять.
"""

from __future__ import annotations

import argparse
import csv
import subprocess
import sys
import time
from pathlib import Path
from statistics import median
from typing import List, Optional

import psutil

ROOT = Path(__file__).resolve().parent.parent
WARMUP_S = 120
CPU_LIMIT_PCT = 10.0
RAM_LIMIT_MB = 300.0
RAM_GROWTH_LIMIT = 0.10
GROWTH_WINDOW = 0.10        # частка вимірів на початку й у кінці, медіани яких порівнюються


def _tree_usage(proc: psutil.Process) -> tuple:
    """CPU (% одного ядра, сума з дочірніми) RSS і private (МБ) процесу разом із дочірніми."""
    procs = [proc] + proc.children(recursive=True)
    cpu = rss = private = 0.0
    for p in procs:
        try:
            cpu += p.cpu_percent(None)
            mem = p.memory_info()
            rss += mem.rss
            private += getattr(mem, "private", mem.rss)     # private є лише у Windows
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    return cpu / max(psutil.cpu_count() or 1, 1), rss / 1e6, private / 1e6


def summarize(rows: List[dict]) -> dict:
    """Підсумок за рядками {"elapsed_s", "cpu_pct", "rss_mb", "private_mb"} (без розігріву)."""
    data = [r for r in rows if r["elapsed_s"] >= WARMUP_S] or rows
    if not data:
        return {}
    cpu = [r["cpu_pct"] for r in data]
    rss = [r["rss_mb"] for r in data]
    private = [r["private_mb"] for r in data]
    window = max(1, round(len(private) * GROWTH_WINDOW))
    start, end = median(private[:window]), median(private[-window:])
    growth = (end - start) / start if start else 0.0
    cpu_avg = sum(cpu) / len(cpu)
    failed = []
    if cpu_avg >= CPU_LIMIT_PCT:
        failed.append(f"CPU сер. {cpu_avg:.1f} % (межа {CPU_LIMIT_PCT:.0f} %)")
    if max(rss) >= RAM_LIMIT_MB:
        over = sum(v >= RAM_LIMIT_MB for v in rss)
        failed.append(f"RAM макс. {max(rss):.0f} МБ (межа {RAM_LIMIT_MB:.0f} МБ, перевищено у {over} з {len(rss)} вимірів)")
    if growth > RAM_GROWTH_LIMIT:
        failed.append(f"приріст виділеної пам'яті {growth * 100:+.1f} % (межа {RAM_GROWTH_LIMIT * 100:.0f} %)")
    return {
        "samples": len(data), "cpu_avg": cpu_avg, "cpu_max": max(cpu),
        "rss_avg": sum(rss) / len(rss), "rss_max": max(rss),
        "private_start": start, "private_end": end, "private_growth": growth,
        "failed": failed, "ok": not failed,
    }


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--hours", type=float, default=8.0)
    ap.add_argument("--interval", type=float, default=60.0, help="секунд між вимірами")
    ap.add_argument("--pid", type=int, help="стежити за вже запущеним процесом")
    ap.add_argument("--exe", help="запустити зібраний exe замість python -m netops")
    ap.add_argument("--out", default=str(ROOT / "logs" / f"soak_{time.strftime('%Y%m%d_%H%M')}.csv"))
    args = ap.parse_args(argv)

    started_here = None
    if args.pid:
        proc = psutil.Process(args.pid)
    else:
        cmd = [args.exe] if args.exe else [sys.executable, "-m", "netops"]
        started_here = subprocess.Popen(cmd, cwd=str(ROOT))
        proc = psutil.Process(started_here.pid)
    _tree_usage(proc)                       # перший виклик cpu_percent лише запускає відлік

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    rows: List[dict] = []
    t0 = time.time()
    deadline = t0 + args.hours * 3600
    print(f"Стежу за PID {proc.pid} {args.hours:g} год, CSV: {out}")
    try:
        with out.open("w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=["time", "elapsed_s", "cpu_pct", "rss_mb", "private_mb"])
            w.writeheader()
            while time.time() < deadline and proc.is_running():
                time.sleep(args.interval)
                cpu, rss, private = _tree_usage(proc)
                row = {"time": time.strftime("%H:%M:%S"), "elapsed_s": round(time.time() - t0),
                       "cpu_pct": round(cpu, 2), "rss_mb": round(rss, 1),
                       "private_mb": round(private, 1)}
                w.writerow(row)
                f.flush()
                rows.append(row)
                print(f"{row['time']}  CPU {row['cpu_pct']:5.1f} %   RAM {row['rss_mb']:7.1f} МБ   "
                      f"виділено {row['private_mb']:7.1f} МБ")
    except KeyboardInterrupt:
        print("Перервано")
    finally:
        if started_here is not None and started_here.poll() is None:
            started_here.terminate()

    s = summarize(rows)
    if not s:
        print("Немає вимірів")
        return 1
    print(f"\nВимірів: {s['samples']}  CPU сер. {s['cpu_avg']:.1f} % (макс. {s['cpu_max']:.1f} %)  "
          f"RAM сер. {s['rss_avg']:.0f} МБ (макс. {s['rss_max']:.0f})  "
          f"виділено {s['private_start']:.0f} → {s['private_end']:.0f} МБ ({s['private_growth'] * 100:+.1f} %)")
    print("Відповідає ТЗ (NF-2, T-9)" if s["ok"] else "НЕ відповідає ТЗ: " + "; ".join(s["failed"]))
    return 0 if s["ok"] else 2


if __name__ == "__main__":
    sys.exit(main())
