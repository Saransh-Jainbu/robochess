"""Automatic board calibration from the wrist-camera photo.

The TMflow vision job always photographs from the same saved arm pose, so for points on the
table plane, image pixel -> robot XY is one fixed homography. We learn it once from a photo of a
board whose square positions are known (--make-reference); afterwards every session is:

    photo -> find_board() -> pixel centre of all 64 squares -> homography -> robot XY
          -> fit a1 / h1 / a8 / seam -> board.yaml

    python3 -m robochess.auto_calibrate                  # dry run on captures/latest.jpg
    python3 -m robochess.auto_calibrate --write          # update config/board.yaml
    python3 -m robochess.auto_calibrate --make-reference PHOTO   # (re)learn from known board.yaml
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

import cv2
import numpy as np

from .core.board_geometry import BoardGeometry
from .vision.board_finder import BoardNotFound, find_board
from .vision.plate_finder import find_plates

PKG = Path(__file__).resolve().parents[1]
BOARD_YAML = PKG / "config" / "board.yaml"
REFERENCE = PKG / "config" / "camera_reference.json"
REPO = Path(__file__).resolve().parents[4]
DEFAULT_IMAGE = REPO / "captures" / "latest.jpg"
PLATE_REACH_MM = (250.0, 720.0)   # distance from the robot base the gripper can serve (TM5-900 reach 900 mm)
PLATE_FAR_MM = 60.0       # a plate that appears further away than this is probably a false circle (plates removed): ask first
PLATE_MOVE_MM = 6.0       # re-save a plate only when it moved more than the Hough fit's noise
SIZE_TOLERANCE = 0.03      # square size in pixels may differ this much before we say the camera moved


def PLATE_R_MM_OK(r: float) -> bool:
    from .vision.plate_finder import PLATE_R_MM
    return PLATE_R_MM[0] <= r <= PLATE_R_MM[1]


def _px_centres(image_path: Path):
    img = cv2.imread(str(image_path))
    if img is None:
        raise SystemExit(f"cannot read image {image_path}")
    fit = find_board(img)
    return fit, fit.centres_px().reshape(-1, 2)          # index = file*8 + rank


def _robot_centres(geo: BoardGeometry) -> np.ndarray:
    # same ordering as _px_centres: file*8 + rank
    return np.array([geo.square_center(f + 8 * r)[:2] for f in range(8) for r in range(8)])


def make_reference(photo: Path, seam_mm: float) -> None:
    geo = BoardGeometry.from_yaml(BOARD_YAML)
    geo.seam_mm = seam_mm
    fit, px = _px_centres(photo)
    robot = _robot_centres(geo)
    H, _ = cv2.findHomography(px, robot, 0)
    res = np.linalg.norm(cv2.perspectiveTransform(px[None].astype(np.float64), H)[0] - robot, axis=1)
    REFERENCE.write_text(json.dumps({
        "photo": photo.name, "square_px": fit.square_px, "image_size": [2592, 1944],
        "H_px_to_robot": H.tolist(), "seam_mm": seam_mm,
        "note": "robot XY (mm) of every pixel on the table plane, learned from board.yaml"}, indent=2))
    print(f"reference saved: square {fit.square_px:.1f}px, residual mean {res.mean():.2f} mm max {res.max():.2f} mm")


def analyse(image: Path, annotate: Path | None = None) -> dict:
    """Find the board and plates in a photo. Pure analysis (nothing is written).

    Returns {ok, error, board:{a1,h1,a8,seam_mm,square_mm,shift_mm,rot_deg,resid_mm,corners,rms_px},
             plates:{graveyard|reserve:{xy,r_mm,saved,moved_mm}}, text:[...]}"""
    ref = json.loads(REFERENCE.read_text())
    out = {"ok": False, "error": None, "board": None, "plates": {}, "text": []}
    img = cv2.imread(str(image))
    if img is None:
        out["error"] = f"cannot read image {image}"
        return out
    try:
        fit = find_board(img)
    except BoardNotFound as e:
        out["error"] = f"Board not found ({e}). Check the board is fully in view and nothing covers it."
        return out
    px = fit.centres_px().reshape(-1, 2)
    dev = abs(fit.square_px / ref["square_px"] - 1)
    out["text"].append(f"board found: {fit.n_corners} corners, rms {fit.rms_px:.2f}px, square {fit.square_px:.1f}px, "
                       f"seam {fit.seam_gap:.3f} sq, white at image {fit.white_side}")
    if dev > SIZE_TOLERANCE:
        out["error"] = (f"Square size is {dev*100:.1f}% off the reference: the photo pose changed "
                        f"(re-teach the TMflow vision position, then --make-reference).")
        return out

    H = np.array(ref["H_px_to_robot"])
    xy = cv2.perspectiveTransform(px[None].astype(np.float64), H)[0]          # (64, 2), file*8+rank
    rows, rhs = [], []                                   # centre = a1 + f*F + r*R + (r>=4)*S
    for f in range(8):
        for r in range(8):
            rows.append([1, f, r, 1.0 if r >= 4 else 0.0]); rhs.append(xy[f * 8 + r])
    A, B = np.array(rows, float), np.array(rhs)
    coef, *_ = np.linalg.lstsq(A, B, rcond=None)
    a1, F, R, S = coef
    resid = float(np.linalg.norm(A @ coef - B, axis=1).max())
    h1, a8 = a1 + 7 * F, a1 + 7 * R + S
    old = BoardGeometry.from_yaml(BOARD_YAML)
    shift = float(np.linalg.norm(np.array(old.a1[:2]) - a1))
    rot = float(np.degrees(np.arctan2(F[1], F[0]) - np.arctan2(old.h1[1] - old.a1[1], old.h1[0] - old.a1[0])))
    out["board"] = {"a1": a1.tolist(), "h1": h1.tolist(), "a8": a8.tolist(), "seam_mm": float(np.linalg.norm(S)),
                    "square_mm": float(np.linalg.norm(F)), "shift_mm": shift, "rot_deg": rot, "resid_mm": resid,
                    "corners": int(fit.n_corners), "rms_px": float(fit.rms_px)}
    out["text"].append(f"a1 ({a1[0]:.1f}, {a1[1]:.1f})  h1 ({h1[0]:.1f}, {h1[1]:.1f})  a8 ({a8[0]:.1f}, {a8[1]:.1f})  "
                       f"seam {out['board']['seam_mm']:.1f} mm  square {out['board']['square_mm']:.2f} mm")
    out["text"].append(f"moved since board.yaml: a1 by {shift:.1f} mm, rotated {rot:+.1f} deg; fit residual max {resid:.2f} mm")

    mm_px = float(np.linalg.norm(F)) / fit.square_px
    circles = [c for c in find_plates(img, H, px, fit.square_px, mm_px) if PLATE_R_MM_OK(c[2])]
    reach = [c for c in circles if PLATE_REACH_MM[0] <= np.hypot(c[0], c[1]) <= PLATE_REACH_MM[1]]
    if len(reach) < len(circles):
        out["text"].append("WARNING: a plate is outside the arm's reach and is ignored")
    circles = reach[:2]
    # which plate is the graveyard? keep each one's identity: pair the plates with the saved positions
    # so that the total distance moved is smallest (plates are free to be on any side)
    saved = {"graveyard": old.graveyard, "reserve": old.reserve}
    best = None
    if len(circles) == 2:
        for order in ((0, 1), (1, 0)):
            d = sum(np.hypot(circles[i][0] - saved[k][0], circles[i][1] - saved[k][1])
                    for i, k in zip(order, ("graveyard", "reserve")))
            best = (d, order) if best is None or d < best[0] else best
        pairs = list(zip(("graveyard", "reserve"), (circles[best[1][0]], circles[best[1][1]])))
    elif len(circles) == 1:                                   # give it to the saved spot it is nearest to
        k = min(saved, key=lambda n: np.hypot(circles[0][0] - saved[n][0], circles[0][1] - saved[n][1]))
        pairs = [(k, circles[0])]
    else:
        pairs = []
    for key, found in pairs:
        cur = getattr(old, key)
        out["plates"][key] = {"xy": [found[0], found[1]], "r_mm": found[2], "saved": list(cur[:2]),
                              "moved_mm": float(np.hypot(found[0] - cur[0], found[1] - cur[1]))}
        out["text"].append(f"{key} plate at ({found[0]:.1f}, {found[1]:.1f}) r {found[2]:.0f} mm "
                           f"(saved {cur[0]:.1f}, {cur[1]:.1f})")
    if len(out["plates"]) < 2:
        out["text"].append(f"WARNING: found {len(out['plates'])} of 2 plates - the saved position is kept for the rest")
    out["ok"] = True

    if annotate is not None:
        vis = img.copy()
        for q in px:
            cv2.circle(vis, (int(q[0]), int(q[1])), 7, (0, 255, 0), -1)
        Hinv = np.linalg.inv(H)
        for key, pl in out["plates"].items():
            c = Hinv @ np.array([pl["xy"][0], pl["xy"][1], 1.0])
            cv2.circle(vis, (int(c[0] / c[2]), int(c[1] / c[2])), int(pl["r_mm"] / mm_px), (0, 200, 255), 5)
            cv2.circle(vis, (int(c[0] / c[2]), int(c[1] / c[2])), 10, (0, 200, 255), -1)
        cv2.imwrite(str(annotate), cv2.resize(vis, None, fx=0.5, fy=0.5))
    return out


def apply(result: dict, reviewed: bool = False) -> list[str]:
    """Write a successful analyse() result into board.yaml (z values and everything else are kept)."""
    b, text, done = result["board"], BOARD_YAML.read_text(), []
    z = BoardGeometry.from_yaml(BOARD_YAML).a1[2]
    for key in ("a1", "h1", "a8"):
        p = b[key]
        text = re.sub(rf"^(\s*{key}:\s*)\[[^\]]*\]",
                      lambda m, p=p: f"{m.group(1)}[{p[0]:.1f}, {p[1]:.1f}, {z:.1f}]", text, count=1, flags=re.M)
    seam = b["seam_mm"]
    if re.search(r"^\s*seam_mm:", text, re.M):
        text = re.sub(r"^(\s*seam_mm:\s*)[-\d.]+", lambda m: f"{m.group(1)}{seam:.1f}", text, count=1, flags=re.M)
    else:
        text = re.sub(r"^(\s*a8:.*)$", lambda m: m.group(1) + f"\n  seam_mm: {seam:.1f}          # folding seam between ranks 4 and 5",
                      text, count=1, flags=re.M)
    both = len(result["plates"]) == 2                    # one circle alone could be anything (a bowl taken away, a shadow)
    for key, pl in result["plates"].items():
        if both and pl["moved_mm"] > PLATE_FAR_MM and not reviewed:     # at startup nobody has looked at the photo
            done.append(f"{key} plate looks {pl['moved_mm']:.0f} mm away - NOT saved; open Calibrate and check the photo")
        elif both and pl["moved_mm"] > PLATE_MOVE_MM:                # smaller differences are just the circle fit's noise
            zz = getattr(BoardGeometry.from_yaml(BOARD_YAML), key)[2]
            text = re.sub(rf"^(\s*{key}:\s*)\[[^\]]*\]",
                          lambda m, a=pl["xy"], c=zz: f"{m.group(1)}[{a[0]:.1f}, {a[1]:.1f}, {c:.1f}]",
                          text, count=1, flags=re.M)
            done.append(f"{key} plate moved {pl['moved_mm']:.0f} mm - saved")
    BOARD_YAML.write_text(text)
    return done


def calibrate(image: Path, write: bool) -> int:
    res = analyse(image)
    print("\n".join(res["text"]))
    if not res["ok"]:
        print("FAILED:", res["error"])
        return 1
    if not write:
        print("dry run - add --write to update board.yaml")
        return 0
    print("\n".join(apply(res)))
    print(f"written to {BOARD_YAML}. Verify with: ros2 run robochess hover_test (E-stop in hand, slow)")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("image", nargs="?", type=Path, default=DEFAULT_IMAGE)
    ap.add_argument("--write", action="store_true", help="update config/board.yaml")
    ap.add_argument("--make-reference", type=Path, metavar="PHOTO",
                    help="learn the pixel->robot mapping from PHOTO, taken while board.yaml is correct")
    ap.add_argument("--seam-mm", type=float, default=3.3, help="seam size used with --make-reference")
    a = ap.parse_args(argv)
    if a.make_reference:
        make_reference(a.make_reference, a.seam_mm)
        return 0
    return calibrate(a.image, a.write)


if __name__ == "__main__":
    sys.exit(main())
