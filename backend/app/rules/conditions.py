"""Чисті предикати умов правил (детерміновані, без ШІ)."""
OPS = {"eq", "ne", "gt", "lt", "gte", "lte", "in"}


def eval_condition(cond: dict, get_state) -> bool:
    st = get_state(cond["device"]) or {}
    v = st.get(cond["field"])
    op, target = cond["op"], cond["value"]
    if op == "eq":
        return v == target
    if op == "ne":
        return v != target
    if op == "gt":
        return v is not None and v > target
    if op == "lt":
        return v is not None and v < target
    if op == "gte":
        return v is not None and v >= target
    if op == "lte":
        return v is not None and v <= target
    if op == "in":
        return v in target
    return False


def eval_all(conditions: list[dict], get_state) -> bool:
    return all(eval_condition(c, get_state) for c in conditions or [])
