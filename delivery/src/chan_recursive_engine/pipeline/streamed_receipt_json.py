"""Bound the transient size of full JSON hashes and staged writes."""
import hashlib
import json
import marshal
from typing import Iterator


def text_chunks(value, *, canonical: bool) -> Iterator[str]:
    options = (
        {"sort_keys": True, "separators": (",", ":")}
        if canonical
        else {"indent": 2}
    )
    encoder = json.JSONEncoder(ensure_ascii=False, **options)
    pending = []
    chars = 0
    for part in encoder.iterencode(value):
        pending.append(part)
        chars += len(part)
        if chars >= 131_072:
            yield "".join(pending)
            pending.clear()
            chars = 0
    if pending:
        yield "".join(pending)


def canonical_revision(value) -> str:
    sha = hashlib.sha256()
    for chunk in text_chunks(value, canonical=True):
        sha.update(chunk.encode("utf-8"))
    return "sha256:" + sha.hexdigest()


def typed_content_revision(mapping) -> str:
    """Reference-insensitive typed digest, framed by key and value bytes."""
    sha = hashlib.sha256()
    for key, value in mapping.items():
        for item in (key, value):
            encoded = marshal.dumps(item, 2)
            sha.update(len(encoded).to_bytes(8, "big"))
            sha.update(encoded)
            del encoded
    return "typed-marshal2-segmented:" + sha.hexdigest()


def write_pretty_bytes(path, value) -> dict:
    sha = hashlib.sha256()
    size = 0
    with path.open("wb") as out:
        for chunk in text_chunks(value, canonical=False):
            encoded = chunk.encode("utf-8")
            out.write(encoded)
            sha.update(encoded)
            size += len(encoded)
    return {"sha256": "sha256:" + sha.hexdigest(), "size": size}
