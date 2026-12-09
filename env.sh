# Source this file to make the locally-extracted Python toolchain available.
# No root required: headers/numpy/pytest live under $HOME/local.
LOCAL="$HOME/local"
export PYTHONPATH="$LOCAL/usr/lib/python3/dist-packages:${PYTHONPATH:-}"
export LD_LIBRARY_PATH="$LOCAL/usr/lib/x86_64-linux-gnu:$LOCAL/usr/lib/x86_64-linux-gnu/blas:$LOCAL/usr/lib/x86_64-linux-gnu/lapack:${LD_LIBRARY_PATH:-}"
