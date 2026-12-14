"""Rebuild the local course project from two verified baselines and one release ZIP."""
import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import stat
import tempfile
import unicodedata
import zipfile

COURSE = "9c12372dccc6f178aa81a38e1dd01a16c44731f41370e507dce87be5946ecdbd"
W05 = {"56f8bb023980daeb7ff5fdae5ebe360e7c7d25fc06b988e11c5f4790cd5cfd25",
       "688545a331f6773ce652d71ac32f0a374af32ff8792e22f3654adb5c35dba1df"}
PREFIX = "fde-student-w06-security-candidate-20261019.1/"
ASM = "artifacts/w06/assembly/"
MANIFEST = ASM + "manifest.json"
OVERLAY = {"platform/fde_product/w05/" + x for x in ("binding.py", "prepare.py", "versioning.py")}
PLATFORM = {"platform/fde_product/" + x + ".py" for x in
            ("actions", "agent", "interaction", "metrics/agent", "metrics/common", "observability",
             "w05/integration", "w05/registry", "w05/runtime", "w06/agent", "w06/identity", "w06/runtime", "web")}
TOOLS = {"tools/" + x + ".py" for x in ("product", "w06", "w06_bind_local", "w06_environment", "w06_delivery")}
CUSTOMER = {"customer/w06/" + x for x in ("fields.linkml.yaml", "model.conf", "policy.csv", "policy.py",
            "presentation.py", "privacy.py", "security_policy.yaml", "service.py", "support.py")}
EXTENSIONS = PLATFORM | TOOLS
# Hash of the sorted (path, content SHA) table for the reviewed @2 implementation.
CORE_DIGEST = "61075d7ea195337056a9ee97d645c21514c35e41230581ec74c397c6106d3cfb"
DELIVERY_REVISION = 5
FILES = {"docs/w06/"+name for name in ["README.md","data_security_plan.md","usage_guide.md","usage_guide.html","product_manual.md","product_manual.html"]}
FILES |= {"artifacts/w06/"+name for name in [
    "assembly/assemble.py","assembly/wheelhouse.json","security_test_report.json","security_policy.yaml",
    "decisions/W06-data-boundary.json","evidence/fit-gap.json","evidence/source-index.json",
    "interviews/20261204-MSG-07140-user-provided.json","interviews/20261204-MSG-07155-user-provided.json",
    "interviews/20261204-MSG-07214-user-provided.json","interviews/20261204-MSG-07238-user-provided.json"]}
TESTS = [
    "test_r1_scope.py", "test_r2_privacy.py", "test_r2_quality_corrections.py",
    "test_r2_support_batch.py", "test_r3_lifecycle.py", "test_r3_delivery.py",
    "test_r3_checkpoint_shape.py", "test_r3_checkpoint_recovery.py", "test_r3_bound.py", "test_r3_review1.py",
    "test_r3_history_contract.py", "test_r3_history_recovery.py", "test_r3_order_record_semantics.py",
]

FILES |= {'artifacts/w06/interviews/W6-interview-dc299509-0496-5914-a5d0-b1b387347aee-transcript.json', 'artifacts/w06/interviews/platform-exports-index.json', 'artifacts/w06/interviews/W6-interview-6dc5f788-bc96-58b0-953e-821267f4a10e-transcript.json', 'artifacts/w06/interviews/W6-interview-1aa251e6-a447-5b45-b04e-f80715528b7b-transcript.json', 'artifacts/w06/interviews/W6-interview-ed1671f1-3531-58b0-80fb-5cd1d29eca08-transcript.json'}

FINAL_FILES = {"artifacts/w06/security-binding.json","artifacts/w06/evidence/batch-verification.json"}
LOCAL_LOCK = "730d6918de81c870bb398745530a93f14847edaf12baf24f9edbcd326376e8f3"


