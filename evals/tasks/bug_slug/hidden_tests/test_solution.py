from solution import slug


def test_slug():
    assert slug(" Hello,   World! ") == "hello-world"
    assert slug("One\tTwo") == "one-two"
