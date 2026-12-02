#!/usr/bin/env python3
"""Merge BAMs into one (unaligned/PacBio BAMs OK) with pysam's bundled
samtools merge, so no samtools binary is needed. Headers, including read
groups, are combined. Skips missing inputs; writes nothing if none exist."""
import argparse
import os
import sys

import pysam


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("-o", "--output", required=True, help="merged BAM")
    ap.add_argument("-t", "--threads", type=int, default=1)
    ap.add_argument("inputs", nargs="+", help="BAMs to merge")
    a = ap.parse_args()
    inputs = [f for f in a.inputs if os.path.exists(f)]
    if not inputs:
        return 0
    pysam.merge("-f", "-c", "-p", "-@", str(a.threads), a.output, *inputs)
    return 0


if __name__ == "__main__":
    sys.exit(main())
