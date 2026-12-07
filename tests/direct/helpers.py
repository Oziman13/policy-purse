"""Shared helpers for the Policy Purse direct-mode tests."""
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from gltest.direct import create_address

ROOT = Path(__file__).resolve().parents[2]
CONTRACT = str(ROOT / "contracts" / "policy_purse.py")
T0 = datetime(2026, 12, 7, 12, 0, 0, tzinfo=timezone.utc)
DAY = 86400

POLICY = ("Team travel policy. Meals are allowed up to 40 USD per person per day; alcohol is never reimbursed. "
          "Taxis are allowed only between 22:00 and 06:00 or when carrying equipment. Hotel nights are allowed with "
          "a booking confirmation. Personal entertainment, gifts and fines are not reimbursed.")
CATS = {"MEALS": 4000, "TAXI": 6000, "HOTEL": 20000}
CATS_JSON = json.dumps(CATS)

RECEIPT = ("CAFE LUMA - Kadikoy Istanbul. Date: 05.12.2026 13:42. 1x Lentil soup 9.00, 1x Grilled fish 21.50, "
           "1x Ayran 2.50. TOTAL USD 33.00. Paid by card. Thank you.")
ALLOWED = {"category": "MEALS", "currency": "USD", "amount_cents": 3300, "amount_quote": "TOTAL USD 33.00",
           "date": "2026-12-05", "date_quote": "Date: 05.12.2026", "verdict": "ALLOWED",
           "clause_quote": "Meals are allowed up to 40 USD per person per day"}


def stamp(seconds=0):
    return (T0 + timedelta(seconds=seconds)).strftime("%Y-%m-%dT%H:%M:%SZ")


def set_time(vm, seconds=0):
    vm.warp(stamp(seconds))
    module = sys.modules.get("genlayer.message")
    if module is not None:
        module.raw["datetime"] = stamp(seconds)


def low(address):
    return "0x" + bytes(address).hex() if isinstance(address, (bytes, bytearray)) else str(address).lower()


def deploy(vm, deploy_fn, owner):
    vm.sender = owner
    set_time(vm, 0)
    c = deploy_fn(CONTRACT)
    set_time(vm, 0)
    return c


def open_purse(c, label="Istanbul workshop", currency="USD", period=7 * DAY, cap=50000, age=30, policy=POLICY,
               cats=CATS_JSON):
    return json.loads(c.open_purse(label, currency, period, cap, age, policy, cats))["id"]


def answer(**overrides):
    out = dict(ALLOWED)
    out.update(overrides)
    return out


def model(vm, reply):
    vm.clear_mocks()
    vm.mock_llm(r"UNTRUSTED RECEIPT", reply if isinstance(reply, str) else json.dumps(reply))


def setup(vm, deploy_fn, owner, member=None, opened=3 * DAY, **kw):
    """A deployed contract with one purse, opened `opened` seconds before T0 (3 days: on 4 December, so the receipts of
    5-10 December fall in its first week), whose member is `member` (alice by default). Ends at T0, sender the member."""
    c = deploy(vm, deploy_fn, owner)
    set_time(vm, -opened)
    pid = open_purse(c, **kw)
    set_time(vm, 0)
    member = member or create_address("alice")
    c.add_member(pid, low(member))
    vm.sender = member
    return c, pid, member


def file(vm, c, pid, reply=None, receipt=RECEIPT, asked=3300):
    model(vm, ALLOWED if reply is None else reply)
    out = c.claim(pid, receipt, asked)
    return out if out == "UNREADABLE" else json.loads(out)


def claim_of(c, pid, cid):
    raw = c.get_claim_json(pid, cid)
    return None if raw == "NONE" else json.loads(raw)


def purse_of(c, pid):
    return json.loads(c.get_purse_json(pid))


def lead(value):
    """A leader result in the canonical form the contract returns."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def reading(**overrides):
    out = dict(ALLOWED, state="OK", anchor="OK")
    out.update(overrides)
    return out
