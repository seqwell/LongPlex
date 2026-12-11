#!/usr/bin/env python3

### MODULE VALIDATE ###
#######################

"""
Functions related to the 'validate' subcommand.
Validate PacBio ConsensusReadSet XMLs and linked dataset bundles.
"""

import json
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.parse import urlsplit

from .module_classes import DatasetError
from .module_constants import DATASET_TYPE, NS
from .module_utils import counts, main_bams, read_xml, require_manifest_fields, require_manifest_string, return_qualified_name, valid_uuid


def require_local_resources(root: ET.Element, label: str) -> None:
	"""Check file references in a dataset root. Return None on success or raise DatasetError with the label."""
	for node in root.iter():
		value = node.get("ResourceId")
		if not value or node.get("MetaType") == DATASET_TYPE:
			continue
		if urlsplit(value).scheme:
			raise DatasetError(f"{label}: --check-files cannot verify a remote resource: {value}")
		if not Path(value).is_file():
			raise DatasetError(f"{label}: missing resource file: {value}")


def _bundle_path(directory: Path, value: str) -> Path:
	"""Resolve a manifest path string to a Path inside the bundle directory."""
	path = (directory / value).resolve()
	if not path.is_relative_to(directory):
		raise DatasetError(f"Bundle reference escapes its directory: {value}")
	return path


def _check_sample_scopes(root: ET.Element, expected_entries: list[dict]) -> None:
	"""
	Compare both BioSamples sections in the root Element with the list of manifest sample records.

	Raise DatasetError if sample IDs, barcode names or child UUIDs differ.
	"""
	expected = [(entry["sample_id"], sorted((name, entry["uuid"]) for name in entry["barcode_names"]))
				for entry in expected_entries]
	for xpath in ("pbds:DataSetMetadata/pbsample:BioSamples",
				  "pbds:DataSetMetadata/pbmeta:Collections/pbmeta:CollectionMetadata/pbmeta:WellSample/pbsample:BioSamples"):
		actual = []
		for bio in root.findall(xpath + "/pbsample:BioSample", NS):
			barcodes = bio.findall("pbsample:DNABarcodes/pbsample:DNABarcode", NS)
			actual.append((bio.get("Name"), sorted((b.get("Name", ""), b.get("UniqueId", "")) for b in barcodes)))
		if actual != expected:
			raise DatasetError("Biological sample/barcode scope differs from manifest or child identities")


def _check_manifest_fields(manifest: object, path: Path) -> None:
	"""Validate fields used for bundle checks before following any XML references."""
	location = f"{path}: $"
	manifest = require_manifest_fields(manifest, location, parent=dict, samples=list, source_uuid=str)
	valid_uuid(manifest["source_uuid"], f"{location}.source_uuid")
	dataset_fields = dict(xml=str, uuid=str, num_records=int, total_length=int)
	parent = manifest["parent"]
	require_manifest_fields(parent, f"{location}.parent", **dataset_fields)
	valid_uuid(parent["uuid"], f"{location}.parent.uuid")
	if not manifest["samples"]:
		raise DatasetError(f"{location}.samples must contain at least one entry")
	child_uuids = set()
	for index, sample in enumerate(manifest["samples"]):
		entry = f"{location}.samples[{index}]"
		require_manifest_fields(sample, entry, **dataset_fields, sample_id=str, barcode_names=list)
		child_uuid = valid_uuid(sample["uuid"], f"{entry}.uuid")
		if child_uuid == parent["uuid"]:
			raise DatasetError(f"{entry}.uuid must differ from parent.uuid")
		if child_uuid in child_uuids:
			raise DatasetError(f"{entry}.uuid duplicates an earlier child UUID")
		child_uuids.add(child_uuid)
		if any(ord(char) < 32 for char in sample["sample_id"]):
			raise DatasetError(f"{entry}.sample_id must not contain control characters")
		for barcode_index, name in enumerate(sample["barcode_names"]):
			require_manifest_string(name, f"{entry}.barcode_names[{barcode_index}]")


