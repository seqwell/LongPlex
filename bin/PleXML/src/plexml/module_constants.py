#!/usr/bin/env python3

import xml.etree.ElementTree as ET


### CONSTANTS ###
#################

# global variables
TOOL_NAME = "pleXML.py"
VERSION = "1.0.2"

DATASET_TYPE = "PacBio.DataSet.ConsensusReadSet"
BAM_TYPE = "PacBio.ConsensusReadFile.ConsensusReadBamFile"
PBI_TYPE = "PacBio.Index.PacBioIndex"
SUFFIX = ".consensusreadset.xml"

# namespaces
NS = {
	"pbds": "http://pacificbiosciences.com/PacBioDatasets.xsd",
	"pbbase": "http://pacificbiosciences.com/PacBioBaseDataModel.xsd",
	"pbmeta": "http://pacificbiosciences.com/PacBioCollectionMetadata.xsd",
	"pbsample": "http://pacificbiosciences.com/PacBioSampleInfo.xsd",
	"xsi": "http://www.w3.org/2001/XMLSchema-instance"
	}

for _prefix, _uri in NS.items():
	ET.register_namespace(_prefix, _uri)
