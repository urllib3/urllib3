from __future__ import annotations

import os
import time
from pathlib import Path

import pytest

from dummyserver.testcase import DualHypercornDummyServerTestCase
from urllib3 import PoolManager, Retry, Timeout
from urllib3.exceptions import HTTPError

from . import PoolManagerFactory


def download(
    http: PoolManager,
    url: str,
    path: str,
    chunk_size: int = 64 * 1024,
    attempts: int = 3,
) -> str:
    partial = f"{path}.part"
    for attempt in range(1, attempts + 1):
        try:
            resp = http.request("GET", url, preload_content=False)
            try:
                if resp.status != 200:
                    raise HTTPError(f"GET {url} returned {resp.status}")
                with open(partial, "wb") as fh:
                    for chunk in resp.stream(chunk_size):
                        fh.write(chunk)
            finally:
                resp.close()
        except HTTPError:
            if attempt == attempts:
                raise
            time.sleep(0.5 * 2 ** (attempt - 1))
        else:
            os.replace(partial, path)
            return path
    raise AssertionError("unreachable")


class TestResilientFetching(DualHypercornDummyServerTestCase):
    def test_streaming_download_to_disk(
        self, tmp_path: Path, pool_manager_factory: PoolManagerFactory
    ) -> None:
        path = tmp_path / "document.pdf"
        expected = 1048576 * b"WOOO YAY BOOYAKAH"
        chunk_size = 64 * 1024
        seen = 0
        chunks = 0

        with pool_manager_factory(timeout=Timeout(connect=5.0, read=30.0)) as http:
            resp = http.request(
                "GET", f"{self.base_url}/bigfile", preload_content=False
            )
            try:
                assert resp.status == 200
                assert resp.length_remaining == len(expected)
                with open(path, "wb") as fh:
                    for chunk in resp.stream(chunk_size):
                        assert len(chunk) <= chunk_size
                        fh.write(chunk)
                        seen += len(chunk)
                        chunks += 1
                        assert resp.length_remaining in (0, len(expected) - seen)
            finally:
                resp.close()

        assert chunks > 1
        assert seen == len(expected)
        assert path.read_bytes() == expected

    def test_retries_truncated_streaming_download(
        self, tmp_path: Path, pool_manager_factory: PoolManagerFactory
    ) -> None:
        path = tmp_path / "document.pdf"
        url = f"{self.base_url}/flaky_download?name={self.scheme}"
        with pool_manager_factory(timeout=Timeout(connect=5.0, read=30.0)) as http:
            result = download(http, url, str(path))

        assert result == str(path)
        assert path.read_bytes() == 1024 * b"WOOO YAY BOOYAKAH"
        assert not path.with_name(path.name + ".part").exists()

    @pytest.mark.usefixtures("reset_retry_state")
    def test_retries_status_with_backoff(
        self, pool_manager_factory: PoolManagerFactory
    ) -> None:
        retry = Retry(
            total=2,
            status=2,
            status_forcelist=[418],
            backoff_factor=0.05,
            backoff_jitter=0.05,
        )
        with pool_manager_factory(retries=retry) as http:
            resp = http.request(
                "GET",
                f"{self.base_url}/successful_retry",
                headers={"test-name": "resilient-fetching-status"},
            )

        assert resp.status == 200
        assert resp.retries is not None
        assert len(resp.retries.history) == 1
        assert resp.retries.history[0].status == 418

    def test_honours_retry_after(
        self, pool_manager_factory: PoolManagerFactory
    ) -> None:
        retry = Retry(total=2, status_forcelist=[429], backoff_factor=0.0)
        fields = {"status": "429 Too Many Requests"}
        with pool_manager_factory(retries=retry) as http:
            while True:
                resp = http.request(
                    "GET",
                    f"{self.base_url}/retry_after",
                    fields=fields,
                    retries=False,
                )
                if resp.status == 200:
                    break
                time.sleep(0.1)
            resp = http.request(
                "GET",
                f"{self.base_url}/retry_after",
                fields=fields,
                retries=False,
            )
            assert resp.status == 429

            start = time.monotonic()
            resp = http.request("GET", f"{self.base_url}/retry_after", fields=fields)
            elapsed = time.monotonic() - start

        assert resp.status == 200
        assert elapsed >= 1.0
