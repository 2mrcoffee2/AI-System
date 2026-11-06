def final_price(price, discount):
    bounded = min(100, max(0, discount))
    return price * (1 - bounded / 100)
