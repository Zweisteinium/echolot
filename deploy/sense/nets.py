"""The audio models as ONNX Runtime runs them, with little memory (hear.py uses them).

- MAEST and EffNet are published as .onnx. MAEST's graph is written anew here: its attention goes through blocks that
  fit the processor's cache, where the published one takes 400 MB at once. Its weights stay in the file, mapped
  into memory, so they are not held twice, and several workers share them.
- The tempo networks and the moods are published for TensorFlow only (.pb). They are small: a chain of convolutions,
  and two matrices. Their weights are read here, TensorFlow is not needed.
"""

import mmap
import struct

import numpy as np
import onnxruntime

BATCH = 4  # pieces a network hears at once: more take more memory and are no faster
LAYERS, WIDTH, TOKENS = 12, 768, 1685  # MAEST's
PARTS = 8  # MAEST's widest step goes over the song in so many parts
TF_FLOAT = 1


# ---- Protocol Buffers, as much as the models' files need


def fields(data, at=0, end=None):
    """(number, value) of a message in data[at:end]. A value is a whole number, or where its bytes start and end."""

    def number(at):
        n = shift = 0
        while True:
            byte = data[at]
            at += 1
            n |= (byte & 127) << shift
            shift += 7
            if byte < 128:
                return n, at

    end = len(data) if end is None else end
    while at < end:
        key, at = number(at)
        if key & 7 == 0:
            value, at = number(at)
        else:
            size, at = number(at) if key & 7 == 2 else ({1: 8, 5: 4}[key & 7], at)
            value = (at, at + size)
            at += size
        yield key >> 3, value


def varint(n):
    out = bytearray()
    n &= (1 << 64) - 1
    while n > 127:
        out.append(n & 127 | 128)
        n >>= 7
    return bytes([*out, n])


def message(*parts):
    out = bytearray()
    for number, value in parts:
        if isinstance(value, float):
            out += varint(number << 3 | 5) + struct.pack("<f", value)
        elif isinstance(value, int):
            out += varint(number << 3) + varint(value)
        else:
            value = value.encode() if isinstance(value, str) else value
            out += varint(number << 3 | 2) + varint(len(value)) + value
    return bytes(out)


# ---- a network, written as ONNX


class Graph:
    """Operations and tensors by name. op() returns the name of what comes out."""

    def __init__(self):
        self.nodes, self.tensors, self.count = [], [], 0

    def const(self, value):
        value = np.asarray(value)
        whole = value.dtype.kind == "i"
        raw = value.astype("<i8" if whole else "<f4").tobytes()
        name = f"c{len(self.tensors)}"
        self.tensors.append(message(*((1, d) for d in value.shape), (2, 7 if whole else 1), (8, name), (9, raw)))
        return name

    def outside(self, file, shape, start, end):
        """A tensor that stays in a file beside the model."""
        name = f"c{len(self.tensors)}"
        where = {"location": file, "offset": str(start), "length": str(end - start)}
        entries = ((13, message((1, k), (2, v))) for k, v in where.items())
        self.tensors.append(message(*((1, d) for d in shape), (2, 1), (8, name), *entries, (14, 1)))
        return name

    def op(self, kind, *inputs, outputs=1, domain="", name=None, **attributes):
        names = [name or f"v{self.count + i}" for i in range(outputs)]
        self.count += outputs
        settings = []
        for key, value in attributes.items():
            if isinstance(value, float):
                settings.append(message((1, key), (2, value), (20, 1)))
            elif isinstance(value, int):
                settings.append(message((1, key), (3, value), (20, 2)))
            elif isinstance(value, str):
                settings.append(message((1, key), (4, value), (20, 3)))
            else:
                settings.append(message((1, key), *((8, x) for x in value), (20, 7)))
        wires = (*((1, i) for i in inputs), *((2, o) for o in names))
        self.nodes.append(message(*wires, (4, kind), *((5, s) for s in settings), (7, domain)))
        return names[0] if outputs == 1 else names

    def model(self, shape):
        """The finished model: from "in", of this shape, to "out"."""

        def value(name, dims):
            sizes = (message((1, d) if isinstance(d, int) else (2, d)) for d in dims)
            tensor = message((1, 1), (2, message(*((1, s) for s in sizes))))
            return message((1, name), (2, message((1, tensor))))

        body = (*((1, n) for n in self.nodes), (2, "graph"), *((5, t) for t in self.tensors))
        graph = message(*body, (11, value("in", shape)), (12, value("out", [shape[0], "styles"])))
        sets = ((8, message((1, name), (2, version))) for name, version in (("", 17), ("com.microsoft", 1)))
        return message((1, 8), (7, graph), *sets)


