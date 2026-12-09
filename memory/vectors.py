"""Compact float32 vectors, with legacy JSON vector compatibility."""
import json
import math
import struct


def encode_vector_f32(values):
    values = [float(value) for value in values]
    if not values or not all(math.isfinite(value) for value in values):
        raise ValueError("invalid embedding")
    return struct.pack(f"<{len(values)}f", *values)


def decode_vector(raw):
    if isinstance(raw, str):
        return json.loads(raw)
    if len(raw) % 4:
        raise ValueError("invalid float32 vector")
    return list(struct.unpack(f"<{len(raw) // 4}f", raw))
