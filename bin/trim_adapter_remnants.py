#!/usr/bin/env python3
"""
Trim partial LongPlex adapter/barcode remnants left at read ends after lima.

Every LongPlex i5/i7 adapter ends in the Tn5 mosaic end (ME,
AGATGTGTATAAGAGACAG) right next to the insert, so any leftover piece of an
adapter that lima did not clip either contains the ME or is a suffix of it.
The script therefore only has to find the ME near each end:

  5' end: search ME in the first --window bp      -> trim read start..ME end
          else, read starts with an ME suffix      -> trim that suffix
  3' end: search rc(ME) in the last --window bp    -> trim rc(ME) start..read end
          else, read ends with an rc(ME) prefix    -> trim that prefix

Reads with an ME more than --window bp from both ends (likely chimeras or
concatemers) are not trimmed. With --internal-out they are set aside, written
unmodified to that BAM and left out of --output; without it they stay in
--output. Either way they are counted as internal_me in the stats.

Sequence, qualities, MM/ML base-modification tags and qs/qe are kept in sync.
Reads shorter than --min-length after trimming are dropped.
"""
import argparse
import os
import re
import array
import sys

import edlib
import pysam

ME = "AGATGTGTATAAGAGACAG"
COMP = str.maketrans("ACGTN", "TGCAN")


def rc(s):
    return s.translate(COMP)[::-1]


ME_RC = rc(ME)


def find_full(query, seg, max_err):
    """Return (start, end_exclusive) of best infix hit or None."""
    r = edlib.align(query, seg, mode="HW", task="locations", k=max_err)
    if r["editDistance"] < 0:
        return None
    return r["locations"]


def trim_5p(seq, window, max_err, min_partial):
    locs = find_full(ME, seq[:window], max_err)
    if locs:
        return max(e for _, e in locs) + 1  # cut after the last base of ME
    # partial: read starts with a suffix of ME
    for L in range(len(ME) - 1, min_partial - 1, -1):
        errs = 1 if L >= 12 else 0
        if edlib.align(ME[-L:], seq[:L], mode="NW", k=errs)["editDistance"] >= 0:
            return L
    return 0


def trim_3p(seq, window, max_err, min_partial):
    n = len(seq)
    off = max(0, n - window)
    locs = find_full(ME_RC, seq[off:], max_err)
    if locs:
        return n - (off + min(s for s, _ in locs))  # bases to remove from end
    for L in range(len(ME) - 1, min_partial - 1, -1):
        errs = 1 if L >= 12 else 0
        if edlib.align(ME_RC[:L], seq[-L:], mode="NW", k=errs)["editDistance"] >= 0:
            return L
    return 0


def count_internal(seq, window, max_err):
    mid = seq[window:len(seq) - window]
    if len(mid) < len(ME):
        return 0
    hit = 0
    for q in (ME, ME_RC):
        if edlib.align(q, mid, mode="HW", k=max_err)["editDistance"] >= 0:
            hit = 1
    return hit


