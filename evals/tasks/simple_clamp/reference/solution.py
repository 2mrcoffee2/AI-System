def clamp(value, low, high):
    if low > high:
        raise ValueError("Неверный интервал")
    return min(max(value, low), high)
