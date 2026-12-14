"""The verifier. A draft is only delivered if every check passes; otherwise the pipeline falls back to plain data points."""
import re

from .insights import NUM, numbers_in

DIRECTION = {"up": 1, "higher": 1, "rising": 1, "increase": 1, "down": -1, "lower": -1, "falling": -1, "drop": -1}


def _sign(rec):
    d = rec.delta.strip()
    if d.startswith("+"):
        return 1
    if d.startswith("-"):
        return -1
    return 0


def verify(draft, by_id, playbooks):
    problems = []
    for c in draft["claims"]:
        recs = [by_id.get(x) for x in c["ids"]]
        if not recs or not all(recs):
            problems.append(f"unknown insight id in: {c['text'][:50]}")
            continue
        # 1. every number in the claim exists in a cited record
        allowed = set().union(*(r.numbers() for r in recs))
        bad = sorted(numbers_in(c["text"]) - allowed)
        if bad:
            problems.append(f"number(s) {bad} not in the cited records: {c['text'][:60]}")
        # 2. every quote is verbatim from the record
        for q in re.findall(r'"([^"]+)"', c["text"]):
            if not any(q == r.quote for r in recs):
                problems.append(f"quote not verbatim: {q[:50]}")
        # 3. direction words match the sign of the change
        for r in recs:
            s = _sign(r)
            if not s:
                continue
            words = set(re.findall(r"[a-z]+", c["text"].lower()))
            wrong = [w for w, d in DIRECTION.items() if w in words and d != s]
            if wrong:
                problems.append(f"direction word(s) {wrong} contradict the change {r.delta}")
    # 4. required playbook questions are present
    for k in draft["kinds"]:
        missing = [q for q in playbooks["entries"][k]["ask"] if q not in draft["questions"]]
        if missing:
            problems.append(f"playbook '{k}' questions missing")
    return problems


def tamper(draft):
    """Demo helper: change the first number in the first claim, as a model might."""
    c = draft["claims"][0]
    c["text"] = NUM.sub(lambda m: str(int(float(m.group().replace(",", ""))) + 3), c["text"], count=1)
