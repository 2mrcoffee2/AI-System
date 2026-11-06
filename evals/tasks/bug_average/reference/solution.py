def average(values):
    if not values:
        raise ValueError("Пустая последовательность")
    return sum(values) / len(values)
