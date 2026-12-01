"""Prepare actual exported OLE objects for application editing acceptance only.

This TEST artifact does not pass content review or certify a production manuscript.
"""
import argparse
import base64
import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services import docx_export, formula_compliance


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    examples = [("Y = a + b*X_1", "Y = a + b*X_2"), ("α_i + β^{2} = γ_0", "α_i + β^{3} = γ_0")]
    doc = {"document_type": "academic_paper", "sections": [{"section": "method", "title": "TEST公式编辑检查",
            "nodes": [{"type": "formula", "label": f"TEST公式{n}", "artifact": {"formula": before}}
                      for n, (before, _) in enumerate(examples, 1)]}], "citations": []}
    result = docx_export.export_docx(doc, mode="review", title_text="TEST MathType 可编辑性样例，非正式材料", formula_format="mathtype")
    raw = base64.b64decode(result["docx"])
    args.output.mkdir(parents=True, exist_ok=True)
    file = args.output / "TEST-MathType-edit.docx"
    file.write_bytes(raw)
    report = {"purpose": "TEST application edit acceptance only", "file": file.name,
              "sha256": hashlib.sha256(raw).hexdigest(), "environment": formula_compliance.environment_status(),
              "structure": formula_compliance.inspect_docx(raw, len(examples)),
              "changes_to_make": [{"before": a, "after": b} for a, b in examples],
              "application_edit_verified": False, "formal_content_review": "not_applicable_to_test_artifact"}
    (args.output / "mathtype-edit-preparation.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"prepared": str(file), "objects": report["structure"]["mathtype_objects"],
                      "application_edit_verified": False}, ensure_ascii=False))


if __name__ == "__main__":
    main()
