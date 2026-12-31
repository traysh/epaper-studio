"""Pinned 8.3.1/firmware 3.4 direct-write bridge.
Compressed START contains *only* geometry, not a single compressed pixel byte.
Never fall back/retry after START; the enclosing connection owns abort cleanup.
"""
import zlib
import time
import math


def verified_stream(frame, stream):
    if not isinstance(frame, bytes) or not frame or not isinstance(stream, bytes) or not stream:
        raise ValueError('Missing compressed frame')
    decoder=zlib.decompressobj()
    try:
        out=decoder.decompress(stream,len(frame)+1)
    except zlib.error as exc:
        raise ValueError('Invalid compressed frame') from exc
    if out!=frame or not decoder.eof or decoder.unused_data or decoder.unconsumed_tail:
        raise ValueError('Compressed payload does not reproduce prepared frame')
    return stream


def optimize_stream(frame, stream):
    """Choose smallest lossless 9-bit-window stream for one native page.

    A bounded set of ordinary DEFLATE encodings, no new wire format or palette.
    Retain the baseline on ties. The original verified stream is always a candidate.
    """
    verified_stream(frame,stream)
    if len(frame)!=192000 or stream[0]!=0x18 or stream[1]&0x20:
        raise ValueError('Expected native page and firmware 9-bit zlib stream')
    best=stream; method='baseline'
    for level,strategy,name in ((9,zlib.Z_DEFAULT_STRATEGY,'level9'),(9,zlib.Z_FILTERED,'filtered'),(6,zlib.Z_RLE,'rle')):
        c=zlib.compressobj(level,zlib.DEFLATED,9,8,strategy)
        candidate=c.compress(frame)+c.flush()
        if len(candidate)<len(best): best=candidate; method=name
    return verified_stream(frame,best),method


async def guarded_drive_write(uploader,channel,mode,frame,*,stream,refresh,progress_callback=None,metrics=None):
    from opendisplay.protocol.commands import build_drive_write_start,build_direct_write_end_command
    from opendisplay.protocol.responses import parse_drive_write_start
    from opendisplay.protocol import CommandCode,validate_ack_response
    from opendisplay.exceptions import DriveModeSubstitutedError,DriveModeTemperatureError,InvalidResponseError
    from opendisplay.device.drive_write import end_timeout,start_timeout
    from opendisplay.device.upload import Uploader
    verified_stream(frame,stream)
    if not uploader.supports_compression:
        raise RuntimeError('Named refresh requires compression; no uncompressed retry')
    start=build_drive_write_start(mode.mode_index,refresh.value,uncompressed_size=len(frame),first_chunk=b'')
    if len(start)!=11: raise RuntimeError('Unexpected compressed START layout')
    metrics={} if metrics is None else metrics
    t=time.monotonic()
    await channel.write(start)
    answer=await channel.read(start_timeout(mode.passes,inline_data=False,first_chunk=Uploader.TIMEOUT_FIRST_CHUNK))
    metrics["start_ack_s"]=round(time.monotonic()-t,3)
    try: actual,passes,temp=parse_drive_write_start(answer)
    except DriveModeTemperatureError as err:
        raise DriveModeTemperatureError(mode.name,mode.temp_min_c,mode.temp_max_c) from err
    if actual!=mode.mode_index: raise DriveModeSubstitutedError(mode.name,actual,temp)
    if passes!=mode.passes: raise InvalidResponseError('Unexpected pass count; no frames sent')
    size_fn=getattr(channel,"direct_chunk_size",None)
    if size_fn is not None:
        size=size_fn()
        if type(size) is int and size>0: metrics.update(chunk_bytes=size,chunk_count=math.ceil(len(stream)/size))
    t=time.monotonic()
    auto=await uploader.send_data_chunks(stream,progress_callback)
    metrics["data_ack_s"]=round(time.monotonic()-t,3)
    if auto: raise InvalidResponseError("Unexpected auto-END on compressed transfer; no retry")
    t=time.monotonic()
    await channel.write(build_direct_write_end_command(refresh.value))
    validate_ack_response(await channel.read(end_timeout(passes)),CommandCode.DIRECT_WRITE_END)
    metrics["end_ack_s"]=round(time.monotonic()-t,3)
    t=time.monotonic()
    await uploader.await_refresh_complete()
    metrics["refresh_notification_s"]=round(time.monotonic()-t,3)
    return temp
