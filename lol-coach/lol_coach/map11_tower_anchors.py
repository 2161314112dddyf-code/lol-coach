"""Locate fixed map landmarks from 16.22 turret names in native keyframes."""
from collections import Counter, defaultdict
from hashlib import sha256
import json
from pathlib import Path

from .movement_1622 import RED_JUNGLE_REPLAY, TEN_PLAYER, VERSION
from .replay_container import container_info, packets


def tower_landmarks(raw, version):
    """Bind known name bytes to static positions, retaining the first supporting time."""
    profile = json.loads(Path(__file__).with_name("profiles").joinpath("turret_map11_16_22.json").read_bytes())
    if version != profile["version"]:
        raise ValueError("Tower name profile does not match this replay")
    names = {bytes.fromhex(s): tower for tower in profile["towers"] for s in tower["wire_names"]}
    lengths = {len(s) for s in names}
    # Length codes depend on the string transform, even for equal lengths.
    headers = {(0x0e, 32): 0x76, (0x5d, 32): 0x11, (0x73, 32): 0x93,
               (0x0e, 31): 0x90, (0x5d, 31): 0x12, (0x73, 31): 0x17}
    result = {}
    conflicts = set()
    for p in packets(raw):
        if p["stream"] != 2 or p["opcode"] != profile["opcode"]:
            continue
        b = p["payload"]
        for length in lengths:
            if (len(b) <= 4 + length or b[3] != headers.get((b[4], length))
                    or b[4+length] != 0x10):
                continue
            tower = names.get(b[4:4+length])
            if tower is None:
                continue
            entity = p["param"]
            if entity in result and result[entity]["name"] != tower["name"]:
                conflicts.add(entity)
            if entity not in result or p["time"] < result[entity]["available_at_seconds"]:
                result[entity] = dict(name=tower["name"], team_id=tower["team"], role=tower["role"],
                                      map_reference_xz=tower["xz"], available_at_seconds=p["time"],
                                      basis="keyframe_turret_name_and_static_map_placement",
                                      source=dict(stream=2, chunk=p["chunk"], offset=p["offset"], opcode="0x402",
                                                  wire_name_hex=b[4:4+length].hex(),
                                                  geometry_sha256=profile["geometry_sha256"]))
    return {entity: row for entity, row in result.items() if entity not in conflicts}


def classroom_tower_index(raw):
    """Build ordinary tower lifetimes on the two cross-checked Map11 replays."""
    digest = sha256(raw).hexdigest()
    info = container_info(raw)
    if info['version'] != VERSION or digest not in (TEN_PLAYER, RED_JUNGLE_REPLAY):
        raise ValueError('No reviewed tower lifecycle for this replay')
    landmarks = tower_landmarks(raw, VERSION)
    starts, ends, witnesses = {}, {}, defaultdict(set)
    for p in packets(raw):
        entity = p['param']
        if p['stream'] != 1 or entity not in landmarks:
            continue
        op, at = p['opcode'], p['time']
        ref = dict(at=at, stream=1, chunk=p['chunk'], offset=p['offset'], opcode=hex(op))
        if op == 0x372 and at == 0:
            starts[entity] = ref
        if op == 0x148:
            witnesses[entity].add(at)
        if op == 0x40f:
            if entity in ends:
                raise ValueError('Ambiguous tower destruction')
            ends[entity] = ref
    if (Counter(landmarks[e]['team_id'] for e in starts) != {100:11, 200:11}
            or any(e not in starts or end['at'] not in witnesses[e] for e, end in ends.items())):
        raise ValueError('Tower roster or destruction witnesses disagree')
    losses = Counter(landmarks[e]['team_id'] for e in ends)
    players = json.loads(info['metadata']['statsJson'])
    if (any(losses[int(p['TEAM'])] != int(p['FRIENDLY_TURRET_LOST']) for p in players)
            or len(ends) != sum(int(p['TURRETS_KILLED']) for p in players)):
        raise ValueError('Tower losses disagree with replay terminal validation')
    return dict(version=VERSION, source_sha256=digest, end_seconds=info['metadata']['gameLength']/1000,
                towers=[dict(entity=hex(e), **landmarks[e], registered=start, destroyed=ends.get(e))
                        for e, start in sorted(starts.items())])
