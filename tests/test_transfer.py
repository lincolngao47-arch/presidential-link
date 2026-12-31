import hashlib

import pytest

from presidential_link.client import RemoteError
from presidential_link.paths import sha256_file, write_private
from presidential_link.transfers import Uploads


def test_upload_checkpoint_integrity_and_ownership(tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    service = Uploads(tmp_path / "uploads", root)
    content = b"a" * 2048
    digest = hashlib.sha256(content).hexdigest()
    result = service.begin("alice", "file.bin", len(content), digest)
    identity = result["id"]
    service.append(identity, "alice", 0, content[:1000])
    resumed = Uploads(tmp_path / "uploads", root).begin("alice", "file.bin", len(content), digest)
    assert resumed == {"id": identity, "offset": 1000}
    with pytest.raises(PermissionError):
        service.append(identity, "bob", 1000, b"bad")
    with pytest.raises(ValueError):
        service.append(identity, "alice", 0, b"bad")
    with pytest.raises(ValueError, match="incomplete"):
        service.commit(identity, "alice")
    assert not (root / "file.bin").exists()
    service.append(identity, "alice", 1000, content[1000:])
    service.commit(identity, "alice")
    assert (root / "file.bin").read_bytes() == content


def test_upload_no_clobber_at_commit(tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    service = Uploads(tmp_path / "uploads", root)
    result = service.begin("alice", "important", 0, hashlib.sha256(b"").hexdigest())
    (root / "important").write_text("keep this")
    with pytest.raises(FileExistsError):
        service.commit(result["id"], "alice")
    assert (root / "important").read_text() == "keep this"


async def test_end_to_end_upload_download_and_range_resume(linked, tmp_path):
    agent, client, root = linked
    source = tmp_path / "source.bin"
    source.write_bytes(bytes(range(256)) * 10000)
    progress = []
    await client.upload(source, "remote.bin", lambda done, total: progress.append(done))
    assert sha256_file(source) == sha256_file(root / "remote.bin")
    destination = tmp_path / "received.bin"
    part = destination.with_name(destination.name + ".presidential-part")
    part.write_bytes(source.read_bytes()[:123456])
    write_private(
        destination.with_name(destination.name + ".presidential-resume.json"),
        {
            "device": client.device["id"],
            "path": "remote.bin",
            "size": source.stat().st_size,
            "sha256": sha256_file(source),
        },
    )
    received = []
    await client.download("remote.bin", destination, lambda done, total: received.append(done))
    assert received[0] > 123456
    assert sha256_file(destination) == sha256_file(source)
    assert progress[-1] == source.stat().st_size
    assert not part.exists()


async def test_folder_transfer_can_be_retried(linked, tmp_path):
    _, client, root = linked
    source = tmp_path / "folder"
    (source / "nested").mkdir(parents=True)
    (source / "nested/a.txt").write_text("hello")
    (source / "empty.txt").touch()
    await client.upload_tree(source, "folder", lambda *args: None)
    await client.upload_tree(source, "folder", lambda *args: None)
    target = tmp_path / "downloaded"
    await client.download_tree("folder", target, lambda *args: None)
    await client.download_tree("folder", target, lambda *args: None)
    assert (target / "nested/a.txt").read_text() == "hello"
    (target / "nested/a.txt").write_text("local changes")
    with pytest.raises(FileExistsError):
        await client.download_tree("folder", target, lambda *args: None)


async def test_remote_paths_are_restricted(linked):
    _, client, _ = linked
    for path in ["../", "/etc/passwd"]:
        with pytest.raises(RemoteError):
            await client.request("GET", "/files", params={"path": path})
