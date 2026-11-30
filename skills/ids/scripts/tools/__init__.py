"""Engine tools (base, network) plus the project pack's tools: IDS_PACK/tools joins this package.

The pack's tools/facts.py gives now(), coverage(source, start, table) and TIME_COLUMN, which base uses.
"""
import os

__path__.append(os.path.join(os.environ['IDS_PACK'], 'tools'))
