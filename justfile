# List all available recipes.
default:
    just --list

# Create the forms, manifests and operation list from tools/catalog.py.
generate:
    python3 tools/generate.py

# Check generated files, format, lints and tests.
check:
    python3 tools/generate.py --check
    cargo fmt --check
    cargo clippy --locked --all-targets -- -D warnings
    cargo test --locked

# Build plugin.wasm.
build:
    sh build.sh

# Start Wormation in front of the ddev shop.
bench-up:
    python3 bench/bench.py up

# Remove the Wormation containers. The shop stays.
bench-down:
    python3 bench/bench.py down

# Run every operation, picker and error check against the test shop.
live: build
    python3 -B bench/live.py
    python3 -B bench/checks.py
