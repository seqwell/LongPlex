#!/usr/bin/env python3
"""Build a linked parent/child PacBio ConsensusReadSet bundle for one LongPlex pool.

Parent : <outdir>/<pool_ID>.parent.consensusreadset.xml
         - lists every sample BAM (+ indices); under each BAM, a link to that sample's child XML
         - read/base totals summed over the samples; sample names at dataset level too
         - Tags "ccs,barcoded"; Provenance records the tool (ParentTool) and LongPlex version
         - run metadata (CollectionMetadata) copied from the pool's native PacBio XML, with
           WellSample/BioSamples listing the LongPlex samples (where PacBio puts sample names)
         - Provenance -> the native pool dataset it was derived from
Child  : <outdir>/per_sample/<sample XML name>
         - the per-sample XML from CREATE_SAMPLE_XML, plus the run metadata (WellSample/
           BioSamples = this sample only) and Provenance -> the parent
         - gets its own UniqueId, distinct from the plain per-sample XML in xml/per_sample/

UniqueIds are derived from content (uuid5), not random: the same pool and demux result give
the same parent and child IDs on every rerun, so SMRT Link sees a re-import as the same dataset.

Idea and design from PleXML by Pierluigi Castelli (https://github.com/genpat-it/pleXML, LongPlex #26).
Standard library only.
"""
import argparse
import copy
import gzip
import struct
import sys
import uuid
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path

NS = {
    "pbds": "http://pacificbiosciences.com/PacBioDatasets.xsd",
    "pbbase": "http://pacificbiosciences.com/PacBioBaseDataModel.xsd",
    "pbmeta": "http://pacificbiosciences.com/PacBioCollectionMetadata.xsd",
    "pbsample": "http://pacificbiosciences.com/PacBioSampleInfo.xsd",
    "pbrk": "http://pacificbiosciences.com/PacBioReagentKit.xsd",
    "xsi": "http://www.w3.org/2001/XMLSchema-instance",
}
for prefix, uri in NS.items():
    ET.register_namespace(prefix, uri)

DATASET_METATYPE = "PacBio.DataSet.ConsensusReadSet"
ID_NAMESPACE = uuid.uuid5(uuid.NAMESPACE_URL, "https://github.com/seqwell/LongPlex/bin/create_linked_xml.py")
BAM_METATYPE = "PacBio.ConsensusReadFile.ConsensusReadBamFile"
TAGS = "ccs,barcoded"                       # as on native per-barcode datasets and PleXML's output
TOOL_NAME = "create_linked_xml.py (LongPlex)"


def q(prefix, tag):
    return f"{{{NS[prefix]}}}{tag}"


def now():
    return datetime.now()


def timestamped(kind, t):
    return f"pacbio_{kind}-{t.strftime('%y%m%d_%H%M%S%f')[:-3]}"


def fail(msg):
    sys.exit(f"ERROR: {msg}")


def parse_args():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--source-xml", required=True, help="Native PacBio XML for the pool (provides run metadata)")
    p.add_argument("--sample-xmls", required=True, nargs="+", help="Per-sample ConsensusReadSet XMLs (CREATE_SAMPLE_XML)")
    p.add_argument("--pool-id", required=True, help="Pool ID, used to name the parent")
    p.add_argument("--check-bam", help="A BAM from this pool: its @RG PU (movie name) must match the native XML's run")
    p.add_argument("--outdir", default="linked", help="Output folder (default: linked)")
    p.add_argument("--tool-version", default="unknown", help="LongPlex version, recorded as the ParentTool in Provenance")
    return p.parse_args()


def read_source(path):
    """Return (dataset root, Collections element) from the native pool XML."""
    root = ET.parse(path).getroot()
    collections = root.find("pbds:DataSetMetadata/pbmeta:Collections", NS)
    if collections is None:
        fail(f"{path}: no DataSetMetadata/Collections block (is this the instrument's dataset XML?)")
    n = len(collections.findall("pbmeta:CollectionMetadata", NS))
    if n != 1:
        fail(f"{path}: expected 1 CollectionMetadata (one SMRT Cell per pool), found {n}")
    return root, collections


def bam_movies(path):
    """Movie names (@RG PU) from a BAM header. BAM is BGZF, which gzip reads as a stream."""
    with gzip.open(path, "rb") as fh:
        if fh.read(4) != b"BAM\1":
            fail(f"{path}: not a BAM file")
        (l_text,) = struct.unpack("<i", fh.read(4))
        header = fh.read(l_text).decode("utf-8", "replace")
    movies = set()
    for line in header.splitlines():
        if line.startswith("@RG"):
            movies.update(f[3:] for f in line.split("\t") if f.startswith("PU:"))
    return movies


