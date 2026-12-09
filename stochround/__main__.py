"""``python3 -m stochround`` runs the full acceptance suite."""

from .acceptance import main

if __name__ == "__main__":
    raise SystemExit(main())
