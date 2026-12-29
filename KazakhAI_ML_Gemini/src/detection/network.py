"""
Runs the trained networks. They are made in the folder `training` and stored next to this file.

Each file is only used if it is exactly the one that was tested. Without it, or without the
program that runs networks, `load` gives None, and the backend goes on without the network.
"""

from __future__ import annotations

import hashlib
import logging
import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, Iterator, Optional, Tuple

import numpy as np

logger = logging.getLogger("Networks")

FOLDER = Path(__file__).resolve().parent
# SHA-256 of the networks that may be used. What each one is good for is in training/README.md.
CHECKSUMS: Dict[str, str] = {
    "radar": "9894f828cc569ad04c3af5d9460919bf4c4574f01595da95f5ffa84d711450a4",
    "photo": "2c884a001a80ac5aa188dfd2d1652aa844ea0d91334e815bf50f286410b35d81",
}

PIECE = 480                 # pixels. A large image is worked through in pieces of this size
MARGIN = 80                 # at the edge of a piece the network lacks the surroundings, so this part is not used
MULTIPLE = 8                # the networks halve an image three times


@dataclass(frozen=True)
class Network:
    name: str                       # with its version, such as photo-net-1
    kinds: Tuple[str, ...]          # what its layers of answers mean
    notes: Dict[str, str]           # settings that belong to it, chosen on images it did not learn from
    session: Any


@lru_cache(maxsize=None)
def load(file_name: str) -> Optional[Network]:
    """The network in `<file_name>.onnx`, or None if it cannot be used. The log says why."""
    try:
        data = (FOLDER / f"{file_name}.onnx").read_bytes()
        if hashlib.sha256(data).hexdigest() != CHECKSUMS.get(file_name):
            raise ValueError("it is not the file that was tested")
        import onnxruntime
        options = onnxruntime.SessionOptions()
        options.intra_op_num_threads = min(4, os.cpu_count() or 1)
        options.enable_cpu_mem_arena = False    # otherwise it keeps the memory of the largest piece
        session = onnxruntime.InferenceSession(data, options, providers=["CPUExecutionProvider"])
        notes = dict(session.get_modelmeta().custom_metadata_map)
        return Network(notes.pop("name"), tuple(notes.pop("kinds").split(",")), notes, session)
    except Exception as exc:  # a network is an extra: nothing may stop because of it
        logger.warning(f"The network {file_name} is not used: {type(exc).__name__}: {str(exc)[:200]}")
        return None


def pieces(network: Network, image: Any, seen: Optional[np.ndarray] = None) -> Iterator[Tuple[slice, slice, np.ndarray]]:
    """What the network says about each pixel, piece by piece: rows, columns, and one layer from 0 to 1 for each kind.

    `image` has the layers first. It can be an array, or anything that gives a part of itself when it is asked
    for `image[:, rows, columns]`. Pieces without `seen` pixels are left out.
    """
    layers = network.session.get_inputs()[0].shape[1]
    if len(image.shape) != 3 or image.shape[0] != layers:
        raise ValueError(f"The network needs an image with {layers} layers.")
    height, width = image.shape[1:]
    for top, bottom in _steps(height):
        for first, last in _steps(width):
            if seen is not None and not seen[top:bottom, first:last].any():
                continue
            above, left = max(0, top - MARGIN), max(0, first - MARGIN)
            answer = _answer(network, image[:, above:bottom + MARGIN, left:last + MARGIN])
            yield (slice(top, bottom), slice(first, last),
                   answer[:, top - above:bottom - above, first - left:last - left])


def run(network: Network, image: np.ndarray, seen: Optional[np.ndarray] = None) -> np.ndarray:
    """The answers for a whole image. Pixels that are not `seen` get NaN, and must have a harmless value."""
    result = np.full((len(network.kinds), *image.shape[1:]), np.nan, dtype=np.float32)
    for rows, columns, answer in pieces(network, image, seen):
        result[:, rows, columns] = answer
    if seen is not None:
        result[:, ~seen] = np.nan
    return result


def _steps(length: int) -> Iterator[Tuple[int, int]]:
    """The parts of a side whose answers are used."""
    step = PIECE - 2 * MARGIN
    return ((start, min(start + step, length)) for start in range(0, length, step))


def _answer(network: Network, piece: np.ndarray) -> np.ndarray:
    height, width = piece.shape[1:]
    missing = [(0, 0), (0, -height % MULTIPLE), (0, -width % MULTIPLE)]
    whole = np.pad(piece, missing, mode="edge") if any(more for _, more in missing) else piece
    name = network.session.get_inputs()[0].name
    answer = network.session.run(None, {name: whole[None].astype(np.float32, copy=False)})[0][0]
    return answer[:, :height, :width]
