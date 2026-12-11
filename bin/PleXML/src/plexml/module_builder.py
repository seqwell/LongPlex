#!/usr/bin/env python3

### MODULE BUILDER ###
######################

"""
Build linked PacBio datasets from per-sample child XML inputs.
"""

import copy
import csv, json
import hashlib
import os, re
import shutil
import tempfile
import uuid
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path
from urllib.parse import unquote, urlsplit

from .module_classes import DatasetError, Sample
from .module_constants import DATASET_TYPE, NS, SUFFIX, TOOL_NAME, VERSION
from .module_utils import counts, main_bams, read_xml, require_manifest_fields, return_qualified_name, valid_uuid
from .module_validate import validate_bundle


### FUNCTIONS ###
#################

def absolute_resource(value: str | None, base_dir: Path) -> str:
	"""Resolve a resource ID against its XML directory. Return an absolute path string or remote URI."""
	if not value:
		raise DatasetError("A resource is missing ResourceId")
	uri = urlsplit(value)
	if uri.scheme and uri.scheme != "file":
		return value  # Preserve S3 and other URIs without claiming local accessibility.
	if uri.scheme == "file":
		if uri.netloc not in ("", "localhost"):
			return value
		value = unquote(uri.path)
	path = Path(value)
	return str((path if path.is_absolute() else base_dir / path).resolve())


def normalize_resources(element: ET.Element, base_dir: Path) -> ET.Element:
	"""Return a copy of the XML element with local resource paths resolved against base_dir."""
	result = copy.deepcopy(element)
	for node in result.iter():
		if "ResourceId" in node.attrib:
			node.set("ResourceId", absolute_resource(node.get("ResourceId"), base_dir))
	return result


def remove_child_dataset_refs(resource: ET.Element) -> None:
	"""Remove nested child dataset references from a BAM resource Element in place."""
	for container in list(resource.iter(return_qualified_name("pbbase", "ExternalResources"))):
		for node in list(container):
			if node.get("MetaType") == DATASET_TYPE:
				container.remove(node)


def read_samples(sample_xmls: list[str | Path] | None = None,
				 samples_json: str | Path | None = None) -> list[Sample]:
	"""Read a list of sample XML paths or a JSON manifest path and return Samples sorted by ID.

	Relative XML paths in the manifest are resolved against its directory.
	"""
	if samples_json:
		manifest_path = Path(samples_json).resolve()
		try:
			manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
		except (OSError, UnicodeDecodeError, json.JSONDecodeError) as e:
			raise DatasetError(f"Cannot read sample manifest {manifest_path}: {e}") from e
		location = f"{manifest_path}: $"
		require_manifest_fields(manifest, location, samples=list)
		rows = manifest["samples"]
		if not rows:
			raise DatasetError(f"{location}.samples must contain at least one entry")
		for index, row in enumerate(rows):
			entry = f"{location}.samples[{index}]"
			require_manifest_fields(row, entry, xml=str)
			if "sample_id" in row:
				require_manifest_fields(row, entry, sample_id=str)
				if any(ord(char) < 32 for char in row["sample_id"]):
					raise DatasetError(f"{entry}.sample_id must not contain control characters")
		base_dir = manifest_path.parent
	else:
		rows = [{"xml": str(path)} for path in (sample_xmls or [])]
		base_dir = Path.cwd()
	if not rows:
		raise DatasetError("No sample XMLs supplied")

	samples, ids, filenames, bam_owners = [], set(), set(), {}
	for index, row in enumerate(rows):
		xml_path = (base_dir / row["xml"]).resolve()
		root = read_xml(xml_path)
		for filters in root.iter(return_qualified_name("pbds", "Filters")):
			if len(filters):
				raise DatasetError(f"{xml_path}: filtered inputs are not supported; use unfiltered LongPlex sample XMLs")
		input_uuid = valid_uuid(root.get("UniqueId"), str(xml_path))
		sample_id = row.get("sample_id", root.get("Name") or xml_path.name.removesuffix(SUFFIX))
		if not isinstance(sample_id, str) or not sample_id.strip() or any(ord(char) < 32 for char in sample_id):
			raise DatasetError(f"{xml_path}: sample_id must be a nonempty name without control characters")
		if sample_id in ids:
			raise DatasetError(f"samples[{index}].sample_id duplicates {sample_id!r}")
		output_filename = xml_path.name
		if not output_filename.endswith(SUFFIX):
			output_filename = xml_path.stem + SUFFIX
		if output_filename in filenames:
			raise DatasetError(f"Duplicate child output filename: {output_filename}")
		num_records, total_length = counts(root, str(xml_path))
		bams = []
		for raw in main_bams(root, str(xml_path)):
			resource = normalize_resources(raw, xml_path.parent)
			remove_child_dataset_refs(resource)
			bam = resource.get("ResourceId")
			if bam in bam_owners:
				raise DatasetError(f"Duplicate BAM membership: {bam} in {bam_owners[bam]} and {sample_id}")
			bam_owners[bam] = sample_id
			bams.append(resource)
		supplemental = root.find(return_qualified_name("pbbase", "SupplementalResources"))
		if supplemental is not None:
			supplemental = normalize_resources(supplemental, xml_path.parent)
		samples.append(Sample(sample_id, xml_path, input_uuid, num_records, total_length,
							  bams, supplemental, output_filename))
		ids.add(sample_id)
		filenames.add(output_filename)
	return sorted(samples, key=lambda sample: sample.sample_id)


