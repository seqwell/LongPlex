#!/usr/bin/env python3

import uuid
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path


### CUSTOM ERRORS ###
#####################

class DatasetError(ValueError):
	"""The input or dataset violates the XML builder's requirements."""


### CUSTOM CLASSES ###
######################

@dataclass
class Sample:
	"""A sample's source XML path, dataset IDs, counts, BAM elements and barcode names."""

	sample_id: str
	xml_path: Path
	input_uuid: str
	num_records: int
	total_length: int
	bams: list[ET.Element]
	supplemental: ET.Element | None
	output_filename: str
	dataset_uuid: str = field(default_factory=lambda: str(uuid.uuid4()))
	barcodes: list[str] = field(default_factory=list)