def check_same_run(bam, collections, source_path):
    """Stop if the pool's reads come from a different SMRT Cell than the native XML describes."""
    xml_movies = {c.get("Context") for c in collections.findall("pbmeta:CollectionMetadata", NS)}
    movies = bam_movies(bam)
    if not movies:
        print(f"WARNING: {bam} has no @RG PU (movie name); cannot check it against {source_path}", file=sys.stderr)
    elif movies != xml_movies:
        fail(f"pool_xml does not match the reads: BAM movie(s) {', '.join(sorted(movies))} "
             f"vs {source_path} run {', '.join(sorted(xml_movies))}. Is pool_xml from the same SMRT Cell as pool_path?")


def read_sample(path):
    """Return a dict describing one per-sample ConsensusReadSet XML."""
    tree = ET.parse(path)
    root = tree.getroot()
    if root.tag != q("pbds", "ConsensusReadSet"):
        fail(f"{path}: not a ConsensusReadSet XML")
    md = root.find("pbds:DataSetMetadata", NS)
    bams = [r for r in root.findall("pbbase:ExternalResources/pbbase:ExternalResource", NS)
            if r.get("MetaType") == BAM_METATYPE]
    if md is None or not bams:
        fail(f"{path}: missing DataSetMetadata or BAM ExternalResource")
    return {
        "path": Path(path),
        "tree": tree,
        "name": root.get("Name") or Path(path).name.split(".consensusreadset.xml")[0],
        "uuid": root.get("UniqueId"),
        "bams": bams,
        "length": int(md.findtext("pbds:TotalLength", "0", NS)),
        "records": int(md.findtext("pbds:NumRecords", "0", NS)),
    }


def child_uuid(source_uuid, pool_id, s):
    """Stable ID for a child: same instrument dataset, pool, sample, counts and BAM name(s)."""
    bams = ",".join(sorted(Path(b.get("ResourceId")).name for b in s["bams"]))
    key = f"child|{source_uuid}|{pool_id}|{s['name']}|{s['records']}|{s['length']}|{bams}"
    return str(uuid.uuid5(ID_NAMESPACE, key))


def parent_uuid(source_uuid, pool_id, child_ids):
    """Stable ID for the parent: same instrument dataset, pool and set of children."""
    key = f"parent|{source_uuid}|{pool_id}|" + ",".join(sorted(child_ids))
    return str(uuid.uuid5(ID_NAMESPACE, key))


def entity_ref(tag, ds_root):
    """A StrictEntityType reference (e.g. ParentDataSet) pointing at ds_root."""
    return ET.Element(tag, {
        "UniqueId": ds_root.get("UniqueId"),
        "MetaType": ds_root.get("MetaType", DATASET_METATYPE),
        "TimeStampedName": ds_root.get("TimeStampedName", ""),
        **({"Name": ds_root.get("Name")} if ds_root.get("Name") else {}),
    })


def biosamples(names):
    el = ET.Element(q("pbsample", "BioSamples"))
    for name in names:
        ET.SubElement(el, q("pbsample", "BioSample"), {"Name": name})
    return el


def scoped_collections(collections, sample_names):
    """Copy of the run metadata whose WellSample/BioSamples lists only these samples
    (replacing the pool's own BioSample from the instrument run design)."""
    col = copy.deepcopy(collections)
    for well in col.iter(q("pbmeta", "WellSample")):
        for old in well.findall("pbsample:BioSamples", NS):
            well.remove(old)
        well.append(biosamples(sample_names))
    return col


def set_metadata(md, provenance_parent, sample_names, collections, tool_version):
    """Rewrite DataSetMetadata in schema order:
    TotalLength, NumRecords, Provenance (ParentTool, ParentDataSet), BioSamples, Collections,
    then anything else kept. Sample names go both at dataset level and in WellSample/BioSamples,
    as in PleXML's SMRT Link-tested output."""
    keep_first = [md.find("pbds:TotalLength", NS), md.find("pbds:NumRecords", NS)]
    replaced = {q("pbds", "Provenance"), q("pbsample", "BioSamples"), q("pbmeta", "Collections")}
    rest = [c for c in md if c not in keep_first and c.tag not in replaced]
    for c in list(md):
        md.remove(c)
    prov = ET.Element(q("pbds", "Provenance"), {"CreatedBy": "AnalysisJob"})
    ET.SubElement(prov, q("pbds", "ParentTool"), {"Name": TOOL_NAME, "Version": tool_version})
    prov.append(entity_ref(q("pbds", "ParentDataSet"), provenance_parent))
    for c in keep_first + [prov, biosamples(sample_names), scoped_collections(collections, sample_names)] + rest:
        md.append(c)


