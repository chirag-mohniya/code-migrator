"""Package proxy. Lets a container reach the listed package sites over HTTPS, and nothing else.

Runs inside its own container: python proxy.py host1,host2
"""

import asyncio
import sys

ALLOWED = set(sys.argv[1].split(","))


async def pipe(reader, writer):
    try:
        while data := await reader.read(65536):
            writer.write(data)
            await writer.drain()
    except OSError:
        pass
    finally:
        writer.close()


async def handle(reader, writer):
    try:
        head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 15)
        method, target, _ = head.split(b"\r\n")[0].decode("latin-1").split(" ")
        host, _, port = target.rpartition(":")
        if method != "CONNECT" or host not in ALLOWED or port != "443":
            print("refused", method, target[:100], flush=True)
            writer.write(b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\n\r\n")
            return await writer.drain()
        up_reader, up_writer = await asyncio.open_connection(host, 443)
        writer.write(b"HTTP/1.1 200 OK\r\n\r\n")
        await asyncio.gather(pipe(reader, up_writer), pipe(up_reader, writer))
    except (TimeoutError, OSError, ValueError, asyncio.IncompleteReadError, asyncio.LimitOverrunError):
        pass
    finally:
        writer.close()


async def main():
    async with await asyncio.start_server(handle, "0.0.0.0", 3128) as server:
        await server.serve_forever()


asyncio.run(main())
