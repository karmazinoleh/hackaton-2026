"""ContextGuard: очікуваний контекст поведінки vs фактичний стан сенсорів.

Повертає (match, observed) — observed іде в арбітра і в БД як доказ.
"""


def context_matches(guard: dict | None, get_state) -> tuple[bool, dict]:
    if not guard:
        return True, {}
    expect = guard.get("expect", [])
    observed: dict = {}
    ok = True
    for e in expect:
        st = get_state(e["device"]) or {}
        observed[e["device"]] = st.get(e["field"])
        passed = False
        v, op, target = st.get(e["field"]), e["op"], e["value"]
        if op == "eq":
            passed = v == target
        elif op == "ne":
            passed = v != target
        elif op == "in":
            passed = v in target
        elif op == "gt":
            passed = v is not None and v > target
        elif op == "lt":
            passed = v is not None and v < target
        if not passed:
            ok = False
    return ok, observed