def assign_barcodes(samples: list[Sample], barcode_map: str | Path | None) -> None:
	"""Append barcode names to the Samples in place from an optional CSV or TSV path.

	The header must contain sample_id and barcode_name. Each sample must appear,
	and each barcode name must occur only once. A None path skips assignment.
	"""
	if not barcode_map:
		return
	by_id = {sample.sample_id: sample for sample in samples}
	owners = {}
	try:
		with Path(barcode_map).open(newline="", encoding="utf-8-sig") as handle:
			for delimiter in (",", "\t"):
				handle.seek(0)
				reader = csv.DictReader(handle, delimiter=delimiter)
				if {"sample_id", "barcode_name"}.issubset(reader.fieldnames or []):
					break
			else:
				raise DatasetError("Barcode map requires comma- or tab-separated columns sample_id and barcode_name")
			for number, row in enumerate(reader, 2):
				sample_id, name = (row.get("sample_id") or "").strip(), (row.get("barcode_name") or "").strip()
				if sample_id not in by_id or not name:
					raise DatasetError(f"Barcode map row {number}: unknown sample or empty barcode_name")
				if name in owners:
					raise DatasetError(f"Barcode {name!r} is assigned more than once ({owners[name]}, {sample_id})")
				owners[name] = sample_id
	except (OSError, UnicodeError, csv.Error) as e:
		raise DatasetError(f"Cannot read barcode map: {e}") from e
	mapped_ids = set(owners.values())
	missing = [sample.sample_id for sample in samples if sample.sample_id not in mapped_ids]
	if missing:
		raise DatasetError("Barcode map must cover all samples when supplied; missing: " + ", ".join(missing))
	for name, sample_id in owners.items():
		by_id[sample_id].barcodes.append(name)


def biosamples(samples: list[Sample]) -> ET.Element:
	"""Return a BioSamples Element containing each Sample's ID and assigned barcode names."""
	result = ET.Element(return_qualified_name("pbsample", "BioSamples"))
	for sample in samples:
		bio = ET.SubElement(result, return_qualified_name("pbsample", "BioSample"), Name=sample.sample_id)
		if sample.barcodes:
			barcodes = ET.SubElement(bio, return_qualified_name("pbsample", "DNABarcodes"))
			for name in sorted(sample.barcodes):
				ET.SubElement(barcodes, return_qualified_name("pbsample", "DNABarcode"),
							  Name=name, UniqueId=sample.dataset_uuid)
	return result


