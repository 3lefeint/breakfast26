"""The board model: one homography per camera (board millimetres to pixels) and the ring radii shared by all cameras.

Board coordinates: millimetres from the center, x to the right, y up; the wire between 20 and 1 lies 9 degrees clockwise from
the top. The model is stored as JSON (`calib_model.json`): `H` (camera -> 3x3, board to pixel), `radii` (the fitted rings) and
the `size` of the frames it was made for, and `plane_height`: how far (mm) the plane the model was fitted on (the wires) lies above the
board surface the point of a dart sits in.
"""
import json
import math
from pathlib import Path

import cv2
import numpy as np

from breakfast.dartboard import SEGMENT_ORDER

R_OUT = 170.0                       # outer edge of the double ring
ANGLES = (9, 99, 189, 279)          # wires 20|1, 6|10, 3|19, 11|14 on the outer double ring, clockwise from the top
FACE_R = 175.0                      # the board face for the empty-board check: the double ring and a few millimetres beyond
RING_R = (170.0, 162.0, 107.0, 99.0, 15.9, 6.35)
NOMINAL_RADII = {99.0: 99.0, 107.0: 107.0, 162.0: 162.0, 170.0: 170.0}   # triple in/out, double in/out
BASE_WIDTH = 800                    # picture width the pixel values of the detection were tuned at
PLANE_HEIGHT = 1.0                  # mm, the plane height of a new calibration until the darts give an estimate


def board_pt(r, deg):
    return (r * math.sin(math.radians(deg)), r * math.cos(math.radians(deg)))


