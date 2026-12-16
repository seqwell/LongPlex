# seqWell LongPlex Demultiplex Nextflow Pipeline

[![Nextflow Workflow Tests](https://github.com/seqwell/LongPlex/actions/workflows/nextflow-tests.yml/badge.svg?branch=main)](https://github.com/seqwell/LongPlex/actions/workflows/nextflow-tests.yml?query=branch%3Amain)
[![Nextflow](https://img.shields.io/badge/Nextflow%20DSL2-%E2%89%A523.11-blue.svg)](https://www.nextflow.io/)

This is the Nextflow pipeline to demultiplex PacBio HiFi data for the seqWell LongPlex Long Fragment Multiplexing Kit.
The pipeline uses [Lima](https://lima.how/) for demultiplexing and uses [longplexpy](https://github.com/seqwell/longplexpy) tools for data filtering.
The pipeline is as shown in the image below.
The pipeline starts with HiFi BAM files and has the following steps:

1. The first Lima process, `LIMA_BOTH_END`, demultiplexes reads using lima's neighbor option.
   This setting will demultiplex reads with both an i7 and i5 seqWell barcode sequence.
2. The `LIST_HYBRIDS` and `REMOVE_HYBRIDS` processes identify and remove any reads with mismatched i7 and i5 seqWell barcode sequences in the remaining non-demultiplexed reads.
3. The second Lima process, `LIMA_EITHER_END`, demultiplexes reads with only an i7 or i5 seqWell barcode sequence.
4. The BAM files for each sample within each pool are merged in the `MERGE_READS` process and merged FASTQ files and bam files are created.
5. The `CREATE_XML` process combines the indexed, merged BAMs for each pool into a single `ConsensusReadSet` XML file using the `pbcore` Python API. This step runs under both the `docker` and `conda` profiles. If `--create_sample_xml true` is set, the same process is also run per sample (as `CREATE_SAMPLE_XML`) to write one `ConsensusReadSet` XML per merged (demultiplexed) BAM. If `--create_parent_xml true` is set, the `CREATE_LINKED_XML` process links those per-sample XMLs under one parent XML that carries the run metadata from the pool's native PacBio XML.
6. The `DEMUX_STATS` process generates a summary of the demultiplexing steps.
7. If a `rename_map` is provided, the `RENAME_DEMUX_STATS` process renames the sample identifiers in the demultiplexing summary to match the user-defined sample names.
8. `NANOSTAT` and `MULTIQC` are used to generate summary metrics for the reads assigned to each sample in the pool.
9. `NANOSTAT_UNBARCODED` generates sequencing metrics for the unbarcoded reads remaining after both lima steps.
   Because the unbarcoded BAM is unaligned, reads are first converted to FASTQ via pysam before being passed to NanoStat.
10. `DEMUX_QC` combines lima barcode statistics, per-sample NanoStat results, and unbarcoded NanoStat results into two final output tables per pool: a per-well stats table and a per-pool summary table.

The final output from this pipeline includes Lima output files, demultiplexed BAM and FASTQ files, a demultiplexing summary, a MultiQC report collating NanoStat results, comprehensive per-pool and per-well demux statistics, and a combined `ConsensusReadSet` XML file per pool.

![Fig1. LongPlex Workflow](./docs/LongPlex_Workflow.png)

## Dependencies

This pipeline requires installation of [Nextflow](https://www.nextflow.io/docs/latest/install.html) version 23.10 through 25.10.4. This pipeline is not compatible with Nextflow 26.04.0 and later.
It also requires installation of either a containerization platform such as [Docker](https://docs.docker.com/engine/install/) or a package manager such as [conda/mamba](https://mamba.readthedocs.io/en/latest/installation/mamba-installation.html).

## Docker Containers

All docker containers used in this pipeline are publicly available.

- *lima*: quay.io/biocontainers/lima:2.13.0--h9ee0642_0
- *samtools*: quay.io/biocontainers/samtools:1.19.2--h50ea8bc_1
- *longplexpy*: seqwell/longplexpy:0.2.1
- *picard*: quay.io/biocontainers/picard:3.2.0--hdfd78af_0
- *R*: rocker/verse:4.3.1
- *nanostat*: quay.io/biocontainers/nanostat:1.6.0--pyhdfd78af_0
- *multiqc*: quay.io/biocontainers/multiqc:1.21--pyhdfd78af_0
- *python*: python:3.12-bookworm
- *pandas*: quay.io/biocontainers/pandas:1.5.2
- *pbcore*: seqwell/pbcore-2.6.0-2026:v1.0 (provides pbindex and pbcore for the CREATE_XML step)

## Conda Environment

The conda environment is defined in `environment-pipeline.yml` and will be built automatically if the pipeline is run with `-profile conda`. This environment includes `pbtk` and `pbcore`, so the `CREATE_XML` step runs under conda as well as docker. Note that this profile is only supported on Linux systems, as **lima (v2.13.0)** is only available for Linux.

## Profiles:

Several profiles are available and can be selected with the `-profile` option at the command line.

- `apptainer`
- `aws`
- `conda`
- `docker`
- `singularity`

# How to run the pipeline:

## Required Parameters

The required parameters are *pool_sheet* and *output*.

### `pool_sheet`

`pool_sheet` is the path to a CSV file.

There are four required columns:

- *pool_ID*: Identifier to be used in naming output files.
  Must contain only letters and numbers in `pool_ID`.
  Please avoid having underscore (`_`), dash (`-`), and dot(`.`) characters in the `pool_ID`.
- *pool_path*: Path to PacBio HiFi BAM file for this pool.
  This path can be a local absolute path or an AWS S3 URI.
  If it is an AWS S3 URI, please make sure to [set your security credentials appropriately](https://www.nextflow.io/docs/latest/amazons3.html#security-credentials).
- *i7_barcode* and *i5_barcode*: Path to the appropriate barcodes in FASTA format.
  Default barcodes are found in `barcodes/`.
  For early access users, please use barcode set labelled `set3`.
  Please use barcode set labelled `set1` if you bought kits after product launch.

One optional column:

- *pool_xml*: Path to the pool's native PacBio XML from the instrument output (e.g. `m84xxx_..._s1.hifi_reads.bc1015.consensusreadset.xml`), local or S3.
  Only needed with `--create_parent_xml true`, and then required for every pool.
  It must come from the same SMRT Cell as `pool_path`: the pipeline compares the movie name in the BAM header (`@RG PU`, e.g. `m84xxx_241001_220042_s2`) with the XML's run and stops if they differ.

### `output`

The output directory path can be a local absolute path or an AWS S3 URI.
If it is an AWS S3 URI, please make sure to [set your security credentials appropriately](https://www.nextflow.io/docs/latest/amazons3.html#security-credentials).

## Optional Parameters

### `create_sample_xml`

Optional boolean (default `false`). When set to `true`, a `ConsensusReadSet` XML is written for each merged BAM in addition to the combined per-pool XML. Files are written to `{pool_ID}/xml/per_sample/{sample_ID}.consensusreadset.xml`, and their `ResourceId` paths point to the published BAM and `.pbi` in `{pool_ID}/merged_bam/`, so they can be imported into SMRT Link individually.

```bash
--create_sample_xml true
```

### `create_parent_xml`

Optional boolean (default `false`). When set to `true`, a linked PacBio dataset is built for each pool: a parent `ConsensusReadSet` XML that references one child XML per sample, with the run, well and instrument metadata copied from the pool's native PacBio XML (the `pool_xml` column of the pool sheet, required for every pool) with the LongPlex sample names listed where PacBio records sample names (`WellSample/BioSamples`). This lets SMRT Link show a LongPlex pool like a natively demultiplexed barcoded dataset. Turns on `--create_sample_xml` automatically; the plain per-sample XMLs are then used only as inputs and are not published (import `linked/` instead), so samples are not imported into SMRT Link twice. Output: `{pool_ID}/xml/linked/`.

```bash
--create_parent_xml true
```

### `xml_path_prefix`

Optional path (default: not set). Every XML (combined, per-sample and linked) refers to the BAMs as `{output}/{pool_ID}/merged_bam/{file}`. If the system that will read the XMLs sees the output folder at a different path, for example SMRT Link on another server or a folder copied off S3, set `xml_path_prefix` to that path and it replaces `{output}` in the XMLs. The files themselves are still written to `--output`.

It must be an **absolute path** (starting with `/`) or a URL such as `s3://...`. It is written into the XMLs exactly as given: `~` is not expanded, and a relative path would be read relative to each XML's own folder, so the BAMs would not be found. The pipeline stops at startup if the value is neither.

```bash
--output s3://my-bucket/run123 --xml_path_prefix /mnt/smrtlink/data/run123
```

### `rename_map`

`rename_map` is the path to a CSV file used to rename output BAM and FASTQ files, as well as the sample identifiers in the demultiplexing summary and the `DEMUX_QC` output tables.
If not provided, output files and all summary tables will use `pool_ID.well_ID` as the default sample identifier.

There are two required columns:

- *pool_ID.well_ID*: The default sample identifier in the format `pool_ID.well_ID` (e.g. `bc1015.A01`). 
   The formatting is strict — the pool ID and well ID must be joined with a `.` (not `_` or any other character). The well ID must follow the format of a letter `A–H` followed by a **two-digit** number (e.g. A01, B12); single-digit row numbers must be zero-padded (e.g. `A1` is invalid, use `A01`).
- *sample_ID*: The desired output sample name (e.g. `bc1015.sample1`). Unlike `pool_ID.well_ID`, underscores (_) are accepted as connectors within the sample name (e.g. `bc1015_sample1` is also valid).

Example (`tests/sample_map.csv`):

| pool_ID.well_ID | sample_ID       |
|---------------|-----------------|
| bc1015.A01    | bc1015.sample1  |
| bc1015.A02    | bc1015.sample2  |
| bc1015.A03    | bc1015.sample3  |
| bc1015.B01    | bc1015.sample4  |
| bc1015.B02    | bc1015.sample5  |
| bc1015.B03    | bc1015.sample6  |
| bc1015.C01    | bc1015.sample7  |

When `rename_map` is provided:
- The `RENAME_DEMUX_STATS` process produces a renamed version of the demultiplexing summary CSV with the user-defined sample names applied.
- The `DEMUX_QC` process uses the map to populate the `Sample_Name` column in the per-well stats table.
  The `Barcode` column always retains the original `pool_ID.well_ID` key (e.g. `bc1015.A01`) regardless of renaming.
- When multiple pools are present in the `pool_sheet`, the `rename_map` may contain entries for all pools.
  Each pool's `DEMUX_QC` run will automatically filter the map to only its own entries using the `pool_ID` prefix, ensuring no cross-pool mixing.

## Example Command

A minimal execution might look like:

```bash
nextflow run \
    -profile docker \
    main.nf \
    --pool_sheet "${PWD}/path/to/pool_sheet.csv" \
    --output "${PWD}/path/to/output"
```

# Running Test Data

## With Docker

The pipeline can be run using included test data without BAM and FASTQ file renaming:

```bash
nextflow run \
    -profile docker \
    main.nf \
    -c nextflow.config \
    --pool_sheet "${PWD}/tests/pool_sheet.csv" \
    --output "${PWD}/test_output" \
    -with-report \
    -with-trace \
    -resume -bg
```

The pipeline can be run using included test data with BAM and FASTQ file renaming:

```bash
nextflow run \
    -profile docker \
    main.nf \
    -c nextflow.config \
    --pool_sheet "${PWD}/tests/pool_sheet.csv" \
    --output "${PWD}/test_output_renamed" \
    --rename_map "${PWD}/tests/sample_map.csv" \
    -with-report \
    -with-trace \
    -resume -bg
```

## With Conda

```bash
nextflow run \
    -profile conda \
    main.nf \
    -c nextflow.config \
    --pool_sheet "${PWD}/tests/pool_sheet.csv" \
    --output "${PWD}/test_output" \
    -with-report \
    -with-trace \
    -resume -bg
```

## Expected Outputs

```console
test_output/
├── bc1015/
│   ├── demux_summary/
│   │   ├── bc1015_demux_report.csv                          # Summary of demultiplexing results
│   │   └── bc1015_demux_report_renamed.csv                  # Renamed summary (only present if --rename_map is provided)
│   ├── hybrids/
│   │   ├── bc1015.hybrid_list.txt                           # List of reads with mismatched i5 & i7 barcode sequences
│   │   └── bc1015.unbarcoded.filtered.bam                   # Reads that did not demultiplex in step LIMA_BOTH_ENDS with hybrid reads removed
│   ├── lima_out/
│   │   ├── demux_either_i7_i5/                              # Demultiplexing results using a single barcode
│   │   │   ├── bc1015.[BARCODE_ID]--[BARCODE_ID].bam        # Reads demultiplexed based on a single barcode
│   │   │   ├── ...
│   │   │   ├── bc1015.unbarcoded.bam                        # Reads that failed to demultiplex
│   │   │   ├── i7_5_bc1015.lima.counts                      # Counts of each observed barcode
│   │   │   └── i7_5_bc1015.lima.summary                     # Summary of lima read filtering results
│   │   └── demux_i7_i5/                                     # Demultiplexing results using i5 and i7 sequences
│   │       ├── bc1015.lima.report                           # lima findings for every read
│   │       ├── bc1015.[P5_BARCODE_ID]--[P7_BARCODE_ID].bam  # Reads demultiplexed based on matching i5 and i7 sequences
│   │       ├── ...
│   │       ├── bc1015.unbarcoded.bam                        # Reads that did not demultiplex in the first lima process
│   │       ├── i7_i5_bc1015.lima.counts                     # Counts of each observed barcode
│   │       └── i7_i5_bc1015.lima.summary                    # Summary of lima read filtering results
│   ├── merged_bam/
│   │   ├── bc1015.[BARCODE_WELL/sample_ID].bam              # Merged BAM file for specific barcode well; sample_ID is used if rename_map is provided, otherwise barcode_well is used (e.g. bc1015.A01)
│   │   └── ...
│   ├── merged_fastq/
│   │   ├── bc1015.[BARCODE_WELL/sample_ID].fastq.gz         # Merged FASTQ file for specific barcode well; sample_ID is used if rename_map is provided, otherwise barcode_well is used (e.g. bc1015.A01)
│   │   └── ...
│   ├── demux_qc/
│   │   ├── bc1015_per_barcode_qc_report.csv                 # Per-barcode QC report for pool bc1015
│   │   └── bc1015_per_pool_qc_report.csv                    # Per-pool QC report for pool bc1015
│   ├── multiqc/
│   │   └── bc1015_multiqc_report.html                       # MultiQC report including NanoStat results
│   └── xml/
│       ├── bc1015.combined.consensusreadset.xml             # Combined ConsensusReadSet XML for pool bc1015
│       ├── per_sample/                                      # Only present if --create_sample_xml true and --create_parent_xml is off
│       │   ├── bc1015.[BARCODE_WELL/sample_ID].consensusreadset.xml  # Per-sample ConsensusReadSet XML pointing to the matching merged_bam/ BAM
│       │   └── ...
│       └── linked/                                          # Only present if --create_parent_xml true
│           ├── bc1015.parent.consensusreadset.xml           # Parent XML with run metadata from pool_xml, linking every sample
│           ├── per_sample/                                  # Child XMLs referenced by the parent
│               └── bc1015.[BARCODE_WELL/sample_ID].consensusreadset.xml
└── logs/
    ├── execution_report_[DATE-TIME-STAMP].html              # Nextflow execution report
    ├── execution_timeline_[DATE-TIME-STAMP].html            # Nextflow execution timeline
    ├── execution_trace_[DATE-TIME-STAMP].txt                # Nextflow execution trace
    └── pipeline_dag_[DATE-TIME-STAMP].html                  # Nextflow pipeline DAG

```

### Per-well stats table (`{pool_ID}/demux_qc/{pool_ID}_per_barcode_qc_report.csv`)

One row per well. 
| Column | Description |
|---|---|
| `Sample_Name` | User-defined sample name from `rename_map`, or `pool_ID.well_ID` if not provided |
| `Barcode` | Original `pool_ID.well_ID` key (e.g. `bc1015.A01`): always the well identifier regardless of renaming |
| `Barcode_Quality` | Mean `ScoreCombined` from both `.lima.report` files across all reads assigned to this well |
| `HiFi_Reads_count` | Total reads assigned to this well: both-end reads plus either-end reads (P5-only and P7-only rows summed per well) |
| `Mean_HiFi_Read_Length` | Mean read length from NanoStat on the merged BAM for this well |
| `Median_HiFi_Read_Quality` | Median read quality (QV) from NanoStat on the merged BAM for this well |
| `HiFi_Yield` | Total bases from NanoStat on the merged BAM for this well |

### Per-pool summary table (`{pool_ID}/demux_qc/{pool_ID}_per_pool_qc_report.csv`)

One summary table per pool covering the full run.

| Metric | Description |
|---|---|
| Unique Barcodes | Number of wells with assigned reads and non-zero yield |
| Barcoded HiFi Reads | Total reads assigned to any barcode across both lima steps |
| Unbarcoded HiFi Reads | Reads not assigned after both lima steps (from lima counts) |
| Barcoded HiFi Reads (%) | Fraction of total reads that are barcoded |
| Barcoded HiFi Yield (Gb) | Total bases across all barcoded wells |
| Unbarcoded HiFi Yield (Gb) | Total bases in the unbarcoded BAM from `NANOSTAT_UNBARCODED` |
| Barcoded HiFi Yield (%) | Fraction of total yield that is barcoded |
| Mean HiFi Reads per Barcode | Mean read count across all wells |
| Max HiFi Reads per Barcode | Highest read count across all wells |
| Min HiFi Reads per Barcode | Lowest read count across all wells |
| Barcoded HiFi Read Length (mean, kb) | Weighted mean read length across all barcoded wells |
| Unbarcoded HiFi Read Length (mean, kb) | Mean read length from `NANOSTAT_UNBARCODED` |


## Acknowledgements

The linked parent/children XML feature (`--create_parent_xml`, `bin/create_linked_xml.py`) is based on the idea and design of [PleXML](https://github.com/genpat-it/pleXML) by Pierluigi Castelli (@PCas95), proposed in [#26](https://github.com/seqwell/LongPlex/pull/26).

## License

This project is released under the [MIT License](LICENSE.txt).
Copyright (c) 2025-2026 seqWell, Inc.