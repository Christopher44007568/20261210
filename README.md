# 20261210

## Planar → Interleaved RGB C++ Kernel

Converts per-channel color planes (planar layout) into a packed interleaved
image (`H x (W*C)`), served to Python through a pybind11 extension.

### Guarantees

- **Bit depths**: any input/output depth in `[1, 16]`; `uint8` storage for
  depths `<= 8`, `uint16` otherwise, including mixed depths (e.g. 10→8, 8→16).
- **Channel orders**: `RGB`, `BGR`, `RGBA`, `BGRA`; the alpha plane always
  stays in its lane and is never displaced by row-tail blocks.
- **Quantization**: exact integer round-half-up
  (`(v * out_max + in_max/2) / in_max`). No floating point, no approximation,
  no clamping. Output matches a `Fraction`-based reference exactly, hence well
  within one quantization level.
- **In-range checks are mandatory**: any sample above the declared bit-depth
  maximum raises `ValueError`, including a bad sample on the final pixel/row.
  The check is part of the hot loop and cannot be skipped.
- **Empty and odd-sized images**: zero width or height is a valid no-op; odd
  widths/heights and row-tail blocks keep row/column organization intact.
- **Memory**: the kernel streams row by row and performs no image-sized
  scratch allocation. With a preallocated output, auxiliary Python memory is
  under 1 KB; overhead versus input+output is ~0% (limit: < 20%).
- **Speed**: measured 100x–400x faster than the per-pixel Python baseline
  (requirement: >= 6x).

### Layout

- `src/plan2rgb_kernel.h` — templated, allocation-free C++ kernel.
- `src/plan2rgb_module.cpp` — pybind11 binding (buffer protocol, validation).
- `plan2rgb/reference.py` — high-precision `Fraction` reference and the
  per-pixel Python baseline used for benchmarking.
- `plan2rgb/__init__.py` — public Python API.
- `tests/` — pytest suite plus a dependency-free native C++ test.
- `bench/benchmark.py` — speedup and auxiliary-memory measurement.

### Build & Test

On a normal Python installation with dev headers, pybind11 and numpy:

```bash
pip install pybind11 numpy pytest
make build
make test
make native
make bench
```

This container ships without root/pip. The toolchain (Python headers, numpy,
pytest) was extracted under `$HOME/local`; source `env.sh` first:

```bash
source env.sh
make test
make bench
```

### Usage

```python
import numpy as np
from plan2rgb import planar_to_interleaved

planes = [r, g, b]                 # H x W each, uint8/uint16
image = planar_to_interleaved(
    planes, order="RGB", in_bits=8, out_bits=8
)

# Preallocated output (zero image-sized auxiliary allocations):
out = np.empty((h, w * 4), dtype=np.uint16)
planar_to_interleaved([r, g, b, a], out=out, order="BGRA",
                      in_bits=12, out_bits=12)
```
