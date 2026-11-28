"""Approximate UMAP (after McInnes, Healy & Melville 2018) in numpy, for display embeddings.

Why not ``umap-learn``: its numba JIT compilation costs 60-80 s in every fresh process (the
compiled parallel functions are not cached), which dominates a behaviour assessment of a few
hundred windows. This is a *simplified approximation* of UMAP for small data (<= a few
thousand points), deterministic for a given ``random_state``. It is not the same algorithm as
umap-learn and does not reproduce its embeddings; ``tests/ml/test_umap_lite.py`` checks that
its neighbourhood preservation (trustworthiness, kNN overlap) is comparable to umap-learn.

Faithful to UMAP:
    - exact k-nearest neighbours (euclidean)
    - fuzzy simplicial set: per point rho = distance to the nearest neighbour and sigma from a
      binary search so that sum(exp(-(d - rho) / sigma)) = log2(k); symmetrised with the
      probabilistic t-conorm  A + A^T - A o A^T
    - low-dimensional curve 1 / (1 + a d^(2b)) with (a, b) fitted to ``min_dist`` (same
      recipe as umap-learn ``find_ab_params``)
    - attractive updates along edges sampled by weight, negative sampling (rate 5), gradient
      clip 4, linearly decaying learning rate
    - ``transform`` initialises new points at the membership-weighted mean of their k nearest
      fitted points (umap-learn's transform initialisation)

Differences from umap-learn:
    - initialisation: scaled PCA instead of the spectral (Laplacian eigenmap) embedding
    - optimisation: updates are batched per epoch and *averaged per point* (sum of gradients /
      number of edge and negative-sample touches) instead of sequential per-edge SGD, which
      changes the effective step size
    - 200 epochs (umap-learn uses 500 for small data) and no pruning of edges whose weight is
      below max / n_epochs
    - local_connectivity fixed at 1, and the sigma floor uses the *global* mean distance
      (umap-learn: per point)
    - ``transform`` keeps rho = nearest distance (umap-learn uses local_connectivity - 1 = 0,
      so a far-away new point is not pinned to membership 1) and applies deterministic
      membership-weighted attraction to all k neighbours plus random negative samples over 30
      epochs with learning rate 0.25, against the fixed fitted embedding
"""

from __future__ import annotations

import numpy as np
from scipy.optimize import curve_fit


def _find_ab(spread: float = 1.0, min_dist: float = 0.1) -> tuple[float, float]:
    x = np.linspace(0, spread * 3, 300)
    y = np.where(x < min_dist, 1.0, np.exp(-(x - min_dist) / spread))
    (a, b), _ = curve_fit(lambda d, a, b: 1.0 / (1.0 + a * d ** (2 * b)), x, y, p0=(1.6, 0.9))
    return float(a), float(b)


def _knn(X: np.ndarray, Y: np.ndarray, k: int, exclude_self: bool) -> tuple[np.ndarray, np.ndarray]:
    d2 = (np.sum(Y ** 2, 1)[:, None] + np.sum(X ** 2, 1)[None, :] - 2 * Y @ X.T)
    d = np.sqrt(np.clip(d2, 0, None))
    if exclude_self:
        np.fill_diagonal(d, np.inf)
    idx = np.argsort(d, axis=1)[:, :k]
    return idx, np.take_along_axis(d, idx, 1)


def _memberships(dist: np.ndarray, k: int) -> np.ndarray:
    target = np.log2(k)
    rho = dist[:, 0]
    lo = np.zeros(len(dist))
    hi = np.full(len(dist), np.inf)
    sigma = np.ones(len(dist))
    for _ in range(64):
        val = np.exp(-np.clip(dist - rho[:, None], 0, None) / sigma[:, None]).sum(1)
        big = val > target
        hi = np.where(big, sigma, hi)
        lo = np.where(big, lo, sigma)
        sigma = np.where(np.isinf(hi), sigma * 2, (lo + hi) / 2)
    mean_d = dist.mean()
    sigma = np.maximum(sigma, 1e-3 * mean_d)
    return np.exp(-np.clip(dist - rho[:, None], 0, None) / sigma[:, None])


def _attract(diff: np.ndarray, a: float, b: float) -> np.ndarray:
    """Attractive gradient coefficient -2ab d^(2(b-1)) / (1 + a d^(2b)) (d2 = squared dist)."""
    d2 = np.sum(diff ** 2, axis=1)
    safe = np.where(d2 > 0, d2, 1.0)
    pb = safe ** b                      # one fractional power: d2^(b-1) = d2^b / d2
    return np.where(d2 > 0, (-2 * a * b * pb / safe) / (1 + a * pb), 0.0)


def _repel(diff: np.ndarray, a: float, b: float) -> np.ndarray:
    """Repulsive gradient coefficient 2b / ((0.001 + d2) (1 + a d2^b))."""
    d2 = np.sum(diff ** 2, axis=1)
    return (2 * b) / ((0.001 + d2) * (1 + a * d2 ** b))


