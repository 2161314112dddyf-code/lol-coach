"""packets() reuses a parsed table; it must stay identical to the reference decoder."""
import struct

import pytest

from lol_coach import replay_container as rc


def packet(marker, *, dt=None, t=None, length=0, opcode=None, dparam=None, param=None, payload=b''):
    out = bytes([marker])
    out += bytes([dt]) if marker & 0x80 else struct.pack('<f', t)
    out += bytes([length]) if marker & 0x10 else struct.pack('<I', length)
    if not marker & 0x40:
        out += struct.pack('<H', opcode)
    out += struct.pack('<b', dparam) if marker & 0x20 else struct.pack('<I', param)
    return out + payload


GOOD = (packet(0x01, t=1.5, length=2, opcode=0x456, param=0x40000001, payload=b'ab')
        + packet(0x80 | 0x10 | 0x40 | 0x20 | 0x02, dt=250, length=1, dparam=-1, payload=b'c')
        + packet(0x10 | 0x03, t=2.0, length=0, opcode=0x2e7, param=7)
        + packet(0x80 | 0x10, dt=0, length=3, opcode=0x456, param=0xffffffff, payload=b'xyz'))


@pytest.fixture
def chunked(monkeypatch):
    def use(*raws):
        data = b'container:' + b'|'.join(raws)
        monkeypatch.setattr(rc, 'chunks', lambda d: [dict(stream=1 + i % 2, chunk=i, raw=r) for i, r in enumerate(raws)])
        rc._cache.clear()
        return data
    return use


def same(a, b):
    return len(a) == len(b) and all(x == y and all(type(x[k]) is type(y[k]) for k in x) for x, y in zip(a, b))


def test_cached_packets_match_reference_and_repeat(chunked):
    data = chunked(GOOD, GOOD[:0], GOOD)
    ref = list(rc._packets_uncached(data))
    assert len(ref) == 8 and same(list(rc.packets(data)), ref) and same(list(rc.packets(data)), ref)
    assert len(rc._cache) == 1


def test_filters_only_drop_packets(chunked):
    data = chunked(GOOD, GOOD)
    ref = list(rc._packets_uncached(data))
    for streams, opcodes in [((1,), None), (None, (0x456,)), ((2,), (0x2e7, 0x456)), ((3,), None)]:
        want = [p for p in ref if (streams is None or p['stream'] in streams) and (opcodes is None or p['opcode'] in opcodes)]
        assert same(list(rc.packets(data, streams=streams, opcodes=opcodes)), want)


@pytest.mark.parametrize('cut', range(1, len(GOOD)))
def test_damaged_chunks_fall_back_to_reference_errors(chunked, cut):
    data = chunked(GOOD[:cut])
    def run(gen):
        got = []
        try:
            for p in gen:
                got.append(p)
        except ValueError as exc:
            return got, str(exc)
        return got, None
    ref, ref_error = run(rc._packets_uncached(data))
    new, new_error = run(rc.packets(data))
    assert same(new, ref) and new_error == ref_error
    assert not rc._cache or ref_error is None


def test_invalid_time_is_not_cached(chunked):
    data = chunked(packet(0x01, t=float('nan'), length=0, opcode=1, param=1))
    with pytest.raises(ValueError, match='Invalid packet time'):
        list(rc.packets(data))
    assert not rc._cache
