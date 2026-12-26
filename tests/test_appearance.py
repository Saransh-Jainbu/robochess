import numpy as np

from robochess.vision.appearance import changed_squares, distance, follow_light, CHANGED_ABOVE


def crop(seed):
    rng = np.random.default_rng(seed)
    return np.kron(rng.integers(40, 200, (20, 20)).astype(np.uint8), np.ones((6, 6), np.uint8))   # 120x120


def test_same_pieces_with_noise_are_not_flagged():
    refs = {n: crop(i) for i, n in enumerate(["b1", "c1", "d1"])}
    rng = np.random.default_rng(1)
    now = {n: np.clip(c.astype(int) + rng.integers(-4, 5, c.shape), 0, 255).astype(np.uint8) for n, c in refs.items()}
    assert changed_squares(refs, now) == []


def test_swapped_pieces_are_flagged():
    refs = {"b1": crop(1), "c1": crop(2), "d1": crop(3)}
    now = {"b1": refs["c1"], "c1": refs["b1"], "d1": refs["d1"]}
    assert changed_squares(refs, now) == ["b1", "c1"]


def test_slow_lighting_change_is_followed_but_a_sudden_swap_is_not():
    base = {n: crop(i) for i, n in enumerate(["b1", "c1", "d1"])}
    refs = {n: c.copy() for n, c in base.items()}
    for step in range(1, 61):                                   # the light fades 0.5 grey levels per scan, 30 in all
        now = {n: np.clip(c.astype(int) - int(0.5 * step), 0, 255).astype(np.uint8) for n, c in base.items()}
        dist = {n: distance(now[n], refs[n]) for n in refs}
        assert all(d < CHANGED_ABOVE for d in dist.values()), (step, dist)
        follow_light(refs, now, dist)
    swapped = {"b1": now["c1"], "c1": now["b1"], "d1": now["d1"]}
    assert changed_squares(refs, swapped) == ["b1", "c1"]
