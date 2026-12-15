Updated the ``urllib3[brotli]`` optional dependency extra to require
brotlicffi 1.2.1.0 or newer to prevent infinite loops when decompressing
responses with trailing data after a complete Brotli stream.
The extra installs brotlicffi on non-CPython implementations. Users on any
Python implementation, including CPython, should check whether brotlicffi
is installed and ensure it is version 1.2.1.0 or newer. urllib3 prefers
brotlicffi over Brotli when both are installed.
