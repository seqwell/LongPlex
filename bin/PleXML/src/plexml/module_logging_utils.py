#!/usr/bin/env python3

### MODULE LOGGING ###
######################

"""Console and file diagnostics for pleXML command-line runs."""

import argparse
import sys
from datetime import datetime
from pathlib import Path


class ArgumentParser(argparse.ArgumentParser):
	"""Report CLI usage errors on stderr with the same prefix as run errors."""

	def error(self, message: str) -> None:
		"""Print a usage error and exit with status 2."""
		self.print_usage(sys.stderr)
		self.exit(2, f"[ERROR] {self.prog}: {message}\n")


def open_logfile(path: Path | None):
	"""Open a UTF-8 text file for one run and return the writable stream."""
	if path is None:
		stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
		return (Path.cwd() / f"pleXML_{stamp}.log").open("x", encoding="utf-8")
	return path.absolute().open("a", encoding="utf-8")


class RunLog:
	"""Write timestamped messages to an open file and mirror them according to the CLI mode."""

	def __init__(self, file, *, verbose: bool, quiet: bool) -> None:
		self.file = file
		self.verbose = verbose
		self.quiet = quiet

	def write(self, message: str, level: str = "LOG") -> None:
		"""Print a LOG, WARN or ERROR message to the file and applicable console stream."""
		line = f"[{level}] {message}"
		print(f"{datetime.now().isoformat(sep=' ', timespec='milliseconds')} {line}", file=self.file, flush=True)
		if self.verbose:
			print(line, flush=True)
		elif not self.quiet and level in ("WARN", "ERROR"):
			print(line, file=sys.stderr, flush=True)
