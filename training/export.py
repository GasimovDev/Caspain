"""
Turns a trained network into the file that the backend uses.

    python export.py photo|radar <trained.pt> <result.onnx> <name> [<setting>=<value> ...]

The settings are stored in the file, such as oil_from=0.7. At the end the file must give the same
answers as the network. Put the printed SHA-256 into CHECKSUMS in src/detection/network.py.
"""

from __future__ import annotations

import hashlib
import sys
from pathlib import Path
from typing import Sequence

import numpy as np
import onnx
import onnxruntime
import torch
from torch import nn


class Answers(nn.Module):
    """The network with chances from 0 to 1 instead of scores."""

    def __init__(self, network: nn.Module, photo: bool):
        super().__init__()
        self.network, self.photo = network, photo

    def forward(self, image: torch.Tensor) -> torch.Tensor:
        scores = self.network(image)
        return scores.softmax(1) if self.photo else scores.sigmoid()


def main(arguments: Sequence[str]) -> None:
    kind, trained, target, name, *settings = arguments
    sys.path.insert(0, str(Path(__file__).parent / ("photos" if kind == "photo" else "radar")))
    if kind == "photo":
        from model import KINDS, PhotoNet
        network, kinds, layers = PhotoNet([0.0] * 11, [1.0] * 11), KINDS, 11
        example = torch.rand(1, layers, 256, 256) * 0.1
    else:
        from model import RadarNet
        network, kinds, layers = RadarNet(), ("oil",), 2
        example = torch.randn(1, layers, 256, 256) * 3 - 22
    network.load_state_dict(torch.load(trained, weights_only=True))
    answers = Answers(network, kind == "photo").eval()
    torch.onnx.export(answers, (example,), target, input_names=["image"], output_names=["chance"], opset_version=17, dynamo=False,
                      dynamic_axes={"image": {2: "height", 3: "width"}, "chance": {2: "height", 3: "width"}})
    stored = onnx.load(target)
    for key, value in (("name", name), ("kinds", ",".join(kinds)), *(setting.split("=", 1) for setting in settings)):
        entry = stored.metadata_props.add()
        entry.key, entry.value = key, value
    onnx.save(stored, target)
    session = onnxruntime.InferenceSession(target, providers=["CPUExecutionProvider"])
    for shape in ((256, 256), (480, 320), (88, 640)):
        image = example[:, :, :1, :1] + torch.randn(1, layers, *shape).abs() * example.std()
        with torch.no_grad():
            apart = np.abs(session.run(None, {"image": image.numpy()})[0] - answers(image).numpy()).max()
        if apart > 1e-3:
            raise SystemExit(f"The file gives other answers than the network: {apart:.4f} apart at {shape}")
    data = Path(target).read_bytes()
    print(f"{target}: {len(data) / 1e6:.1f} MB, SHA-256 {hashlib.sha256(data).hexdigest()}")


if __name__ == "__main__":
    main(sys.argv[1:])