def rebuild_mods(read, seq, start, end):
    """Rebuild MM/ML for the kept interval [start, end) of the original read."""
    if not read.has_tag("MM"):
        return None
    mods = read.modified_bases  # {(base, strand, code): [(pos, qual), ...]}
    if not mods:
        return None
    mm_raw = read.get_tag("MM")
    # keep original per-mod flag ('?' / '.'), keyed by "C+m" style prefix
    flags = {}
    for field in mm_raw.rstrip(";").split(";"):
        head = field.split(",")[0]
        if head and head[-1] in "?.":
            flags[head[:-1]] = head[-1]
    new_seq = seq[start:end]
    mm_parts, ml_vals = [], []
    for (base, strand, code), calls in mods.items():
        strand_c = "+" if strand == 0 else "-"
        key = f"{base}{strand_c}{code}"
        kept = sorted((p - start, q) for p, q in calls if start <= p < end)
        # deltas = number of skipped canonical bases between calls
        base_pos = [i for i, b in enumerate(new_seq) if b == base]
        idx = {p: i for i, p in enumerate(base_pos)}
        deltas, prev = [], -1
        for p, q in kept:
            i = idx.get(p)
            if i is None:
                continue
            deltas.append(i - prev - 1)
            ml_vals.append(q)
            prev = i
        flag = flags.get(key, "")
        mm_parts.append(key + flag + "".join(f",{d}" for d in deltas) + ";")
    return "".join(mm_parts), ml_vals


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("-i", "--input", required=True, help="lima-demuxed BAM")
    ap.add_argument("-o", "--output", required=True, help="trimmed BAM")
    ap.add_argument("-s", "--stats", required=True, help="per-sample stats TSV")
    ap.add_argument("--sample", default=None, help="sample name for stats")
    ap.add_argument("--window", type=int, default=100,
                    help="search ME only within this many bp of each end [100]")
    ap.add_argument("--max-err", type=int, default=1,
                    help="max edit distance for a full 19 bp ME hit [1]; HiFi reads "
                         "are >=Q20, so 1 edit covers sequencing error (e.g. a "
                         "homopolymer indel). Higher values match ME-like genomic "
                         "sequence in AT-rich genomes and set aside good reads")
    ap.add_argument("--min-partial", type=int, default=10,
                    help="shortest ME suffix/prefix trimmed at the very end [10]")
    ap.add_argument("--min-length", type=int, default=50,
                    help="drop reads shorter than this after trimming [50]")
    ap.add_argument("--internal-out", default=None,
                    help="set aside reads with an internal ME into this BAM "
                         "(removed if no reads are set aside)")
    ap.add_argument("-t", "--threads", type=int, default=1)
    a = ap.parse_args()

    st = dict(reads_in=0, reads_out=0, dropped_short=0, trimmed_5p=0,
              trimmed_3p=0, bases_trimmed=0, internal_me=0, set_aside=0)
    fin = pysam.AlignmentFile(a.input, "rb", check_sq=False, threads=a.threads)
    fout = pysam.AlignmentFile(a.output, "wb", template=fin, threads=a.threads)
    fint = (pysam.AlignmentFile(a.internal_out, "wb", template=fin, threads=a.threads)
            if a.internal_out else None)
    try:
        for r in fin:
            st["reads_in"] += 1
            seq = r.query_sequence
            qual = r.query_qualities
            if count_internal(seq, a.window, a.max_err):
                st["internal_me"] += 1
                if fint is not None:
                    fint.write(r)  # set aside unmodified
                    continue
            t5 = trim_5p(seq, a.window, a.max_err, a.min_partial)
            t3 = trim_3p(seq, a.window, a.max_err, a.min_partial)
            start, end = t5, len(seq) - t3
            if end - start < a.min_length:
                st["dropped_short"] += 1
                continue
            if t5 or t3:
                st["trimmed_5p"] += t5 > 0
                st["trimmed_3p"] += t3 > 0
                st["bases_trimmed"] += t5 + t3
                mods = rebuild_mods(r, seq, start, end)
                r.query_sequence = seq[start:end]  # resets qualities
                r.query_qualities = qual[start:end]
                if mods is not None:
                    mm, ml = mods
                    r.set_tag("MM", mm, value_type="Z")
                    r.set_tag("ML", array.array("B", ml))
                if r.has_tag("qs") and r.has_tag("qe"):
                    r.set_tag("qs", r.get_tag("qs") + t5, value_type="i")
                    r.set_tag("qe", r.get_tag("qe") - t3, value_type="i")
                r.set_tag("xl", t5, value_type="i")  # bp trimmed from 5'
                r.set_tag("xr", t3, value_type="i")  # bp trimmed from 3'
            fout.write(r)
            st["reads_out"] += 1
    finally:
        for fh in (fin, fout, fint):
            if fh is not None:
                fh.close()
    if fint is not None:
        st["set_aside"] = st["internal_me"]
    if fint is not None and st["internal_me"] == 0:
        os.remove(a.internal_out)

    name = a.sample or re.sub(r"\.bam$", "", a.input.rsplit("/", 1)[-1])
    with open(a.stats, "w") as fh:
        fh.write("sample\t" + "\t".join(st) + "\n")
        fh.write(name + "\t" + "\t".join(str(v) for v in st.values()) + "\n")


if __name__ == "__main__":
    sys.exit(main())
