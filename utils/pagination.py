from rest_framework.exceptions import ValidationError


def _window_url(request, limit, offset):
    """Build an absolute URL for the page starting at ``offset``.

    Other query parameters present on the request (for example a ``status``
    filter) are preserved unchanged; only ``limit`` and ``offset`` are
    rewritten.
    """
    params = request.query_params.copy()
    params['limit'] = limit
    params['offset'] = offset
    return request.build_absolute_uri(f"{request.path}?{params.urlencode()}")


def paginate(request, queryset, serializer_class, default_limit=20):
    """
    Returns a paginated envelope dict with count, next, previous, results.
    Reads limit/offset from request.query_params.
    Raises ValidationError for non-integer limit/offset values.
    """
    params = request.query_params

    # Parse and validate limit
    raw_limit = params.get('limit', None)
    if raw_limit is not None:
        try:
            limit = int(raw_limit)
        except (ValueError, TypeError):
            raise ValidationError({'limit': ['Must be a valid integer.']})
    else:
        limit = default_limit

    # Parse and validate offset
    raw_offset = params.get('offset', None)
    if raw_offset is not None:
        try:
            offset = int(raw_offset)
        except (ValueError, TypeError):
            raise ValidationError({'offset': ['Must be a valid integer.']})
    else:
        offset = 0

    # Clamp limit
    limit = max(1, min(500, limit))
    # Clamp offset to non-negative
    offset = max(0, offset)

    count = queryset.count()
    items = queryset[offset: offset + limit]
    serialized = serializer_class(items, many=True).data

    next_url = (
        _window_url(request, limit, offset + limit)
        if offset + limit < count
        else None
    )
    prev_url = (
        _window_url(request, limit, max(0, offset - limit))
        if offset > 0
        else None
    )

    return {
        'count': count,
        'next': next_url,
        'previous': prev_url,
        'results': serialized,
    }
