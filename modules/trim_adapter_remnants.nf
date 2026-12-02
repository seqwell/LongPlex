process TRIM_ADAPTER_REMNANTS {
    tag "${meta.pool_ID}.${meta.well_ID}"

    input:
    tuple val(meta), path(bams, stageAs: 'in/*')

    output:
    tuple val(meta), path("trimmed/*.bam"), emit: bam
    tuple val(meta), path("*.trim_stats.tsv"), emit: stats

    script:
    """
    mkdir -p trimmed
    for b in ${bams}; do
        n=\$(basename \$b .bam)
        trim_adapter_remnants.py \\
            -i \$b \\
            -o trimmed/\$n.bam \\
            -s \$n.tmp_stats.tsv \\
            --sample \$n \\
            --window ${params.remnant_window} \\
            --min-length ${params.remnant_min_length} \\
            -t ${task.cpus}
    done
    # one stats table per sample (header once)
    awk 'FNR==1 && NR!=1 {next} {print}' *.tmp_stats.tsv > ${meta.sample_ID}.trim_stats.tsv
    """
}
