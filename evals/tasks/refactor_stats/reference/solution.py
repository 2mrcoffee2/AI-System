def summarize(values):
    minimum = maximum = None
    total = 0
    for value in values:
        total += value
        minimum = value if minimum is None else min(minimum, value)
        maximum = value if maximum is None else max(maximum, value)
    return {"min": minimum, "max": maximum, "sum": total}
