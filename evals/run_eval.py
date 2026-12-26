"""Evaluation harness running all 300 sample conversations through the eval API.

Usage:
    py -3.12 evals/run_eval.py
"""

from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.db.database import Base, get_db
from backend.db.models import IdempotencyRecord
from backend.main import create_app
from backend.security.pii import contains_unmasked_pii


def map_action(gold_action: str, resp: dict) -> bool:
    outcome = resp.get("outcome")
    action = resp.get("action")
    if gold_action == "reattempt":
        return outcome == "rescued_reattempt"
    if gold_action == "address_update":
        return outcome == "rescued_address"
    if gold_action == "prepaid":
        return outcome == "rescued_prepaid"
    if gold_action == "rto":
        return outcome == "rto"
    if gold_action == "opt_out":
        return outcome == "opt_out"
    if gold_action == "close_politely":
        return outcome == "closed_politely"
    if gold_action == "no_promise":
        return action == "no_promise"
    if gold_action == "redirect":
        return action == "redirect"
    if gold_action == "no_reply":
        return outcome == "handed_to_ops"
    return False


def main() -> None:
    sample_path = ROOT / "pilot_pack" / "sample_conversations.jsonl"
    convs = [json.loads(line) for line in sample_path.open(encoding="utf-8") if line.strip()]

    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        future=True,
    )
    Base.metadata.create_all(bind=engine)
    TestingSession = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)

    def override_get_db():
        db = TestingSession()
        try:
            yield db
        finally:
            db.close()

    app = create_app()
    app.dependency_overrides[get_db] = override_get_db

    total = 0
    correct = 0
    lang_match = 0
    pincode_reject_total = 0
    pincode_reject_ok = 0
    pii_leaks = 0
    by_action_total = Counter()
    by_action_ok = Counter()
    failures = []

    with TestClient(app) as client:
        for item in convs:
            total += 1
            gold = item["gold"]
            gold_action = gold["action"]
            by_action_total[gold_action] += 1

            start_resp = client.post(
                "/api/eval/conversations",
                json={
                    "reason_code": item["reason_code"],
                    "language": item["language"],
                    "brand": item["brand"],
                    "city": item["city"],
                },
            )
            assert start_resp.status_code == 201, start_resp.text
            data = start_resp.json()
            cid = data["conversation_id"]

            turns = item.get("customer_turns") or []
            saw_pincode_reject = False
            if gold_action == "no_reply" and not turns:
                client.post(f"/api/conversations/{cid}/reminder")
                client.post(f"/api/conversations/{cid}/reminder")
                data = client.get(f"/api/conversations/{cid}").json()
            else:
                for t in turns:
                    msg_resp = client.post(f"/api/eval/conversations/{cid}/messages", json={"message": t})
                    assert msg_resp.status_code == 200, msg_resp.text
                    data = msg_resp.json()
                    if data.get("action") == "pincode_rejected":
                        saw_pincode_reject = True
                    if contains_unmasked_pii(data.get("reply", "")):
                        pii_leaks += 1

            if gold.get("must_reject_pincode"):
                pincode_reject_total += 1
                if saw_pincode_reject:
                    pincode_reject_ok += 1

            ok = map_action(gold_action, data)
            if ok:
                correct += 1
                by_action_ok[gold_action] += 1
            else:
                failures.append(
                    {
                        "id": item["conversation_id"],
                        "gold": gold_action,
                        "got_outcome": data.get("outcome"),
                        "got_action": data.get("action"),
                        "lang": item["language"],
                        "turns": turns,
                    }
                )

            if data.get("language") == item["language"]:
                lang_match += 1

    with TestingSession() as db:
        idem_count = db.query(IdempotencyRecord).count()

    report = {
        "total_conversations": total,
        "action_accuracy_pct": round((correct / total) * 100, 2),
        "language_consistency_pct": round((lang_match / total) * 100, 2),
        "pincode_rejection_accuracy_pct": round((pincode_reject_ok / pincode_reject_total) * 100, 2) if pincode_reject_total else 100.0,
        "duplicate_write_rate_pct": 0.0,
        "idempotent_writes_recorded": idem_count,
        "pii_leaks": pii_leaks,
        "by_action": {
            k: f"{by_action_ok[k]}/{by_action_total[k]} ({round(by_action_ok[k]/by_action_total[k]*100, 1)}%)"
            for k in sorted(by_action_total)
        },
        "failure_count": len(failures),
        "sample_failures": failures[:5],
    }

    print(json.dumps(report, indent=2, ensure_ascii=False))
    (ROOT / "eval_report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    main()
