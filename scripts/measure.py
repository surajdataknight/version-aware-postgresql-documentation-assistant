"""Run on the Windows host to include WSL in total physical memory use."""

import argparse
import csv
import ctypes
import json
import os
import subprocess
import time


class MemoryStatus(ctypes.Structure):
    _fields_ = [("length", ctypes.c_uint32), ("load", ctypes.c_uint32)] + [
        (name, ctypes.c_uint64) for name in ("total", "available", "page_total", "page_available",
                                              "virtual_total", "virtual_available", "extended")]


def sample():
    info = MemoryStatus()
    info.length = ctypes.sizeof(info)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(info)):
        raise ctypes.WinError()
    raw = subprocess.check_output(["nvidia-smi", "--query-gpu=name,memory.used,memory.total",
                                   "--format=csv,noheader,nounits"], text=True)
    rows = list(csv.reader(raw.splitlines(), skipinitialspace=True))
    return {"host_used_mib": (info.total - info.available) // 2**20,
            "host_total_mib": info.total // 2**20,
            "gpus": [{"device": name, "used_mib": int(used), "total_mib": int(total)}
                     for name, used, total in rows]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", nargs=argparse.REMAINDER, help="command to measure after --")
    args = parser.parse_args()
    if os.name != "nt":
        parser.error("launch from Windows for host-wide WSL accounting")
    command = args.command[1:] if args.command[:1] == ["--"] else args.command
    baseline = sample()
    print(json.dumps({"baseline": baseline}), flush=True)
    if not command:
        return 0
    child = subprocess.Popen(command)
    peak_ram = baseline["host_used_mib"]
    peak_gpu = [g["used_mib"] for g in baseline["gpus"]]
    count = 0
    while True:
        current = sample()
        count += 1
        peak_ram = max(peak_ram, current["host_used_mib"])
        peak_gpu = [max(old, g["used_mib"]) for old, g in zip(peak_gpu, current["gpus"], strict=True)]
        if child.poll() is not None:
            break
        time.sleep(.25)
    print(json.dumps({"sampled_peak_host_mib": peak_ram, "sampled_peak_gpu_mib": peak_gpu, "samples": count}))
    return child.returncode


if __name__ == "__main__":
    raise SystemExit(main())
