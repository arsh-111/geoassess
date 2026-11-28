"""umap_lite (approximate numpy UMAP) vs umap-learn on a small fixture (R-review-4).

umap_lite is a simplified approximation, so the embeddings are not compared point by point;
instead both must preserve local neighbourhoods about equally well: trustworthiness (Venna &
Kaski 2001, as in sklearn.manifold.trustworthiness; implemented in numpy here because
sklearn.manifold may be blocked by Application Control) and k-nearest-neighbour overlap.
umap-learn is a dev-only dependency (requirements-dev.txt), so the test skips without it.
"""

import numpy as np
import pytest

from sensorsense.analytics.umap_lite import UMAPLite

K = 10


def _ranks(X: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    d = np.sum((X[:, None, :] - X[None, :, :]) ** 2, axis=-1)
    np.fill_diagonal(d, np.inf)
    order = np.argsort(d, axis=1, kind="stable")
    ranks = np.empty_like(order)
    rows = np.arange(len(X))[:, None]
    ranks[rows, order] = np.arange(1, len(X) + 1)[None, :]
    return order, ranks


def trustworthiness(X: np.ndarray, Y: np.ndarray, k: int = K) -> float:
    """1 - 2 / (n k (2n - 3k - 1)) * sum_i sum_{j in N_k^Y(i) \\ N_k^X(i)} (r_X(i, j) - k)."""
    n = len(X)
    _, rank_x = _ranks(X)
    order_y, _ = _ranks(Y)
    nn_y = order_y[:, :k]
    r = np.take_along_axis(rank_x, nn_y, axis=1)
    penalty = np.sum(np.where(r > k, r - k, 0))
    return float(1.0 - 2.0 / (n * k * (2.0 * n - 3.0 * k - 1.0)) * penalty)


def knn_overlap(X: np.ndarray, Y: np.ndarray, k: int = K) -> float:
    ox, _ = _ranks(X)
    oy, _ = _ranks(Y)
    return float(np.mean([len(set(a[:k]) & set(b[:k])) / k for a, b in zip(ox, oy, strict=True)]))


@pytest.fixture(scope="module")
def fixture_data() -> np.ndarray:
    """Three Gaussian clusters and a noisy curve in 8-D (300 points)."""
    rng = np.random.default_rng(3)
    blobs = [rng.normal(c, 0.6, size=(70, 8)) for c in (0.0, 4.0, -4.0)]
    t = np.linspace(0, 3 * np.pi, 90)
    curve = np.c_[6 * np.cos(t), 6 * np.sin(t), t, rng.normal(0, 0.2, (90, 5))] + 8.0
    return np.vstack([*blobs, curve])


def test_trustworthiness_matches_definition_on_identity(fixture_data):
    assert trustworthiness(fixture_data, fixture_data) == pytest.approx(1.0)
    shuffled = np.random.default_rng(0).permutation(fixture_data)
    assert trustworthiness(fixture_data, shuffled) < 0.7


def test_umap_lite_preserves_neighbourhoods_like_umap_learn(fixture_data):
    umap = pytest.importorskip("umap")
    X = fixture_data
    lite = UMAPLite(n_neighbors=15, min_dist=0.1, random_state=0).fit(X).embedding_
    ref = umap.UMAP(n_neighbors=15, min_dist=0.1, random_state=0).fit_transform(X)
    t_lite, t_ref = trustworthiness(X, lite), trustworthiness(X, ref)
    o_lite, o_ref = knn_overlap(X, lite), knn_overlap(X, ref)
    print(f"trustworthiness lite {t_lite:.3f} umap-learn {t_ref:.3f}; "
          f"kNN overlap lite {o_lite:.3f} umap-learn {o_ref:.3f}")
    # measured on this fixture: trustworthiness lite 0.969 vs umap-learn 0.973, kNN overlap
    # 0.602 vs 0.610 (umap-learn 0.6.0)
    assert t_lite >= t_ref - 0.02
    assert o_lite >= o_ref - 0.05
    assert t_lite >= 0.95


def test_umap_lite_transform_places_reference_points_near_their_fit(fixture_data):
    X = fixture_data
    model = UMAPLite(n_neighbors=15, min_dist=0.1, random_state=0).fit(X)
    Y = model.transform(X)
    # a fitted point's transform lands in its own fitted neighbourhood (measured: kNN overlap
    # 0.86, trustworthiness 0.968, median displacement 0.09 on a 20 x 5 embedding)
    assert knn_overlap(model.embedding_, Y) >= 0.75
    assert trustworthiness(X, Y) >= 0.95
    assert np.median(np.linalg.norm(Y - model.embedding_, axis=1)) < 0.5