def validate_bundle(directory: str | Path, check_files: bool = False) -> dict:
	"""
	Check the bundle at directory and return its parsed manifest dictionary.

	Verify XML membership, counts, sample scopes and UUID links. If check_files is True,
	also require the referenced local data files to exist.
	"""

	directory = Path(directory).resolve()
	manifest_path = directory / "manifest.json"
	try:
		manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
	except (OSError, UnicodeDecodeError, json.JSONDecodeError) as e:
		raise DatasetError(f"Cannot read bundle manifest {manifest_path}: {e}") from e

	_check_manifest_fields(manifest, manifest_path)
	parent = read_xml(_bundle_path(directory, manifest["parent"]["xml"]))
	parent_uuid = valid_uuid(parent.get("UniqueId"), "Combined dataset")
	if parent_uuid != manifest["parent"]["uuid"]:
		raise DatasetError("Combined UUID differs from manifest")
	source_ref = parent.find("pbds:DataSetMetadata/pbds:Provenance/pbds:ParentDataSet", NS)
	if source_ref is None or source_ref.get("UniqueId") != manifest["source_uuid"]:
		raise DatasetError("Combined source provenance differs from manifest")

	parent_bams = main_bams(parent, "Combined dataset")
	seen_bams, links, totals = set(), {}, [0, 0]
	for index, entry in enumerate(manifest["samples"]):
		child = read_xml(_bundle_path(directory, entry["xml"]))
		child_uuid = valid_uuid(child.get("UniqueId"), entry["sample_id"])
		if child_uuid != entry["uuid"]:
			raise DatasetError(f"samples[{index}].uuid differs from the child XML UUID")
		parent_ref = child.find("pbds:DataSetMetadata/pbds:Provenance/pbds:ParentDataSet", NS)
		if parent_ref is None or parent_ref.get("UniqueId") != parent_uuid:
			raise DatasetError(f"{entry['sample_id']}: incorrect parent reference")
		child_counts = counts(child, entry["sample_id"])
		if child_counts != (entry["num_records"], entry["total_length"]):
			raise DatasetError(f"{entry['sample_id']}: counts differ from manifest")
		for i, count in enumerate(child_counts):
			totals[i] += count
		_check_sample_scopes(child, [entry])
		for bam in main_bams(child, entry["sample_id"]):
			resource_id = bam.get("ResourceId")
			if resource_id in seen_bams:
				raise DatasetError(f"Duplicate BAM membership: {resource_id}")
			seen_bams.add(resource_id)
			links[resource_id] = (child_uuid, entry["xml"])
			if any(node.get("MetaType") == DATASET_TYPE for node in bam.iter(return_qualified_name("pbbase", "ExternalResource"))):
				raise DatasetError(f"{entry['sample_id']}: child BAM contains a nested dataset reference")
		if check_files:
			require_local_resources(child, entry["sample_id"])
	if counts(parent, "Combined dataset") != tuple(totals):
		raise DatasetError("Combined counts do not equal the sum of child counts")
	if tuple(totals) != (manifest["parent"]["num_records"], manifest["parent"]["total_length"]):
		raise DatasetError("Combined counts differ from manifest")
	if len(parent_bams) != len(seen_bams) or {b.get("ResourceId") for b in parent_bams} != seen_bams:
		raise DatasetError("Combined BAM membership differs from child membership")
	for bam in parent_bams:
		children = [node for node in bam.findall("pbbase:ExternalResources/pbbase:ExternalResource", NS)
					if node.get("MetaType") == DATASET_TYPE]
		expected_uuid, expected_path = links[bam.get("ResourceId")]
		if len(children) != 1 or children[0].get("UniqueId") != expected_uuid or children[0].get("ResourceId") != expected_path:
			raise DatasetError("Combined BAM-to-child reference is inconsistent")
		_bundle_path(directory, children[0].get("ResourceId"))
	_check_sample_scopes(parent, manifest["samples"])
	return manifest
