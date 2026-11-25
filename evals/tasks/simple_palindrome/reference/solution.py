def is_palindrome(text):
    clean = "".join(char.casefold() for char in text if char.isalnum())
    return clean == clean[::-1]
