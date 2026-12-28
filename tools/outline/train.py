"""Teach one outline network on the .npz files made by scenes.py, in the current folder.

    python train.py A|B MINUTES THREADS   (A: the whole picture, B: the card up close)

Expects train0.npz to train9.npz and val.npz; needs PyTorch, which the scanner itself does not use.
"""

import glob
import sys
import time
import numpy as np
import torch
import torch.nn as nn
import torch.nn.functional as Fn

which, mins = sys.argv[1], float(sys.argv[2])
torch.set_num_threads(int(sys.argv[3]))
torch.manual_seed(0)


def cb(i, o, s=1, g=1):
    return nn.Sequential(nn.Conv2d(i, o, 3, s, 1, groups=g, bias=False), nn.BatchNorm2d(o), nn.ReLU(True))


class Res(nn.Module):
    def __init__(s, c):
        super().__init__()
        s.a = cb(c, c)
        s.b = nn.Sequential(nn.Conv2d(c, c, 3, 1, 1, bias=False), nn.BatchNorm2d(c))

    def forward(s, x):
        return Fn.relu(x + s.b(s.a(x)))


class Locate(nn.Module):  # 256x144 -> 4 corner maps 64x36, presence
    def __init__(s):
        super().__init__()
        s.e1 = nn.Sequential(cb(3, 12, 2), cb(12, 24, 2), Res(24))
        s.e2 = nn.Sequential(cb(24, 40, 2), Res(40))
        s.e3 = nn.Sequential(cb(40, 64, 2), Res(64), Res(64))
        s.e4 = nn.Sequential(cb(64, 80, 2), Res(80), Res(80))
        s.u3 = cb(80 + 64, 64)
        s.u2 = cb(64 + 40, 40)
        s.u1 = nn.Sequential(cb(40 + 24, 32), nn.Conv2d(32, 4, 1))
        s.p = nn.Linear(80, 1)
        s.up = nn.Upsample(scale_factor=2, mode="nearest")

    def forward(s, x):
        a = s.e1(x)
        b = s.e2(a)
        c = s.e3(b)
        d = s.e4(c[:, :, :, :])
        p = s.p(d.mean((2, 3)))
        y = s.u3(torch.cat((s.up(d)[:, :, : c.shape[2]], c), 1))
        y = s.u2(torch.cat((s.up(y)[:, :, : b.shape[2]], b), 1))
        return s.u1(torch.cat((s.up(y)[:, :, : a.shape[2]], a), 1)), p


class Refine(nn.Module):  # 144x200 -> 8 corner coordinates, is-card, is-right
    def __init__(s):
        super().__init__()
        s.f = nn.Sequential(
            cb(3, 16, 2),
            cb(16, 32, 2),
            Res(32),
            cb(32, 48, 2),
            Res(48),
            cb(48, 64, 2),
            Res(64),
            nn.Conv2d(64, 24, 1),
            nn.ReLU(True),
            nn.Flatten(),
        )
        s.h = nn.Sequential(nn.Linear(24 * 13 * 9, 96), nn.ReLU(True))
        s.c = nn.Linear(96, 8)
        s.q = nn.Linear(96, 2)
        nn.init.zeros_(s.c.weight)
        s.c.bias.data = torch.tensor([0.1154, 0.1154, 0.8846, 0.1154, 0.8846, 0.8846, 0.1154, 0.8846])

    def forward(s, x):
        h = s.h(s.f(x))
        return s.c(h), s.q(h)


def soft(m):
    B, C, H, W = m.shape
    p = m.flatten(2).softmax(-1).view(B, C, H, W)
    x = (torch.arange(W) + 0.5) / W
    y = (torch.arange(H) + 0.5) / H
    return torch.stack(((p.sum(2) * x).sum(-1), (p.sum(3) * y).sum(-1)), -1), p


def load(f):
    z = np.load(f)
    k = ("A", "AT") if which == "A" else ("B", "BT")
    return torch.from_numpy(z[k[0]]).permute(0, 3, 1, 2).contiguous(), torch.from_numpy(z[k[1]])


