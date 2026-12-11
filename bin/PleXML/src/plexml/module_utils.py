#!/usr/bin/env python3

### MODULE UTILS ###
####################

"""
Shared utilities to read and inspect PacBio dataset XML.
"""

import re
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path

from .module_classes import DatasetError
from .module_constants import BAM_TYPE, DATASET_TYPE, NS, PBI_TYPE


def require_manifest_string(value: object, field: str) -> None:
	"""Require nonblank JSON text usable as UTF-8 and report its field path on failure."""
	if not isinstance(value, str) or not value.strip():
		raise DatasetError(f"{field} must be a nonempty string")
	if re.search(r"[\x00\ud800-\udfff]", value):
		raise DatasetError(f"{field} contains a null character or an unpaired Unicode surrogate")


def require_manifest_fields(record: object, location: str, **fields: type) -> dict:
	"""Return the checked JSON object or raise DatasetError with the first invalid field path."""
	if not isinstance(record, dict):
		raise DatasetError(f"{location} must be an object")
	type_names = {int: "an integer", list: "an array", dict: "an object"}
	for key, expected in fields.items():
		field = f"{location}.{key}"
		if key not in record:
			raise DatasetError(f"{field} is required")
		value = record[key]
		if expected is str:
			require_manifest_string(value, field)
		elif type(value) is not expected:  # JSON booleans are distinct from integers.
			raise DatasetError(f"{field} must be {type_names[expected]}")
		if expected is int and value < 0:
			raise DatasetError(f"{field} must be non-negative")
	return record


def return_qualified_name(prefix: str, name: str) -> str:
	"""Return ElementTree's '{uri}name' string for a namespace prefix and local tag name."""
	return "{" + NS[prefix] + "}" + name


def read_xml(path: str | Path) -> ET.Element:
	"""
	Read a ConsensusReadSet XML file by path and return its root Element.
	"""
	try:
		root = ET.parse(path).getroot()
	except (OSError, ET.ParseError) as e:
		raise DatasetError(f"Cannot read XML {path}: {e}") from e
	if root.tag != return_qualified_name("pbds", "ConsensusReadSet") or root.get("MetaType") != DATASET_TYPE:
		raise DatasetError(f"{path}: expected a PacBio ConsensusReadSet")
	return root


def valid_uuid(value: str | None, label: str) -> str:
	"""
	Return the original hyphenated UUID string, or raise DatasetError with the input label.
	"""
	value = value or ""
	try:
		parsed = uuid.UUID(value)
	except (ValueError, AttributeError) as e:
		raise DatasetError(f"{label}: missing or invalid UUID") from e
	if str(parsed) != value.lower():
		raise DatasetError(f"{label}: UUID must use the standard hyphenated form")
	return value


def counts(root: ET.Element, label: str) -> tuple[int, int]:
	"""
	Return (read count, total bases) as integers from a dataset root; label for error messages.
	"""
	metadata = root.find(return_qualified_name("pbds", "DataSetMetadata"))
	if metadata is None:
		raise DatasetError(f"{label}: missing DataSetMetadata")
	values = {}
	for name in ("NumRecords", "TotalLength"):
		nodes = [node for node in metadata if node.tag in (return_qualified_name("pbds", name), return_qualified_name("pbbase", name))]
		if len(nodes) != 1 or not re.fullmatch(r"\d+", (nodes[0].text or "").strip()):
			raise DatasetError(f"{label}: DataSetMetadata must contain exactly one {name} with a non-negative integer value")
		values[name] = int(nodes[0].text.strip())
	if (values["NumRecords"] == 0) != (values["TotalLength"] == 0):
		raise DatasetError(f"{label}: zero reads and zero bases must agree")
	return values["NumRecords"], values["TotalLength"]


def main_bams(root: ET.Element, label: str) -> list[ET.Element]:
	"""
	Return the dataset root's list of BAM elements after checking their PBI references. Use label in errors.
	"""
	container = root.find(return_qualified_name("pbbase", "ExternalResources"))
	resources = list(container) if container is not None else []
	if not resources:
		raise DatasetError(f"{label}: no main BAM resources")
	for resource in resources:
		if resource.tag != return_qualified_name("pbbase", "ExternalResource") or resource.get("MetaType") != BAM_TYPE:
			raise DatasetError(f"{label}: main resources must be consensus-read BAMs")
		if not resource.get("ResourceId"):
			raise DatasetError(f"{label}: a main BAM lacks ResourceId")
		indexes = resource.find(return_qualified_name("pbbase", "FileIndices"))
		if indexes is None or not any(index.get("MetaType") == PBI_TYPE for index in indexes):
			raise DatasetError(f"{label}: BAM {resource.get('ResourceId')} has no PBI reference")
		if any(not index.get("ResourceId") for index in indexes):
			raise DatasetError(f"{label}: a BAM index is missing its ResourceId")
	return resources
