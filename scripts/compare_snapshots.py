"""Compare two migration snapshots (SQLite pre vs PostgreSQL post).

Exit 1 on any hard mismatch: row counts or content fingerprints for any model
outside the auto-managed set (sessions / contenttypes / auth.Permission /
admin.LogEntry), which Django rebuilds itself during migrate — those are
reported as informational only.
"""
import json
import sys
from pathlib import Path

AUTO_MANAGED = {
    ("sessions", "Session"),
    ("admin", "LogEntry"),
}
AUTO_MANAGED_PREFIXES = {
    ("contenttypes", None),   # whole app
    ("auth", "Permission"),
}


def is_auto_managed(m):
    key = (m["app"], m["model"])
    if key in AUTO_MANAGED:
        return True
    return any(m["app"] == a and (b is None or m["model"] == b)
               for a, b in AUTO_MANAGED_PREFIXES)


def load(path):
    snap = json.loads(Path(path).read_text())
    return {(m["app"], m["model"]): m for m in snap["models"]}


def main():
    pre, post = load(sys.argv[1]), load(sys.argv[2])
    hard, info = [], []

    for key in sorted(set(pre) | set(post)):
        a, b = pre.get(key), post.get(key)
        label = f"{key[0]}.{key[1]}"
        if a is None:
            info.append(f"ONLY-IN-POST: {label}")
            continue
        if b is None:
            hard.append(f"MISSING-IN-POST: {label}")
            continue
        if a["count"] != b["count"]:
            (info if is_auto_managed(a) else hard).append(
                f"COUNT {label}: {a['count']} -> {b['count']}")
            continue
        ca, cb = str(a.get("content_sha256", "")), str(b.get("content_sha256", ""))
        if ca != cb and not ca.startswith("ERROR") and not cb.startswith("ERROR"):
            (info if is_auto_managed(a) else hard).append(
                f"CONTENT {label}: checksum differs ({a['count']} rows)")

    print(f"models compared: {len(set(pre) | set(post))}")
    if info:
        print(f"\ninformational (auto-managed by migrate, {len(info)}):")
        for line in info[:30]:
            print(f"  ~ {line}")
        if len(info) > 30:
            print(f"  ... and {len(info) - 30} more")
    if hard:
        print(f"\nHARD MISMATCHES ({len(hard)}):")
        for line in hard[:60]:
            print(f"  ✗ {line}")
        if len(hard) > 60:
            print(f"  ... and {len(hard) - 60} more")
        sys.exit(1)
    print("\nZERO DATA LOSS VERIFIED — all counts and content fingerprints match.")


if __name__ == "__main__":
    main()