def scoped_collections(source_collections: ET.Element, samples: list[Sample]) -> ET.Element:
	"""Return a copy of the Collections Element with the well's BioSamples set from the Sample list."""
	collections = copy.deepcopy(source_collections)
	collection = collections.find(return_qualified_name("pbmeta", "CollectionMetadata"))
	well = collection.find(return_qualified_name("pbmeta", "WellSample"))
	old = well.find(return_qualified_name("pbsample", "BioSamples"))
	if old is not None:
		position = list(well).index(old)
		well.remove(old)
		well.insert(position, biosamples(samples))
	else:
		well.append(biosamples(samples))
	return collections


def metadata(samples: list[Sample], source_collections: ET.Element, parent_uuid: str, parent_name: str, stamp: str) -> ET.Element:
	"""
	Return a DataSetMetadata Element with sample totals and scoped collection metadata.

	The parent UUID, display name and timestamp strings identify the parent dataset in provenance.
	"""
	result = ET.Element(return_qualified_name("pbds", "DataSetMetadata"))
	ET.SubElement(result, return_qualified_name("pbds", "TotalLength")).text = str(sum(s.total_length for s in samples))
	ET.SubElement(result, return_qualified_name("pbds", "NumRecords")).text = str(sum(s.num_records for s in samples))
	provenance = ET.SubElement(result, return_qualified_name("pbds", "Provenance"), CreatedBy="User")
	ET.SubElement(provenance, return_qualified_name("pbds", "ParentTool"), Name=TOOL_NAME, Version=VERSION)
	ET.SubElement(provenance, return_qualified_name("pbds", "ParentDataSet"),
				  MetaType=DATASET_TYPE, UniqueId=parent_uuid, Name=parent_name,
				  TimeStampedName="pacbio_dataset_consensusreadset-" + stamp)
	result.append(biosamples(samples))
	result.append(scoped_collections(source_collections, samples))
	return result


def dataset_root(name: str, dataset_uuid: str, created: str, stamp: str, version: str) -> ET.Element:
	"""
	Return a ConsensusReadSet root Element for a name, UUID and dataset version.

	created and stamp are the same local time in ISO and compact formats, respectively.
	"""
	return ET.Element(return_qualified_name("pbds", "ConsensusReadSet"), {
		"UniqueId": dataset_uuid, "MetaType": DATASET_TYPE, "Name": name,
		"Tags": "ccs,barcoded", "CreatedAt": created, "Version": version,
		"TimeStampedName": "pacbio_dataset_consensusreadset-" + stamp,
		return_qualified_name("xsi", "schemaLocation"): NS["pbds"],
	})


def write_xml(root: ET.Element, path: str | Path) -> None:
	"""Indent the root Element in place and write it to the given path as UTF-8 XML."""
	ET.indent(root, space="  ")
	ET.ElementTree(root).write(path, encoding="UTF-8", xml_declaration=True)