def write(tree_or_root, path):
    tree = tree_or_root if isinstance(tree_or_root, ET.ElementTree) else ET.ElementTree(tree_or_root)
    ET.indent(tree)
    tree.write(path, xml_declaration=True, encoding="UTF-8")


def main():
    args = parse_args()
    source_root, collections = read_source(args.source_xml)
    if args.check_bam:
        check_same_run(args.check_bam, collections, args.source_xml)
    samples = sorted((read_sample(p) for p in args.sample_xmls), key=lambda s: s["name"])

    names = [s["name"] for s in samples]
    dup = {n for n in names if names.count(n) > 1}
    if dup:
        fail(f"duplicate sample names: {', '.join(sorted(dup))}")
    bam_ids = [b.get("ResourceId") for s in samples for b in s["bams"]]
    if len(bam_ids) != len(set(bam_ids)):
        fail("the same BAM is referenced by more than one sample XML")

    outdir = Path(args.outdir)
    (outdir / "per_sample").mkdir(parents=True, exist_ok=True)
    t = now()

    # Content-derived IDs (stable across reruns)
    source_uuid = source_root.get("UniqueId", "")
    for s in samples:
        s["uuid"] = child_uuid(source_uuid, args.pool_id, s)

    # Parent dataset shell
    parent = ET.Element(q("pbds", "ConsensusReadSet"), {
        "UniqueId": parent_uuid(source_uuid, args.pool_id, [s["uuid"] for s in samples]),
        "MetaType": DATASET_METATYPE,
        "Name": f"{args.pool_id} (LongPlex demultiplexed)",
        "Tags": TAGS,
        "Version": source_root.get("Version", "3.0.1"),
        "TimeStampedName": timestamped("dataset_consensusreadset", t),
        "CreatedAt": t.isoformat(timespec="milliseconds"),
        f"{{{NS['xsi']}}}schemaLocation": "http://pacificbiosciences.com/PacBioDatasets.xsd",  # as in native XMLs
    })
    parent_resources = ET.SubElement(parent, q("pbbase", "ExternalResources"))

    for s in samples:
        child_root = s["tree"].getroot()
        child_file = f"per_sample/{s['path'].name}"
        # Own identity: the child differs from the plain per-sample XML (run metadata, parent
        # link), so it must not share its UniqueId, or SMRT Link may treat the two as one dataset.
        child_root.set("UniqueId", s["uuid"])
        child_root.set("Tags", TAGS)

        # Child: add Provenance -> parent, its BioSample, the run metadata
        set_metadata(child_root.find("pbds:DataSetMetadata", NS), parent, [s["name"]], collections, args.tool_version)
        write(s["tree"], outdir / child_file)

        # Parent: copy the sample's BAM resource(s); link the child XML under the first BAM
        for i, bam in enumerate(s["bams"]):
            bam = copy.deepcopy(bam)
            if i == 0:
                nested = bam.find("pbbase:ExternalResources", NS)
                if nested is None:
                    nested = ET.SubElement(bam, q("pbbase", "ExternalResources"))
                ET.SubElement(nested, q("pbbase", "ExternalResource"), {
                    "UniqueId": s["uuid"],
                    "MetaType": DATASET_METATYPE,
                    "TimeStampedName": child_root.get("TimeStampedName", timestamped("dataset_consensusreadset", t)),
                    "ResourceId": child_file,
                    "Name": s["name"],
                    "Version": child_root.get("Version", "3.0.1"),     # dataset XML format version
                    "CreatedAt": t.isoformat(timespec="milliseconds"),
                })
            parent_resources.append(bam)

    md = ET.SubElement(parent, q("pbds", "DataSetMetadata"))
    ET.SubElement(md, q("pbds", "TotalLength")).text = str(sum(s["length"] for s in samples))
    ET.SubElement(md, q("pbds", "NumRecords")).text = str(sum(s["records"] for s in samples))
    set_metadata(md, source_root, names, collections, args.tool_version)

    parent_path = outdir / f"{args.pool_id}.parent.consensusreadset.xml"
    write(parent, parent_path)
    print(f"{args.pool_id}: {len(samples)} samples, "
          f"{sum(s['records'] for s in samples):,} reads, {sum(s['length'] for s in samples):,} bases -> {parent_path}")


if __name__ == "__main__":
    main()
