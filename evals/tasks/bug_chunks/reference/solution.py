def chunks(items, size):
    if size <= 0:
        raise ValueError("Размер должен быть положительным")
    return [items[i:i + size] for i in range(0, len(items), size)]
