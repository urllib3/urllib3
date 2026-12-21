Fixed ``urllib3.util.parse_url()`` dropping the root path when ``..``
segments climbed above the root and the path ended with a slash, so
``http://example.com/../`` now correctly keeps ``path="/"``.
