"""Stage small warehouse metadata until provider IO can run without nested reads."""

import sys
from contextlib import ExitStack
from tempfile import SpooledTemporaryFile
from typing import BinaryIO, Callable


class BufferedWarehouseStream:
    def __init__(self, commit: Callable[[BinaryIO], None], stack: ExitStack):
        self.buffer = SpooledTemporaryFile(max_size=1024 * 1024, mode="w+b")
        self.commit = commit
        self.stack = stack

    def __getattr__(self, name):
        return getattr(self.buffer, name)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        if exc_type is not None:
            self.buffer.close()
            self.stack.__exit__(exc_type, exc, traceback)
        else:
            self.close()

    def close(self):
        if self.buffer.closed:
            return
        try:
            self.buffer.flush()
            self.buffer.seek(0)
            self.commit(self.buffer)
        except BaseException:
            self.stack.__exit__(*sys.exc_info())
            raise
        else:
            self.stack.close()
        finally:
            self.buffer.close()
