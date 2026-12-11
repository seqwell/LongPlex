#!/usr/bin/env python3

'''
PleXML: build PacBio dataset's parent XML from LongPlex per-sample XMLs (requires Python 3.10+).

Creates a new combined parent XML with enriched child XMLs. Does not read or alter the BAMs.
Counts and BAM/index membership come from the sample XMLs, while collection metadata comes from a native PacBio source XML.
'''

import argparse
import sys
from pathlib import Path

# Allow direct execution from a source checkout as well as the installed command.
if __name__ == '__main__' and not __package__:
	sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from plexml import module_builder, module_classes, module_constants, module_logging_utils, module_validate


### SUBCOMMAND RUNNER ###
#########################

def run_command(args: argparse.Namespace, log: module_logging_utils.RunLog) -> int:
	"""
	Run one parsed command, report the outcome and return its integer exit status.
	"""
	
	log.write(f'Check referenced local files: {args.check_files}')
	if args.command == 'validate':
		log.write(f'Validating bundle {args.bundle}')
	else:
		log.write(f'Building pool {args.pool_id} in {args.output_dir}')
		log.write(f'Source XML: {args.source_xml}')
		if args.samples_json:
			log.write(f'Sample manifest: {args.samples_json}')
		else:
			log.write(f'Sample XML files supplied: {len(args.sample_xmls)}')
		if args.barcode_map:
			log.write(f'Barcode map: {args.barcode_map}')

	try:

		if args.command == 'validate':
			result = module_validate.validate_bundle(args.bundle, args.check_files)
		else:
			result = module_builder.build_dataset(args.source_xml, args.pool_id,
												  args.output_dir, args.sample_xmls,
												  args.samples_json, args.name, 
												  args.barcode_map, args.check_files)

			parent_path = args.output_dir.resolve() / result['parent']['xml']
	
	except (module_classes.DatasetError, OSError) as e:
		log.write(f'{args.command.capitalize()} failed: {e}', 'ERROR')
		return 2

	sample_count = len(result['samples'])
	if args.command == 'validate':
		log.write(f'Validated the parent dataset and {sample_count} sample datasets.')
	else:
		parent = result['parent']
		log.write(f"Built {sample_count} sample datasets ({parent['num_records']:,} reads, {parent['total_length']:,} bases).")
		log.write(f'Parent XML: {parent_path}')
	return 0


### MAIN (CLI) ###
##################

def main(argv: list[str] | None = None) -> int:
	"""Run the requested CLI command and return its integer exit status."""

	tool_version = f'{module_constants.TOOL_NAME} {module_constants.VERSION}'

	log_options = argparse.ArgumentParser(add_help=False, argument_default=argparse.SUPPRESS)
	log_options.add_argument('-l', '--logfile', type=Path, help='Append diagnostics to this file (default: pleXML_<timestamp>.log in the working directory)') # maybe change if block in open_logfile to a default in this option
	parser = module_logging_utils.ArgumentParser(prog=module_constants.TOOL_NAME, description=__doc__, parents=[log_options])

	parser.add_argument('-V', '--version', action='version', version=tool_version)
	commands = parser.add_subparsers(dest='command', required=True)

	# subcommand: build
	build = commands.add_parser('build', parents=[log_options], help='Build a linked dataset bundle')
	verbosity = build.add_mutually_exclusive_group()
	verbosity.add_argument('-v', '--verbose', action='store_true', help='Also print all build diagnostics to stdout')
	verbosity.add_argument('-q', '--quiet', action='store_true', help='Write build diagnostics only to the log file')
	build.add_argument('-s', '--source-xml', type=Path, required=True, help='Native per-pool XML supplying original metadata for the collection')
	build.add_argument('-p', '--pool-id', required=True, help='Pool identifier / PacBio barcode, e.g. bc2010')

	inputs = build.add_mutually_exclusive_group(required=True)
	inputs.add_argument('-x', '--sample-xmls', type=Path, nargs='+', help='LongPlex per-sample XML files')
	inputs.add_argument('-j', '--samples-json', type=Path, help="JSON containing: {'samples': [{'sample_id': '...', 'xml': '...'}]}")
	build.add_argument('-o', '--output-dir', type=Path, required=True, help='New or empty destination directory')
	build.add_argument('-n', '--name', help='Combined dataset display name (default: <pool-id> (combined))')
	build.add_argument('-b', '--barcode-map', type=Path, help='CSV or TSV with sample_id and barcode_name columns covering every sample')
	build.add_argument('-c', '--check-files', action='store_true', help='Also require local BAM/index/supplemental files to exist')

	# subcommand: validate
	validate = commands.add_parser('validate', parents=[log_options], help='Validate an existing output bundle')
	validate.add_argument('bundle', type=Path, metavar='BUNDLE', help='Path to the output bundle')
	validate.add_argument('-c', '--check-files', action='store_true', help='Also require local BAM/index/supplemental files to exist')

	args = parser.parse_args(argv, namespace=argparse.Namespace(logfile=None, verbose=False, quiet=False))

	try:
		logfile = module_logging_utils.open_logfile(args.logfile)
	except OSError as e:
		print(f'[ERROR] Could not open log file: {e}', file=sys.stderr)
		return 2

	log = module_logging_utils.RunLog(logfile, verbose=args.verbose, quiet=args.quiet)
	try:
		log.write(f'Log file: {logfile.name}')
	except OSError as e:
		print(f'[ERROR] Cannot write to log: {e}', file=sys.stderr)
		try:
			logfile.close()
		except OSError:
			pass  # Closing can retry the flush that just failed.
		return 2

	with logfile:
		log.write(f'{tool_version} {args.command}')
		return run_command(args, log)


### MAIN GUARD ###
##################

if __name__ == '__main__':
	sys.exit(main())
