Here are two concrete fixes you can apply. They target the issues fantix raised today.

**Note:** On the current `win` branch, `PseudoSocket.dup()` already uses `socket_dup` (not `os.dup`), and `socket_dup = socket.dup` is already in `stdlib.pxi`. So that part is done. The remaining problem is **native-width socket values** (`int` truncates on Win64).

---

### Fix 1 — `PseudoSocket`: store `_fd` as native width

**File: `uvloop/pseudosock.pyx`**

```cython
cdef class PseudoSocket:
    cdef:
        int _family
        int _type
        int _proto
        # Was: int _fd
        # On Win64, SOCKET / uv_os_fd_t is pointer-sized.
        uv.uv_os_fd_t _fd
        object _peername
        object _sockname

    # Was: def __init__(self, int family, int type, int proto, int fd):
    def __init__(self, int family, int type, int proto, uv.uv_os_fd_t fd):
        self._family = family
        self._type = type
        self._proto = proto
        self._fd = fd
        self._peername = None
        self._sockname = None

    # ... rest unchanged ...

    def fileno(self):
        return self._fd

    def dup(self):
        # Already correct on current branch; keep as-is:
        fd = socket_dup(self._fd)
        sock = socket_socket(self._family, self._type, self._proto, fileno=fd)
        sock.settimeout(0)
        return sock
```

Also update the close path that zeros the cached socket (in `uvloop/handles/handle.pyx`):

```cython
# in UVSocketHandle._close
if self.__cached_socket is not None:
    (<PseudoSocket>self.__cached_socket)._fd = <uv.uv_os_fd_t>-1
```

(`-1` still works; the cast keeps the type consistent.)

---

### Fix 2 — TCP / UDP open + get-socket paths: stop narrowing to `int`

**File: `uvloop/handles/tcp.pyx`**

```cython
# Was: cdef __tcp_open(UVStream handle, int sockfd):
cdef __tcp_open(UVStream handle, uv.uv_os_sock_t sockfd):
    cdef int err
    err = uv.uv_tcp_open(<uv.uv_tcp_t *>handle._handle, sockfd)
    if err < 0:
        exc = convert_error(err)
        raise exc


cdef __tcp_get_socket(UVSocketHandle handle):
    cdef:
        int buf_len = sizeof(system.sockaddr_storage)
        # Was: int fileno
        uv.uv_os_fd_t fileno
        int err
        system.sockaddr_storage buf

    fileno = handle._fileno()

    err = uv.uv_tcp_getsockname(<uv.uv_tcp_t*>handle._handle,
                                <system.sockaddr*>&buf,
                                &buf_len)
    if err < 0:
        raise convert_error(err)

    return PseudoSocket(buf.ss_family, uv.SOCK_STREAM, 0, fileno)
```

And the methods that call it:

```cython
# TCPServer
cdef _open(self, uv.uv_os_sock_t sockfd):
    self._ensure_alive()
    try:
        __tcp_open(<UVStream>self, sockfd)
    except Exception as exc:
        self._fatal_error(exc, True)
    else:
        self._mark_as_open()

# TCPTransport
cdef _open(self, uv.uv_os_sock_t sockfd):
    self._ensure_alive()
    __tcp_open(<UVStream>self, sockfd)
```

**File: `uvloop/handles/udp.pyx`**

```cython
# Was: cdef open(self, int family, int sockfd):
cdef open(self, int family, uv.uv_os_sock_t sockfd):
    if family in (uv.AF_INET, uv.AF_INET6, uv.AF_UNIX):
        self._family = family
    else:
        raise ValueError(
            'cannot open a UDP handle, invalid family {}'.format(family))

    cdef int err
    err = uv.uv_udp_open(<uv.uv_udp_t*>self._handle, sockfd)

    if err < 0:
        exc = convert_error(err)
        raise exc
```

**File: `uvloop/handles/handle.pxd`**

```cython
# Was: cdef _open(self, int sockfd)
cdef _open(self, uv.uv_os_sock_t sockfd)
```

**File: `uvloop/handles/handle.pyx`** (declaration match)

```cython
cdef _open(self, uv.uv_os_sock_t sockfd):
    raise NotImplementedError
```

---

### Optional but recommended: fix the `uv_os_sock_t` typedef

In `uvloop/includes/uv.pxd` you currently have:

```cython
ctypedef int uv_os_sock_t
```

On Windows that is wrong (`SOCKET` is pointer-sized). Prefer aligning with what `compat.h` already does for `uvloop_fd_t`, e.g.:

```cython
# Rough approach — exact form depends on how you want to mirror uv.h:
from libc.stdint cimport intptr_t
# On Windows SOCKET is UINT_PTR; intptr_t / uvloop_fd_t is the practical choice in this codebase.
ctypedef system.uvloop_fd_t uv_os_sock_t
```

Or declare it via the real header the way `uv_os_fd_t` is already handled:

```cython
ctypedef intptr_t uv_os_sock_t "uv_os_sock_t"   # only if the platform header makes this safe
```

If you leave `uv_os_sock_t` as `int`, the casts in `__tcp_open` / `uv_udp_open` still risk truncation at the Cython boundary. Changing the typedef (or consistently using `uv.uv_os_fd_t` / `system.uvloop_fd_t` for socket fds) is the robust fix.

---

### Suggested regression tests (what fantix asked for)

1. **`AF_INET` PseudoSocket / `dup()` on Windows**  
   - Create a server, take `server.sockets[0]`.  
   - `dup()` it.  
   - Assert duplicate is non-blocking and non-inheritable.  
   - Close the duplicate; assert the original is still usable.

2. **Native-width preservation** (conversion-only, no real huge SOCKET required):  
   - Construct `PseudoSocket(AF_INET, SOCK_STREAM, 0, (1 << 32) + 42)`.  
   - Assert `fileno() == (1 << 32) + 42` (no truncation / no `OverflowError`).

---

### Apply order

1. `uv.pxd` / sock type (if you touch the typedef).  
2. `pseudosock.pyx` + the `_fd = -1` cast in `handle.pyx`.  
3. `tcp.pyx` / `udp.pyx` / `handle.pxd` / `handle.pyx` open paths.  
4. Add the two tests.  
5. Push and ping fantix for re-review.

If you want, I can also draft the full test methods in the style of the existing `tests/` files.