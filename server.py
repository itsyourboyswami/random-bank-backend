"""
Random Bank — demo deposit backend (runs on your PC).

The Android app uploads the front + back check photos (and an optional, visible
verification selfie) here over your LAN. This server does the "heavy lifting":
geometric check detection, optional OCR, signature detection + rough matching,
duplicate blocking, and crediting a local JSON balance.

It is NOT a bank. No money, no external connections. For demonstration only.

Run:
    pip install -r requirements.txt
    python server.py              # listens on 0.0.0.0:8000
Then point the Android app at  http://<your-PC-LAN-IP>:8000
"""
from __future__ import annotations
import os, json, time, socket, datetime, uuid
from pathlib import Path

from fastapi import FastAPI, UploadFile, File, Form, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

import checkproc as cp

DATA = Path(__file__).parent / "data"
DATA.mkdir(exist_ok=True)
STATE_FILE = DATA / "state.json"
FLAGGED_DIR = DATA / "flagged_attempts"      # retained ONLY for flagged/fake checks
FLAGGED_DIR.mkdir(exist_ok=True)

DEPOSIT_LIMIT = 5000.0
DUP_HAMMING = 22         # <= this bit-distance (of 256) to a prior check = duplicate

app = FastAPI(title="Random Bank (demo)")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])


def load_state():
    if STATE_FILE.exists():
        return json.loads(STATE_FILE.read_text())
    return {"balance": 1240.50, "txns": [], "check_hashes": [], "flagged": []}

def save_state(s):
    STATE_FILE.write_text(json.dumps(s, indent=2))

def _now():
    return datetime.datetime.now().strftime("%b %d, %H:%M")


@app.get("/health")
def health():
    return {"ok": True, "service": "random-bank-demo", "ocr": cp._HAS_OCR,
            "time": time.time()}

@app.get("/balance")
def balance():
    s = load_state()
    return {"balance": round(s["balance"], 2), "txns": s["txns"][:20]}


@app.post("/deposit")
async def deposit(
    amount: float = Form(...),
    payee: str = Form(""),
    endorsed: bool = Form(False),            # user's on-screen confirmation
    front: UploadFile = File(...),
    back: UploadFile = File(...),
):
    front_bytes = await front.read()
    back_bytes = await back.read()
    if not front_bytes or not back_bytes:
        raise HTTPException(400, "front and back images are required")

    analysis = cp.analyze_deposit(front_bytes, back_bytes, amount)
    valid, checks = cp.is_valid(analysis, amount,
                                client_confirmed_endorsed=endorsed,
                                deposit_limit=DEPOSIT_LIMIT)

    s = load_state()

    # duplicate-check guard (perceptual hash of the front)
    fhash = cp.perceptual_hash(front_bytes)
    is_dup = any(cp.hamming(fhash, h) <= DUP_HAMMING for h in s["check_hashes"])
    checks.append(("Not a duplicate deposit", not is_dup))
    if is_dup:
        valid = False

    failed = [n for n, ok in checks if not ok]

    result = {
        "accepted": bool(valid),
        "amount": round(amount, 2),
        "checks": [{"name": n, "ok": bool(ok)} for n, ok in checks],
        "analysis": analysis.to_dict(),
        "flagged_recorded": False,
        "reference": None,
        "new_balance": round(s["balance"], 2),
    }

    if valid:
        # Clean, legitimate deposit: credit it and KEEP NO selfie.
        s["balance"] += amount
        ref = f"RB{int(time.time())%100000000:08d}"
        s["txns"].insert(0, {"t": "Mobile Check Deposit", "d": _now(),
                             "a": round(amount, 2), "ic": "📷", "ref": ref})
        s["check_hashes"].append(fhash)
        save_state(s)
        result["reference"] = ref
        result["new_balance"] = round(s["balance"], 2)
    else:
        # Flagged / fake / failed: retain the attempt for human review.
        case_id = "FLAG" + uuid.uuid4().hex[:8].upper()
        case_dir = FLAGGED_DIR / case_id
        case_dir.mkdir(exist_ok=True)
        (case_dir / "front.jpg").write_bytes(front_bytes)
        (case_dir / "back.jpg").write_bytes(back_bytes)
        record = {
            "case_id": case_id,
            "time": datetime.datetime.now().isoformat(timespec="seconds"),
            "amount": round(amount, 2),
            "payee": payee,
            "failed_checks": failed,
            "reasons": analysis.reasons,
            "duplicate": is_dup,
            "front": str(case_dir / "front.jpg"),
            "back": str(case_dir / "back.jpg"),
            "status": "needs_review",
        }
        (case_dir / "record.json").write_text(json.dumps(record, indent=2))
        s.setdefault("flagged", []).insert(0, record)
        save_state(s)
        result["flagged_recorded"] = True
        result["case_id"] = case_id

    return JSONResponse(result)


@app.get("/flagged")
def flagged():
    """Reviewable list of flagged deposit attempts (fake / failed checks)."""
    s = load_state()
    return {"count": len(s.get("flagged", [])), "flagged": s.get("flagged", [])}


def _lan_ip():
    try:
        sk = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sk.connect(("8.8.8.8", 80)); ip = sk.getsockname()[0]; sk.close(); return ip
    except Exception:
        return "127.0.0.1"


if __name__ == "__main__":
    import uvicorn
    ip = _lan_ip()
    print("=" * 56)
    print("  Random Bank demo backend")
    print(f"  On this PC point the phone to:  http://{ip}:8000")
    print(f"  Health check:                   http://{ip}:8000/health")
    print(f"  OCR available: {cp._HAS_OCR}")
    print("=" * 56)
    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("PORT", "8000")))
