"""Exercise the public HTTP entry point of the local stack."""
import json
import re
import sys
import time
import uuid
from urllib.error import HTTPError
from urllib.request import Request, urlopen

BASE = sys.argv[1].rstrip("/") if len(sys.argv) > 1 else "http://localhost:8080"
API = "/api/v1"


def check(ok, message):
    if not ok:
        raise RuntimeError(message)


def fetch(path, body=None, html=False):
    data = None if body is None else json.dumps(body).encode()
    req = Request(BASE + path, data=data, headers={"Content-Type": "application/json"})
    try:
        with urlopen(req, timeout=20) as res:
            check(res.status == (202 if body else 200), f"{path}: HTTP {res.status}")
            return res.read().decode() if html else json.load(res)
    except HTTPError as exc:
        raise RuntimeError(f"{path}: HTTP {exc.code} {exc.read()[:512]!r}") from exc


def run(clean):
    name = "clean" if clean else "dirty"
    count = 150 if clean else 1600
    payload = {"request_id": "smoke-" + uuid.uuid4().hex,
               "config": {"seed": 42, "start_date": "2026-04-01", "days": 30,
                          "clean": clean, "voice_count": count, "sms_count": count}}
    runs = API + "/runs"
    rid = fetch(runs, payload)["run_id"]
    path = f"{runs}/{rid}"
    deadline = time.monotonic() + 240
    last = None
    while time.monotonic() < deadline:
        stages = fetch(path)["stages"]
        state = {s["stage"]: s["status"] for s in stages}
        if state != last:
            print(name, rid, state, flush=True)
            last = state
        check(not {"failed", "canceled"}.intersection(state.values()), str(stages))
        if all(state.get(key) == "succeeded" for key in ("generation", "mediation")):
            break
        time.sleep(1)
    else:
        raise TimeoutError(f"{name} run {rid}: {last}")

    check(any(r["run_id"] == rid for r in fetch(runs)["items"]), "missing run")
    files = fetch(path + "/manifest")["files"]
    counts = len(files), sum(f["records"] for f in files)
    check(counts == ((268, 300) if clean else (1109, 3232)), f"manifest: {counts}")
    directory = API + "/subscribers"
    numbers = {s["msisdn"] for s in fetch(directory)["items"]}
    check(len(numbers) == 10, "subscriber count")
    number = min(numbers)
    check(fetch(directory + "/" + number)["msisdn"] == number, "subscriber lookup")
    query = f"?month=2026-04&run_id={rid}"
    reports = API + "/udr"
    items = fetch(reports + query)["items"]
    check(len(items) == 10 and {u["msisdn"] for u in items} == numbers, "UDR list")
    for item in items:
        number = item["msisdn"]
        check(fetch(reports + "/" + number + query) == item, f"UDR mismatch: {number}")
    fields = ("source_record_count", "duplicates_skipped", "partial_records_merged",
              "late_records_included")
    totals = [sum(u[k] for u in items) for k in fields]
    totals.append(sum(u["voice"]["failed_attempts"] for u in items))
    expected = [299, 0, 0, 0, 0] if clean else [3202, 24, 12, 48, 160]
    check(totals == expected, f"{name}: {totals} != {expected}")
    print(f"{name} PASS run_id={rid} files/rows={counts} April={totals}")
    return reports + query, items


if __name__ == "__main__":
    page = fetch("/generation", html=True)
    asset = re.search(r'src="(/assets/[^"]+\.js)"', page)
    check(asset and fetch(asset[1], html=True).strip(), "missing Vue bundle")
    check(fetch("/health")["status"] == "ok", "health")
    first, clean_items = run(True)
    _, dirty_items = run(False)
    check(fetch(first)["items"] == clean_items, "clean changed after dirty")
    check(fetch(API + "/udr?month=2026-04")["items"] == dirty_items, "default run")
    print("SMOKE PASS")
