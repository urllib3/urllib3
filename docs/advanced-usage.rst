Advanced Usage
==============

.. currentmodule:: urllib3


Customizing Pool Behavior
-------------------------

The :class:`~poolmanager.PoolManager` class automatically handles creating
:class:`~connectionpool.ConnectionPool` instances for each host as needed. By
default, it will keep a maximum of 10 :class:`~connectionpool.ConnectionPool`
instances. If you're making requests to many different hosts it might improve
performance to increase this number.

.. code-block:: python

    import urllib3

    http = urllib3.PoolManager(num_pools=50)

However, keep in mind that this does increase memory and socket consumption.

Similarly, the :class:`~connectionpool.ConnectionPool` class keeps a pool
of individual :class:`~connection.HTTPConnection` instances. These connections
are used during an individual request and returned to the pool when the request
is complete. By default only one connection will be saved for re-use. If you
are making many requests to the same host simultaneously it might improve
performance to increase this number.

.. code-block:: python

    import urllib3

    http = urllib3.PoolManager(maxsize=10)
    # Alternatively
    pool = urllib3.HTTPConnectionPool("google.com", maxsize=10)

The behavior of the pooling for :class:`~connectionpool.ConnectionPool` is
different from :class:`~poolmanager.PoolManager`. By default, if a new
request is made and there is no free connection in the pool then a new
connection will be created. However, this connection will not be saved if more
than ``maxsize`` connections exist. This means that ``maxsize`` does not
determine the maximum number of connections that can be open to a particular
host, just the maximum number of connections to keep in the pool. However, if you specify ``block=True`` then there can be at most ``maxsize`` connections
open to a particular host.

.. code-block:: python

    http = urllib3.PoolManager(maxsize=10, block=True)

    # Alternatively
    pool = urllib3.HTTPConnectionPool("google.com", maxsize=10, block=True)

Any new requests will block until a connection is available from the pool.
This is a great way to prevent flooding a host with too many connections in
multi-threaded applications.

.. _stream:
.. _streaming_and_io:

Streaming and I/O
-----------------

When using ``preload_content=True`` (the default setting) the
response body will be read immediately into memory and the HTTP connection
will be released back into the pool without manual intervention.

However, when dealing with responses of large or unknown length,
it's often better to stream the response
content using ``preload_content=False``. Setting ``preload_content`` to ``False`` means
that urllib3 will only read from the socket when data is requested.

.. note:: When using ``preload_content=False``, you need to manually release
    the HTTP connection back to the connection pool so that it can be re-used.
    To ensure the HTTP connection is in a valid state before being re-used
    all data should be read off the wire.

    You can call the  :meth:`~response.HTTPResponse.drain_conn` to throw away
    unread data still on the wire. This call isn't necessary if data has already
    been completely read from the response.

    After all data is read you can call :meth:`~response.HTTPResponse.release_conn`
    to release the connection into the pool.

    You can call the :meth:`~response.HTTPResponse.close` to close the connection,
    but this call doesn’t return the connection to the pool, throws away the unread
    data on the wire, and leaves the connection in an undefined protocol state.
    This is desirable if you prefer not reading data from the socket to re-using the
    HTTP connection.

:meth:`~response.HTTPResponse.stream` lets you iterate over chunks of the response content.

.. code-block:: python

    import urllib3

    resp = urllib3.request(
        "GET",
        "https://httpbin.org/bytes/1024",
        preload_content=False
    )

    for chunk in resp.stream(32):
        print(chunk)
        # b"\x9e\xa97'\x8e\x1eT ....

    resp.release_conn()

However, you can also treat the :class:`~response.HTTPResponse` instance as
a file-like object. This allows you to do buffering:

.. code-block:: python

    import urllib3

    resp = urllib3.request(
        "GET",
        "https://httpbin.org/bytes/1024",
        preload_content=False
    )

    print(resp.read(4))
    # b"\x88\x1f\x8b\xe5"

Calls to :meth:`~response.HTTPResponse.read()` will block until more response
data is available.

.. code-block:: python

    import io
    import urllib3

    resp = urllib3.request(
        "GET",
        "https://httpbin.org/bytes/1024",
        preload_content=False
    )

    reader = io.BufferedReader(resp, 8)
    print(reader.read(4))
    # b"\xbf\x9c\xd6"

    resp.release_conn()

