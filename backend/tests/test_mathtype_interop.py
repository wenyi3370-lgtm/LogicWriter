"""Interop regressions from MS-OLEDS and Wiris MTEF v5, not just self round trips."""
import io
import struct
import sys

import olefile
import pytest

from app.services import mathtype_ole, mtef


@pytest.mark.skipif(sys.platform != "win32", reason="OLE structured storage uses Windows COM")
def test_ole_has_loadable_class_and_28_byte_compobj_header():
    raw = mathtype_ole.build_ole_bytes("X_1")
    with olefile.OleFileIO(io.BytesIO(raw)) as obj:
        assert obj.root.clsid == "0002CE03-0000-0000-C000-000000000046"
        stream = obj.openstream("\x01CompObj").read()
    # MS-OLEDS 2.3.8 starts AnsiUserType after the 28-byte header.
    length = struct.unpack_from("<I", stream, 28)[0]
    assert stream[32:32 + length] == b"MathType Equation\x00"
    offset = 32 + length
    format_length = struct.unpack_from("<I", stream, offset)[0]
    assert stream[offset + 4:offset + 4 + format_length] == b"MathType EF\x00"


def test_mtef_header_and_point_units_follow_external_specification():
    raw = mtef.encode_formula("X")
    assert raw[5:11] == b"DSMT4\x00"  # No application-key length prefix.
    assert raw[11] == 0
    assert raw[12:14] == bytes([9, 101])
    assert struct.unpack_from("<h", raw, 14)[0] == -384  # 12 points in 32nds.
    assert raw[-2:] == b"\x00\x00"  # LINE and MTEF terminators.


def test_script_base_is_outside_template_and_both_slots_are_present():
    raw = mtef.encode_formula("X_1")
    # CHAR X, TMPL subscript, SIZE_SUB, subscript LINE, missing superscript,
    # template END, SIZE_FULL. ScrBoxClass has no base child slot.
    expected = bytes.fromhex("0200835800 03001b0000 0b 0100 0200883100 00 0101 00 0a")
    assert expected in raw


@pytest.mark.parametrize("formula", ["X_1^2", "α_i+β^{2}=γ_0", "Y=a+b*X_1", "X^{a_2}"])
def test_scripts_and_greek_preserve_formula_content(formula):
    assert mtef.decode_formula(mtef.encode_formula(formula)) == mtef.normalize(formula)
