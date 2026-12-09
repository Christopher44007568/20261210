"""Command-line demo: read two columns (or two CSV files) and run the test."""
import argparse
import csv
import math
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from ranktest import MannWhitneyStream, RankTestError


def _parse(token):
    token = token.strip()
    if token == "" or token.lower() in ("na", "nan", "null", "none"):
        return float("nan")
    return float(token)


def _read_rows(path):
    x, y = [], []
    with open(path, newline="") as fh:
        reader = csv.reader(fh)
        for row in reader:
            if not row or row[0].lstrip().startswith("#"):
                continue
            x.append(_parse(row[0]))
            if len(row) > 1:
                y.append(_parse(row[1]))
    return x, y


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="Streaming two-sample Mann-Whitney rank-sum test.")
    ap.add_argument("file", help="CSV with x in column 1 and y in column 2")
    ap.add_argument("-k", "--blocks", type=int, default=10,
                    help="number of shards to simulate (default 10)")
    ap.add_argument("--alternative", default="two-sided",
                    choices=["two-sided", "greater", "less"])
    ap.add_argument("--alpha", type=float, default=0.05)
    ap.add_argument("--conf-level", type=float, default=0.95)
    ap.add_argument("--engine", default="auto",
                    choices=["auto", "c", "python"])
    args = ap.parse_args(argv)

    x, y = _read_rows(args.file)
    stream = MannWhitneyStream(alternative=args.alternative, alpha=args.alpha,
                               conf_level=args.conf_level, engine=args.engine)
    for i in range(args.blocks):
        stream.add_block(x[i::args.blocks], y[i::args.blocks])
    try:
        r = stream.result()
    except RankTestError as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 2
    print("engine           : %s" % stream.engine_name)
    print("n_x, n_y, missing: %d, %d, %d" % (r.n1, r.n0, r.n_missing))
    print("method           : %s" % r.method)
    print("U_x, U_y         : %s, %s" % (r.u_x, r.u_y))
    print("z, p-value       : %s, %s" % (r.z, r.pvalue))
    print("reject H0 (alpha): %s" % r.reject)
    print("HL shift est.    : %s" % r.estimate)
    print("%.0f%% confidence  : (%s, %s)"
          % (r.conf_level * 100, r.ci_low, r.ci_high))
    for w in r.warnings:
        print("warning: %s" % w, file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
