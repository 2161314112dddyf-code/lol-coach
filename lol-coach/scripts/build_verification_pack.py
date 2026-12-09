"""Publish a sanitised, recomputed verification pack for one sealed course.

The pack contains only aggregate evidence: counts, verdicts, model usage and
SHA-256 hashes.  It never contains lesson prose, player questions or raw tool
receipts, so it is safe to commit while the original session stays private.

Every number is recomputed from the sealed session by the same audit entry
points used in the run report; a reader can compare the pack with
docs/evidence-manifest.json and the run's hashes.

Usage:
    python -m scripts.build_verification_pack --session DIR --sequence FILE --audio DIR
"""
import argparse
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

from scripts.audit_fresh_course import audit as audit_course
from scripts.audit_playable_classroom import verify_local_narration

KEEP_COURSE_KEYS = (
    "planned", "finished", "formally_accepted", "deepseek_response_stops",
    "verified_provider_stops", "stdio_mcp_stops", "verification_failures",
    "first_attempt_contiguous_stops", "reviewer_verdicts", "links", "prepared_links",
    "tool_receipts", "accepted_from_new_cloud_drafts", "reported_deepseek_usage",
    "zero_model_call_stops", "new_first_candidate_passes", "stops_with_multiple_attempts",
)
KEEP_NARRATION_KEYS = (
    "engine", "chapters", "phase_cues", "verified_pcm_cues", "verified_vtt_cues",
    "seconds", "audio_sha256", "binding_sha256", "manifest_sha256",
)


def sha256(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def build(session, sequence, audio):
    session, sequence, audio = Path(session), Path(sequence), Path(audio)
    header = json.loads((session / "session-header.json").read_text(encoding="utf-8"))
    course = audit_course(session, sequence)
    narration = verify_local_narration(session, audio, "neural")
    subject = header.get("verified_subject", {})
    return {
        "schema": "course-verification/v1",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "generated_by": "scripts.build_verification_pack (recomputed from the sealed session)",
        "subject": {
            "match_id_sha256": hashlib.sha256(str(subject.get("match_id")).encode()).hexdigest()
            if subject.get("match_id") else None,
            "champion": subject.get("local_champion"),
            "team_id": subject.get("local_team_id"),
            "replay_sha256": subject.get("replay_sha256"),
            "log_sha256": subject.get("log_sha256"),
        },
        "inputs": {
            "manifest_sha256": sha256(session / "manifest.json"),
            "session_header_sha256": sha256(session / "session-header.json"),
            "sequence_sha256": sha256(sequence),
            "job_sha256": header.get("job_sha256"),
        },
        "course_audit": {key: course[key] for key in KEEP_COURSE_KEYS if key in course},
        "narration_audit": {key: narration[key] for key in KEEP_NARRATION_KEYS if key in narration},
        "boundaries": [
            "No lesson prose, player question or raw tool receipt is included.",
            "The original session and audio stay private; hashes let a holder compare.",
            "A passing recomputation is software/evidence evidence, not tactical quality.",
        ],
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--session", type=Path, required=True)
    parser.add_argument("--sequence", type=Path, required=True)
    parser.add_argument("--audio", type=Path, required=True)
    parser.add_argument("--output", type=Path,
                        default=Path(__file__).resolve().parents[1] / "docs/evidence/course-verification.json")
    args = parser.parse_args(argv)
    pack = build(args.session, args.sequence, args.audio)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(pack, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(json.dumps(pack["course_audit"], ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
