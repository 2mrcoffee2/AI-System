def celsius_to_fahrenheit(value):
    scaled = value * 9
    scaled = scaled / 5
    result = scaled + 32
    return result


def fahrenheit_to_celsius(value):
    shifted = value - 32
    scaled = shifted * 5
    result = scaled / 9
    return result