class UMAPLite:
    def __init__(self, n_neighbors: int = 15, min_dist: float = 0.1, n_epochs: int = 200,
                 negative_sample_rate: int = 5, random_state: int = 0):
        self.k = n_neighbors
        self.min_dist = min_dist
        self.n_epochs = n_epochs
        self.neg = negative_sample_rate
        self.seed = random_state
        self.a, self.b = _find_ab(1.0, min_dist)

    def fit(self, X: np.ndarray) -> UMAPLite:
        X = np.asarray(X, dtype=float)
        n = len(X)
        k = max(2, min(self.k, n - 1))
        idx, dist = _knn(X, X, k, exclude_self=True)
        w = _memberships(dist, k)
        A = np.zeros((n, n))
        A[np.repeat(np.arange(n), k), idx.ravel()] = w.ravel()
        G = A + A.T - A * A.T
        heads, tails = np.nonzero(np.triu(G, 1))
        weights = G[heads, tails]
        rng = np.random.default_rng(self.seed)

        # initialisation: PCA scaled to [-10, 10] (+ tiny jitter to break ties)
        Xc = X - X.mean(0)
        _, _, vt = np.linalg.svd(Xc, full_matrices=False)
        Y = Xc @ vt[:2].T if vt.shape[0] >= 2 else np.c_[Xc @ vt[:1].T, np.zeros(n)]
        Y = 10 * Y / (np.abs(Y).max() or 1.0) + rng.normal(0, 1e-4, Y.shape)

        probs = weights / weights.max()
        for epoch in range(self.n_epochs):
            alpha = 1.0 - epoch / self.n_epochs
            take = rng.random(len(probs)) < probs
            h, t = heads[take], tails[take]
            diff = Y[h] - Y[t]
            att = _attract(diff, self.a, self.b)
            g = np.clip(att[:, None] * diff, -4, 4) * alpha
            upd = np.zeros_like(Y)
            np.add.at(upd, h, g)
            np.add.at(upd, t, -g)
            hn = np.repeat(h, self.neg)
            tn = rng.integers(0, n, len(hn))
            diff = Y[hn] - Y[tn]
            rep = _repel(diff, self.a, self.b)
            gr = np.clip(rep[:, None] * diff, -4, 4) * alpha
            gr[hn == tn] = 0.0
            np.add.at(upd, hn, gr)
            Y = Y + upd / np.maximum(np.bincount(np.r_[h, t, hn], minlength=n), 1)[:, None]
        self.X_, self.embedding_ = X, Y
        return self

    # ------------------------------------------------------------------ fitted state
    def to_state(self) -> tuple[dict, dict[str, np.ndarray]]:
        """Training state (JSON-safe meta, numeric arrays): everything ``transform`` needs."""
        meta = {"n_neighbors": int(self.k), "min_dist": float(self.min_dist),
                "n_epochs": int(self.n_epochs), "negative_sample_rate": int(self.neg),
                "random_state": int(self.seed), "a": float(self.a), "b": float(self.b)}
        return meta, {"X": np.asarray(self.X_, dtype=float),
                      "embedding": np.asarray(self.embedding_, dtype=float)}

    @classmethod
    def from_state(cls, meta: dict, arrays: dict[str, np.ndarray]) -> UMAPLite:
        """Inverse of ``to_state`` (no refit; a, b restored exactly)."""
        obj = cls.__new__(cls)
        obj.k = int(meta["n_neighbors"])
        obj.min_dist = float(meta["min_dist"])
        obj.n_epochs = int(meta["n_epochs"])
        obj.neg = int(meta["negative_sample_rate"])
        obj.seed = int(meta["random_state"])
        obj.a, obj.b = float(meta["a"]), float(meta["b"])
        obj.X_ = np.asarray(arrays["X"], dtype=float)
        obj.embedding_ = np.asarray(arrays["embedding"], dtype=float)
        return obj

    def transform(self, Xn: np.ndarray, n_epochs: int = 30) -> np.ndarray:
        Xn = np.asarray(Xn, dtype=float)
        k = max(2, min(self.k, len(self.X_) - 1))
        idx, dist = _knn(self.X_, Xn, k, exclude_self=False)
        w = _memberships(dist, k)
        w = w / np.clip(w.sum(1, keepdims=True), 1e-12, None)
        Y = np.einsum("ij,ijk->ik", w, self.embedding_[idx])
        rng = np.random.default_rng(self.seed + 1)
        m = len(self.embedding_)
        for epoch in range(n_epochs):
            alpha = 0.25 * (1.0 - epoch / n_epochs)
            diff = Y[:, None, :] - self.embedding_[idx]
            d2 = np.sum(diff ** 2, -1)
            safe = np.where(d2 > 0, d2, 1.0)
            att = np.where(d2 > 0, (-2 * self.a * self.b * safe ** (self.b - 1))
                           / (1 + self.a * safe ** self.b), 0.0)
            g = np.clip(att[..., None] * diff, -4, 4) * w[..., None]
            neg = rng.integers(0, m, (len(Y), self.neg))
            diffn = Y[:, None, :] - self.embedding_[neg]
            d2n = np.sum(diffn ** 2, -1)
            rep = (2 * self.b) / ((0.001 + d2n) * (1 + self.a * d2n ** self.b))
            gr = np.clip(rep[..., None] * diffn, -4, 4) / self.neg
            Y = Y + alpha * (g.sum(1) + gr.sum(1))
        return Y
