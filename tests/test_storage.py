import hashlib

from storage import save_upload


def test_save_upload_writes_hashed_path(storage_tmp):
    data = b"%PDF-1.4 some bytes"
    sha = hashlib.sha256(data).hexdigest()

    stored = save_upload(data)

    assert stored.sha256 == sha
    assert stored.size == len(data)
    assert stored.storage_path == f"{sha[:2]}/{sha}.pdf"
    assert stored.created is True
    assert (storage_tmp / sha[:2] / f"{sha}.pdf").read_bytes() == data


def test_same_bytes_twice_gives_one_file(storage_tmp):
    data = b"%PDF-1.4 duplicate me"
    first = save_upload(data)
    second = save_upload(data)

    assert first.storage_path == second.storage_path
    assert second.created is False
    files = [p for p in storage_tmp.rglob("*") if p.is_file()]
    assert len(files) == 1  # no leftover temp files either


def test_filename_is_never_used_on_disk(storage_tmp):
    stored = save_upload(b"%PDF-1.4 x")
    assert "/" in stored.storage_path and ".." not in stored.storage_path
    assert stored.storage_path.endswith(f"{stored.sha256}.pdf")
