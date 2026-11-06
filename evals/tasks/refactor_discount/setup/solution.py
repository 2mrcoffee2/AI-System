def final_price(price, discount):
    if discount < 0:
        discount = 0
    else:
        if discount > 100:
            discount = 100
        else:
            discount = discount
    result = price - (price * discount / 100)
    return result
