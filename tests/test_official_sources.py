"""SP-Tushonka 官方 SPT 发布清单解析、匹配与下载校验测试（不依赖外网）。"""

from __future__ import annotations

import base64
import hashlib
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from spt_deploy_studio.core import official_sources as osrc
from spt_deploy_studio.core.official_sources import (
    OfficialMirror,
    SptRelease,
    _parse_release,
    download_spt_release,
    match_release_index,
    verify_file_hash,
)

PAYLOAD = b"7z\xbc\xaf'\x1c" + b"fake-7z-archive-body" * 2048


def _md5_b64(data: bytes) -> str:
    return base64.b64encode(hashlib.md5(data).digest()).decode()


def _release_payload(**overrides):
    item = {
        "SPTVersion": "5.0",
        "ClientVersion": "48982",
        "RuntimeFolderName": "SPT_Runtime",
        "Legacy": False,
        "LinuxCompatible": True,
        "RequiredRuntimes": [{"DisplayName": ".Net 10 Desktop Runtime", "MinimumVersion": "10.0.9"}],
        "Mirrors": [
            {
                "Name": "Main",
                "DownloadUrl": "https://patcher.sp-tushonka.com/releases/SPT-5.0.0-48982-6f2bddd.7z",
                "Hash": "tdxPWhl4TOR+IKXEThnxJg==",
            },
            {
                "Name": "Mirror",
                "DownloadUrl": "https://mirror.sp-tushonka.com/releases/SPT-5.0.0-48982-6f2bddd.7z",
                "Hash": "tdxPWhl4TOR+IKXEThnxJg==",
            },
        ],
    }
    item.update(overrides)
    return item


def test_parse_official_release_manifest() -> None:
    release = _parse_release(_release_payload(), "https://patcher.sp-tushonka.com")
    assert release is not None
    assert release.spt_version == "5.0.0"
    assert release.client_build == "48982"
    assert release.runtime_folder == "SPT_Runtime"
    assert release.legacy is False
    assert [m.name for m in release.mirrors] == ["Main", "Mirror"]
    assert release.mirrors[0].md5_b64 == "tdxPWhl4TOR+IKXEThnxJg=="
    assert release.mirrors[0].algorithm == "MD5"


def test_parse_legacy_runtime_folder_not_defaulted() -> None:
    old = _parse_release(_release_payload(SPTVersion="4.0", ClientVersion="40087", RuntimeFolderName="SPT"), "h")
    assert old is not None
    assert old.runtime_folder == "SPT"
    legacy = _parse_release(_release_payload(SPTVersion="3.11", ClientVersion="35392", RuntimeFolderName="", Legacy=True), "h")
    assert legacy is not None
    assert legacy.runtime_folder == "" and legacy.legacy is True


def test_match_release_index_by_build_and_spt() -> None:
    releases = [
        SptRelease(spt_version="5.0.0", client_build="48982"),
        SptRelease(spt_version="4.1.7", client_build="40743"),
        SptRelease(spt_version="4.0.14", client_build="40087"),
    ]
    assert match_release_index(releases, build="40743") == 1
    assert match_release_index(releases, build="40087") == 2
    assert match_release_index(releases, spt="4.1.7") == 1
    assert match_release_index(releases, build="99999") == 0


class _Handler(BaseHTTPRequestHandler):
    body = PAYLOAD

    def do_GET(self):  # noqa: N802
        self.send_response(200)
        self.send_header("Content-Length", str(len(self.body)))
        self.end_headers()
        self.wfile.write(self.body)

    def log_message(self, *args):
        pass


@pytest.fixture()
def local_server(monkeypatch):
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    monkeypatch.setattr(osrc, "_proxy_opener", lambda: __import__("urllib.request").request.build_opener())
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}/SPT-5.0.0-48982-demo.7z"
    finally:
        server.shutdown()
        server.server_close()


def test_download_verifies_md5_and_reuses_cache(tmp_path: Path, local_server: str) -> None:
    mirror = OfficialMirror("Main", local_server, md5_b64=_md5_b64(PAYLOAD))
    release = SptRelease(spt_version="5.0.0", client_build="48982", mirrors=[mirror])
    events: list[tuple[float, str]] = []
    path = download_spt_release(release, mirror, tmp_path, on_progress=lambda p, s: events.append((p, s)))
    assert path.name == "SPT-5.0.0-48982-demo.7z"
    assert path.read_bytes() == PAYLOAD
    assert verify_file_hash(path, mirror) is True
    assert events[-1][0] == 100.0

    # 第二次直接用缓存，不应再发请求
    def fail(*_a, **_k):
        raise AssertionError("缓存有效时不应重新下载")

    osrc._download_stream_orig = osrc._download_stream
    try:
        osrc._download_stream = fail
        cached = download_spt_release(release, mirror, tmp_path)
        assert cached == path
    finally:
        osrc._download_stream = osrc._download_stream_orig


def test_download_rejects_bad_hash(tmp_path: Path, local_server: str) -> None:
    mirror = OfficialMirror("Main", local_server, md5_b64=_md5_b64(b"different"))
    release = SptRelease(spt_version="5.0.0", client_build="48982", mirrors=[mirror])
    with pytest.raises(ValueError, match="哈希校验失败"):
        download_spt_release(release, mirror, tmp_path)
    assert not list(tmp_path.glob("*"))