You can use this file-like object to do things like decode the content using
:mod:`codecs`:

.. code-block:: python

    import codecs
    import json
    import urllib3

    reader = codecs.getreader("utf-8")

    resp = urllib3.request(
        "GET",
        "https://httpbin.org/ip",
        preload_content=False
    )

    print(json.load(reader(resp)))
    # {"origin": "127.0.0.1"}

    resp.release_conn()

.. _upload_buffering:

Upload Buffering
----------------

To upload a file without reading it all into memory first, pass an open binary
file as the request's ``body``. urllib3 reads file-like bodies by calling
``body.read(blocksize)``. The default ``blocksize`` is 16 KiB (16384 bytes).
Generic iterables of bytes retain their own yielded chunk sizes: ``blocksize``
does not split or resize their elements. Bodies supplied as ``bytes`` are also
sent without being split according to ``blocksize``.

Larger reads reduce the number of Python-level ``send()`` calls, which may
improve upload throughput on fast networks. For a large file, using 128 KiB
instead of 16 KiB means roughly one-eighth as many body reads and sends.

Set ``blocksize`` when creating a :class:`~poolmanager.PoolManager` or a
:class:`~connectionpool.HTTPConnectionPool` or
:class:`~connectionpool.HTTPSConnectionPool`:

.. code-block:: python

    import urllib3

    http = urllib3.PoolManager(
        blocksize=128 * 1024,  # 128 KiB
    )

    with open("large-file.bin", "rb") as body:
        resp = http.request(
            "PUT",
            "https://example.com/upload",
            body=body,
            headers={"Content-Type": "application/octet-stream"},
        )

For a file-like body without an explicit ``Content-Length`` header, urllib3
uses HTTP/1.1 chunked transfer encoding. Each non-empty body chunk is framed
separately, so the read size also affects observable HTTP chunk boundaries and
the amount of framing and copying work. For iterable bodies, the yielded
elements determine these boundaries instead.

Larger buffers use more memory per active upload and make progress callbacks
attached to reads less frequent. Custom file-like objects will receive different
``read(n)`` sizes. Benchmark with your workload to choose an appropriate value.

The 16 KiB default was chosen to match OpenSSL's default read size. Application
writes do not need to match TLS record or TCP packet sizes; TLS and TCP handle
their own segmentation.

.. _proxies:

Proxies
-------

You can use :class:`~poolmanager.ProxyManager` to tunnel requests through an
HTTP proxy:

.. code-block:: python

    import urllib3

    proxy = urllib3.ProxyManager("https://localhost:3128/")
    proxy.request("GET", "https://google.com/")

The usage of :class:`~poolmanager.ProxyManager` is the same as
:class:`~poolmanager.PoolManager`.

You can connect to a proxy using HTTP, HTTPS or SOCKS. urllib3's behavior will
be different depending on the type of proxy you selected and the destination
you're contacting.

HTTP and HTTPS Proxies
~~~~~~~~~~~~~~~~~~~~~~

