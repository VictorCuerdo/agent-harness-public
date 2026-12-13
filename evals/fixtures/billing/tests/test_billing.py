from billing import calculate_total


def test_total():
    assert calculate_total([{"price": 10, "qty": 1}], tax_rate=0) == 10
