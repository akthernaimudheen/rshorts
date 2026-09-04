"""Live HTTP smoke test against a running API. Phase 2 verification."""
import json
import sys
import urllib.error
import urllib.request

BASE = "http://127.0.0.1:8011"
PW = "correct-horse-battery-staple"
MP4 = b"\x00\x00\x00\x20ftypisom\x00\x00\x02\x00" + b"\x00" * 8192

cookies = {}
csrf = None


def call(method, path, body=None, form=None, expect=None, use_csrf=True):
    url = BASE + path
    headers = {}
    data = None
    if form is not None:
        boundary = "----smoke"
        parts = []
        for k, (fn, content, ct) in form.items():
            parts.append(
                f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"; '
                f'filename="{fn}"\r\nContent-Type: {ct}\r\n\r\n'.encode() + content
                + b"\r\n")
        data = b"".join(parts) + f"--{boundary}--\r\n".encode()
        headers["Content-Type"] = f"multipart/form-data; boundary={boundary}"
    elif body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"

    if cookies:
        headers["Cookie"] = "; ".join(f"{k}={v}" for k, v in cookies.items())
    if csrf and use_csrf and method != "GET":
        headers["X-CSRF-Token"] = csrf

    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req) as r:
            for h in r.headers.get_all("Set-Cookie") or []:
                k, _, v = h.partition("=")
                cookies[k] = v.split(";")[0]
            raw = r.read()
            status = r.status
    except urllib.error.HTTPError as e:
        raw, status = e.read(), e.code

    if expect is not None and status != expect:
        print(f"  FAIL {method} {path} -> {status} (want {expect}): {raw[:200]}")
        sys.exit(1)
    try:
        return status, json.loads(raw)
    except Exception:
        return status, raw


ok = lambda m: print(f"  PASS {m}")

code = open("/tmp/invite_code").read().strip()

print("live smoke test")
s, cfg = call("GET", "/api/config", expect=200)
assert cfg["urlIngestionEnabled"] is False and cfg["billingActive"] is False
ok("config advertises no URL ingestion, no billing")

call("GET", "/api/jobs", expect=401)
call("POST", "/api/uploads", expect=401)
ok("anonymous refused on user surface")

call("POST", "/api/auth/register",
     body={"email": "beta@example.com", "password": PW,
           "invitation_code": "wrong-code"}, expect=400)
ok("bad invitation refused")

s, reg = call("POST", "/api/auth/register",
              body={"email": "beta@example.com", "password": PW,
                    "invitation_code": code}, expect=200)
call("POST", "/api/auth/verify-email",
     body={"token": reg["devVerificationToken"]}, expect=200)
ok("registered + verified via invitation")

call("POST", "/api/auth/register",
     body={"email": "beta@example.com", "password": PW,
           "invitation_code": code}, expect=400)
ok("invitation cannot be reused")

s, login = call("POST", "/api/auth/login",
                body={"email": "beta@example.com", "password": PW}, expect=200)
csrf = login["csrfToken"]
ok("signed in")

s, ent = call("GET", "/api/entitlements", expect=200)
assert ent["creditsRemaining"] == 50, ent
ok(f"credits from invitation: {ent['creditsRemaining']}")

# CSRF enforcement
saved, csrf = csrf, None
call("POST", "/api/uploads", form={"file": ("a.mp4", MP4, "video/mp4")},
     expect=403, use_csrf=False)
csrf = saved
ok("upload without CSRF refused")

call("POST", "/api/uploads",
     form={"file": ("x.exe", b"MZ\x90\x00" + b"\x00" * 60,
                    "application/x-msdownload")}, expect=400)
ok("non-video upload refused")

s, up = call("POST", "/api/uploads",
             form={"file": ("../../etc/passwd.mp4", MP4, "video/mp4")},
             expect=200)
assert "/" not in up["name"], up
ok(f"upload accepted, filename sanitised -> {up['name']}")

s, j1 = call("POST", "/api/process",
             body={"upload_id": up["uploadId"], "idempotency_key": "k1"},
             expect=200)
s, j2 = call("POST", "/api/process",
             body={"upload_id": up["uploadId"], "idempotency_key": "k1"},
             expect=200)
assert j1["job"]["id"] == j2["job"]["id"] and j2["created"] is False
ok(f"job created idempotently ({j1['creditsReserved']} credits reserved)")

s, ent2 = call("GET", "/api/entitlements", expect=200)
assert ent2["creditsHeld"] == j1["creditsReserved"]
ok(f"credits held while running: {ent2['creditsHeld']}")

job_id = j1["job"]["id"]
call("GET", f"/api/status/{job_id}", expect=200)
call("POST", f"/api/jobs/{job_id}/cancel", expect=200)
s, ent3 = call("GET", "/api/entitlements", expect=200)
assert ent3["creditsRemaining"] == 50 and ent3["creditsHeld"] == 0, ent3
ok("cancel returned the reserved credits in full")

for path in ["/videos/x/y.mp4", "/thumbnails/a.jpg"]:
    call("GET", path, expect=404)
call("POST", "/api/faceless/generate", body={}, expect=404)
call("POST", "/api/social/post", body={}, expect=404)
call("GET", "/gallery", expect=404)
ok("public mounts and out-of-scope routes closed")

s, page = call("GET", "/", expect=200)
assert b"openshorts" not in bytes(page).lower()
ok("served page carries no upstream identity")

print("\nall live checks passed")
