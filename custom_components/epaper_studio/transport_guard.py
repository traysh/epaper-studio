"""Pinned 8.3.1/firmware 3.4 direct-write bridge.
Compressed START contains *only* geometry, not a single compressed pixel byte.
Never fall back/retry after START; the enclosing connection owns abort cleanup.
"""
import zlib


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


async def guarded_drive_write(uploader,channel,mode,frame,*,stream,refresh,progress_callback=None):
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
    await channel.write(start)
    answer=await channel.read(start_timeout(mode.passes,inline_data=False,first_chunk=Uploader.TIMEOUT_FIRST_CHUNK))
    try: actual,passes,temp=parse_drive_write_start(answer)
    except DriveModeTemperatureError as err:
        raise DriveModeTemperatureError(mode.name,mode.temp_min_c,mode.temp_max_c) from err
    if actual!=mode.mode_index: raise DriveModeSubstitutedError(mode.name,actual,temp)
    if passes!=mode.passes: raise InvalidResponseError('Unexpected pass count; no frames sent')
    auto=await uploader.send_data_chunks(stream,progress_callback)
    if auto: raise InvalidResponseError("Unexpected auto-END on compressed transfer; no retry")
    await channel.write(build_direct_write_end_command(refresh.value))
    validate_ack_response(await channel.read(end_timeout(passes)),CommandCode.DIRECT_WRITE_END)
    await uploader.await_refresh_complete()
    return temp
