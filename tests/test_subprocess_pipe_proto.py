import asyncio
import sys

from uvloop import _testbase as tb
from uvloop.loop import ReadSubprocessPipeProto, WriteSubprocessPipeProto


class TestSubprocessPipeProto(tb.UVTestCase):
    def test_rejects_non_process_owner(self):
        for proto in (ReadSubprocessPipeProto, WriteSubprocessPipeProto):
            with self.subTest(proto=proto):
                with self.assertRaisesRegex(TypeError, 'proc must be'):
                    proto(1, 7)

    def test_rejects_non_int_fd(self):
        async def test():
            proc = await asyncio.create_subprocess_exec(
                sys.executable, '-c', 'pass')
            await proc.wait()
            for proto in (ReadSubprocessPipeProto, WriteSubprocessPipeProto):
                with self.subTest(proto=proto):
                    with self.assertRaisesRegex(TypeError, 'fd must be'):
                        proto(proc._transport, 'nope')

        self.loop.run_until_complete(test())
