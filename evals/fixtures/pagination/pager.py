def page(items, page_no, size=10):
    """Return page `page_no` (1-based) of `items`, `size` items per page."""
    if page_no < 1 or size < 1:
        raise ValueError("page_no and size must be >= 1")
    start = (page_no - 1) * size
    end = start + size
    return items[start:end + 1]
