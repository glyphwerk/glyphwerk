"""ROM pointer discovery, fail-closed locklists, pool relocation, and table-base guards."""

from glyphwerk.rom.byte_scan import find_free_runs, read_pcs_at, scan_bytes
from glyphwerk.rom.pointers import (
    AlignedPointerIndex,
    PointerBlocklist,
    find_aligned_pointers,
    find_aligned_pointers_bulk,
    find_all_pointers,
    find_unaligned_xse_pointers,
)
from glyphwerk.rom.relocate import (
    PoolAllocator,
    graphic_lock_ranges,
    lz77_stream_length,
    relocate_string,
    write_inplace,
)
from glyphwerk.rom.table_guard import detect_table_base_literals

__all__ = [
    "AlignedPointerIndex",
    "PointerBlocklist",
    "PoolAllocator",
    "detect_table_base_literals",
    "find_aligned_pointers",
    "find_aligned_pointers_bulk",
    "find_all_pointers",
    "find_free_runs",
    "find_unaligned_xse_pointers",
    "graphic_lock_ranges",
    "lz77_stream_length",
    "read_pcs_at",
    "relocate_string",
    "scan_bytes",
    "write_inplace",
]
