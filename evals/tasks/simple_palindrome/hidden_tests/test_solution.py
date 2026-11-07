from solution import is_palindrome


def test_palindrome():
    assert is_palindrome("А роза упала на лапу Азора")
    assert is_palindrome("A man, a plan, a canal: Panama!")
    assert not is_palindrome("abc")
