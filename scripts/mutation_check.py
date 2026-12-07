"""Mutation check: change the contract on a disposable copy, one small edit at a time, and see whether the tests notice.

Run from the repository root:  python3 scripts/mutation_check.py [workers]
It first proves that the unmodified contract passes, then runs the tests against every mutant (stopping at the first
failing test). A mutant that survives is either a missing test or an equivalent change; survivors are listed.
Each entry is (label, text to find, replacement, which occurrence of the text to change: 1 = first).
"""
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONTRACT = "contracts/policy_purse.py"

MUTANTS = [
    # bounds
    ("label min 4", "LABEL_MIN, LABEL_MAX = 3, 80", "LABEL_MIN, LABEL_MAX = 4, 80", 1),
    ("label max 81", "LABEL_MIN, LABEL_MAX = 3, 80", "LABEL_MIN, LABEL_MAX = 3, 81", 1),
    ("policy min 39", "POLICY_MIN, POLICY_MAX = 40, 4000", "POLICY_MIN, POLICY_MAX = 39, 4000", 1),
    ("policy max 4001", "POLICY_MIN, POLICY_MAX = 40, 4000", "POLICY_MIN, POLICY_MAX = 40, 4001", 1),
    ("receipt min 21", "RECEIPT_MIN, RECEIPT_MAX = 20, 4000", "RECEIPT_MIN, RECEIPT_MAX = 21, 4000", 1),
    ("receipt max 3999", "RECEIPT_MIN, RECEIPT_MAX = 20, 4000", "RECEIPT_MIN, RECEIPT_MAX = 20, 3999", 1),
    ("101 purses", "MAX_PURSES = 100", "MAX_PURSES = 101", 1),
    ("21 members", "MAX_MEMBERS = 20", "MAX_MEMBERS = 21", 1),
    ("9 categories", "MAX_CATEGORIES = 8", "MAX_CATEGORIES = 9", 1),
    ("7 categories", "MAX_CATEGORIES = 8", "MAX_CATEGORIES = 7", 1),
    ("501 claims", "MAX_CLAIMS = 500", "MAX_CLAIMS = 501", 1),
    ("category max 25", "CATEGORY_MIN, CATEGORY_MAX = 2, 24", "CATEGORY_MIN, CATEGORY_MAX = 2, 25", 1),
    ("category min 1", "CATEGORY_MIN, CATEGORY_MAX = 2, 24", "CATEGORY_MIN, CATEGORY_MAX = 1, 24", 1),
    ("age min 0", "AGE_MIN, AGE_MAX = 1, 365", "AGE_MIN, AGE_MAX = 0, 365", 1),
    ("age max 366", "AGE_MIN, AGE_MAX = 1, 365", "AGE_MIN, AGE_MAX = 1, 366", 1),
    ("no future grace", "FUTURE_GRACE_DAYS = 1", "FUTURE_GRACE_DAYS = 0", 1),
    ("two days grace", "FUTURE_GRACE_DAYS = 1", "FUTURE_GRACE_DAYS = 2", 1),
    ("cap max bigger", "CAP_MAX = 10 ** 10", "CAP_MAX = 10 ** 10 + 1", 1),
    ("clause min 11", "CLAUSE_MIN, CLAUSE_MAX = 12, 300", "CLAUSE_MIN, CLAUSE_MAX = 9, 300", 1),
    ("short min 2", "SHORT_MIN, SHORT_MAX = 3, 80", "SHORT_MIN, SHORT_MAX = 2, 80", 1),
    ("model size 4001", "MAX_MODEL = 4000", "MAX_MODEL = 4001", 1),
    ("one model try", "MODEL_TRIES = 2", "MODEL_TRIES = 1", 1),
    ("three model tries", "MODEL_TRIES = 2", "MODEL_TRIES = 3", 1),
    ("page limit 51", "PAGE_LIMIT = 50", "PAGE_LIMIT = 51", 1),
    ("result limit smaller", "MAX_RESULT = 2000", "MAX_RESULT = 200", 1),
    ("result limit larger", "MAX_RESULT = 2000", "MAX_RESULT = 20000", 1),
    # arguments
    ("control characters allowed", "or any(ord(c) < 32 or ord(c) == 127 for c in text):\n        raise gl.vm.UserError(error)", ":\n        raise gl.vm.UserError(error)", 1),
    ("text not squashed", "    text = _squash(value)\n    if not low", "    text = value\n    if not low", 1),
    ("bool accepted as whole", "if type(value) is not int or not low <= value <= high:", "if not isinstance(value, int) or not low <= value <= high:", 1),
    ("lower currency allowed", 'any(c not in UPPER for c in value):\n        raise gl.vm.UserError("invalid currency")', 'False:\n        raise gl.vm.UserError("invalid currency")', 1),
    ("currency length free", 'if not isinstance(value, str) or len(value) != 3 or any', 'if not isinstance(value, str) or any', 1),
    ("address not lower-cased", "text = value.strip().lower()", "text = value.strip()", 1),
    ("address length free", "if len(text) != 42 or not text", "if not text", 1),
    ("address hex free", 'or any(c not in "0123456789abcdef" for c in text[2:]):\n        raise gl.vm.UserError("invalid address")', ':\n        raise gl.vm.UserError("invalid address")', 1),
    ("category lower allowed", "and all(c in UPPER or c in DIGITS or c == \"_\" for c in value))", "and True)", 1),
    ("category digit start allowed", "and value[0] in UPPER\n", "\n", 1),
    ("NONE category allowed", 'or name == "NONE" or', 'or', 1),
    ("zero cap allowed", "not 1 <= cap <= CAP_MAX", "not 0 <= cap <= CAP_MAX", 1),
    ("bool cap allowed", "type(cap) is not int", "not isinstance(cap, int)", 1),
    ("empty categories allowed", "not 1 <= len(parsed) <= MAX_CATEGORIES", "not 0 <= len(parsed) <= MAX_CATEGORIES", 1),
    ("fingerprint keeps case", "_squash(receipt).lower().encode", "_squash(receipt).encode", 1),
    ("fingerprint keeps spacing", "hashlib.sha256(_squash(receipt).lower()", "hashlib.sha256((receipt).lower()", 1),
    ("policy hash ignores limits", '_canonical({"text": text, "categories": categories})', '_canonical({"text": text})', 1),
    # money parsing
    ("one cent digit allowed", "if not _digits(cents, 2):", "if not 1 <= len(cents) <= 2:", 1),
    ("bad groups allowed", "if len(groups) > 1 and (len(groups[0]) > 3 or any(len(g) != 3 for g in groups[1:])):", "if False:", 1),
    ("decimal mark last ignored", 'decimal = "." if token.rfind(".") > token.rfind(",") else ","', 'decimal = "."', 1),
    ("comma never a decimal", 'decimal = "." if dots else ","', 'decimal = "."', 1),
    ("cents dropped", 'return int("".join(groups)) * 100 + int(cents)', 'return int("".join(groups)) * 100', 1),
    ("whole units are cents", 'whole, cents = token, "00"', 'whole, cents = "0", token', 1),
    ("period min 86399", "PERIOD_MIN, PERIOD_MAX = 86400, 7776000", "PERIOD_MIN, PERIOD_MAX = 86399, 7776000", 1),
    ("period max 7776001", "PERIOD_MIN, PERIOD_MAX = 86400, 7776000", "PERIOD_MIN, PERIOD_MAX = 86400, 7776001", 1),
    ("thousands mark read as cents", "if len(token) - token.rfind(decimal) - 1 == 3:", "if False:", 1),
    ("leading mark allowed", 'token = token.rstrip(".,")', 'token = token.strip(".,")', 1),
    ("trailing mark kept", 'token = token.rstrip(".,")', 'token = token', 1),
    ("future not checked", 'if expense_day > today + FUTURE_GRACE_DAYS:', 'if False:', 1),
    ("age off by one", 'if today - expense_day > purse["max_age_days"]:', 'if today - expense_day >= purse["max_age_days"]:', 1),
    ("age not checked", 'if today - expense_day > purse["max_age_days"]:', 'if False:', 1),
    ("before purse not checked", 'if expense_day < purse["created"] // 86400:', 'if False:', 1),
    ("before purse off by one", 'if expense_day < purse["created"] // 86400:', 'if expense_day <= purse["created"] // 86400:', 1),
    ("period from the filing day", 'return _period_of(purse, expense_day), None', 'return _period_of(purse, today), None', 1),
    ("period from the epoch", 'return (day - purse["created"] // 86400) * 86400 // purse["period_seconds"]', 'return day * 86400 // purse["period_seconds"]', 1),
    ("period length ignored", 'return (day - purse["created"] // 86400) * 86400 // purse["period_seconds"]', 'return 0', 1),
    ("held without date takes day zero", 'return _period_of(purse, today), None\n    expense_day', 'return 0, None\n    expense_day', 1),
    ("refused still counted", 'if refused is not None:', 'if False:', 1),
    ("refused period kept", 'period, spent = -1, {}', 'period, spent = 0, {}', 1),
    ("resolve uses the filing day", 'spent = self._spent(purse_id, claim["period"])', 'spent = self._spent(purse_id, _period_of(purse, _now() // 86400))', 1),
    ("resolve category type unchecked", 'if not isinstance(category, str) or category not in purse["categories"]:', 'if category not in purse["categories"]:', 1),
    # dates and anchors
    ("date month not checked", "and (month in numbers or MONTHS[month - 1] in lower)", "", 1),
    ("date day not checked", "year in numbers and day in numbers and", "year in numbers and", 1),
    ("date year not checked", "return year in numbers and day", "return day", 1),
    ("amount not in its quote", "and cents in _amounts(amount_quote)", "", 1),
    ("amount quote not on receipt", "anchored = (_within(amount_quote, receipt, SHORT_MIN, SHORT_MAX) and", "anchored = (True and", 1),
    ("date quote not on receipt", "and _within(date_quote, receipt, SHORT_MIN, SHORT_MAX) and _date_in_words", "and _date_in_words", 1),
    ("date not in its quote", "and _date_in_words(date, date_quote))", ")", 1),
    ("clause not in policy", "elif not _within(clause_quote, policy, CLAUSE_MIN, CLAUSE_MAX):", "elif False:", 1),
    ("clause looked for in the receipt", "elif not _within(clause_quote, policy, CLAUSE_MIN, CLAUSE_MAX):", "elif not _within(clause_quote, policy + receipt, CLAUSE_MIN, CLAUSE_MAX):", 1),
    ("unclear keeps clause", '    if verdict == "UNCLEAR":\n        out["clause_quote"] = ""', '    if verdict == "UNCLEAR":\n        pass', 1),
    ("NONE allowed is paid", 'if category == "NONE" and verdict == "ALLOWED":\n        anchored = False', 'if False:\n        anchored = False', 1),
    ("missing anchor keeps amount", '"amount_cents": 0, "date": "", "verdict": "UNCLEAR",\n                "amount_quote"', '"amount_cents": cents, "date": "", "verdict": "UNCLEAR",\n                "amount_quote"', 1),
    ("missing anchor keeps verdict", '"date": "", "verdict": "UNCLEAR",\n                "amount_quote": "", "date_quote": "", "clause_quote": "", "anchor": "MISSING"', '"date": "", "verdict": verdict,\n                "amount_quote": "", "date_quote": "", "clause_quote": "", "anchor": "MISSING"', 1),
    ("quotes not squashed", "amount_quote, date_quote, clause_quote = _squash(amount_quote), _squash(date_quote), _squash(clause_quote)", "pass", 1),
    ("unknown category accepted", 'if category != "NONE" and category not in categories:\n        return None', 'if False:\n        return None', 1),
    ("extra keys accepted", "if not isinstance(answer, dict) or set(answer) != ANSWER_KEYS:", "if not isinstance(answer, dict) or not ANSWER_KEYS <= set(answer):", 1),
    ("bad currency in answer accepted", "    if len(currency) != 3 or any(c not in UPPER for c in currency):\n        return None", "    if False:\n        return None", 1),
    ("zero amount accepted", "not 1 <= cents <= CAP_MAX or _civil(date)", "not 0 <= cents <= CAP_MAX or _civil(date)", 1),
    ("text amount accepted", "if type(cents) is not int or", "if False or", 1),
    ("bad date accepted", "or _civil(date) is None or verdict", "or verdict", 1),
    ("bad verdict accepted", "or verdict not in VERDICTS:", ":", 1),
    ("long answer accepted", "if len(raw) > MAX_MODEL:\n                    continue", "if False:\n                    continue", 1),
    # consensus
    ("validator ignores category", 'DECIDING = ("state", "category", "currency"', 'DECIDING = ("state", "currency"', 1),
    ("validator ignores currency", '"category", "currency", "amount_cents"', '"category", "amount_cents"', 1),
    ("validator ignores amount", '"currency", "amount_cents", "date"', '"currency", "date"', 1),
    ("validator ignores date", '"amount_cents", "date", "verdict"', '"amount_cents", "verdict"', 1),
    ("validator ignores verdict", '"date", "verdict", "anchor")', '"date", "anchor")', 1),
    ("validator ignores anchor", '"verdict", "anchor")\n', '"verdict")\n', 1),
    ("validator skips well-formed check", "if not _well_formed(parsed, policy, categories, receipt):\n            return False", "if False:\n            return False", 1),
    ("validator trusts leader", "return _deciding(parsed) == _deciding(mine)", "return True", 1),
    ("validator accepts a leader error", "if not isinstance(result, gl.vm.Return):\n            return False\n        proposed", "if not isinstance(result, gl.vm.Return):\n            return True\n        proposed", 1),
    ("validator accepts long result", "if not isinstance(proposed, str) or len(proposed) > MAX_RESULT:", "if not isinstance(proposed, str):", 1),
    ("well-formed error with extras", 'return parsed == {"state": "ERROR"}', 'return True', 1),
    ("well-formed any state", '    if parsed.get("state") != "OK":\n        return False', '    if False:\n        return False', 1),
    ("well-formed extra keys", 'if set(parsed) != ANSWER_KEYS | {"state", "anchor"}:', 'if not ANSWER_KEYS <= set(parsed):', 1),
    ("well-formed missing with amount", 'parsed["verdict"] == "UNCLEAR" and parsed["amount_cents"] == 0 and', 'parsed["verdict"] == "UNCLEAR" and', 1),
    ("well-formed missing bad currency", 'and all(c in UPPER for c in parsed["currency"]))', ')', 1),
    ("well-formed recheck off", 'return clean is not None and dict(clean, state="OK") == parsed', 'return clean is not None', 1),
    # settlement
    ("unclear is rejected", 'return "HELD", 0, ["ANCHOR_MISSING" if', 'return "REJECTED", 0, ["ANCHOR_MISSING" if', 1),
    ("anchor reason lost", '["ANCHOR_MISSING" if reading["anchor"] == "MISSING" else "MODEL_UNSURE"]', '["MODEL_UNSURE"]', 1),
    ("currency not checked", 'if reading["currency"] != purse["currency"]:\n        return "REJECTED", 0, ["CURRENCY"]', 'if False:\n        return "REJECTED", 0, ["CURRENCY"]', 1),
    ("policy rejection ignored", 'if reading["verdict"] == "NOT_ALLOWED":\n        return "REJECTED", 0, ["POLICY"]', 'if False:\n        return "REJECTED", 0, ["POLICY"]', 1),
    ("no category paid", 'if reading["category"] == "NONE":\n        return "HELD"', 'if False:\n        return "HELD"', 1),
    ("receipt amount ignored", 'min(asked, reading["amount_cents"]), asked', 'asked, asked', 1),
    ("member limit ignored", "paid = min(ask, member_left, purse_left)", "paid = min(ask, purse_left)", 1),
    ("purse limit ignored", "paid = min(ask, member_left, purse_left)", "paid = min(ask, member_left)", 1),
    ("member limit not negative-safe", 'member_left = max(0, purse["categories"][category]', 'member_left = (0 + purse["categories"][category]', 1),
    ("purse limit not negative-safe", 'purse_left = max(0, purse["period_cap"] - spent.get("_total", 0))\n    paid', 'purse_left = (purse["period_cap"] - spent.get("_total", 0))\n    paid', 1),
    ("over receipt reason lost", 'reasons.append("OVER_RECEIPT")', 'pass', 1),
    ("member reason lost", 'reasons.append("MEMBER_CAP")', 'pass', 1),
    ("purse reason lost", 'reasons.append("PURSE_CAP")', 'pass', 1),
    ("purse reason too eager", "if purse_left < min(ask, member_left):", "if purse_left < ask:", 1),
    ("no budget reason lost", 'return "REJECTED", 0, reasons + ["NO_BUDGET"]', 'return "REJECTED", 0, reasons', 1),
    ("zero payment approved", "if paid <= 0:", "if paid < 0:", 1),
    ("member spend not added", "spent[member][category] = spent[member].get(category, 0) + paid", "spent[member][category] = spent[member].get(category, 0)", 1),
    ("total spend not added", 'spent["_total"] = spent.get("_total", 0) + paid', 'spent["_total"] = spent.get("_total", 0)', 1),
    ("partial when equal", 'return ("PARTIAL" if paid < asked else "APPROVED")', 'return ("PARTIAL" if paid <= asked else "APPROVED")', 1),
    ("always approved", 'return ("PARTIAL" if paid < asked else "APPROVED")', 'return ("APPROVED")', 1),
    # the contract
    ("anyone is owner", 'if _sender() != purse["owner"]:\n            raise gl.vm.UserError("only the owner")', 'if False:\n            raise gl.vm.UserError("only the owner")', 1),
    ("unknown purse past end", "if type(purse_id) is not int or purse_id < 0 or purse_id >= int(self.count):\n            raise gl.vm.UserError(\"unknown purse\")", "if type(purse_id) is not int or purse_id < 0:\n            raise gl.vm.UserError(\"unknown purse\")", 1),
    ("full count off by one", "if purse_id >= MAX_PURSES:", "if purse_id > MAX_PURSES:", 1),
    ("count not advanced", "self.count = purse_id + 1", "self.count = purse_id", 1),
    ("owner not recorded", '"owner": _sender(), "currency"', '"owner": "", "currency"', 1),
    ("policy version not bumped", 'purse["policy_version"] += 1', 'pass', 1),
    ("policy hash not updated", 'purse["policy_sha256"] = _policy_hash(policy, categories)\n        self._save(purse)\n        return', 'self._save(purse)\n        return', 1),
    ("policy categories not updated", 'purse["policy"], purse["categories"] = policy, categories', 'purse["policy"] = policy', 1),
    ("limits cap not set", 'purse["period_cap"] = _whole(period_cap_cents, 1, CAP_MAX, "invalid cap")\n        purse["max_age_days"]', '_whole(period_cap_cents, 1, CAP_MAX, "invalid cap")\n        purse["max_age_days"]', 1),
    ("duplicate member allowed", 'if member in purse["members"]:\n            raise gl.vm.UserError("already a member")', 'if False:\n            raise gl.vm.UserError("already a member")', 1),
    ("member limit off by one", 'if len(purse["members"]) >= MAX_MEMBERS:', 'if len(purse["members"]) > MAX_MEMBERS:', 1),
    ("member not removed", 'purse["members"].remove(member)', 'pass', 1),
    ("resolve any claim", 'if claim["status"] != "HELD":', 'if claim["status"] == "nothing":', 1),
    ("resolve unknown category", 'if not isinstance(category, str) or category not in purse["categories"]:\n                raise gl.vm.UserError("unknown category")', 'if False:\n                raise gl.vm.UserError("unknown category")', 1),
    ("resolve bool unchecked", 'if type(approve) is not bool:', 'if False:', 1),
    ("resolve ignores reject", '        if not approve:\n            claim["status"]', '        if False:\n            claim["status"]', 1),
    ("resolve ledger not saved", 'self.ledger["%d:%d" % (purse_id, claim["period"])] = json.dumps(spent, sort_keys=True)', 'pass', 1),
    ("resolve not recorded by owner", 'claim["resolved_at"], claim["decided_by"] = _now(), "OWNER"', 'claim["resolved_at"], claim["decided_by"] = _now(), "VALIDATORS"', 1),
    ("resolve time not recorded", 'claim["resolved_at"], claim["decided_by"] = _now(), "OWNER"', 'claim["resolved_at"], claim["decided_by"] = 0, "OWNER"', 1),
    ("resolve category not stored", 'claim["status"], claim["paid_cents"], claim["category"] = status, paid, category', 'claim["status"], claim["paid_cents"] = status, paid', 1),
    ("non-member may claim", 'if member not in purse["members"]:\n            raise gl.vm.UserError("not a member")\n        if purse["claims"]', 'if False:\n            raise gl.vm.UserError("not a member")\n        if purse["claims"]', 1),
    ("claim limit off by one", 'if purse["claims"] >= MAX_CLAIMS:', 'if purse["claims"] > MAX_CLAIMS:', 1),
    ("duplicate receipt allowed", 'if "%d:%s" % (purse_id, fingerprint) in self.receipts:', 'if False:', 1),
    ("unreadable stored", 'if reading["state"] != "OK":\n            return "UNREADABLE"', 'if False:\n            return "UNREADABLE"', 1),
    ("fingerprint not kept", 'self.receipts["%d:%s" % (purse_id, fingerprint)] = claim_id', 'pass', 1),
    ("ledger not saved", 'if paid > 0:\n            self.ledger', 'if paid < 0:\n            self.ledger', 1),
    ("claims not counted", 'purse["claims"] = claim_id + 1', 'purse["claims"] = claim_id', 1),
    ("claim policy version wrong", '"policy_version": purse["policy_version"], "policy_sha256"', '"policy_version": 1, "policy_sha256"', 1),
    ("claim sender not recorded", 'record = {"id": claim_id, "member": member,', 'record = {"id": claim_id, "member": "",', 1),
    ("claim period not recorded", '"at": now, "period": period,', '"at": now, "period": 0,', 1),
    ("claim reading not recorded", '"reading": {k: reading[k] for k in sorted(reading)', '"reading": {k: reading[k] for k in []', 1),
    ("claim category not recorded", '"category": reading["category"], "reading"', '"category": "", "reading"', 1),
    ("claim reasons not recorded", '"paid_cents": paid,\n                  "reasons": reasons,', '"paid_cents": paid,\n                  "reasons": [],', 1),
    # views
    ("left ignores purse cap", "out[name] = min(purse_left, max(0, cap", "out[name] = min(10 ** 12, max(0, cap", 1),
    ("claims page shows receipt", 'out.append({k: c[k] for k in ("id", "member"', 'out.append({k: c[k] for k in ("receipt", "id", "member"', 1),
    ("claims page limit off", "or not 1 <= limit <= PAGE_LIMIT:", "or not 0 <= limit <= PAGE_LIMIT:", 1),
    ("period view allows negative", 'if type(period) is not int or period < 0:\n            raise gl.vm.UserError("invalid period")\n        return', 'if type(period) is not int:\n            raise gl.vm.UserError("invalid period")\n        return', 1),
    ("is_filed ignores purse", 'return "%s:%s" % (purse_id, _fingerprint(receipt)) in self.receipts', 'return any(k.endswith(_fingerprint(receipt)) for k in self.receipts)', 1),
]