Both HTTP/HTTPS proxies support HTTP and HTTPS destinations. The only
difference between them is if you need to establish a TLS connection to the
proxy first. You can specify which proxy you need to contact by specifying the
proper proxy scheme. (i.e ``http://`` or ``https://``)

urllib3's behavior will be different depending on your proxy and destination:

* HTTP proxy + HTTP destination
   Your request will be forwarded with the `absolute URI
   <https://datatracker.ietf.org/doc/html/rfc9112#name-absolute-form>`_.

* HTTP proxy + HTTPS destination
    A TCP tunnel will be established with a `HTTP
    CONNECT <https://datatracker.ietf.org/doc/html/rfc9110#name-connect>`_. Afterward a
    TLS connection will be established with the destination and your request
    will be sent.

* HTTPS proxy + HTTP destination
    A TLS connection will be established to the proxy and later your request
    will be forwarded with the `absolute URI
    <https://datatracker.ietf.org/doc/html/rfc9112#name-absolute-form>`_.

* HTTPS proxy + HTTPS destination
    A TLS-in-TLS tunnel will be established.  An initial TLS connection will be
    established to the proxy, then an `HTTP CONNECT
    <https://datatracker.ietf.org/doc/html/rfc9110#name-connect>`_ will be sent to
    establish a TCP connection to the destination and finally a second TLS
    connection will be established to the destination. You can customize the
    :class:`ssl.SSLContext` used for the proxy TLS connection through the
    ``proxy_ssl_context`` argument of the :class:`~poolmanager.ProxyManager`
    class.

For HTTPS proxies we also support forwarding your requests to HTTPS destinations with
an `absolute URI <https://datatracker.ietf.org/doc/html/rfc9112#name-absolute-form>`_ if the
``use_forwarding_for_https`` argument is set to ``True``. We strongly recommend you
**only use this option with trusted or corporate proxies** as the proxy will have
full visibility of your requests.

.. _https_proxy_error_http_proxy:

Your proxy appears to only use HTTP and not HTTPS
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

If you're receiving the :class:`~urllib3.exceptions.ProxyError` and it mentions
your proxy only speaks HTTP and not HTTPS here's what to do to solve your issue:

If you're using ``urllib3`` directly, make sure the URL you're passing into :class:`urllib3.ProxyManager`
starts with ``http://`` instead of ``https://``:

.. code-block:: python

     # Do this:
     http = urllib3.ProxyManager("http://...")
     
     # Not this:
     http = urllib3.ProxyManager("https://...")

If instead you're using ``urllib3`` through another library like Requests
there are multiple ways your proxy could be misconfigured. You need to figure out
where the configuration isn't correct and make the fix there. Some common places
to look are environment variables like ``HTTP_PROXY``, ``HTTPS_PROXY``, and ``ALL_PROXY``.

Ensure that the values for all of these environment variables starts with ``http://``
and not ``https://``:

.. code-block:: bash

     # Check your existing environment variables in bash
     $ env | grep "_PROXY"
     HTTP_PROXY=http://127.0.0.1:8888
     HTTPS_PROXY=https://127.0.0.1:8888  # <--- This setting is the problem!
     
     # Make the fix in your current session and test your script
     $ export HTTPS_PROXY="http://127.0.0.1:8888"
     $ python test-proxy.py  # This should now pass.
     
     # Persist your change in your shell 'profile' (~/.bashrc, ~/.profile, ~/.bash_profile, etc)
     # You may need to logout and log back in to ensure this works across all programs.
     $ vim ~/.bashrc

If you're on Windows or macOS your proxy may be getting set at a system level.
To check this first ensure that the above environment variables aren't set
then run the following:

.. code-block:: bash

    $ python -c 'import urllib.request; print(urllib.request.getproxies())'

If the output of the above command isn't empty and looks like this:

.. code-block:: python

    {
      "http": "http://127.0.0.1:8888",
      "https": "https://127.0.0.1:8888"  # <--- This setting is the problem!
    }

Search how to configure proxies on your operating system and change the ``https://...`` URL into ``http://``.
After you make the change the return value of ``urllib.request.getproxies()`` should be:

.. code-block:: python

    {  # Everything is good here! :)
      "http": "http://127.0.0.1:8888",
      "https": "http://127.0.0.1:8888"
    }

If you still can't figure out how to configure your proxy after all these steps
please `join our community Discord <https://discord.gg/urllib3>`_ and we'll try to help you with your issue.

SOCKS Proxies
~~~~~~~~~~~~~


For SOCKS, you can use :class:`~contrib.socks.SOCKSProxyManager` to connect to
SOCKS4 or SOCKS5 proxies. In order to use SOCKS proxies you will need to
install `PySocks <https://pypi.org/project/PySocks/>`_ or install urllib3 with
the ``socks`` extra:

.. code-block:: bash

     python -m pip install urllib3[socks]

Once PySocks is installed, you can use
:class:`~contrib.socks.SOCKSProxyManager`:

.. code-block:: python

    from urllib3.contrib.socks import SOCKSProxyManager

    proxy = SOCKSProxyManager("socks5h://localhost:8889/")
    proxy.request("GET", "https://google.com/")

.. note::
      It is recommended to use ``socks5h://`` or ``socks4a://`` schemes in
      your ``proxy_url`` to ensure that DNS resolution is done from the remote
      server instead of client-side when connecting to a domain name.

.. _ssl_custom:
.. _custom_ssl_certificates:

Custom TLS Certificates
-----------------------

Instead of using `certifi <https://certifi.io/>`_ you can provide your
own certificate authority bundle. This is useful for cases where you've
generated your own certificates or when you're using a private certificate
authority. Just provide the full path to the certificate bundle when creating a
:class:`~poolmanager.PoolManager`:

.. code-block:: python

    import urllib3

    http = urllib3.PoolManager(
        cert_reqs="CERT_REQUIRED",
        ca_certs="/path/to/your/certificate_bundle"
    )
    resp = http.request("GET", "https://example.com")

When you specify your own certificate bundle only requests that can be
verified with that bundle will succeed. It's recommended to use a separate
:class:`~poolmanager.PoolManager` to make requests to URLs that do not need
the custom certificate.

.. _sni_custom:

Custom SNI Hostname
-------------------

If you want to create a connection to a host over HTTPS which uses SNI, there
are two places where the hostname is expected. It must be included in the Host
header sent, so that the server will know which host is being requested. The
hostname should also match the certificate served by the server, which is
checked by urllib3.

Normally, urllib3 takes care of setting and checking these values for you when
you connect to a host by name. However, it's sometimes useful to set a
connection's expected Host header and certificate hostname (subject),
especially when you are connecting without using name resolution. For example,
you could connect to a server by IP using HTTPS like so:

.. code-block:: python

    import urllib3

    pool = urllib3.HTTPSConnectionPool(
        "104.154.89.105",
        server_hostname="badssl.com"
    )
    pool.request(
        "GET",
        "/",
        headers={"Host": "badssl.com"},
        assert_same_host=False
    )


Note that when you use a connection in this way, you must specify
``assert_same_host=False``.

This is useful when DNS resolution for ``example.org`` does not match the
address that you would like to use. The IP may be for a private interface, or
you may want to use a specific host under round-robin DNS.


.. _assert_hostname:

Verifying TLS against a different host
--------------------------------------

If the server you're connecting to presents a different certificate than the
hostname or the SNI hostname, you can use ``assert_hostname``:

.. code-block:: python

    import urllib3

    pool = urllib3.HTTPSConnectionPool(
        "wrong.host.badssl.com",
        assert_hostname="badssl.com",
    )
    pool.request("GET", "/")


.. _ssl_client:

Client Certificates
-------------------

You can also specify a client certificate. This is useful when both the server
and the client need to verify each other's identity. Typically these
certificates are issued from the same authority. To use a client certificate,
provide the full path when creating a :class:`~poolmanager.PoolManager`:

.. code-block:: python

    http = urllib3.PoolManager(
        cert_file="/path/to/your/client_cert.pem",
        cert_reqs="CERT_REQUIRED",
        ca_certs="/path/to/your/certificate_bundle"
    )

If you have an encrypted client certificate private key you can use
the ``key_password`` parameter to specify a password to decrypt the key.

.. code-block:: python

    http = urllib3.PoolManager(
        cert_file="/path/to/your/client_cert.pem",
        cert_reqs="CERT_REQUIRED",
        key_file="/path/to/your/client.key",
        key_password="keyfile_password"
    )

If your key isn't encrypted the ``key_password`` parameter isn't required.

TLS minimum and maximum versions
--------------------------------

When the configured TLS versions by urllib3 aren't compatible with the TLS versions that
the server is willing to use you'll likely see an error like this one:

.. code-block::

    SSLError(1, '[SSL: UNSUPPORTED_PROTOCOL] unsupported protocol (_ssl.c:1124)')

Starting in v2.0 by default urllib3 uses TLS 1.2 and later so servers that only support TLS 1.1
or earlier will not work by default with urllib3.

To fix the issue you'll need to use the ``ssl_minimum_version`` option along with the `TLSVersion enum`_
in the standard library ``ssl`` module to configure urllib3 to accept a wider range of TLS versions.

For the best security it's a good idea to set this value to the version of TLS that's being used by the
server. For example if the server requires TLS 1.0 you'd configure urllib3 like so:

.. code-block:: python
    
    import ssl
    import urllib3
    
    http = urllib3.PoolManager(
        ssl_minimum_version=ssl.TLSVersion.TLSv1
    )
    # This request works!
    resp = http.request("GET", "https://tls-v1-0.badssl.com:1010")

.. _TLSVersion enum: https://docs.python.org/3/library/ssl.html#ssl.TLSVersion

.. _ssl_mac:
.. _certificate_validation_and_mac_os_x:

Certificate Validation and macOS
--------------------------------

Apple-provided Python and OpenSSL libraries contain a patches that make them
automatically check the system keychain's certificates. This can be
surprising if you specify custom certificates and see requests unexpectedly
succeed. For example, if you are specifying your own certificate for validation
and the server presents a different certificate you would expect the connection
to fail. However, if that server presents a certificate that is in the system
keychain then the connection will succeed.

`This article <https://hynek.me/articles/apple-openssl-verification-surprises/>`_
has more in-depth analysis and explanation.

.. _ssl_warnings:

TLS Warnings
------------

urllib3 will issue several different warnings based on the level of certificate
verification support. These warnings indicate particular situations and can
be resolved in different ways.

* :class:`~exceptions.InsecureRequestWarning`
    This happens when a request is made to an HTTPS URL without certificate
    verification enabled. Follow the :ref:`certificate verification <ssl>`
    guide to resolve this warning.

.. _disable_ssl_warnings:

Making unverified HTTPS requests is **strongly** discouraged, however, if you
understand the risks and wish to disable these warnings, you can use :func:`~urllib3.disable_warnings`:

.. code-block:: python

    import urllib3
    
    urllib3.disable_warnings()

Alternatively you can capture the warnings with the standard :mod:`logging` module:

.. code-block:: python

    logging.captureWarnings(True)

Finally, you can suppress the warnings at the interpreter level by setting the
``PYTHONWARNINGS`` environment variable or by using the
`-W flag <https://docs.python.org/3/using/cmdline.html#cmdoption-w>`_.

Brotli Encoding
---------------

Brotli is a compression algorithm created by Google with better compression
than gzip and deflate and is supported by urllib3 if the
`Brotli <https://pypi.org/project/brotli/>`_ package or
`brotlicffi <https://github.com/python-hyper/brotlicffi>`_ package is installed.
You may also request the package be installed via the ``urllib3[brotli]`` extra:

.. code-block:: bash

    $ python -m pip install urllib3[brotli]

Here's an example using brotli encoding via the ``Accept-Encoding`` header:

.. code-block:: python

    import urllib3

    urllib3.request(
        "GET",
        "https://www.google.com/",
        headers={"Accept-Encoding": "br"}
    )

Zstandard Encoding
------------------

`Zstandard <https://datatracker.ietf.org/doc/html/rfc8878>`_
is a compression algorithm created by Facebook with better compression
than brotli, gzip and deflate (see `benchmarks <https://facebook.github.io/zstd/#benchmarks>`_)
and is supported by urllib3 in Python 3.14+ using the `compression.zstd <https://peps.python.org/pep-0784/>`_ standard library module
and for Python 3.13 and earlier if the `backports.zstd package <https://pypi.org/project/backports.zstd/>`_ is installed.
You may also request the package be installed via the ``urllib3[zstd]`` extra:

.. code-block:: bash

    # This is only necessary on Python 3.13 and earlier.
    # Otherwise zstandard support is included in the Python standard library.
    $ python -m pip install urllib3[zstd]

Here's an example using zstd encoding via the ``Accept-Encoding`` header:

.. code-block:: python

    import urllib3

    urllib3.request(
        "GET",
        "https://www.facebook.com/",
        headers={"Accept-Encoding": "zstd"}
    )


Decrypting Captured TLS Sessions with Wireshark
-----------------------------------------------
Python supports logging of TLS pre-master secrets.
With these secrets tools like `Wireshark <https://wireshark.org>`_ can decrypt captured
network traffic.

To enable this simply define environment variable `SSLKEYLOGFILE`:

.. code-block:: bash

    export SSLKEYLOGFILE=/path/to/keylogfile.txt

Then configure the key logfile in `Wireshark <https://wireshark.org>`_, see
`Wireshark TLS Decryption <https://wiki.wireshark.org/TLS#TLS_Decryption>`_ for instructions.

Custom SSL Contexts
-------------------

You can exercise fine-grained control over the urllib3 SSL configuration by
providing a :class:`ssl.SSLContext <python:ssl.SSLContext>` object. For purposes
of compatibility, we recommend you obtain one from
:func:`~urllib3.util.create_urllib3_context`.

Once you have a context object, you can mutate it to achieve whatever effect
you'd like. For example, the code below loads the default SSL certificates, sets
the :data:`ssl.OP_ENABLE_MIDDLEBOX_COMPAT<python:ssl.OP_ENABLE_MIDDLEBOX_COMPAT>`
flag that isn't set by default, and then makes a HTTPS request:

.. code-block:: python

    import ssl

    from urllib3 import PoolManager
    from urllib3.util import create_urllib3_context

    ctx = create_urllib3_context()
    ctx.load_default_certs()
    ctx.options |= ssl.OP_ENABLE_MIDDLEBOX_COMPAT

    with PoolManager(ssl_context=ctx) as pool:
        pool.request("GET", "https://www.google.com/")

Note that this is different from passing an ``options`` argument to
:func:`~urllib3.util.create_urllib3_context` because we don't overwrite
the default options: we only add a new one.

.. _resilient_fetching:

Resilient Document Fetching
---------------------------

Applications that ingest PDFs, archives, or web evidence often download files
larger than memory from servers that fail temporarily. This section combines
streaming, timeouts, retries, and connection pool sizing into one download
pattern. The behaviour described here is exercised against a local server in
``test/with_dummyserver/test_resilient_fetching.py``.

.. code-block:: python

    import os
    import time

    import urllib3

    http = urllib3.PoolManager(
        num_pools=10,
        maxsize=4,
        block=True,
        timeout=urllib3.Timeout(connect=5.0, read=30.0),
        retries=urllib3.Retry(
            total=3,
            connect=2,
            read=2,
            status=2,
            backoff_factor=0.5,
            backoff_jitter=0.5,
            status_forcelist=[429, 500, 502, 503, 504],
        ),
    )

    def download(url, path, chunk_size=64 * 1024, attempts=3):
        partial = f"{path}.part"
        for attempt in range(1, attempts + 1):
            try:
                resp = http.request("GET", url, preload_content=False)
                try:
                    if resp.status != 200:
                        raise urllib3.exceptions.HTTPError(
                            f"GET {url} returned {resp.status}"
                        )
                    with open(partial, "wb") as fh:
                        for chunk in resp.stream(chunk_size):
                            fh.write(chunk)
                finally:
                    resp.close()
            except urllib3.exceptions.HTTPError:
                if attempt == attempts:
                    raise
                time.sleep(0.5 * 2 ** (attempt - 1))
            else:
                os.replace(partial, path)
                return path

The response is read with ``preload_content=False`` and
:meth:`~response.HTTPResponse.stream`, so only one chunk is held in memory at
a time. The download is written to a temporary ``.part`` file and renamed
only after the last chunk has been written, so an interrupted transfer cannot
be mistaken for a finished document. :meth:`~response.HTTPResponse.close`
discards a half-read connection instead of returning it to the pool.

Streaming
~~~~~~~~~

:meth:`~response.HTTPResponse.stream` yields up to ``chunk_size`` bytes per
iteration, and the last chunk may be shorter. Pass ``decode_content=True``
(the default) to decompress ``Content-Encoding`` responses such as gzip
streams. Do not access ``resp.data`` on a response opened with
``preload_content=False``: it reads the entire body into memory. If the body
must be consumed as a file object instead of by chunks, see
:ref:`streaming_and_io`.

Timeouts
~~~~~~~~

``Timeout(connect=5.0, read=30.0)`` sets separate limits for establishing a
connection (including the TLS handshake) and for waiting on data from the
socket. The ``read`` timeout applies to each individual read, not to the
whole transfer: a server that sends one byte at a time can keep a response
alive past a 30-second read timeout. To enforce a total deadline, check
``time.monotonic()`` in the chunk loop or use a smaller read timeout.

Timeouts configured on :class:`~poolmanager.PoolManager` apply to every
request; pass ``timeout=...`` to :meth:`~urllib3.PoolManager.request` to
override them for one call. When retries are enabled, exhausted timeouts are
raised as :class:`~exceptions.MaxRetryError` with a
:class:`~exceptions.ConnectTimeoutError` or
:class:`~exceptions.ReadTimeoutError` in its ``reason`` attribute.

Retries, Backoff, and Retry-After
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

:class:`~util.retry.Retry` handles failures that happen before the first body
chunk reaches the caller: connection errors, connect and read timeouts while
waiting for response headers, and status codes listed in ``status_forcelist``.
Once ``preload_content=False`` has returned, a read timeout or dropped
connection in the middle of the body raises
:class:`~exceptions.ReadTimeoutError` or :class:`~exceptions.ProtocolError`,
and urllib3 does not resume the transfer. The retry loop in ``download()``
above catches that error and starts the download again.

``total`` caps all attempts, while ``connect``, ``read``, and ``status`` cap
each category. ``backoff_factor`` adds an exponential delay and
``backoff_jitter`` adds random variance to avoid many clients retrying in
lockstep; the delay is capped by ``backoff_max``. By default,
``respect_retry_after_header`` honours the server's ``Retry-After`` header
for the status codes in ``Retry.RETRY_AFTER_STATUS_CODES`` (413, 429, and
503), limiting very large values to ``retry_after_max``.

Only idempotent methods are retried by default (``GET``, ``HEAD``, ``PUT``,
``DELETE``, ``OPTIONS``, and ``TRACE``). Only add ``POST`` to
``allowed_methods`` when the endpoint is safe to call twice. After the last
allowed retry, ``raise_on_status`` (the default) raises
:class:`~exceptions.MaxRetryError`; set it to ``False`` to return the final
response instead.

Connection Pool Sizing
~~~~~~~~~~~~~~~~~~~~~~

:class:`~poolmanager.PoolManager` keeps one pool per host (and scheme).
``num_pools`` limits how many host pools are cached before the least recently
used one is discarded. Each host pool keeps up to ``maxsize`` connections;
with ``block=True``, requests wait for a free connection once that limit is
reached, which prevents a client from flooding a host. Without ``block``,
extra connections are opened when needed and closed rather than kept. Size
``maxsize`` to the number of concurrent workers you expect per host and share
one :class:`~poolmanager.PoolManager` across threads.

Proxy and TLS Troubleshooting
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

:class:`~poolmanager.ProxyManager` accepts the same timeout, retry, and TLS
options as :class:`~poolmanager.PoolManager`:

.. code-block:: python

    import urllib3

    proxy = urllib3.ProxyManager(
        "http://proxy.example.com:8080",
        timeout=urllib3.Timeout(connect=5.0, read=30.0),
        retries=urllib3.Retry(
            total=3,
            backoff_factor=0.5,
            status_forcelist=[429, 502, 503, 504],
        ),
        cert_reqs="CERT_REQUIRED",
        ca_certs="/path/to/corporate-ca.pem",
    )

- A :class:`~exceptions.ProxyError` saying the proxy appears to only use HTTP
  and not HTTPS means the proxy URL should start with ``http://``; see
  :ref:`https_proxy_error_http_proxy`.
- A :class:`~exceptions.SSLError` with a certificate verification failure
  means the server's certificate chain is not trusted by the configured
  bundle; pass the right CA with ``ca_certs`` and keep
  ``cert_reqs="CERT_REQUIRED"``. See :ref:`custom_ssl_certificates`.
- An :class:`~exceptions.InsecureRequestWarning` means certificate
  verification is disabled. Fix the verification settings rather than
  suppressing the warning; see :ref:`ssl_warnings`.
- A :class:`~exceptions.MaxRetryError` whose ``reason`` is a
  :class:`~exceptions.ConnectTimeoutError` or
  :class:`~exceptions.ReadTimeoutError` means the server did not answer within
  the configured timeout; increase the matching timeout or reduce concurrent
  requests. Proxy and TLS setup are covered in more depth under
  :ref:`proxies`.
