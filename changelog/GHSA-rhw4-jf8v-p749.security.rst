Fixed proxy headers, including ``Proxy-Authorization``, being sent to the
target server through an existing HTTPS tunnel when
``ProxyManager.connection_from_url().urlopen(..., assert_same_host=False)``
followed a redirect from HTTPS to HTTP.
