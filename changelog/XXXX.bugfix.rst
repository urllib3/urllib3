Fixed ``HTTPHeaderDict.items()`` behaving as an empty set in set operations
such as ``set(headers.items())`` and ``frozenset(headers.items())``, which
also caused connection pool keys to ignore headers passed as an
``HTTPHeaderDict``.
