"""Made-up webcam pictures (960x540) of cards with the true corners, to teach the outline networks.

    python scenes.py FIRST_SEED END_SEED OUTPUT.npz CARD_PICTURES_FOLDER

CARD_PICTURES_FOLDER holds upright card pictures as .jpg (Scryfall's "normal" size). They are not included here.
"""

import glob
import os
import sys
import cv2
import numpy as np
from concurrent.futures import ProcessPoolExecutor

W, H = 960, 540
F = sorted(glob.glob(os.path.join(sys.argv[4], "*.jpg")) if len(sys.argv) > 4 else [])


def card(rng):
    im = cv2.imread(F[rng.integers(len(F))])
    r = rng.random()
    if r < 0.12:  # recolour the border: white, silver, gold, odd
        b = int(im.shape[1] * rng.uniform(0.035, 0.055))
        c = im.copy()
        im[:] = [[235, 240, 240], [165, 165, 160], [90, 170, 200], rng.integers(0, 255, 3)][rng.integers(4)]
        im[b:-b, b:-b] = c[b:-b, b:-b]
    return im


def texture(rng, h=H, w=W):
    k = rng.integers(6)
    if k == 0:
        b = np.full(
            (h, w, 3), rng.integers(5, 250, 3) if rng.random() < 0.5 else rng.integers(5, 245), np.uint8
        )
    elif k == 1:
        sx, sy = rng.uniform(2, 200, 2)
        g = rng.normal(0, 1, (int(h / sy) + 2, int(w / sx) + 2)).astype(np.float32)
        g = cv2.resize(g, (w, h), interpolation=cv2.INTER_CUBIC)
        b = np.clip(rng.integers(10, 230, 3) + g[..., None] * rng.uniform(3, 25), 0, 255).astype(np.uint8)
    elif k in (2, 3):
        o = cv2.imread(F[rng.integers(len(F))])[80:370, 45:445]
        b = cv2.GaussianBlur(
            cv2.resize(o, (w, h), interpolation=cv2.INTER_CUBIC), (0, 0), float(rng.uniform(0.6, 8))
        )
        if rng.random() < 0.5:
            b = cv2.convertScaleAbs(b, alpha=rng.uniform(0.3, 1), beta=rng.uniform(0, 60))
    elif k == 4:  # clutter
        b = np.full((h, w, 3), rng.integers(10, 240, 3), np.uint8)
        for _ in range(rng.integers(3, 16)):
            c = tuple(int(v) for v in rng.integers(0, 255, 3))
            p = rng.uniform(-0.1, 1.1, 2) * [w, h]
            box = cv2.boxPoints(
                (
                    (float(p[0]), float(p[1])),
                    (float(rng.uniform(20, 500)), float(rng.uniform(5, 350))),
                    float(rng.uniform(-90, 90)),
                )
            )
            (
                cv2.fillPoly(b, [np.int32(box)], c)
                if rng.random() < 0.75
                else cv2.ellipse(
                    b,
                    (int(p[0]), int(p[1])),
                    (int(rng.integers(10, 200)), int(rng.integers(10, 200))),
                    0,
                    0,
                    360,
                    c,
                    -1 if rng.random() < 0.6 else 3,
                )
            )
        b = cv2.GaussianBlur(b, (0, 0), float(rng.uniform(0.5, 12)))
    else:  # planks, cloth
        b = np.full((h, w, 3), rng.integers(20, 220, 3), np.uint8)
        st = int(rng.integers(6, 150))
        for x in range(0, w, st):
            b[:, x : x + int(rng.integers(1, 4))] = rng.integers(0, 220)
        if rng.random() < 0.5:
            b = cv2.resize(cv2.rotate(b, cv2.ROTATE_90_CLOCKWISE), (w, h))
    return b


def quad(rng, cen, h, a, j):
    w = h * 63 / 88
    a = np.deg2rad(a)
    q = np.array([[-w / 2, -h / 2], [w / 2, -h / 2], [w / 2, h / 2], [-w / 2, h / 2]]) @ np.array(
        [[np.cos(a), np.sin(a)], [-np.sin(a), np.cos(a)]]
    )
    # tilt towards the camera
    t = rng.normal(0, j, 2) / h
    z = 1 + q @ t
    return q / z[:, None] + cen