def build_dataset(source_xml: str | Path, pool_id: str, output_dir: str | Path,
				  sample_xmls: list[str | Path] | None = None, samples_json: str | Path | None = None,
				  name: str | None = None, barcode_map: str | Path | None = None,
				  check_files: bool = False) -> dict:
	"""
	Build one pool's linked XMLs in output_dir and return the manifest dictionary.

	Pass the native XML path, pool ID and either a list of sample XML paths or a JSON
	manifest path. name overrides the display name. barcode_map is an optional CSV or
	TSV path. With check_files enabled, verify local files before publishing the bundle.
	The returned dictionary includes the parent dataset record and a list of sample records.
	"""
	if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", pool_id):
		raise DatasetError("pool_id must be a safe filename component starting with a letter or digit")
	destination = Path(output_dir).resolve()
	if destination.exists() and (not destination.is_dir() or any(destination.iterdir())):
		raise DatasetError(f"Output directory is not empty: {destination}. Choose a new directory.")
	if bool(sample_xmls) == bool(samples_json):
		raise DatasetError("Supply exactly one of sample_xmls or samples_json")
	source_path = Path(source_xml).resolve()
	source = read_xml(source_path)
	source_uuid = valid_uuid(source.get("UniqueId"), "Source dataset")
	collections = source.find("pbds:DataSetMetadata/pbmeta:Collections", NS)
	if collections is None or len(collections.findall(return_qualified_name("pbmeta", "CollectionMetadata"))) != 1:
		raise DatasetError("The source XML must describe exactly one collection; supply the native XML for this pool")
	if collections.find("pbmeta:CollectionMetadata/pbmeta:WellSample", NS) is None:
		raise DatasetError("The source collection has no WellSample metadata")
	samples = read_samples(sample_xmls, samples_json)
	assign_barcodes(samples, barcode_map)
	parent_uuid = str(uuid.uuid4())
	parent_name = name if name is not None else f"{pool_id} (combined)"
	if not parent_name.strip():
		raise DatasetError("The combined dataset name cannot be empty")
	now = datetime.now()
	created, stamp = now.isoformat(timespec="milliseconds"), now.strftime("%y%m%d_%H%M%S%f")[:-3]
	version = source.get("Version", "3.0.1")
	parent_filename = pool_id + ".combined" + SUFFIX
	parent = dataset_root(parent_name, parent_uuid, created, stamp, version)
	parent_resources = ET.SubElement(parent, return_qualified_name("pbbase", "ExternalResources"))
	children = []
	manifest = {
		"format_version": 1, "generator": TOOL_NAME, "generator_version": VERSION,
		"pool_id": pool_id, "created_at": created,
		"source_xml": str(source_path), "source_uuid": source_uuid,
		"source_sha256": hashlib.sha256(source_path.read_bytes()).hexdigest(),
		"parent": {"xml": parent_filename, "uuid": parent_uuid, "name": parent_name,
				   "num_records": sum(s.num_records for s in samples),
				   "total_length": sum(s.total_length for s in samples)},
		"samples": [],
	}
	for sample in samples:
		child_path = "per_sample/" + sample.output_filename
		child = dataset_root(sample.sample_id, sample.dataset_uuid, created, stamp, version)
		child_resources = ET.SubElement(child, return_qualified_name("pbbase", "ExternalResources"))
		for resource in sample.bams:
			child_resources.append(copy.deepcopy(resource))
			parent_resource = copy.deepcopy(resource)
			nested = parent_resource.find(return_qualified_name("pbbase", "ExternalResources"))
			if nested is None:
				nested = ET.SubElement(parent_resource, return_qualified_name("pbbase", "ExternalResources"))
			reference = ET.SubElement(nested, return_qualified_name("pbbase", "ExternalResource"), {
				"MetaType": DATASET_TYPE, "UniqueId": sample.dataset_uuid,
				"ResourceId": child_path, "Version": version, "CreatedAt": created,
				"TimeStampedName": child.get("TimeStampedName"),
			})
			ET.SubElement(reference, return_qualified_name("pbbase", "FileIndices"))
			parent_resources.append(parent_resource)
		if sample.supplemental is not None:
			child.append(copy.deepcopy(sample.supplemental))
		child.append(metadata([sample], collections, parent_uuid, parent_name, stamp))
		children.append((child_path, child))
		manifest["samples"].append({
			"sample_id": sample.sample_id, "xml": child_path, "uuid": sample.dataset_uuid,
			"input_xml": str(sample.xml_path), "input_uuid": sample.input_uuid,
			"num_records": sample.num_records, "total_length": sample.total_length,
			"bams": [resource.get("ResourceId") for resource in sample.bams],
			"barcode_names": sample.barcodes,
		})
	parent.append(metadata(samples, collections, source_uuid, source.get("Name", pool_id), stamp))

	destination.parent.mkdir(parents=True, exist_ok=True)
	staging = Path(tempfile.mkdtemp(prefix="." + destination.name + ".tmp-", dir=destination.parent))
	try:
		(staging / "per_sample").mkdir()
		for relative_path, child in children:
			write_xml(child, staging / relative_path)
		write_xml(parent, staging / parent_filename)
		(staging / "manifest.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
		validate_bundle(staging, check_files)
		if destination.exists():
			destination.rmdir()  # Only an empty directory may be replaced.
		os.replace(staging, destination)
	finally:
		if staging.exists():
			shutil.rmtree(staging)
	return manifest
