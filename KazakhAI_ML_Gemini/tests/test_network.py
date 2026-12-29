"""Trained networks on the server. The networks here are tiny ones that we know the answers of."""

import hashlib

import numpy as np
import onnx
import pytest
from onnx import TensorProto, helper

from src.detection import network
from src.detection.network import MARGIN, PIECE, load, run


def make(path, kernel=None, **notes):
    """Writes a network with one input channel and two answers: the mean around each pixel, and one minus it."""
    size = kernel or 1
    nodes = [helper.make_node("AveragePool", ["image"], ["mean"], kernel_shape=[size, size], pads=[size // 2] * 4,
                              count_include_pad=0),
             helper.make_node("Sub", ["one", "mean"], ["rest"]), helper.make_node("Concat", ["mean", "rest"], ["chance"], axis=1)]
    image = helper.make_tensor_value_info("image", TensorProto.FLOAT, [1, 1, "height", "width"])
    chance = helper.make_tensor_value_info("chance", TensorProto.FLOAT, [1, 2, "height", "width"])
    graph = helper.make_graph(nodes, "tiny", [image], [chance], [helper.make_tensor("one", TensorProto.FLOAT, [1], [1.0])])
    model = helper.make_model(graph, opset_imports=[helper.make_opsetid("", 17)], ir_version=8)
    helper.set_model_props(model, {"name": "tiny-1", "kinds": "water,oil", **notes})
    onnx.save(model, path)
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.fixture
def tiny(tmp_path, monkeypatch):
    monkeypatch.setattr(network, "FOLDER", tmp_path)

    def one(**options):
        monkeypatch.setitem(network.CHECKSUMS, "tiny", make(tmp_path / "tiny.onnx", **options))
        load.cache_clear()
        return load("tiny")
    yield one
    load.cache_clear()


def test_a_network_says_what_it_is(tiny):
    found = tiny(threshold="0.7")
    assert found.name == "tiny-1" and found.kinds == ("water", "oil")
    assert found.notes["threshold"] == "0.7"


@pytest.mark.parametrize("damage", ["missing", "changed", "not a network", "not listed"])
def test_a_network_that_is_not_the_tested_one_is_not_used(tiny, tmp_path, monkeypatch, caplog, damage):
    assert tiny()
    file = tmp_path / "tiny.onnx"
    if damage == "missing":
        file.unlink()
    elif damage == "changed":
        file.write_bytes(file.read_bytes() + b"\0")
    elif damage == "not a network":
        file.write_bytes(b"hello")
        monkeypatch.setitem(network.CHECKSUMS, "tiny", hashlib.sha256(b"hello").hexdigest())
    else:
        monkeypatch.delitem(network.CHECKSUMS, "tiny")
    load.cache_clear()
    assert load("tiny") is None
    assert "tiny" in caplog.text


def test_without_the_program_that_runs_networks_there_are_none(tiny, monkeypatch):
    assert tiny()
    load.cache_clear()
    monkeypatch.setitem(__import__("sys").modules, "onnxruntime", None)
    assert load("tiny") is None


@pytest.mark.parametrize("height, width", [(PIECE, PIECE), (40, 90), (PIECE + 1, PIECE - 1), (2 * PIECE - 5, 700)])
def test_the_pieces_join_without_a_seam(tiny, height, width):
    net = tiny(kernel=2 * (MARGIN // 2) + 1)                    # looks as far as half the margin
    image = np.random.default_rng(1).random((1, height, width), dtype="float32")
    chance = run(net, image)
    filled = np.pad(image, [(0, 0), (0, -height % 8), (0, -width % 8)], mode="edge")
    whole = net.session.run(None, {"image": filled[None]})[0][0][:, :height, :width]
    assert chance.shape == (2, height, width) and chance.dtype == np.float32
    np.testing.assert_allclose(chance, whole, atol=1e-5)


def test_a_piece_without_any_data_is_not_looked_at(tiny, monkeypatch):
    net = tiny()
    asked = []
    real = network._answer
    monkeypatch.setattr(network, "_answer", lambda *given: asked.append(1) or real(*given))
    image = np.full((1, 1200, 1200), 0.25, dtype="float32")
    seen = np.zeros((1200, 1200), dtype=bool)
    seen[:100, :100] = True
    chance = run(net, image, seen)
    assert len(asked) == 1
    assert chance[0, 50, 50] == pytest.approx(0.25)
    assert np.isnan(chance[:, ~seen]).all()


def test_an_image_with_other_layers_is_refused(tiny):
    with pytest.raises(ValueError, match="layers"):
        run(tiny(), np.zeros((3, 100, 100), dtype="float32"))
