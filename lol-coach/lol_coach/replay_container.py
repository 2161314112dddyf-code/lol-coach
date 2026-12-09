"""Bounded container framing for observed builds; no gameplay semantics."""
from array import array
from collections import OrderedDict
import hashlib
import json
import math
import struct
import threading
import zstandard

HEADERS={'16.20.824.8524':17,'16.21.829.9102':18,'16.22.836.1077':18}


def container_info(data):
    if len(data)<280 or data[:5]!=b'RIOT\x02':raise ValueError('Unsupported container')
    start=15+data[14]
    version=data[15:start].decode('ascii')
    if version not in HEADERS:raise ValueError('Unobserved build')
    size=int.from_bytes(data[-4:],'little');end=len(data)-4-size-256
    if size<=0 or end<start:raise ValueError('Invalid metadata boundary')
    metadata=json.loads(data[end+256:-4])
    if not isinstance(metadata,dict):raise ValueError('Invalid metadata')
    return dict(version=version,start=start,end=end,metadata=metadata,chunk_header_size=HEADERS[version])


def chunks(data):
    info=container_info(data);pos=info['start'];end=info['end'];size=info['chunk_header_size']
    while pos<end:
        if pos+size>end:raise ValueError('Truncated chunk header')
        chunk,next_id,stream,raw_size,compressed_size=struct.unpack_from('<IIBII',data,pos)
        if size==18 and data[pos+17]!=4:raise ValueError('Unknown extended chunk header flag')
        stored=compressed_size or raw_size
        if raw_size>64*1024*1024 or pos+size+stored>end:raise ValueError('Invalid chunk size')
        blob=data[pos+size:pos+size+stored]
        raw=zstandard.ZstdDecompressor().decompress(blob,max_output_size=raw_size) if compressed_size else blob
        if len(raw)!=raw_size:raise ValueError('Chunk size mismatch')
        yield dict(chunk=chunk,next_id=next_id,stream=stream,container_offset=pos,
                   header_size=size,header_extension_hex=data[pos+17:pos+size].hex(),raw=raw)
        pos+=size+stored
    if pos!=end:raise ValueError('Container boundary mismatch')


def _packets_uncached(data):
    """Reference decoder. packets() must yield exactly what this yields."""
    for chunk in chunks(data):
        raw=chunk['raw'];pos=0;t=0.;opcode=param=0
        def take(fmt):
            nonlocal pos
            n=struct.calcsize(fmt)
            if pos+n>len(raw):raise ValueError('Truncated packet field')
            value=struct.unpack_from(fmt,raw,pos)[0];pos+=n;return value
        while pos<len(raw):
            start=pos;marker=take('<B')
            t=t+take('<B')/1000 if marker&0x80 else take('<f')
            if not math.isfinite(t) or t<0:raise ValueError('Invalid packet time')
            length=take('<B') if marker&0x10 else take('<I')
            if not marker&0x40:opcode=take('<H')
            param=(param+take('<b'))&0xffffffff if marker&0x20 else take('<I')
            if pos+length>len(raw):raise ValueError('Packet exceeds chunk')
            payload=raw[pos:pos+length];pos+=length
            yield dict(stream=chunk['stream'],chunk=chunk['chunk'],channel=marker&15,time=t,
                       opcode=opcode,param=param,offset=start,payload=payload)


# One replay is read many times while a course is prepared: every frame asks for lane
# minions, wave clocks and allied paths, each a full pass. Parsing the packet framing
# once per replay and reusing it keeps those passes from re-reading every byte.
_CACHE_SIZE=2
_cache=OrderedDict()
_cache_lock=threading.Lock()
_F32=struct.Struct('<f');_U32=struct.Struct('<I');_U16=struct.Struct('<H');_I8=struct.Struct('<b')


def _packet_table(data):
    """Column table of every packet, or None when the reference decoder must decide.

    Any irregularity (truncation, bad time, overrun) returns None so that the
    reference decoder raises the same error after yielding the same packets.
    """
    try:
        tables=[]
        for chunk in chunks(data):
            raw=chunk['raw'];end=len(raw);pos=0;t=0.;opcode=param=0
            offset=array('Q');start_at=array('Q');size=array('Q');channel=array('B')
            times=array('d');opcodes=array('H');params=array('Q')
            while pos<end:
                start=pos;marker=raw[pos];pos+=1
                if marker&0x80:
                    t=t+raw[pos]/1000;pos+=1
                else:
                    if pos+4>end:return None
                    t=_F32.unpack_from(raw,pos)[0];pos+=4
                if not math.isfinite(t) or t<0:return None
                if marker&0x10:
                    length=raw[pos];pos+=1
                else:
                    if pos+4>end:return None
                    length=_U32.unpack_from(raw,pos)[0];pos+=4
                if not marker&0x40:
                    if pos+2>end:return None
                    opcode=_U16.unpack_from(raw,pos)[0];pos+=2
                if marker&0x20:
                    if pos+1>end:return None
                    param=(param+_I8.unpack_from(raw,pos)[0])&0xffffffff;pos+=1
                else:
                    if pos+4>end:return None
                    param=_U32.unpack_from(raw,pos)[0];pos+=4
                if pos+length>end:return None
                offset.append(start);start_at.append(pos);size.append(length);channel.append(marker&15)
                times.append(t);opcodes.append(opcode);params.append(param)
                pos+=length
            tables.append((chunk['stream'],chunk['chunk'],raw,offset,start_at,size,channel,times,opcodes,params))
        return tuple(tables)
    except (IndexError,ValueError,struct.error):
        return None


def _cached_table(data):
    key=hashlib.sha256(data).digest()
    with _cache_lock:
        if key in _cache:
            _cache.move_to_end(key)
            return _cache[key]
    table=_packet_table(data)
    if table is not None:
        with _cache_lock:
            _cache[key]=table
            while len(_cache)>_CACHE_SIZE:
                _cache.popitem(last=False)
    return table


def packets(data, *, streams=None, opcodes=None):
    """Yield framed packets in file order.

    ``streams``/``opcodes`` only skip packets the caller would ignore anyway; the
    packets that are yielded, their order and their fields do not change.
    """
    table=_cached_table(bytes(data)) if isinstance(data,(bytes,bytearray,memoryview)) else None
    if table is None:
        for packet in _packets_uncached(data):
            if ((streams is None or packet['stream'] in streams)
                    and (opcodes is None or packet['opcode'] in opcodes)):
                yield packet
        return
    for stream,chunk,raw,offset,start_at,size,channel,times,opcodes_,params in table:
        if streams is not None and stream not in streams:
            continue
        for i in range(len(offset)):
            opcode=opcodes_[i]
            if opcodes is not None and opcode not in opcodes:
                continue
            begin=start_at[i]
            yield dict(stream=stream,chunk=chunk,channel=channel[i],time=times[i],
                       opcode=opcode,param=params[i],offset=offset[i],payload=raw[begin:begin+size[i]])