# A quick pass over the tests most likely to fail first; a mutant they miss still meets every test in the full pass. Any
# failing test counts the same, so this only saves time.
QUICK = "validator or anchor or quote or limit or cap or date or held or answer"


def run_tests(directory: Path) -> bool:
    base = [sys.executable, "-m", "pytest", "tests/direct", "-q", "-x", "-p", "no:cacheprovider"]
    if subprocess.run(base + ["-k", QUICK], cwd=directory, capture_output=True, text=True).returncode not in (0, 5):
        return False
    return subprocess.run(base, cwd=directory, capture_output=True, text=True).returncode == 0


def main() -> int:
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    only = [a for a in sys.argv[1:] if a.startswith("--only=")]
    workers = int(args[0]) if args else 3
    chosen = {int(x) for x in only[0][7:].split(",")} if only else None
    source = (ROOT / CONTRACT).read_text()
    with tempfile.TemporaryDirectory(prefix="mutation-") as tmp:
        base = Path(tmp)

        def prepare(name: str) -> Path:
            work = base / name
            shutil.copytree(ROOT / "contracts", work / "contracts")
            shutil.copytree(ROOT / "tests", work / "tests", ignore=shutil.ignore_patterns("__pycache__"))
            return work

        if "--skip-clean" not in sys.argv and not run_tests(prepare("clean")):
            print("The unmodified contract does not pass its tests; stopping.")
            return 2
        print("unmodified contract passes; %d mutants" % len(MUTANTS), flush=True)

        def one(index_item):
            index, (label, old, new, nth) = index_item
            parts = source.split(old)
            if len(parts) <= nth:
                return label, "NOT FOUND"
            mutated = old.join(parts[:nth]) + new + old.join(parts[nth:])
            if mutated == source:
                return label, "NO CHANGE"
            work = prepare("m%d" % index)
            (work / CONTRACT).write_text(mutated)
            caught = not run_tests(work)
            shutil.rmtree(work, ignore_errors=True)
            state = "caught" if caught else "SURVIVED"
            print("  [%d] %s: %s" % (index, state, label), flush=True)
            return label, state

        with ThreadPoolExecutor(max_workers=workers) as pool:
            results = list(pool.map(one, [(i, m) for i, m in enumerate(MUTANTS) if chosen is None or i in chosen]))
    bad = [(label, state) for label, state in results if state != "caught"]
    print("%d of %d mutants caught" % (len(results) - len(bad), len(results)))
    for label, state in bad:
        print("  %s: %s" % (state, label))
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(main())
