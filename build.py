#!/usr/bin/env python3
"""Build the pybind11 extension in-place.

Works with a normal system Python (dev headers + pybind11 installed) and with
the root-less local toolchain under ``$HOME/local`` used in this environment.
"""

import os
import subprocess
import sys
from pathlib import Path


def run(cmd):
    print(" ".join(cmd))
    subprocess.check_call(cmd)


def main():
    root = Path(__file__).resolve().parent
    include_dirs = []
    library_dirs = []

    local = Path(os.environ.get("PLAN2RGB_LOCAL", Path.home() / "local"))
    if (local / "usr/include/python3.12/Python.h").exists():
        include_dirs += [
            str(local / "usr/include/python3.12"),
            str(local / "usr/include/x86_64-linux-gnu/python3.12"),
            str(local / "usr/include"),
        ]
        library_dirs.append(str(local / "usr/lib/x86_64-linux-gnu"))

    import pybind11

    include_dirs.append(pybind11.get_include())

    import numpy

    include_dirs.append(numpy.get_include())

    source = root / "src" / "plan2rgb_module.cpp"
    output = root / "plan2rgb" / "_plan2rgb.so"

    cmd = [
        os.environ.get("CXX", "g++"),
        "-O3",
        "-std=c++17",
        "-shared",
        "-fPIC",
        "-fvisibility=hidden",
        "-Wall",
        "-Wextra",
        str(source),
        "-o",
        str(output),
    ]
    for directory in include_dirs:
        cmd += ["-I", directory]
    for directory in library_dirs:
        cmd += ["-L", directory]
    if library_dirs:
        # The extension itself only needs libpython at link time here; keep
        # rpath pointed at the local runtime libraries.
        cmd += ["-Wl,-rpath," + ":".join(library_dirs)]
    run(cmd)
    print(f"built {output}")


if __name__ == "__main__":
    main()
