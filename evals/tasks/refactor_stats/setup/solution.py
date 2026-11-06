def summarize(values):
    total = 0
    for value in values:
        total += value
    minimum = None
    for value in values:
        if minimum is None or value < minimum:
            minimum = value
    maximum = None
    for value in values:
        if maximum is None or value > maximum:
            maximum = value
    return {"min": minimum, "max": maximum, "sum": total}
