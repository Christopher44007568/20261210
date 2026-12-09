# Source this to locate the Rust toolchain in both normal login shells and
# isolated HOME layouts used by the parallel execution harness.
if [ -z "${RUSTUP_HOME:-}" ] && [ -d /home/hj/.rustup/toolchains ]; then
    export RUSTUP_HOME=/home/hj/.rustup
fi
if [ -z "${CARGO_HOME:-}" ] && [ -d /home/hj/.cargo/bin ]; then
    export CARGO_HOME=/home/hj/.cargo
fi
for envfile in "$HOME/.cargo/env" /home/hj/.cargo/env; do
    if [ -f "$envfile" ]; then
        # shellcheck disable=SC1090
        source "$envfile"
        break
    fi
done
if [ -d "${CARGO_HOME:-/home/hj/.cargo}/bin" ]; then
    export PATH="${CARGO_HOME}/bin:${PATH}"
fi