def loss(net, x, t):
    x = x.float() / 255 - 0.5
    has = t[:, 0] > 0.5
    if which == "A":
        m, p = net(x)
        c, pr = soft(m)
        g = t[:, 1:].view(-1, 4, 2)
        H, W = m.shape[2:]
        X = (torch.arange(W) + 0.5)[None, None, None]
        Y = (torch.arange(H) + 0.5)[None, None, :, None]
        G = torch.exp(-(((X - g[..., 0, None, None] * W) ** 2 + (Y - g[..., 1, None, None] * H) ** 2) / 2))
        G = G / (G.sum((2, 3), keepdim=True) + 1e-6)
        ce = -(G * torch.log(pr + 1e-8)).sum((2, 3))[has].mean()
        d = (c - g)[has] * torch.tensor([1.0, 0.5625])
        err = d.norm(dim=-1).max(1)[0] / ((g[has][:, 1] - g[has][:, 0]) * torch.tensor([1.0, 0.5625])).norm(
            dim=-1
        )
        return (
            0.3 * ce
            + 30 * Fn.smooth_l1_loss(d, torch.zeros_like(d), beta=0.02)
            + 0.3 * Fn.binary_cross_entropy_with_logits(p[:, 0], t[:, 0]),
            err,
            ((p[:, 0] > 0) == has).float().mean(),
        )
    c, q = net(x)
    d = (c - t[:, 1:])[has].view(-1, 4, 2) * torch.tensor([1.3, 1.3 * 88 / 63])
    err = d.norm(dim=-1).max(1)[0]
    r = torch.zeros(len(t))
    r[has] = (err.detach() < 0.03).float()
    return (
        40 * Fn.smooth_l1_loss(d, torch.zeros_like(d), beta=0.01)
        + 0.3 * Fn.binary_cross_entropy_with_logits(q[:, 0], t[:, 0])
        + 0.15 * Fn.binary_cross_entropy_with_logits(q[:, 1], r),
        err,
        ((q[:, 0] > 0) == has).float().mean(),
    )


if __name__ == "__main__":
    net = (Locate if which == "A" else Refine)()
    print(sum(p.numel() for p in net.parameters()))
    lr = 3e-3
    opt = torch.optim.AdamW(net.parameters(), lr=lr, weight_decay=1e-4)
    t0 = time.time()
    vx, vt = load("val.npz")
    files = []
    X = T = None
    n = 0
    ep = 0
    bs = 64
    while True:
        fs = sorted(glob.glob("train[0-9].npz"))
        if len(fs) > len(files) and (time.time() - t0 < mins * 50 or not files):
            time.sleep(1 if files else 0)
            for f in fs:
                if f in files:
                    continue
                try:
                    x, t = load(f)
                except Exception:
                    break
                files.append(f)
                X = x if X is None else torch.cat((X, x))
                T = t if T is None else torch.cat((T, t))
        for i in torch.randperm(len(X))[:12800].split(bs):
            frac = min(1, (time.time() - t0) / 60 / mins)
            for g in opt.param_groups:
                g["lr"] = lr * (0.02 + 0.98 * 0.5 * (1 + np.cos(np.pi * frac)))
            x, t = X[i], T[i].clone()
            if torch.rand(1) < 0.5:  # mirror left to right
                x = x.flip(3)
                c = t[:, 1:].view(-1, 4, 2).clone()
                c[..., 0] = torch.where(t[:, :1] > 0.5, 1 - c[..., 0], c[..., 0])
                t[:, 1:] = c[:, [1, 0, 3, 2]].reshape(-1, 8)
            if torch.rand(1) < 0.2:
                x = x[:, torch.randperm(3)]
            l, _, _ = loss(net, x, t)
            opt.zero_grad()
            l.backward()
            nn.utils.clip_grad_norm_(net.parameters(), 2)
            opt.step()
            n += 1
            if frac >= 1:
                break
        ep += 1
        net.eval()
        with torch.no_grad():
            r = [loss(net, a, b) for a, b in zip(vx.split(200), vt.split(200))]
        net.train()
        e = torch.cat([a[1] for a in r])
        print(
            f"{time.time()-t0:.0f}s steps {n} files {len(files)} val median {e.median():.4f} p90 {e.quantile(.9):.4f} <3% {(e<.03).float().mean():.3f} <8% {(e<.08).float().mean():.3f} card {np.mean([float(a[2]) for a in r]):.3f}",
            flush=True,
        )
        torch.save(net.state_dict(), which + ".pt")
        if frac >= 1:
            break
