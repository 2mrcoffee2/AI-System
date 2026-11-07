def totals(rows):
    result = {}
    for row in rows:
        key = row["category"]
        result[key] = result.get(key, 0) + int(row["amount"])
    return result
