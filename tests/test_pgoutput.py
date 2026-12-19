import json
import struct

import pytest

from datadna.cdc import Decoder


def string(value):
    return value.encode() + b"\0"


def row(values):
    fields = []
    for value in values:
        raw = value.encode()
        fields.append(b"t" + struct.pack("!I", len(raw)) + raw)
    return struct.pack("!H", len(values)) + b"".join(fields)


@pytest.mark.parametrize("op,tag", [("INSERT", b"I"), ("UPDATE", b"U"), ("DELETE", b"D")])
def test_pgoutput_commits_row_images(op, tag):
    decoder = Decoder()
    columns = [("simulation_id", 1043), ("change_id", 1043), ("after", 3802)]
    shape = b"".join(b"\x01" + string(name) + struct.pack("!Ii", typ, -1) for name, typ in columns)
    relation_id = struct.pack("!I", 7073)
    assert decoder.feed(b"B" + struct.pack("!QqI", 50, 0, 22)) is None
    assert decoder.feed(b"R" + relation_id + string("public") + string("sandbox_changes")
                        + b"f" + struct.pack("!H", 3) + shape) is None
    old = b"O" + row(["sim", "change", json.dumps({"cents": 1})])
    new = b"N" + row(["sim", "change", json.dumps({"cents": 2})])
    decoder.feed(tag + relation_id + (old if op != "INSERT" else b"") + (new if op != "DELETE" else b""))
    checkpoint, committed_at, messages = decoder.feed(b"C\x00" + struct.pack("!QQq", 66, 70, 1600))
    assert checkpoint == 70
    assert committed_at.year == 2000
    assert messages[0][0] == op
    assert messages[0][1]["after"]["cents"] == (1 if op == "DELETE" else 2)
