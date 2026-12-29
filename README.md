# Random Bank — PC backend (demo)

The "heavy lifting": check image analysis, optional OCR, signature detection,
duplicate blocking, and the flagged-attempt review store. Runs on your PC; the
Android app talks to it over your LAN.

**This is a demonstration. It is not a bank. No real money, accounts, or external
connections. It credits a number in a local JSON file.**

## Run it (Windows PowerShell)

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python server.py
```

On start it prints the address to point your phone at, e.g.:

```
On this PC point the phone to:  http://192.168.1.42:8000
```

Your PC and phone must be on the **same Wi-Fi/LAN**. If the phone can't connect,
allow Python through Windows Firewall for Private networks (it usually prompts the
first time).

Optional OCR: install the Tesseract binary
(<https://github.com/UB-Mannheim/tesseract/wiki>) and it will read the amount /
payee / MICR line. Without it the server still validates on the geometry +
endorsement + duplicate checks.

## Endpoints

| Method | Path       | What it does |
|--------|------------|--------------|
| GET    | `/health`  | liveness + whether OCR is available |
| GET    | `/balance` | current demo balance + recent transactions |
| POST   | `/deposit` | multipart: `amount`, `payee`, `endorsed`, `front`, `back` |
| GET    | `/flagged` | list of flagged attempts (fake / failed checks) for review |

## Validation (`checkproc.py`)

A deposit is accepted only if **all** of:

- front looks like a check (bright, wide sheet filling the frame)
- back looks like a check
- **endorsement confirmed by the user on the phone** (authoritative gate)
- amount within the $5,000 demo limit
- amount matches the check (only enforced when OCR actually read a number)
- not a duplicate of a previously deposited check (256-bit dHash, Hamming ≤ 22)

Advisory signals also returned for the reviewer (not hard gates, because they
aren't reliable from a phone photo): image-based endorsement detection, whether a
drawer signature is present on the front, and a rough front-vs-back signature
similarity score.

## Flagged attempts

- **Clean, accepted deposits:** credited to the demo balance; nothing is retained
  beyond the transaction and the check's dHash (for duplicate blocking).
- **Flagged / failed / fake checks:** the attempt is retained for review under
  `data/flagged_attempts/<CASE_ID>/` — `front.jpg`, `back.jpg`, and `record.json`
  (amount, time, failed checks, reasons). Also listed at `/flagged`.

So you get a reviewable record of attempts to pass a bad check without keeping
anything on legitimate deposits.
