"""Policy Purse on a local 5-validator network (glsim): signed transactions, leader and validators, FINALIZED receipts.

Run from the repository root:  python3 -m pytest tests/glsim
The model is mocked (every validator gets the same answer); disagreement between validators is covered in tests/direct.
"""
import json
import os

import pytest
from net import Net, value_json

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
CONTRACT = os.path.join(ROOT, "contracts", "policy_purse.py")
POLICY = ("Team travel policy. Meals are allowed up to 40 USD per person per day; alcohol is never reimbursed. "
          "Taxis are allowed only between 22:00 and 06:00.")
CATS = json.dumps({"MEALS": 4000, "TAXI": 6000})
RECEIPT = "CAFE LUMA - Kadikoy Istanbul. Date: 05.12.2026 13:42. Lentil soup, grilled fish. TOTAL USD 33.00. Card."
ALLOWED = {"category": "MEALS", "currency": "USD", "amount_cents": 3300, "amount_quote": "TOTAL USD 33.00",
           "date": "2026-12-05", "date_quote": "Date: 05.12.2026", "verdict": "ALLOWED",
           "clause_quote": "Meals are allowed up to 40 USD per person per day"}
MEMBER_KEY = "0x" + "11" * 32
OUTSIDER_KEY = "0x" + "22" * 32


@pytest.fixture(scope="module")
def world(sim):
    sim.set_time("2026-12-04T12:00:00Z")                 # the purse opens on 4 December; receipts are from 5-6 December
    owner = Net(sim.url, "localnet")
    member = owner.as_account(MEMBER_KEY)
    out = owner.deploy(CONTRACT)
    assert out["status"] == "FINALIZED" and out["execution"] == "SUCCESS"
    address = out["address"]
    out = owner.write(address, "open_purse", ["Istanbul workshop", "USD", 7 * 86400, 5000, 30, POLICY, CATS])
    assert value_json(out) == {"id": 0}
    owner.write(address, "add_member", [0, member.address.lower()])
    sim.set_time("2026-12-07T12:00:00Z")
    return {"sim": sim, "owner": owner, "member": member, "address": address}


def agreed(out):
    votes = list(out["votes"].values())
    return out["status"] == "FINALIZED" and len(votes) == 5 and all(v == "agree" for v in votes)


def test_an_allowed_claim_passes_five_validators_and_is_paid(world):
    world["sim"].model("UNTRUSTED RECEIPT", ALLOWED)
    out = world["member"].write(world["address"], "claim", [0, RECEIPT, 3300])
    assert agreed(out) and out["execution"] == "SUCCESS"
    assert value_json(out) == {"claim": 0, "status": "APPROVED", "paid_cents": 3300, "reasons": []}
    claim = world["owner"].read(world["address"], "get_claim_json", [0, 0])
    assert claim["status"] == "APPROVED" and claim["member"] == world["member"].address.lower()


def test_the_purse_limit_cuts_the_next_claim_over_the_network(world):
    receipt = RECEIPT.replace("33.00", "30.00").replace("CAFE LUMA", "CAFE NOVA")
    world["sim"].model("UNTRUSTED RECEIPT", dict(ALLOWED, amount_cents=3000, amount_quote="TOTAL USD 30.00"))
    out = world["member"].write(world["address"], "claim", [0, receipt, 3000])
    assert agreed(out)
    assert value_json(out) == {"claim": 1, "status": "PARTIAL", "paid_cents": 700, "reasons": ["MEMBER_CAP"]}
    period = world["owner"].read(world["address"], "get_period_json", [0, 0])
    assert period == {world["member"].address.lower(): {"MEALS": 4000}, "_total": 4000}


def test_a_filed_receipt_is_refused_by_every_validator(world):
    world["sim"].model("UNTRUSTED RECEIPT", ALLOWED)
    out = world["member"].write(world["address"], "claim", [0, RECEIPT, 3300])
    assert out["status"] == "FINALIZED" and out["execution"] == "ERROR" and "receipt already filed" in str(out["value"])
    assert world["owner"].read(world["address"], "get_purse_json", [0])["claims"] == 2


def test_an_invented_clause_is_held_and_the_owner_decides(world):
    receipt = "TAXI 34 ride 23:40. Date: 06.12.2026. TOTAL USD 20.00. Card."
    world["sim"].model("UNTRUSTED RECEIPT", dict(ALLOWED, category="TAXI", amount_cents=2000,
                                                  amount_quote="TOTAL USD 20.00", date="2026-12-06",
                                                  date_quote="Date: 06.12.2026",
                                                  clause_quote="All taxi rides are always allowed"))
    out = world["member"].write(world["address"], "claim", [0, receipt, 2000])
    assert agreed(out)
    assert value_json(out) == {"claim": 2, "status": "HELD", "paid_cents": 0, "reasons": ["ANCHOR_MISSING"]}
    out = world["owner"].write(world["address"], "resolve_held", [0, 2, True, "TAXI"])
    assert out["execution"] == "SUCCESS" and value_json(out) == {"status": "PARTIAL", "paid_cents": 1000}


def test_an_unusable_answer_settles_nothing(world):
    world["sim"].model("UNTRUSTED RECEIPT", "this is not json")
    receipt = "BOOKSTORE. Date: 06.12.2026. TOTAL USD 12.00."
    out = world["member"].write(world["address"], "claim", [0, receipt, 1200])
    assert agreed(out) and out["value"] == "UNREADABLE"
    assert world["owner"].read(world["address"], "is_filed", [0, receipt]) is False


def test_an_outsider_cannot_claim(world):
    outsider = world["owner"].as_account(OUTSIDER_KEY)
    world["sim"].model("UNTRUSTED RECEIPT", ALLOWED)
    out = outsider.write(world["address"], "claim", [0, "Some other receipt, TOTAL USD 1.00", 100])
    assert out["execution"] == "ERROR" and "not a member" in str(out["value"])