def session(model, folder=None):
    o = onnxruntime.SessionOptions()
    o.intra_op_num_threads = o.inter_op_num_threads = 1
    o.log_severity_level = 3
    # Memory goes back when it is free instead of into ONNX Runtime's reserve, and no weights are copied for a slightly
    # quicker start of each multiplication: together 350 MB of MAEST's, for no measurable time
    o.enable_cpu_mem_arena = o.enable_mem_pattern = False
    o.add_session_config_entry("session.disable_prepacking", "1")
    if folder:
        o.add_session_config_entry("session.model_external_initializers_file_folder_path", str(folder))
    return onnxruntime.InferenceSession(model, o, providers=["CPUExecutionProvider"])


# ---- MAEST


def tensors(data):
    """An .onnx file's tensors: name -> (shape, start, end)."""
    found = {}
    graph = next(value for number, value in fields(data) if number == 7)
    for number, value in fields(data, *graph):
        if number != 5:
            continue
        shape, name, raw = [], "", (0, 0)
        for key, v in fields(data, *value):
            if key == 1:
                shape.append(v)
            elif key == 8:
                name = bytes(data[slice(*v)]).decode()
            elif key == 9:
                raw = v
        found[name] = (shape, *raw)
    return found


def maest(path):
    """MAEST (a vision transformer over the mel spectrogram): 30 s of mel frames in, 400 styles out."""
    with open(path, "rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as data:
        g, held, made = Graph(), tensors(data), {}

        def w(name):
            if name in made:
                return made[name]
            shape, start, end = held[name]
            if end - start > 1 << 16:
                made[name] = g.outside(path.name, shape, start, end)
            else:
                made[name] = g.const(np.frombuffer(data[start:end], "<f4").reshape(shape))
            return made[name]

        def norm(x, name):
            return g.op("LayerNormalization", x, w(f"{name}.weight"), w(f"{name}.bias"), axis=-1, epsilon=1e-12)

        def dense(x, weight, bias):
            return g.op("Add", g.op("MatMul", x, w(weight)), w(bias))

        root = "audio_spectrogram_transformer"
        # The matrices have lost their names: in order, three a layer, and one that makes query, key and value at once
        plain = sorted((n for n in held if n.startswith("onnx::MatMul_")), key=lambda n: int(n.rpartition("_")[2]))
        triple = [n for n, (shape, *_) in held.items() if shape == [WIDTH, 3 * WIDTH]]
        if len(plain) != 3 * LAYERS or len(triple) != LAYERS:
            raise ValueError(f"{path.name} is not the MAEST this was written for")

        patches = f"{root}.embeddings.patch_embeddings.projection"
        x = g.op("Transpose", g.op("Unsqueeze", "in", g.const([1])), perm=[0, 1, 3, 2])
        x = g.op("Conv", x, w(f"{patches}.weight"), w(f"{patches}.bias"), strides=[10, 10], kernel_shape=[16, 16])
        x = g.op("Transpose", g.op("Reshape", x, g.const([0, WIDTH, -1])), perm=[0, 2, 1])
        marks = [w(f"/{root}/embeddings/Expand{n}_output_0") for n in ("", "_1")]
        x = g.op("Add", g.op("Concat", *marks, x, axis=1), w(f"{root}.embeddings.position_embeddings"))
        thirds = g.const([WIDTH] * 3)
        parts = g.const([TOKENS // PARTS + (i < TOKENS % PARTS) for i in range(PARTS)])
        for i in range(LAYERS):
            layer = f"{root}.encoder.layer.{i}"
            joined, wide, narrow = plain[3 * i : 3 * i + 3]
            both = g.op("MatMul", norm(x, f"{layer}.layernorm_before"), w(triple[i]))
            split = g.op("Split", both, thirds, outputs=3, axis=-1)
            biases = (w(f"{layer}.attention.attention.{n}.bias") for n in ("query", "key", "value"))
            qkv = [g.op("Add", part, bias) for part, bias in zip(split, biases, strict=True)]
            y = g.op("MultiHeadAttention", *qkv, domain="com.microsoft", num_heads=12)
            x = g.op("Add", x, dense(y, joined, f"{layer}.attention.output.dense.bias"))
            # The layer's widest part, a piece of the song after the other: each stands alone there
            pieces = []
            for part in g.op("Split", norm(x, f"{layer}.layernorm_after"), parts, outputs=PARTS, axis=1):
                y = g.op("Gelu", dense(part, wide, f"{layer}.intermediate.dense.bias"), domain="com.microsoft")
                pieces.append(dense(y, narrow, f"{layer}.output.dense.bias"))
            x = g.op("Add", x, g.op("Concat", *pieces, axis=1))
        first = g.op("Slice", norm(x, f"{root}.layernorm"), g.const([0]), g.const([2]), g.const([1]))
        x = norm(g.op("ReduceMean", first, axes=[1], keepdims=0), "classifier.layernorm")
        x = g.op("Gemm", x, w("classifier.dense.weight"), w("classifier.dense.bias"), transB=1)
        g.op("Sigmoid", x, name="out")
        return session(g.model([1, 1876, 96]), path.parent)


# ---- the models published for TensorFlow


def constants(path):
    """The float tensors in a frozen TensorFlow graph (.pb), by their node's name."""
    data, found = path.read_bytes(), {}

    def tensor(at):
        kind, shape, raw = 0, [], b""
        for number, value in fields(data, *at):
            if number == 1:
                kind = value
            elif number == 2:
                dims = [v for n, v in fields(data, *value) if n == 2]
                shape = [next((size for n, size in fields(data, *d) if n == 1), 0) for d in dims]
            elif number == 4:
                raw = data[slice(*value)]
        return np.frombuffer(raw, "<f4").reshape(shape) if kind == TF_FLOAT and raw else None

    for number, node in fields(data):
        if number != 1:
            continue
        parts = list(fields(data, *node))
        name = next(data[slice(*v)].decode() for n, v in parts if n == 1)
        for n, attribute in parts:
            at = dict(fields(data, *attribute)).get(2) if n == 5 else None
            held = dict(fields(data, *at)).get(8) if at else None  # (AttrValue.tensor)
            if held is not None and (value := tensor(held)) is not None:
                found[name] = value
    return found


def tempo_cnn(path):
    """TempoCNN: twelve convolutions, each with its normalisation, a pooling after every second. Patches of 40 mel
    bands and 256 frames in, 256 tempi out."""
    held, g, x = constants(path), Graph(), "in"

    def w(start):
        return next(v for name, v in held.items() if name.startswith(start))

    for i in range(13):
        name = f"Conv{i}/" if i < 12 else "1x1/"
        kernel, bias = w(f"{name}kernel"), w(f"{name}bias")
        shape = list(kernel.shape[2:])
        x = g.op("Conv", x, g.const(kernel), g.const(bias), auto_pad="SAME_UPPER", kernel_shape=shape)
        x = g.op("Relu", x)
        if i == 12:
            break
        n = str(11 - i) if i < 11 else ""  # (the normalisations are numbered from the end, the last without one)
        bn = [g.const(held[part + n]) for part in ("scale", "bias", "mean", "var")]
        x = g.op("BatchNormalization", x, *bn, epsilon=1e-6)
        if i % 2:
            size = [1, 2] if i == 11 else [2, 2]
            x = g.op("MaxPool", x, kernel_shape=size, strides=size)
    x = g.op("ReduceMean", x, axes=[2, 3], keepdims=0)
    g.op("Softmax", x, axis=-1, name="out")
    return session(g.model(["n", 1, 40, 256]))


def mood(path):
    """A mood head: two layers over EffNet's embedding, its classes' shares out."""
    held = constants(path)
    first, second = ((held[f"{name}/kernel"], held[f"{name}/bias"]) for name in ("dense", "dense_1"))

    def shares(embedding):
        x = np.maximum(embedding @ first[0] + first[1], 0) @ second[0] + second[1]
        x = np.exp(x - x.max(axis=1, keepdims=True))
        return x / x.sum(axis=1, keepdims=True)

    return shares


def batches(model, outputs, name, pieces):
    """A network's outputs over many pieces, a batch at a time."""
    found = [model.run(outputs, {name: pieces[i : i + BATCH]}) for i in range(0, len(pieces), BATCH)]
    return [np.concatenate(part) for part in zip(*found, strict=True)]