def shape(h, w, r):
    m = np.zeros((h, w), np.uint8)
    cv2.rectangle(m, (r, 0), (w - r - 1, h), 255, -1)
    cv2.rectangle(m, (0, r), (w, h - r - 1), 255, -1)
    for x in (r, w - r - 1):
        for y in (r, h - r - 1):
            cv2.circle(m, (x, y), r, 255, -1)
    return m


def comp(s, layer, a, op=1.0):
    if op < 1:
        a = cv2.convertScaleAbs(a, alpha=op)
    a = cv2.merge([a] * 3)
    return cv2.add(cv2.multiply(s, 255 - a, scale=1 / 255), cv2.multiply(layer, a, scale=1 / 255))


def shadow(s, a, rng):
    d = rng.integers(-7, 8, 2)
    k = int(rng.integers(2, 12)) * 2 + 1
    x = cv2.convertScaleAbs(
        cv2.blur(np.roll(a, (int(d[0]), int(d[1])), (0, 1)), (k, k)), alpha=rng.uniform(0, 0.55)
    )
    return cv2.multiply(s, cv2.merge([255 - x] * 3), scale=1 / 255)


def put(s, rng, im, q, sleeve):
    h, w = im.shape[:2]
    if sleeve:
        mx, my = rng.uniform(0.015, 0.05) * w, rng.uniform(0.01, 0.04) * h
        top = my + (rng.uniform(0, 0.06) * h if rng.random() < 0.3 else 0)
        M = cv2.getPerspectiveTransform(np.float32([[0, 0], [w, 0], [w, h], [0, h]]), np.float32(q))
        o = cv2.perspectiveTransform(
            np.float32([[[-mx, -top], [w + mx, -top], [w + mx, h + my], [-mx, h + my]]]), M
        )[0]
        a = np.zeros((H, W), np.uint8)
        cv2.fillPoly(a, [np.int32(o * 16)], 255, cv2.LINE_AA, 4)
        s = shadow(s, a, rng)
        s = comp(
            s,
            np.full_like(
                s,
                (
                    rng.integers(0, 255, 3).astype(np.uint8)
                    if rng.random() < 0.6
                    else np.uint8(rng.integers(0, 40))
                ),
            ),
            a,
            1.0 if rng.random() < 0.5 else rng.uniform(0.05, 0.4),
        )
        if rng.random() < 0.7:
            cv2.polylines(
                s,
                [np.int32(o * 16)],
                True,
                tuple(int(v) for v in rng.integers(100, 255) * np.ones(3)),
                1,
                cv2.LINE_AA,
                4,
            )
    M = cv2.getPerspectiveTransform(np.float32([[0, 0], [w, 0], [w, h], [0, h]]), np.float32(q))
    a = cv2.warpPerspective(shape(h, w, int(w * rng.uniform(0.03, 0.052))), M, (W, H), flags=cv2.INTER_AREA)
    L = cv2.warpPerspective(im, M, (W, H), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    s = shadow(s, a, rng)
    s = comp(s, L, a)
    if sleeve and rng.random() < 0.4:
        s = comp(s, np.full_like(s, 220), a, rng.uniform(0.03, 0.18))
    return s


def hands(s, rng, q):
    skin = np.array(
        [[120, 150, 205], [95, 125, 185], [60, 85, 140], [35, 50, 85], [150, 175, 225]][rng.integers(5)]
    ) * rng.uniform(0.8, 1.15)
    for _ in range(rng.integers(1, 5)):
        k = rng.integers(4)
        p0, p1 = q[k], q[(k + 1) % 4]
        L = np.linalg.norm(p1 - p0)
        t = rng.uniform(0.08, 0.92)
        p = p0 + (p1 - p0) * t
        n = p - q.mean(0)
        n /= np.linalg.norm(n)
        wd = rng.uniform(0.05, 0.13) * np.linalg.norm(q[3] - q[0])
        dirv = n + rng.normal(0, 0.35, 2)
        dirv /= np.linalg.norm(dirv)
        tip = p - n * rng.uniform(0.0, 0.14) * np.linalg.norm(q[3] - q[0])
        end = tip + dirv * rng.uniform(80, 500)
        a = np.zeros((H, W), np.uint8)
        cv2.line(a, tuple(int(v) for v in tip), tuple(int(v) for v in end), 255, max(4, int(wd)), cv2.LINE_AA)
        a = cv2.GaussianBlur(a, (0, 0), 1.2)
        lay = np.full_like(s, np.clip(skin * rng.uniform(0.85, 1.1), 0, 255).astype(np.uint8))
        s = shadow(s, a, rng)
        s = comp(s, lay, a)
    return s


def scene(seed):
    rng = np.random.default_rng(seed)
    s = texture(rng)
    neg = rng.random() < 0.1
    h = rng.uniform(190, 505)
    kind = rng.random()
    land = rng.random() < 0.1
    if land:
        h = min(h, 480)
    span = (h if not land else h * 0.72) * 0.52
    cen = np.array(
        [
            W / 2 + rng.normal(0, 90),
            np.clip(H / 2 + rng.normal(0, 45), min(span, H / 2), max(H - span, H / 2)),
        ]
    )
    ang = rng.normal(0, 6) if rng.random() < 0.8 else rng.uniform(-28, 28)
    if 0.35 <= kind < 0.6 and not neg:
        cen = np.array([W / 2 + rng.normal(0, 0.12 * h), cen[1]])
    if land:
        ang += 90 if rng.random() < 0.5 else -90
    q = quad(rng, cen, h, ang, 0.06 if rng.random() < 0.8 else 0.16)
    sl = rng.random() < 0.4
    if neg:
        for _ in range(rng.integers(0, 3)):  # part of a card, or a back-coloured box
            s = put(
                s,
                rng,
                card(rng),
                quad(
                    rng,
                    np.array(
                        [rng.choice([rng.uniform(-150, 20), rng.uniform(940, 1100)]), rng.uniform(0, H)]
                    ),
                    h,
                    ang,
                    0.05,
                ),
                False,
            )
        q = None
    else:
        if kind < 0.35:
            for _ in range(rng.integers(1, 6)):
                s = put(
                    s,
                    rng,
                    card(rng),
                    quad(
                        rng,
                        cen + rng.normal(0, 0.035 * h, 2),
                        h * rng.uniform(0.99, 1.01),
                        ang + rng.normal(0, 3),
                        0.02,
                    ),
                    sl,
                )
        elif kind < 0.6:
            r = np.deg2rad(ang)
            for m in rng.permutation([-2, -1, 1, 2]):
                dx = m * (h * 63 / 88) * rng.uniform(1.0, 1.3)
                s = put(
                    s,
                    rng,
                    card(rng),
                    quad(
                        rng,
                        cen + [dx * np.cos(r), dx * np.sin(r) + rng.normal(0, 15)],
                        h,
                        ang + rng.normal(0, 3),
                        0.02,
                    ),
                    sl,
                )
                if rng.random() < 0.35:
                    s = put(
                        s,
                        rng,
                        card(rng),
                        quad(
                            rng,
                            cen + [dx * np.cos(r), (h + rng.uniform(5, 40)) * rng.choice([-1, 1])],
                            h,
                            ang,
                            0.02,
                        ),
                        sl,
                    )
        s = put(s, rng, card(rng) if rng.random() > 0.1 else cv2.rotate(card(rng), cv2.ROTATE_180), q, sl)
        if rng.random() < 0.3:
            s = hands(s, rng, q)
    out = s.astype(np.float32)
    xx = np.linspace(-0.5, 0.5, W, dtype=np.float32)[None]
    yy = np.linspace(-0.5, 0.5, H, dtype=np.float32)[:, None]
    d = rng.uniform(0, 6.3)
    out *= (rng.uniform(0.35, 1.15) + (xx * np.cos(d) + yy * np.sin(d)) * rng.uniform(0, 0.7))[..., None]
    if q is not None and rng.random() < 0.2:  # foil rainbow
        ph = (xx * np.cos(d) + yy * np.sin(d)) * rng.uniform(10, 40)
        a = np.zeros((H, W), np.uint8)
        cv2.fillPoly(a, [np.int32(q)], 255)
        m = (a / 255 * rng.uniform(10, 55)).astype(np.float32)
        out += np.stack([np.sin(ph + c) * m for c in (0, 2.1, 4.2)], -1)
    for _ in range(rng.integers(0, 4)):
        gx, gy = rng.uniform(-0.4, 0.4), rng.uniform(-0.45, 0.45)
        sx, sy = rng.uniform(0.01, 0.12, 2)
        out += (rng.uniform(30, 230) * np.exp(-(((xx - gx) / sx) ** 2 + ((yy - gy) / sy) ** 2)))[..., None]
    out = out * rng.uniform(0.8, 1.2, 3).astype(np.float32) + rng.uniform(0, 25)
    out = 255 * np.clip(out / 255, 0, 1) ** rng.uniform(0.7, 1.5)
    if rng.random() < 0.8:
        out = cv2.GaussianBlur(out, (0, 0), float(rng.uniform(0.3, 1.9)))
    if rng.random() < 0.15:
        n = int(rng.integers(3, 10))
        k = np.zeros((n, n), np.float32)
        cv2.line(k, (0, int(rng.integers(n))), (n - 1, int(rng.integers(n))), 1)
        out = cv2.filter2D(out.astype(np.float32), -1, k / k.sum())
    cv2.setRNGSeed(int(seed))
    n = np.empty((H, W, 3), np.float32)
    cv2.randn(n, 0, float(rng.uniform(0.5, 6)))
    return np.clip(out + n, 0, 255).astype(np.uint8), q


CW, CH, M = 144, 200, 0.15


def order(q):
    c = q.mean(0)
    q = q[np.argsort(np.arctan2(q[:, 1] - c[1], q[:, 0] - c[0]))]
    return np.roll(q, -int(np.argmin(q.sum(1))), 0)


def portrait(q):
    s = np.linalg.norm(np.roll(q, -1, 0) - q, axis=1)
    return np.roll(q, -1, 0) if s[0] + s[2] > s[1] + s[3] else q


def crop_matrix(q):
    u = np.float32(
        [
            [M / (1 + 2 * M), M / (1 + 2 * M)],
            [1 - M / (1 + 2 * M), M / (1 + 2 * M)],
            [1 - M / (1 + 2 * M)] * 2,
            [M / (1 + 2 * M), 1 - M / (1 + 2 * M)],
        ]
    ) * [CW, CH]
    return cv2.getPerspectiveTransform(np.float32(q), np.float32(u))


def job(b):
    cv2.setNumThreads(1)
    A = []
    AT = []
    B = []
    BT = []
    for n in b:
        s, q = scene(n)
        rng = np.random.default_rng(n + 10**8)
        A.append(cv2.resize(s, (256, 144), interpolation=cv2.INTER_AREA))
        AT.append(
            np.full(9, 0, np.float32)
            if q is None
            else np.r_[1, (order(q) / [W, H]).ravel()].astype(np.float32)
        )
        for k in range(3):
            far = q is None or rng.random() < 0.12
            if q is None:
                g = quad(
                    rng,
                    np.array([rng.uniform(250, 710), rng.uniform(200, 340)]),
                    rng.uniform(190, 500),
                    rng.normal(0, 8),
                    0.05,
                )
            else:
                g = portrait(order(q))
                w = np.linalg.norm(g[1] - g[0])
                c = g.mean(0)
                if far:
                    g = (
                        (g - c) * rng.uniform(0.4, 1.6)
                        + c
                        + rng.uniform(0.4, 1.2) * w * np.array([np.cos(t := rng.uniform(0, 6.3)), np.sin(t)])
                    )
                else:
                    e = abs(rng.normal(0, 0.07)) if k else abs(rng.normal(0, 0.025))
                    g = (
                        (g - c) * (1 + rng.normal(0, e, 2))
                        + c
                        + rng.normal(0, e * w * 0.7, 2)
                        + rng.normal(0, e * w * 0.6, (4, 2))
                    )
            m = crop_matrix(g)
            B.append(cv2.warpPerspective(s, m, (CW, CH), flags=cv2.INTER_LINEAR))
            if far:
                BT.append(np.zeros(9, np.float32))
            else:
                BT.append(
                    np.r_[
                        1,
                        (cv2.perspectiveTransform(np.float32([portrait(order(q))]), m)[0] / [CW, CH]).ravel(),
                    ].astype(np.float32)
                )
    return np.array(A), np.array(AT), np.array(B), np.array(BT)


if __name__ == "__main__":
    a, b = int(sys.argv[1]), int(sys.argv[2])
    with ProcessPoolExecutor(4) as p:
        r = list(p.map(job, [range(i, min(i + 50, b)) for i in range(a, b, 50)]))
    np.savez(
        sys.argv[3], **{k: np.concatenate([x[i] for x in r]) for i, k in enumerate(("A", "AT", "B", "BT"))}
    )
