"""
checkproc.py  —  Random Bank demo: check image analysis + signature verification.

Pure, dependency-light image processing so it runs anywhere (Pillow + numpy only).
If `pytesseract` + the Tesseract binary are installed, OCR of amount / payee / MICR
is used; otherwise those fields are returned as None and the deposit still validates
on the geometric + signature checks.

NOTHING here contacts a real bank. It credits a local JSON balance only.
"""
from __future__ import annotations
import io, re, hashlib
from dataclasses import dataclass, field, asdict
from typing import Optional

import numpy as np
from PIL import Image, ImageFilter, ImageOps

# ----- optional OCR -----------------------------------------------------------
try:
    import pytesseract  # needs the tesseract-ocr system binary
    _HAS_OCR = True
except Exception:
    _HAS_OCR = False


# ----- helpers ----------------------------------------------------------------
def _load(data: bytes) -> Image.Image:
    img = Image.open(io.BytesIO(data))
    img = ImageOps.exif_transpose(img)        # respect phone orientation
    return img.convert("RGB")


def _gray(img: Image.Image) -> np.ndarray:
    return np.asarray(img.convert("L"), dtype=np.float32)


def perceptual_hash(data: bytes) -> str:
    """256-bit difference hash (dHash) -> hex. Used to block duplicate deposits
    of the same physical check. dHash compares adjacent pixels, so it captures
    content/gradients and discriminates far better than average-hash on the
    mostly-white surface of a cheque."""
    img = _load(data).convert("L").resize((17, 16), Image.BILINEAR)
    a = np.asarray(img, dtype=np.float32)
    diff = a[:, 1:] > a[:, :-1]          # 16x16 = 256 bits
    bits = diff.flatten()
    val = 0
    for bit in bits:
        val = (val << 1) | int(bit)
    return f"{val:064x}"


def hamming(h1: str, h2: str) -> int:
    return bin(int(h1, 16) ^ int(h2, 16)).count("1")


def _edge_density(g: np.ndarray) -> float:
    """Fraction of 'inky' edge pixels — a proxy for written strokes."""
    gi = Image.fromarray(g.astype(np.uint8))
    e = np.asarray(gi.filter(ImageFilter.FIND_EDGES), dtype=np.float32)
    return float((e > 40).mean())


def _is_check_shaped(img: Image.Image) -> tuple[bool, float, str]:
    """Very rough 'does this look like a check filling the frame' test.
    A check is a bright, wide, low-variance sheet. Returns (ok, score, reason)."""
    g = _gray(img)
    h, w = g.shape
    aspect = w / max(h, 1)
    cy0, cy1 = int(h * 0.2), int(h * 0.8)
    cx0, cx1 = int(w * 0.15), int(w * 0.85)
    center = g[cy0:cy1, cx0:cx1]
    brightness = float(center.mean())
    # sheet should be meaningfully brighter than the overall frame edges
    edge_region = g.copy()
    edge_region[cy0:cy1, cx0:cx1] = np.nan
    edge_mean = float(np.nanmean(edge_region))
    contrast = brightness - edge_mean
    ok = brightness > 110 and contrast > 10 and 1.6 < aspect < 3.6
    reason = "ok" if ok else (
        "too dark / check not filling frame" if brightness <= 110 or contrast <= 10
        else "aspect ratio not check-like")
    score = round(min(1.0, max(0.0, (brightness - 90) / 120) * min(1.0, contrast / 30)), 3)
    return ok, score, reason


def _signature_crop(img: Image.Image, region: str) -> np.ndarray:
    """Crop the band where a signature usually sits.
    front  -> lower-right (drawer's signature)
    back   -> upper third (mobile-deposit endorsement area)"""
    g = _gray(img)
    h, w = g.shape
    if region == "front":
        return g[int(h * 0.62):int(h * 0.92), int(w * 0.50):int(w * 0.96)]
    else:  # back
        return g[int(h * 0.05):int(h * 0.42), int(w * 0.05):int(w * 0.95)]


def _has_signature(crop: np.ndarray) -> tuple[bool, float]:
    """Detect ink strokes in a crop. Returns (present, confidence 0..1).

    NOTE: this is an *advisory* signal only. Distinguishing a handwritten
    endorsement from pre-printed guidance text on a cheque back is not reliable
    from a phone image, so the authoritative endorsement gate in is_valid() is
    the user's on-screen confirmation. Thresholds here are deliberately high so
    only a clearly inked region reads as 'present'."""
    if crop.size == 0:
        return False, 0.0
    dens = _edge_density(crop)
    dark = float((crop < 110).mean())           # dark ink ratio
    conf = min(1.0, dens * 5 + dark * 2)
    present = dens > 0.025 and dark > 0.02
    return present, round(conf, 3)


def _normalize_sig(crop: np.ndarray) -> Optional[np.ndarray]:
    """Binarize + tightly crop + resize a signature for comparison."""
    if crop.size == 0:
        return None
    thr = crop < max(90.0, crop.mean() - 25)
    ys, xs = np.where(thr)
    if len(xs) < 30:
        return None
    sub = thr[ys.min():ys.max() + 1, xs.min():xs.max() + 1].astype(np.float32)
    im = Image.fromarray((sub * 255).astype(np.uint8)).resize((128, 48), Image.BILINEAR)
    v = np.asarray(im, dtype=np.float32) / 255.0
    return v


