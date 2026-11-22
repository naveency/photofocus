"""Minimal BK-tree over 64-bit hashes with Hamming distance.

Lets near-dup candidate search scale better than O(n^2): each query returns only
the hashes within a small radius. Items are arbitrary payloads keyed by an int
hash; distance is popcount(a ^ b)."""

from __future__ import annotations


def hamming(a: int, b: int) -> int:
    return (a ^ b).bit_count()


class BKTree:
    def __init__(self):
        self._root = None  # (hash_int, payload, {dist: node})

    def add(self, h: int, payload) -> None:
        if self._root is None:
            self._root = [h, payload, {}]
            return
        node = self._root
        while True:
            d = hamming(h, node[0])
            child = node[2].get(d)
            if child is None:
                node[2][d] = [h, payload, {}]
                return
            node = child

    def find(self, h: int, radius: int):
        """Yield (distance, hash_int, payload) for every item within `radius`."""
        if self._root is None:
            return
        stack = [self._root]
        while stack:
            node = stack.pop()
            d = hamming(h, node[0])
            if d <= radius:
                yield d, node[0], node[1]
            lo, hi = d - radius, d + radius
            for dist, child in node[2].items():
                if lo <= dist <= hi:
                    stack.append(child)
