Fixed :class:`~urllib3.HTTPConnectionPool` failing to follow redirects whose
``Location`` header is a relative reference such as ``next`` or ``./next``.
The location is now resolved against the request URL, as
:class:`~urllib3.PoolManager` already did. Previously this raised
:class:`~urllib3.exceptions.HostChangedError`.