def require(condition, error):
    if not condition:
        raise ValueError(error)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def file_sha(path):
    with open(path, "rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def encoded(obj):
    return (json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode()


def core_digest(table):
    names = PLATFORM | CUSTOMER | OVERLAY | {"tools/product.py", "tools/w06.py", "tools/w06_bind_local.py"}
    return sha(encoded({n: sha(table[n]) for n in sorted(names)}))


def members(archive):
    files, kinds, spelling, explicit = {}, {}, {}, set()
    for entry in archive.infolist():
        raw = entry.orig_filename
        name = raw[:-1] if entry.is_dir() else raw
        parts = name.split("/")
        require(all(p not in ("", ".", "..") and ":" not in p and "\\" not in p and
                    all(ord(c) >= 32 for c in p) for p in parts), "INVALID_ZIP_PATH")
        kind = stat.S_IFMT(entry.external_attr >> 16)
        require(kind in (0, stat.S_IFDIR if entry.is_dir() else stat.S_IFREG), "ZIP_SPECIAL_FILE")
        require(name not in explicit, "ZIP_DUPLICATE")
        explicit.add(name)
        for i in range(1, len(parts) + 1):
            path = "/".join(parts[:i])
            key = unicodedata.normalize("NFC", path).casefold()
            is_dir = i < len(parts) or entry.is_dir()
            require(spelling.setdefault(key, path) == path and kinds.setdefault(key, is_dir) == is_dir,
                    "ZIP_NAME_COLLISION")
        if not entry.is_dir():
            files[name] = entry
    return files


def verify_manifest(z, prefix, path):
    entries = members(z)
    data = json.loads(z.read(prefix + path))
    files = data["files"]
    require(set(entries) == {prefix + n for n in files} | {prefix + path}, "INCOMPLETE_MANIFEST")
    for name, expected in files.items():
        with z.open(prefix + name) as item:
            require(hashlib.file_digest(item, "sha256").hexdigest() == expected, "FILE_HASH_CHANGED:" + name)
    return data


def baselines(course, w05):
    require(file_sha(course) == COURSE, "COURSE_SHA_MISMATCH")
    w05_sha = file_sha(w05)
    require(w05_sha in W05, "W05_SHA_MISMATCH")
    with zipfile.ZipFile(course) as z:
        verify_manifest(z, PREFIX, "MANIFEST.json")
        base = {n[len(PREFIX):]: z.read(n) for n in members(z)}
    overlay = {}
    with zipfile.ZipFile(w05) as z:
        files = verify_manifest(z, "", "evidence/package-manifest.json")["files"]
        for name in files:
            if name.startswith("customer/w05/"):
                base[name] = base["inputs/w05-v6.1/" + name] = z.read(name)
            elif name.startswith(("evidence/inputs/raw/", "evidence/inputs/library/", "evidence/inputs/w04-compatible-cleaned/")) or name in {
                    "evidence/inputs/review-manifest.json", "evidence/inputs/quarantine.json", "evidence/inputs/case-register.json"}:
                base["inputs/w05-v6.1/" + name] = z.read(name)
            elif name in {"docs/w05/business_model.md", "requirements-w05.lock.txt"}:
                base[name] = z.read(name)
        for name in sorted(OVERLAY):
            source = z.read("evidence/framework/overlay/" + name)
            overlay[name] = {"base": sha(base[name]) if name in base else None, "target": sha(source)}
            base[name] = source
        req = json.loads(z.read("requests/prepare.json"))
        for name in ("raw", "library", "w04_cleaned"):
            req[name] = "inputs/w05-v6.1/" + req[name]
        req["service_inputs"] = {k: "inputs/w05-v6.1/" + v for k, v in req["service_inputs"].items()}
        base["requests/prepare-v6.1.json"] = (json.dumps(req, ensure_ascii=False, indent=2) + "\n").encode()
    lock = base["requirements-w06.lock.txt"].splitlines(keepends=True)
    local_lock = b"".join(line for line in lock if not line.startswith(b"zh-core-web-sm @ "))
    require(sha(local_lock) == LOCAL_LOCK, "LOCAL_LOCK_CHANGED")
    base["requirements-w06.local.txt"] = local_lock
    return base, overlay


def payload_name(name):
    return ASM + "patches/" + name + ".json"


def apply_patch(original, patch):
    lines = (original or b"").decode().splitlines(keepends=True)
    result, cursor = [], 0
    for start, end, replacement in patch:
        require(type(start) is int and type(end) is int and cursor <= start <= end <= len(lines)
                and isinstance(replacement, str), "INVALID_PATCH_HUNK")
        result.extend(lines[cursor:start])
        result.append(replacement)
        cursor = end
    return ("".join(result) + "".join(lines[cursor:])).encode()

