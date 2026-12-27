import asyncio
import contextlib
import gc
import json
import os
import pathlib
import signal
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest

try:
    import psutil

    SKIP_PSUTIL = False
except ModuleNotFoundError:
    SKIP_PSUTIL = True


from uvloop import _testbase as tb

NL = b"\r\n" if tb.is_windows else b"\n"


class _RedirectFD(contextlib.AbstractContextManager):
    def __init__(self, old_file, new_file):
        self._old_fd = old_file.fileno()
        self._old_fd_save = os.dup(self._old_fd)
        self._new_fd = new_file.fileno()

    def __enter__(self):
        os.dup2(self._new_fd, self._old_fd)

    def __exit__(self, exc_type, exc_val, exc_tb):
        os.dup2(self._old_fd_save, self._old_fd)
        os.close(self._old_fd_save)


class _TestProcess:
    def get_num_fds(self):
        # Winloop comment: use num_handles() as a meaningful
        # substitute for num_fds() on Windows.
        if sys.platform == "win32":
            # psutil.Process().num_handles only available on Windows
            return psutil.Process(os.getpid()).num_handles()
        else:
            # psutil.Process().num_fds only available on Unix
            return psutil.Process(os.getpid()).num_fds()
    def test_process_exec_argument_quoting(self):
        args = [
            "don't", "a&b", "a|b", "a>b", "a b", 'literal "quotes"',
            "C:\\some path\\file.txt", "",
        ]

        async def test():
            proc = await asyncio.create_subprocess_exec(
                sys.executable, "-c",
                "import json, sys; print(json.dumps(sys.argv[1:]))",
                *args,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
            out, err = await asyncio.wait_for(proc.communicate(), 10)
            self.assertEqual(proc.returncode, 0, err)
            self.assertEqual(err, b"")
            self.assertEqual(json.loads(out), args)

        self.loop.run_until_complete(test())


    @unittest.skipUnless(tb.is_windows, "Windows shell quoting")
    def test_process_shell_windows_quoting(self):
        commands = [
            "echo don't",
            'echo "hello&ver"',
            'echo "left|more"',
            'echo "hello>shell-output.txt"',
            "echo hello>shell-output.txt",
            "echo a    b",
            "echo C:\\some path\\file.txt",
            'echo "%UVLOOP_SHELL_TEST%"',
            f'"{sys.executable}" -c "print(\'hi\')"',
            f'"{sys.executable}" -c "print(\'中文🙂\')"',
        ]
        env = dict(os.environ, PYTHONUTF8="1", UVLOOP_SHELL_TEST="a&b")

        def output_file(cwd):
            path = pathlib.Path(cwd, "shell-output.txt")
            return path.read_bytes() if path.exists() else None

        async def execute(command, cwd):
            proc = await asyncio.create_subprocess_shell(
                command, cwd=cwd, env=env,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            )
            try:
                out, err = await asyncio.wait_for(proc.communicate(), 10)
            except BaseException:
                if proc.returncode is None:
                    proc.kill()
                await proc.wait()
                raise
            return proc.returncode, out, err, output_file(cwd)

        for command in commands:
            with tempfile.TemporaryDirectory() as cwd:
                expected = subprocess.run(
                    command, check=False, shell=True, cwd=cwd, env=env,
                    capture_output=True, timeout=10,
                )
                expected = (
                    expected.returncode, expected.stdout, expected.stderr,
                    output_file(cwd),
                )
            
            if self.implementation == "uvloop":
                actual_commands = (command, command.encode("utf-8"))
            else:
                # asyncio doesn't support bytes in windows
                # it's a uvloop feature explicitly added by 
                # the winloop author to create unix compatibilty 
                # in windows. 
                actual_commands = (command,)
            for actual_command in actual_commands:
                with self.subTest(command=actual_command):
                    with tempfile.TemporaryDirectory() as cwd:
                        actual = self.loop.run_until_complete(
                            execute(actual_command, cwd)
                        )
                    self.assertEqual(actual, expected)

    def test_process_env_1(self):
        async def test():
            if not tb.is_windows:
                cmd = "echo $FOO$BAR"
            else:
                cmd = "echo %FOO%%BAR%"
            env = {"FOO": "sp", "BAR": "am"}
            proc = await asyncio.create_subprocess_shell(
                cmd, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE
            )

            out, _ = await proc.communicate()
            self.assertEqual(out, b"spam" + NL)
            self.assertEqual(proc.returncode, 0)

        self.loop.run_until_complete(test())

    @unittest.skipIf(sys.platform == "win32", "no empty env on Windows really")
    def test_process_env_2(self):
        async def test():
            cmd = "env"
            env = {}  # empty environment
            proc = await asyncio.create_subprocess_exec(
                cmd, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE
            )

            out, _ = await proc.communicate()
            self.assertEqual(out, b"")
            self.assertEqual(proc.returncode, 0)

        self.loop.run_until_complete(test())

    def test_process_cwd_1(self):
        async def test():
            cmd = "pwd" if not tb.is_windows else "cd"
            if tb.is_windows and sys.version_info < (3, 11, 0):
                # Winloop comment: empty env={} gives
                # "hp, ht, pid, tid = _winapi.CreateProcess(executable, args,
                #  OSError: [WinError 87] The parameter is incorrect"
                # for Python 3.10-.
                env = None
            else:
                env = {}
            cwd = "/"
            proc = await asyncio.create_subprocess_shell(
                cmd,
                cwd=cwd,
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )

            out, _ = await proc.communicate()
            if not tb.is_windows:
                self.assertEqual(out, b"/\n")
            else:
                self.assertIn(b"\\\r\n", out)  # also contains drive label
            self.assertEqual(proc.returncode, 0)

        self.loop.run_until_complete(test())

    @unittest.skipUnless(hasattr(os, "fspath"), "no os.fspath()")
    def test_process_cwd_2(self):
        async def test():
            cmd = "pwd" if not tb.is_windows else "cd"
            if tb.is_windows and sys.version_info < (3, 11, 0):
                # Winloop comment: empty env={} gives
                # "hp, ht, pid, tid = _winapi.CreateProcess(executable, args,
                #  OSError: [WinError 87] The parameter is incorrect"
                # for Python 3.10-.
                env = None
            else:
                env = {}
            cwd = pathlib.Path("/")
            proc = await asyncio.create_subprocess_shell(
                cmd,
                cwd=cwd,
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )

            out, _ = await proc.communicate()
            if not tb.is_windows:
                self.assertEqual(out, b"/\n")
            else:
                self.assertIn(b"\\" + NL, out)  # also contains drive label
            self.assertEqual(proc.returncode, 0)

        self.loop.run_until_complete(test())

    @unittest.skipIf(tb.is_windows, "no preexec_fn on Windows")
    def test_process_preexec_fn_1(self):
        # Copied from CPython/test_suprocess.py

        # DISCLAIMER: Setting environment variables is *not* a good use
        # of a preexec_fn.  This is merely a test.

        async def test():
            cmd = sys.executable
            proc = await asyncio.create_subprocess_exec(
                cmd,
                b"-W",
                b"ignore",
                "-c",
                'import os,sys;sys.stdout.write(os.getenv("FRUIT"))',
                stdout=subprocess.PIPE,
                preexec_fn=lambda: os.putenv("FRUIT", "apple"),
            )

            out, _ = await proc.communicate()
            self.assertEqual(out, b"apple")
            self.assertEqual(proc.returncode, 0)

        self.loop.run_until_complete(test())

    @unittest.skipIf(tb.is_windows, "no preexec_fn on Windows")
    def test_process_preexec_fn_2(self):
        # Copied from CPython/test_suprocess.py

        def raise_it():
            raise ValueError("spam")

        async def test():
            cmd = sys.executable
            proc = await asyncio.create_subprocess_exec(
                cmd,
                b"-W",
                b"ignore",
                "-c",
                "import time; time.sleep(10)",
                preexec_fn=raise_it,
            )

            await proc.communicate()

        started = time.time()
        try:
            self.loop.run_until_complete(test())
        except subprocess.SubprocessError as ex:
            self.assertIn("preexec_fn", ex.args[0])
            if ex.__cause__ is not None:
                # uvloop will set __cause__
                self.assertIs(type(ex.__cause__), ValueError)
                self.assertEqual(ex.__cause__.args[0], "spam")
        else:
            self.fail(
                "exception in preexec_fn did not propagate to the parent"
            )

        if time.time() - started > 5:
            self.fail("exception in preexec_fn did not kill the child process")

    def test_process_executable_1(self):
        async def test():
            proc = await asyncio.create_subprocess_exec(
                b"doesnotexist",
                b"-W",
                b"ignore",
                b"-c",
                b'print("spam")',
                executable=sys.executable,
                stdout=subprocess.PIPE,
            )

            out, _err = await proc.communicate()
            self.assertEqual(out, b"spam" + NL)

        self.loop.run_until_complete(test())

    def test_process_executable_2(self):
        async def test():
            proc = await asyncio.create_subprocess_exec(
                pathlib.Path(sys.executable),
                b"-W",
                b"ignore",
                b"-c",
                b'print("spam")',
                stdout=subprocess.PIPE,
            )

            out, _err = await proc.communicate()
            self.assertEqual(out, b"spam" + NL)

        self.loop.run_until_complete(test())

    @unittest.skipIf(tb.is_windows, "PID shows a different number.")
    def test_process_pid_1(self):
        async def test():
            prog = """\
import os
print(os.getpid())
                """
            cmd = sys.executable
            proc = await asyncio.create_subprocess_exec(
                cmd,
                b"-W",
                b"ignore",
                b"-c",
                prog,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
            )

            pid = proc.pid
            expected_result = f"{pid}".encode() + NL

            out, _err = await proc.communicate()
            self.assertEqual(out, expected_result)

        self.loop.run_until_complete(test())

    def test_process_send_signal_1(self):
        async def test():
            prog = """\
import signal
import sys

def handler(signum, frame):
    if signum == signal.SIGUSR1:
        print('WORLD')

if sys.platform != 'win32':
    signal.signal(signal.SIGUSR1, handler)
a = input()
print(a)
a = input()
print(a)
exit(11)
            """

            cmd = sys.executable
            proc = await asyncio.create_subprocess_exec(
                cmd,
                b"-W",
                b"ignore",
                b"-c",
                prog,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )

            proc.stdin.write(b"HELLO\n")
            await proc.stdin.drain()

            self.assertEqual(await proc.stdout.readline(), b"HELLO" + NL)

            if sys.platform != "win32":
                proc.send_signal(signal.SIGUSR1)

            proc.stdin.write(b"!\n")
            await proc.stdin.drain()

            if sys.platform != "win32":
                self.assertEqual(await proc.stdout.readline(), b"WORLD\n")
            self.assertEqual(await proc.stdout.readline(), b"!" + NL)
            self.assertEqual(await proc.wait(), 11)

        self.loop.run_until_complete(test())

    def test_process_streams_basic_1(self):
        async def test():
            prog = """\
import sys
while True:
    a = input()
    if a == 'stop':
        exit(20)
    elif a == 'stderr':
        print('OUCH', file=sys.stderr)
    else:
        print('>' + a + '<')
            """

            cmd = sys.executable
            proc = await asyncio.create_subprocess_exec(
                cmd,
                b"-W",
                b"ignore",
                b"-c",
                prog,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )

            self.assertGreater(proc.pid, 0)
            self.assertIs(proc.returncode, None)

            transp = proc._transport
            with self.assertRaises(NotImplementedError):
                # stdin is WriteTransport
                transp.get_pipe_transport(0).pause_reading()
            with self.assertRaises((NotImplementedError, AttributeError)):
                # stdout is ReadTransport
                transp.get_pipe_transport(1).write(b"wat")

            proc.stdin.write(b"foobar\n")
            await proc.stdin.drain()
            out = await proc.stdout.readline()
            self.assertEqual(out, b">foobar<" + NL)

            proc.stdin.write(b"stderr\n")
            await proc.stdin.drain()
            out = await proc.stderr.readline()
            self.assertEqual(out, b"OUCH" + NL)

            proc.stdin.write(b"stop\n")
            await proc.stdin.drain()

            exitcode = await proc.wait()
            self.assertEqual(exitcode, 20)

        self.loop.run_until_complete(test())

    def test_process_streams_stderr_to_stdout(self):
        async def test():
            prog = """\
import sys
print('out', flush=True)
print('err', file=sys.stderr, flush=True)
            """

            proc = await asyncio.create_subprocess_exec(
                sys.executable,
                b"-W",
                b"ignore",
                b"-c",
                prog,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
            )

            out, err = await proc.communicate()
            self.assertIsNone(err)
            self.assertEqual(out, b"out" + NL + b"err" + NL)

        self.loop.run_until_complete(test())

    def test_process_streams_devnull(self):
        async def test():
            prog = """\
import sys
print('out', flush=True)
print('err', file=sys.stderr, flush=True)
            """

            proc = await asyncio.create_subprocess_exec(
                sys.executable,
                b"-W",
                b"ignore",
                b"-c",
                prog,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )

            out, err = await proc.communicate()
            self.assertIsNone(err)
            self.assertIsNone(out)

        self.loop.run_until_complete(test())

    def test_process_streams_pass_fds(self):
        if tb.is_windows:
            # Winloop comment: certainly not supported for asyncio
            # Maybe can be made to work for winloop, as libuv has
            # support for pass_fds on Windows.
            raise unittest.SkipTest("pass_fds not supported on Windows")

        async def test():
            prog = """\
import sys, os
assert sys.argv[1] == '--'
inherited = int(sys.argv[2])
non_inherited = int(sys.argv[3])

os.fstat(inherited)

try:
    os.fstat(non_inherited)
except:
    pass
else:
    raise RuntimeError()

print("OK")
            """

            with (
                tempfile.TemporaryFile() as inherited,
                tempfile.TemporaryFile() as non_inherited,
            ):
                proc = await asyncio.create_subprocess_exec(
                    sys.executable,
                    b"-W",
                    b"ignore",
                    b"-c",
                    prog,
                    "--",
                    str(inherited.fileno()),
                    str(non_inherited.fileno()),
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    pass_fds=(inherited.fileno(),),
                )

                out, err = await proc.communicate()
                self.assertEqual(err, b"")
                self.assertEqual(out, b"OK\n")

        self.loop.run_until_complete(test())

    @unittest.skipIf(SKIP_PSUTIL, "We don't have PSUTIL")
    def test_subprocess_fd_leak_1(self):
        async def main(n):
            for i in range(n):
                try:
                    await asyncio.create_subprocess_exec(
                        "nonexistant",
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                    )
                except FileNotFoundError:
                    pass
                await asyncio.sleep(0)

        self.loop.run_until_complete(main(10))
        num_fd_1 = self.get_num_fds()
        self.loop.run_until_complete(main(10))
        num_fd_2 = self.get_num_fds()

        self.assertEqual(num_fd_1, num_fd_2)

    @unittest.skipIf(SKIP_PSUTIL, "We don't have PSUTIL")
    def test_subprocess_fd_leak_2(self):
        # Vizonex Comment: Numbers can vary from 207 -> 208 on windows.
        # This is not normal behavior and needs further investigation.
        # I would mark this as an XFail if that is the case.
        if tb.is_windows and isinstance(self, Test_AIO_Process):
            raise unittest.SkipTest(
                "FD numbers are various, on uvloop windows this is "
                "not a problem."
            )

        async def main(n):
            for i in range(n):
                try:
                    p = await asyncio.create_subprocess_exec(
                        "ls" if not tb.is_windows else "help",
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                    )
                finally:
                    await p.wait()
                await asyncio.sleep(0)

        self.loop.run_until_complete(main(10))
        num_fd_1 = self.get_num_fds()
        self.loop.run_until_complete(main(10))
        num_fd_2 = self.get_num_fds()
        self.assertEqual(num_fd_1, num_fd_2)

    def test_subprocess_invalid_stdin(self):
        fd = None
        for tryfd in range(10000, 1000, -1):
            try:
                tryfd = os.dup(tryfd)
            except OSError:
                fd = tryfd
                break
            else:
                os.close(tryfd)
        else:
            self.fail("could not find a free FD")

        async def main():
            with self.assertRaises(OSError):
                await asyncio.create_subprocess_exec("ls", stdin=fd)

            with self.assertRaises(OSError):
                await asyncio.create_subprocess_exec("ls", stdout=fd)

            with self.assertRaises(OSError):
                await asyncio.create_subprocess_exec("ls", stderr=fd)

        self.loop.run_until_complete(main())

    @unittest.skipIf(
        tb.is_windows and sys.version_info < (3, 10, 0),
        "no fix for Python 3.9- on Windows",
    )
    def test_process_streams_redirect(self):
        async def test():
            prog = Rb"""
import sys
print('out', flush=True)
print('err', file=sys.stderr, flush=True)
                """

            proc = await asyncio.create_subprocess_exec(
                sys.executable, b"-W", b"ignore", b"-c", prog
            )

            out, err = await proc.communicate()
            self.assertIsNone(out)
            self.assertIsNone(err)

        # Winloop comment: on Windows we get a PermissionError
        # when opening stdout.name and sterr.name below.
        # To resolve this issue, we use a special opener.
        # For Python 3.12+, an alternative fix is to use
        # NamedTemporaryFile with delete_on_close=False. See also:
        # docs.python.org/3/library/tempfile.html#tempfile.NamedTemporaryFile
        if tb.is_windows:
            opener = lambda name, flags: os.open(
                name, os.O_TEMPORARY, os.O_RDONLY | os.O_BINARY
            )
        else:
            opener = None

        with tempfile.NamedTemporaryFile("w") as stdout:
            with tempfile.NamedTemporaryFile("w") as stderr:
                with _RedirectFD(sys.stdout, stdout):
                    with _RedirectFD(sys.stderr, stderr):
                        self.loop.run_until_complete(test())
                stdout.flush()
                stderr.flush()

                with open(stdout.name, "rb", opener=opener) as so:
                    self.assertEqual(so.read(), b"out" + NL)

                with open(stderr.name, "rb", opener=opener) as se:
                    self.assertEqual(se.read(), b"err" + NL)


class _AsyncioTests:
    # Program blocking
    PROGRAM_BLOCKED = [  # noqa: RUF012
        sys.executable,
        b"-W",
        b"ignore",
        b"-c",
        b"import time; time.sleep(3600)",
    ]

    # Program copying input to output
    PROGRAM_CAT = [  # noqa: RUF012
        sys.executable,
        b"-c",
        b";".join(
            (
                b"import sys",
                b"data = sys.stdin.buffer.read()",
                b"sys.stdout.buffer.write(data)",
            )
        ),
    ]

    PROGRAM_ERROR = [sys.executable, b"-W", b"ignore", b"-c", b"1/0"]

    def test_stdin_not_inheritable(self):
        # asyncio issue #209: stdin must not be inheritable, otherwise
        # the Process.communicate() hangs
        async def len_message(message):
            code = "import sys; data = sys.stdin.read(); print(len(data))"
            proc = await asyncio.create_subprocess_exec(
                sys.executable,
                b"-W",
                b"ignore",
                b"-c",
                code,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                close_fds=False,
            )
            stdout, _stderr = await proc.communicate(message)
            exitcode = await proc.wait()
            return (stdout, exitcode)

        output, exitcode = self.loop.run_until_complete(len_message(b"abc"))
        self.assertEqual(output.rstrip(), b"3")
        self.assertEqual(exitcode, 0)

    def test_stdin_stdout_pipe(self):
        args = self.PROGRAM_CAT

        async def run(data):
            proc = await asyncio.create_subprocess_exec(
                *args, stdin=subprocess.PIPE, stdout=subprocess.PIPE
            )

            # feed data
            proc.stdin.write(data)
            await proc.stdin.drain()
            proc.stdin.close()

            # get output and exitcode
            data = await proc.stdout.read()
            exitcode = await proc.wait()
            return (exitcode, data)

        task = run(b"some data")
        task = asyncio.wait_for(task, 60.0)
        exitcode, stdout = self.loop.run_until_complete(task)
        self.assertEqual(exitcode, 0)
        self.assertEqual(stdout, b"some data")

    def test_stdin_stdout_file(self):
        args = self.PROGRAM_CAT

        async def run(data, stdout):
            proc = await asyncio.create_subprocess_exec(
                *args, stdin=subprocess.PIPE, stdout=stdout
            )

            # feed data
            proc.stdin.write(data)
            await proc.stdin.drain()
            proc.stdin.close()

            exitcode = await proc.wait()
            return exitcode

        with tempfile.TemporaryFile("w+b") as new_stdout:
            task = run(b"some data", new_stdout)
            task = asyncio.wait_for(task, 60.0)
            exitcode = self.loop.run_until_complete(task)
            self.assertEqual(exitcode, 0)

            new_stdout.seek(0)
            self.assertEqual(new_stdout.read(), b"some data")

    def test_stdin_stderr_file(self):
        args = self.PROGRAM_ERROR

        async def run(stderr):
            proc = await asyncio.create_subprocess_exec(
                *args, stdin=subprocess.PIPE, stderr=stderr
            )

            exitcode = await proc.wait()
            return exitcode

        with tempfile.TemporaryFile("w+b") as new_stderr:
            task = run(new_stderr)
            task = asyncio.wait_for(task, 60.0)
            exitcode = self.loop.run_until_complete(task)
            self.assertEqual(exitcode, 1)

            new_stderr.seek(0)
            self.assertIn(b"ZeroDivisionError", new_stderr.read())

    def test_communicate(self):
        args = self.PROGRAM_CAT

        async def run(data):
            proc = await asyncio.create_subprocess_exec(
                *args, stdin=subprocess.PIPE, stdout=subprocess.PIPE
            )
            stdout, _stderr = await proc.communicate(data)
            return proc.returncode, stdout

        task = run(b"some data")
        task = asyncio.wait_for(task, 60.0)
        exitcode, stdout = self.loop.run_until_complete(task)
        self.assertEqual(exitcode, 0)
        self.assertEqual(stdout, b"some data")

    def test_start_new_session(self):
        # start the new process in a new session
        create = asyncio.create_subprocess_shell(
            "exit 8", start_new_session=True
        )
        proc = self.loop.run_until_complete(create)
        exitcode = self.loop.run_until_complete(proc.wait())
        self.assertEqual(exitcode, 8)

    def test_shell(self):
        create = asyncio.create_subprocess_shell("exit 7")
        proc = self.loop.run_until_complete(create)
        exitcode = self.loop.run_until_complete(proc.wait())
        self.assertEqual(exitcode, 7)

    @unittest.skipIf(tb.is_windows, "no SIGKILL on Windows")
    def test_kill(self):
        args = self.PROGRAM_BLOCKED
        create = asyncio.create_subprocess_exec(*args)
        proc = self.loop.run_until_complete(create)
        proc.kill()
        returncode = self.loop.run_until_complete(proc.wait())
        self.assertEqual(-signal.SIGKILL, returncode)

    def test_terminate(self):
        args = self.PROGRAM_BLOCKED
        create = asyncio.create_subprocess_exec(*args)
        proc = self.loop.run_until_complete(create)
        proc.terminate()
        returncode = self.loop.run_until_complete(proc.wait())
        # Winloop comment: for returncode we have
        # "A negative value -N indicates that the child was
        #  terminated by signal N (POSIX only)."
        # On Windows, this is also done by uvloop uv, but
        # not by asyncio.
        if tb.is_windows and self.is_asyncio_loop():
            self.assertEqual(1, returncode)
        else:
            self.assertEqual(-signal.SIGTERM, returncode)

    @unittest.skipIf(tb.is_windows, "no SIGHUP on Windows")
    def test_send_signal(self):
        code = 'import time; print("sleeping", flush=True); time.sleep(3600)'
        args = [sys.executable, b"-W", b"ignore", b"-c", code]
        create = asyncio.create_subprocess_exec(*args, stdout=subprocess.PIPE)
        proc = self.loop.run_until_complete(create)

        async def send_signal(proc):
            # basic synchronization to wait until the program is sleeping
            line = await proc.stdout.readline()
            self.assertEqual(line, b"sleeping\n")

            proc.send_signal(signal.SIGHUP)
            returncode = await proc.wait()
            return returncode

        returncode = self.loop.run_until_complete(send_signal(proc))
        self.assertEqual(-signal.SIGHUP, returncode)

    def test_cancel_process_wait(self):
        # Issue #23140: cancel Process.wait()

        async def cancel_wait():
            proc = await asyncio.create_subprocess_exec(*self.PROGRAM_BLOCKED)

            # Create an internal future waiting on the process exit
            task = self.loop.create_task(proc.wait())
            self.loop.call_soon(task.cancel)
            try:
                await task
            except asyncio.CancelledError:
                pass

            # Cancel the future
            task.cancel()

            # Kill the process and wait until it is done
            proc.kill()
            await proc.wait()

        self.loop.run_until_complete(cancel_wait())

    def test_cancel_make_subprocess_transport_exec(self):
        async def cancel_make_transport():
            coro = asyncio.create_subprocess_exec(*self.PROGRAM_BLOCKED)
            task = self.loop.create_task(coro)

            self.loop.call_soon(task.cancel)
            try:
                await task
            except asyncio.CancelledError:
                pass

            # Give the process handler some time to close itself
            await asyncio.sleep(0.3)
            gc.collect()

        # ignore the log:
        # "Exception during subprocess creation, kill the subprocess"
        with tb.disable_logger():
            self.loop.run_until_complete(cancel_make_transport())

    def test_cancel_post_init(self):
        if sys.version_info >= (3, 13) and self.implementation == "asyncio":
            # https://github.com/python/cpython/issues/103847#issuecomment-3736561321
            # This test started to flake on CPython 3.13 and later,
            # so we skip it for asyncio tests until the issue is resolved.
            self.skipTest("flaky test on CPython 3.13+")

        async def cancel_make_transport():
            coro = self.loop.subprocess_exec(
                asyncio.SubprocessProtocol, *self.PROGRAM_BLOCKED
            )
            task = self.loop.create_task(coro)

            self.loop.call_soon(task.cancel)
            try:
                await task
            except asyncio.CancelledError:
                pass

            # Give the process handler some time to close itself
            await asyncio.sleep(0.3)
            gc.collect()

        # ignore the log:
        # "Exception during subprocess creation, kill the subprocess"
        with tb.disable_logger():
            self.loop.run_until_complete(cancel_make_transport())
            tb.run_briefly(self.loop)

    def test_close_gets_process_closed(self):
        loop = self.loop

        class Protocol(asyncio.SubprocessProtocol):
            def __init__(self):
                self.closed = loop.create_future()

            def connection_lost(self, exc):
                self.closed.set_result(1)

        async def test_subprocess():
            transport, protocol = await loop.subprocess_exec(
                Protocol, *self.PROGRAM_BLOCKED
            )
            pid = transport.get_pid()
            transport.close()
            self.assertIsNone(transport.get_returncode())
            await protocol.closed
            self.assertIsNotNone(transport.get_returncode())
            with self.assertRaises(ProcessLookupError):
                # Winloop comment: on Windows os.kill() does not
                # work in this case, using transport.kill()
                # instead (this could probably be used on
                # all platforms).
                if tb.is_windows:
                    transport.kill()
                else:
                    os.kill(pid, 0)

    def test_communicate_large_stdout_65536(self):
        self._test_communicate_large_stdout(65536)

    def test_communicate_large_stdout_65537(self):
        self._test_communicate_large_stdout(65537)

    def test_communicate_large_stdout_1000000(self):
        self._test_communicate_large_stdout(1000000)

    def _test_communicate_large_stdout(self, size):
        async def copy_stdin_to_stdout(stdin):
            # See https://github.com/MagicStack/uvloop/issues/363
            # A program that copies stdin to stdout character by character
            code = (
                "import sys, shutil; shutil.copyfileobj("
                "sys.stdin, sys.stdout, 1)"
            )
            proc = await asyncio.create_subprocess_exec(
                sys.executable,
                b"-W",
                b"ignore",
                b"-c",
                code,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout, _stderr = await asyncio.wait_for(
                proc.communicate(stdin), 60.0
            )
            return stdout

        stdin = b"x" * size
        stdout = self.loop.run_until_complete(copy_stdin_to_stdout(stdin))
        self.assertEqual(stdout, stdin)

    def test_write_huge_stdin_8192(self):
        self._test_write_huge_stdin(8192)

    def test_write_huge_stdin_8193(self):
        self._test_write_huge_stdin(8193)

    def test_write_huge_stdin_219263(self):
        self._test_write_huge_stdin(219263)

    def test_write_huge_stdin_219264(self):
        self._test_write_huge_stdin(219264)

    def _test_write_huge_stdin(self, buf_size):
        if self.implementation == "asyncio":
            raise unittest.SkipTest(
                "not working on standard asyncio at the moment."
            )
        code = """
import sys
n = 0
while True:
    line = sys.stdin.readline()
    if not line:
        print("unexpected EOF", file=sys.stderr)
        break
    if line == "END\\n":
        break
    n+=1
print(n)"""
        num_lines = buf_size - len(b"END\n")
        args = [sys.executable, b"-W", b"ignore", b"-c", code]

        async def test():
            proc = await asyncio.create_subprocess_exec(
                *args,
                stdout=asyncio.subprocess.PIPE,
                stdin=asyncio.subprocess.PIPE,
            )
            data = b"\n" * num_lines + b"END\n"
            self.assertEqual(len(data), buf_size)
            proc.stdin.write(data)
            proc.stdin.write_eof()
            await asyncio.wait_for(proc.stdin.drain(), timeout=5.0)
            try:
                await asyncio.wait_for(proc.wait(), timeout=5.0)
            except asyncio.TimeoutError:
                proc.kill()
                proc.stdin.close()
                await proc.wait()
                raise
            out = await proc.stdout.read()
            self.assertEqual(int(out), num_lines)

        self.loop.run_until_complete(test())


class Test_UV_Process(_TestProcess, tb.UVTestCase):
    # Contributed from (winloop)
    # users had wanted playwright support really badly

    @unittest.skipUnless(tb.is_windows, "Windows startupinfo")
    def test_process_startupinfo_unsupported_flags(self):
        async def test():
            startupinfo = subprocess.STARTUPINFO()
            startupinfo.dwFlags |= subprocess.STARTF_USESTDHANDLES

            with self.assertRaisesRegex(ValueError, "startupinfo.dwFlags"):
                await asyncio.create_subprocess_exec(
                    sys.executable,
                    "-c",
                    "pass",
                    startupinfo=startupinfo,
                )

        self.loop.run_until_complete(test())

    @unittest.skipIf(tb.is_windows, "POSIX startupinfo validation")
    def test_process_startupinfo_posix(self):
        async def test():
            with self.assertRaisesRegex(ValueError, "startupinfo"):
                await asyncio.create_subprocess_exec(
                    sys.executable,
                    "-c",
                    "pass",
                    startupinfo=object(),
                )

        self.loop.run_until_complete(test())

    @unittest.skipUnless(tb.is_windows, "problem is windows related only")
    def test_windows_issue_153(self):
        """Winloop issue 153 is related to bringing back the shlex parser
        which because there is a different system involved from regular
        python subprocess's system to prevent the libuv library
        from doing something worse and needing to change up more code.

        SEE: https://github.com/Vizonex/Winloop/issues/153
        """

        async def test():
            CMD = "python -c \"import sys; print('hi')\""
            proc = await asyncio.create_subprocess_shell(
                CMD,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )

            out, err = await proc.communicate()
            assert out == b"hi" + NL
            assert err == b""
            assert proc.returncode == 0

        self.loop.run_until_complete(test())

    @unittest.skipUnless(tb.is_windows, "problem is windows related only")
    def test_windows_issue_153_bytes(self):
        """Winloop issue 153 is related to bringing back the shlex parser
        which because there is a different system involved from regular
        python subprocess's system to prevent the libuv library
        from doing something worse and needing to change up more code.
        """

        async def test():
            CMD = b"python -c \"import sys; print('hi')\""
            proc = await asyncio.create_subprocess_shell(
                CMD,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            out, err = await proc.communicate()
            assert out == b"hi\r\n"
            assert err == b""
            assert proc.returncode == 0

        self.loop.run_until_complete(test())

    def test_process_double_close(self):
        script = textwrap.dedent("""
            import os
            import sys
            from unittest import mock

            import asyncio

            pipes = []
            original_os_pipe = os.pipe
            def log_pipes():
                pipe = original_os_pipe()
                pipes.append(pipe)
                return pipe

            dups = []
            original_os_dup = os.dup
            def log_dups(*args, **kwargs):
                dup = original_os_dup(*args, **kwargs)
                dups.append(dup)
                return dup

            with mock.patch(
                "os.close", wraps=os.close
            ) as os_close, mock.patch(
                "os.pipe", new=log_pipes
            ), mock.patch(
                "os.dup", new=log_dups
            ):
                import uvloop


            async def test():
                proc = await asyncio.create_subprocess_exec(
                    sys.executable, "-c", "pass"
                )
                await proc.communicate()

            uvloop.run(test())

            stdin, stdout, stderr = dups
            (r, w), = pipes
            assert os_close.mock_calls == [
                mock.call(w),
                mock.call(r),
                mock.call(stderr),
                mock.call(stdout),
                mock.call(stdin),
            ]
        """)
        subprocess.run([sys.executable, "-c", script], check=True)


# @unittest.skipIf(tb.is_windows, "TODO")
class Test_AIO_Process(_TestProcess, tb.AIOTestCase):
    pass


# @unittest.skipIf(tb.is_windows, "handler closes problem.")
class TestAsyncio_UV_Process(_AsyncioTests, tb.UVTestCase):
    pass


class TestAsyncio_AIO_Process(_AsyncioTests, tb.AIOTestCase):
    pass


class Test_UV_Process_Delayed(tb.UVTestCase):
    class TestProto:
        def __init__(self, closed):
            self.lost = 0
            self.stages = []
            self.closed = closed

        def connection_made(self, transport):
            self.stages.append(("CM", transport))

        def pipe_data_received(self, fd, data):
            if fd == 1:
                self.stages.append(("STDOUT", data))

        def pipe_connection_lost(self, fd, exc):
            if fd == 1:
                self.stages.append(("STDOUT", "LOST"))

        def process_exited(self):
            self.stages.append("PROC_EXIT")

        def connection_lost(self, exc):
            self.stages.append(("CL", self.lost, exc))
            self.lost += 1
            self.closed.set_result(None)

    async def run_sub(
        self, **kwargs
    ) -> tuple[asyncio.SubprocessTransport, TestProto]:
        return await self.loop.subprocess_shell(
            lambda: self.TestProto(self.loop.create_future()),
            "echo 1",
            **kwargs,
        )

    def test_process_delayed_stdio__paused__stdin_pipe(self):
        transport, proto = self.loop.run_until_complete(
            self.run_sub(
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                __uvloop_sleep_after_fork=True,
            )
        )
        self.assertIsNot(transport, None)
        self.assertEqual(transport.get_returncode(), 0)

        stages_needed = (
            {
                ("CM", transport),
                "PROC_EXIT",
                ("STDOUT", b"1" + NL),
                ("STDOUT", "LOST"),
                ("CL", 0, None),
            }
            if not tb.is_windows
            else {
                ("CM", transport),
                "PROC_EXIT",
                ("STDOUT", b"1" + NL),
                ("STDOUT", "LOST"),
            }
        )
        self.assertEqual(set(proto.stages), stages_needed)

        # XXX: Resource leakage happens, this is also a common
        # problem within winloop itself.

    def test_process_delayed_stdio__paused__no_stdin(self):
        transport, proto = self.loop.run_until_complete(
            self.run_sub(
                stdin=None,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                __uvloop_sleep_after_fork=True,
            )
        )
        self.assertIsNot(transport, None)
        self.assertEqual(transport.get_returncode(), 0)
        self.assertEqual(
            set(proto.stages),
            {
                ("CM", transport),
                "PROC_EXIT",
                ("STDOUT", b"1" + NL),
                ("STDOUT", "LOST"),
                ("CL", 0, None),
            },
        )
        if tb.is_windows:
            transport.close()

    def test_process_delayed_stdio__not_paused__no_stdin(self):
        if os.environ.get("TRAVIS_OS_NAME") or os.environ.get(
            "GITHUB_WORKFLOW"
        ):
            if sys.platform in ["linux", "darwin"]:
                # Randomly crashes on Travis, can't reproduce locally.
                raise unittest.SkipTest()

        transport, proto = self.loop.run_until_complete(
            self.run_sub(
                stdin=None, stdout=subprocess.PIPE, stderr=subprocess.PIPE
            )
        )
        self.loop.run_until_complete(transport._wait())
        self.assertEqual(transport.get_returncode(), 0)
        self.assertIsNot(transport, None)
        self.assertEqual(
            set(proto.stages),
            {
                ("CM", transport),
                "PROC_EXIT",
                ("STDOUT", b"1" + NL),
                ("STDOUT", "LOST"),
                ("CL", 0, None),
            },
        )