class BoardModel:
    def __init__(self, homographies, radii=None, size=(800, 600), plane_height=PLANE_HEIGHT):
        """homographies: camera index -> 3x3 matrix, board millimetres to pixels. size: (width, height) of the pictures of every
        camera, or camera index -> (width, height). plane_height: mm of the calibrated plane above the board surface."""
        self.plane_height = float(plane_height)
        self.H = {int(c): np.array(h, dtype=np.float64) for c, h in homographies.items()}
        sizes = size if isinstance(size, dict) else {c: size for c in self.H}
        self.sizes = {int(c): (int(s[0]), int(s[1])) for c, s in sizes.items() if int(c) in self.H}
        self.inv = {c: np.linalg.inv(h) for c, h in self.H.items()}
        self.radii = dict(NOMINAL_RADII)
        self.radii.update({float(k): float(v) for k, v in (radii or {}).items()})
        self.cams = sorted(self.H)
        self.masks = {c: self._mask(c) for c in self.cams}
        self.faces = {c: self._face(c) for c in self.cams}

    @classmethod
    def from_file(cls, path):
        m = json.loads(Path(path).read_text())
        return cls.from_json(m)

    @classmethod
    def from_json(cls, m):
        return cls(m["H"], m.get("radii"), m.get("sizes") or m.get("size", (800, 600)), m.get("plane_height", PLANE_HEIGHT))

    def to_json(self, **extra):
        return {"H": {str(c): self.H[c].tolist() for c in self.cams}, "radii": {str(k): v for k, v in self.radii.items()},
                "sizes": {str(c): list(self.sizes[c]) for c in self.cams}, "size": list(self.sizes[self.cams[0]]),
                "plane_height": self.plane_height, **extra}

    def scale(self, cam):
        """How much wider the camera's picture is than the one the pixel values of the detection were tuned at (1.0 at 800 pixels)."""
        return self.sizes[cam][0] / BASE_WIDTH

    def resized(self, sizes):
        """The same model for pictures of other sizes (camera -> (width, height)): the pixels of every camera scaled with its
        picture, so a picture that was only made smaller (or bigger) keeps its fit."""
        H = {}
        for c in self.cams:
            w0, h0 = self.sizes[c]
            w1, h1 = sizes.get(c, (w0, h0))
            H[c] = np.diag([w1 / w0, h1 / h0, 1.0]) @ self.H[c]
        return BoardModel(H, self.radii, {c: sizes.get(c, self.sizes[c]) for c in self.cams}, self.plane_height)

    # ------------------------------------------------------------------ geometry

    def to_board(self, cam, x, y):
        v = self.inv[cam] @ np.array([x, y, 1.0])
        return v[0] / v[2], v[1] / v[2]

    def view_shift(self, cam, x, y):
        """How far (mm on the board, per mm of plane height) the point of a dart at pixel (x, y) lies from where the calibrated plane
        has it. Seen at an elevation e, a point on the board surface below the plane shows where the plane is cot(e) per mm closer to the
        camera, so it lies that far away from the camera. The local foreshortening tells both: a small circle on the board is an ellipse
        in the picture with axis ratio sin(e), its short axis along the view direction; the near side of a camera is the bottom of its
        picture."""
        a = np.array(self.to_board(cam, x, y))
        J = np.column_stack([np.array(self.to_board(cam, x + 1, y)) - a, np.array(self.to_board(cam, x, y + 1)) - a])
        _, s, vt = np.linalg.svd(np.linalg.inv(J))            # board -> picture: the smaller singular value is along the view
        r, v = s[1] / s[0], vt[1]
        if v @ (J @ np.array([0.0, 1.0])) > 0:                # away from the camera is picture up
            v = -v
        return v * math.sqrt(max(1.0 - r * r, 0.0)) / max(r, 1e-3)

    def dart_point(self, cam, x, y, height=None):
        """The board point (mm) of the tip of a dart at pixel (x, y): the point on the calibrated plane, moved for the plane height
        (`height`, mm; the model's own unless given). Rings and wires lie on the plane and use `to_board`."""
        h = self.plane_height if height is None else height
        a = self.to_board(cam, x, y)
        if not h:
            return a
        d = self.view_shift(cam, x, y)
        return a[0] + h * d[0], a[1] + h * d[1]

    def to_pixel(self, cam, x_mm, y_mm):
        v = self.H[cam] @ np.array([x_mm, y_mm, 1.0])
        return v[0] / v[2], v[1] / v[2]

    def pixel_cov(self, cam, tip, sigma_px=2.0):
        """Covariance on the board (mm^2) of a tip pixel: the pixel uncertainty carried through the transform."""
        x, y = tip
        base = np.array(self.to_board(cam, x, y))
        jx = np.array(self.to_board(cam, x + 1, y)) - base
        jy = np.array(self.to_board(cam, x, y + 1)) - base
        J = np.stack([jx, jy], axis=1)
        return (sigma_px ** 2) * J @ J.T

    def field(self, x_mm, y_mm):
        """The field at a point: `S20`, `D16`, `T19`, `25`, `50` or `0` (off the board), with the ring radii of this model."""
        radius = math.hypot(x_mm, y_mm)
        r = self.radii
        if radius > r[170.0]:
            return "0"
        if radius <= 6.35:
            return "50"
        if radius <= 15.9:
            return "25"
        number = SEGMENT_ORDER[int((math.degrees(math.atan2(x_mm, y_mm)) % 360 + 9) % 360 // 18)]
        if r[99.0] < radius <= r[107.0]:
            return f"T{number}"
        if radius > r[162.0]:
            return f"D{number}"
        return f"S{number}"

    def edge_distance(self, x_mm, y_mm):
        """Distance in mm from a point to the nearest field boundary (ring or wire): how safe the field is."""
        radius = math.hypot(x_mm, y_mm)
        d = min(abs(radius - r) for r in (self.radii[170.0], self.radii[162.0], self.radii[107.0], self.radii[99.0], 15.9, 6.35))
        if radius > 15.9:
            ang = (math.degrees(math.atan2(x_mm, y_mm)) - 9) % 18
            d = min(d, radius * math.sin(math.radians(min(ang, 18 - ang))))
        return d

    # ------------------------------------------------------------------ region of interest

    def _mask(self, cam, margin=25, up=130):
        """Where a dart can show up in the picture: the board circle projected, plus room above (the dart sticks out)."""
        w, h = self.sizes[cam]
        k = self.scale(cam)
        margin, up = int(margin * k), int(up * k)
        pts = np.array([self.to_pixel(cam, *board_pt(R_OUT, a)) for a in range(0, 360, 10)])
        x0 = max(0, int(pts[:, 0].min()) - margin)
        x1 = min(w, int(pts[:, 0].max()) + margin)
        y0 = max(0, int(pts[:, 1].min()) - up)
        y1 = min(h, int(pts[:, 1].max()) + margin)
        m = np.zeros((h, w), np.uint8)
        m[y0:y1, x0:x1] = 255
        return m

    def _face(self, cam, radius_mm=FACE_R):
        """The board face in the picture, a little beyond the double ring: where a dart that sticks in the board shows."""
        m = np.zeros((self.sizes[cam][1], self.sizes[cam][0]), np.uint8)
        return cv2.fillPoly(m, [self.outline(cam, radius_mm)], 255)

    def outline(self, cam, radius_mm=None):
        """Pixel polygon of a ring of the board, for drawing overlays."""
        r = radius_mm or R_OUT
        return np.array([self.to_pixel(cam, *board_pt(r, a)) for a in range(0, 360, 4)], np.int32)

    def draw(self, cam, frame):
        """The rings and wires of the model on a copy of the frame."""
        img = frame.copy()
        for r in (self.radii[170.0], self.radii[162.0], self.radii[107.0], self.radii[99.0], 15.9, 6.35):
            cv2.polylines(img, [self.outline(cam, r)], True, (0, 255, 255), 1, cv2.LINE_AA)
        for k in range(20):
            a = 9 + 18 * k
            p0 = self.to_pixel(cam, *board_pt(15.9, a))
            p1 = self.to_pixel(cam, *board_pt(self.radii[170.0], a))
            cv2.line(img, tuple(int(v) for v in p0), tuple(int(v) for v in p1), (0, 200, 0), 1, cv2.LINE_AA)
        return img
