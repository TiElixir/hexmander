"""Binary layout of GET /scenarios/{id}/arrays.

    uint32 LE   header length L (a multiple of 4)
    L bytes     UTF-8 JSON header, padded with spaces
    float32 LE  population of group 0 (n_hexes values), ..., group G-1, then nda_votes, then india_votes

The data starts at byte 4 + L, so it is 4-byte aligned and a Float32Array can view it directly.
"""

import json
from typing import Any

import numpy as np
from numpy.typing import NDArray

FORMAT = "hexmander-scenario-arrays"
VERSION = 1


def encode(
    groups: list[str],
    population: NDArray[np.float32],
    nda: NDArray[np.float32],
    india: NDArray[np.float32],
) -> bytes:
    n = len(nda)
    header: dict[str, Any] = {
        "format": FORMAT,
        "version": VERSION,
        "dtype": "float32",
        "byte_order": "little",
        "n_hexes": n,
        "groups": groups,
        "arrays": [{"name": "population", "group": g} for g in groups]
        + [{"name": "nda_votes"}, {"name": "india_votes"}],
    }
    text = json.dumps(header, separators=(",", ":")).encode()
    text += b" " * (-len(text) % 4)
    body = np.concatenate([population.reshape(-1), nda, india]).astype("<f4", copy=False)
    return len(text).to_bytes(4, "little") + text + body.tobytes()


def decode(blob: bytes) -> tuple[dict[str, Any], NDArray[np.float32]]:
    """(header, data) where data has shape (len(arrays), n_hexes)."""
    length = int.from_bytes(blob[:4], "little")
    header = json.loads(blob[4 : 4 + length])
    data = np.frombuffer(blob, dtype="<f4", offset=4 + length)
    return header, data.reshape(len(header["arrays"]), header["n_hexes"])
