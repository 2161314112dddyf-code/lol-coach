"""The committed course-verification pack must stay aggregate and machine-checkable."""
import json
import re
from pathlib import Path

PACK = Path(__file__).resolve().parents[1] / "docs" / "evidence" / "course-verification.json"
HEX = re.compile(r"[0-9a-f]{64}")


def test_pack_is_well_formed():
    data = json.loads(PACK.read_text(encoding="utf-8"))
    assert data["schema"] == "course-verification/v1"
    course, narration = data["course_audit"], data["narration_audit"]
    assert course["planned"] == course["finished"] == 23
    assert course["verification_failures"] == 0
    assert narration["chapters"] == 23
    assert narration["verified_pcm_cues"] == narration["verified_vtt_cues"] == 718
    for key in ("manifest_sha256", "session_header_sha256", "sequence_sha256"):
        assert HEX.fullmatch(data["inputs"][key]), key
    for key in ("audio_sha256", "binding_sha256", "manifest_sha256"):
        assert HEX.fullmatch(narration[key]), key


def test_pack_is_sanitised():
    text = PACK.read_text(encoding="utf-8")
    assert "data/private" not in text
    assert "C:\\Users" not in text
    assert len(text) < 20000
