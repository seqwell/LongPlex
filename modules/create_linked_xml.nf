/*
 * Linked parent/child ConsensusReadSet bundle for one pool (bin/create_linked_xml.py):
 * a parent XML linking every per-sample XML, with run metadata from the pool's native PacBio XML.
 * check_bam: one of the pool's merged BAMs, used only to confirm pool_xml is from the same SMRT Cell.
 */
process CREATE_LINKED_XML {
    tag "${meta.pool_ID}"

    input:
    tuple val(meta), path(sample_xmls, stageAs: 'samples/*'), path(source_xml, stageAs: 'source/*'), path(check_bam, stageAs: 'check/*')

    output:
    tuple val(meta), path('linked'), emit: bundle
    tuple val(meta), path("linked/${meta.pool_ID}.parent.consensusreadset.xml"), emit: parent

    script:
    """
    create_linked_xml.py \\
        --source-xml ${source_xml} \\
        --check-bam ${check_bam} \\
        --pool-id ${meta.pool_ID} \\
        --sample-xmls ${sample_xmls} \\
        --tool-version ${workflow.manifest.version} \\
        --outdir linked
    """
}