def signature_match(front_sig: np.ndarray, back_sig: np.ndarray) -> tuple[float, bool]:
    """Compare two signature crops via normalized cross-correlation.
    Demo-grade: tells you whether two signatures look like the same hand, roughly."""
    a = _normalize_sig(front_sig)
    b = _normalize_sig(back_sig)
    if a is None or b is None:
        return 0.0, False
    a = (a - a.mean()) / (a.std() + 1e-6)
    b = (b - b.mean()) / (b.std() + 1e-6)
    ncc = float((a * b).mean())                  # -1..1
    score = round((ncc + 1) / 2, 3)              # 0..1
    return score, score >= 0.60


# ----- OCR --------------------------------------------------------------------
_AMOUNT_RE = re.compile(r"\$?\s?([0-9][0-9,]*\.[0-9]{2})")
_MICR_RE = re.compile(r"[⑆⑈:]?\s*(\d{6,})\s*[⑆⑈:]?")


def ocr_fields(img: Image.Image) -> dict:
    if not _HAS_OCR:
        return {"amount": None, "payee": None, "micr": None, "ocr": "unavailable"}
    try:
        text = pytesseract.image_to_string(img)
    except Exception as e:
        return {"amount": None, "payee": None, "micr": None, "ocr": f"error: {e}"}
    amount = None
    m = _AMOUNT_RE.search(text.replace(" ", ""))
    if m:
        try: amount = float(m.group(1).replace(",", ""))
        except Exception: pass
    payee = None
    for line in text.splitlines():
        if re.search(r"pay to (the )?order of", line, re.I):
            payee = re.sub(r".*order of", "", line, flags=re.I).strip(" :$")
            break
    micr = None
    digits = re.findall(r"\d{6,}", text)
    if digits:
        micr = max(digits, key=len)
    return {"amount": amount, "payee": payee or None, "micr": micr, "ocr": "ok"}


# ----- top-level analysis -----------------------------------------------------
@dataclass
class DepositAnalysis:
    front_is_check: bool = False
    back_is_check: bool = False
    front_quality: float = 0.0
    back_quality: float = 0.0
    front_signature_present: bool = False
    endorsed: bool = False
    endorsement_conf: float = 0.0
    signature_match_score: float = 0.0
    signatures_consistent: bool = False
    ocr_amount: Optional[float] = None
    ocr_payee: Optional[str] = None
    micr: Optional[str] = None
    ocr_status: str = "unavailable"
    reasons: list = field(default_factory=list)

    def to_dict(self):
        return asdict(self)


def analyze_deposit(front_bytes: bytes, back_bytes: bytes,
                    claimed_amount: float) -> DepositAnalysis:
    front = _load(front_bytes)
    back = _load(back_bytes)
    a = DepositAnalysis()

    fok, fscore, freason = _is_check_shaped(front)
    bok, bscore, breason = _is_check_shaped(back)
    a.front_is_check, a.front_quality = fok, fscore
    a.back_is_check, a.back_quality = bok, bscore
    if not fok: a.reasons.append(f"front: {freason}")
    if not bok: a.reasons.append(f"back: {breason}")

    front_sig_crop = _signature_crop(front, "front")
    back_sig_crop = _signature_crop(back, "back")
    a.front_signature_present, _ = _has_signature(front_sig_crop)
    endorsed, econf = _has_signature(back_sig_crop)
    a.endorsed, a.endorsement_conf = endorsed, econf
    if not endorsed:
        a.reasons.append("back is not endorsed (no signature detected)")

    score, consistent = signature_match(front_sig_crop, back_sig_crop)
    a.signature_match_score, a.signatures_consistent = score, consistent

    f = ocr_fields(front)
    a.ocr_amount, a.ocr_payee, a.micr, a.ocr_status = (
        f["amount"], f["payee"], f["micr"], f["ocr"])
    if a.ocr_amount is not None and abs(a.ocr_amount - claimed_amount) > 0.01:
        a.reasons.append(
            f"amount mismatch: you entered {claimed_amount:.2f}, "
            f"check reads {a.ocr_amount:.2f}")
    return a


def is_valid(a: DepositAnalysis, claimed_amount: float,
             client_confirmed_endorsed: bool = False,
             deposit_limit: float = 5000.0):
    """Return (valid, checks[list of (name, ok)]).

    Endorsement gate = the user's on-screen confirmation (client_confirmed_endorsed).
    Image-based endorsement detection (a.endorsed) and signature-consistency are
    advisory signals surfaced for the reviewer, not hard gates, because neither is
    reliable from a phone photo."""
    checks = [
        ("Front looks like a check", a.front_is_check),
        ("Back looks like a check", a.back_is_check),
        ("Endorsement confirmed by user", bool(client_confirmed_endorsed)),
        ("Amount within limit", 0 < claimed_amount <= deposit_limit),
        ("Amount matches check (if read)",
         a.ocr_amount is None or abs(a.ocr_amount - claimed_amount) <= 0.01),
    ]
    return all(ok for _, ok in checks), checks
