"""Binary, textual, terminology, and repository-hygiene quality gates."""

from glyphwerk.gates.code_pointers import (
    CodePointerFinding,
    CodePointerReport,
    check_code_pointers,
    restore_code_pointers,
)
from glyphwerk.gates.consistency import (
    ConsistencyFinding,
    ConsistencyReport,
    ConsistencyVariant,
    check_consistency,
    check_rom_consistency,
)
from glyphwerk.gates.gfx_pointers import GfxPointerFinding, check_gfx_pointers
from glyphwerk.gates.real_width import RealWidthFinding, RealWidthReport, check_real_width
from glyphwerk.gates.rom_header import check_rom_header_pointers
from glyphwerk.gates.script_input import ScriptInputFinding, check_script_inputs
from glyphwerk.gates.secret_scan import SecretFinding, scan_directory
from glyphwerk.gates.strcpy_safety import StrcpyFinding, check_strcpy_safety
from glyphwerk.gates.terminology import TermFinding, check_terminology
from glyphwerk.gates.text_diff import TextFinding, check_text_entry

__all__ = [
    "CodePointerFinding",
    "CodePointerReport",
    "check_code_pointers",
    "restore_code_pointers",
    "ConsistencyFinding",
    "ConsistencyReport",
    "ConsistencyVariant",
    "check_consistency",
    "check_rom_consistency",
    "GfxPointerFinding",
    "check_gfx_pointers",
    "RealWidthFinding",
    "RealWidthReport",
    "check_real_width",
    "StrcpyFinding",
    "check_strcpy_safety",
    "check_rom_header_pointers",
    "ScriptInputFinding",
    "check_script_inputs",
    "TextFinding",
    "check_text_entry",
    "TermFinding",
    "check_terminology",
    "SecretFinding",
    "scan_directory",
]
