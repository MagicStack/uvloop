from libc.stdint cimport int8_t, uint64_t, uintptr_t, intptr_t

cdef extern from "includes/compat.h" nogil:
    ctypedef ssize_t uvloop_fd_t "uvloop_fd_t"

    int ntohl(int)
    int htonl(int)
    int ntohs(int)

    struct sockaddr:
        unsigned short sa_family
        char           sa_data[14]

    struct addrinfo:
        int            ai_flags
        int            ai_family
        int            ai_socktype
        int            ai_protocol
        size_t         ai_addrlen
        sockaddr*      ai_addr
        char*          ai_canonname
        addrinfo*      ai_next

    struct sockaddr_in:
        unsigned short sin_family
        unsigned short sin_port
        # ...

    struct sockaddr_in6:
        unsigned short sin6_family
        unsigned short sin6_port
        unsigned long  sin6_flowinfo
        # ...
        unsigned long  sin6_scope_id

    struct sockaddr_storage:
        unsigned short ss_family
        # ...

    const char *gai_strerror(int errcode)

    int socketpair(int domain, int type, int protocol, int socket_vector[2])

    int setsockopt(int socket, int level, int option_name,
                   const void *option_value, int option_len)

    struct sockaddr_un:
        unsigned short sun_family
        char*          sun_path
        # ...

    ssize_t write(uvloop_fd_t fd, const void *buf, size_t count)
    void _exit(int status)

    cdef int EWOULDBLOCK

    cdef int PLATFORM_IS_APPLE
    cdef int PLATFORM_IS_LINUX
    cdef int PLATFORM_IS_WINDOWS

    struct epoll_event:
        # We don't use the fields
        pass

    int EPOLL_CTL_DEL
    int epoll_ctl(int epfd, int op, int fd, epoll_event *event)
    object MakeUnixSockPyAddr(sockaddr_un *addr)

    # Checks if values are -2. T
    # this check only applies to windows and is used
    # to prevent cx-freeze bugs.
    int __UVLOOP_STDIN_BAD
    int __UVLOOP_STDOUT_BAD
    int __UVLOOP_STDERR_BAD

    # PyCommandLineToArgvW is based on CommandLineToArgvW
    # it is used for preventing shell corruption with libuv.
    list PyCommandLineToArgvW(str cmdline) # str -> list[str]


cdef extern from "includes/fork_handler.h":

    uint64_t MAIN_THREAD_ID
    int8_t MAIN_THREAD_ID_SET
    ctypedef void (*OnForkHandler)()
    void handleAtFork()
    void setForkHandler(OnForkHandler handler)
    void resetForkHandler()
    void setMainThreadID(uint64_t id)

    int pthread_atfork(
        void (*prepare)(),
        void (*parent)(),
        void (*child)())


cdef extern from * nogil:
    """
#ifdef _WIN32
#include <windows.h>
static inline uint64_t
__win_atomic_fetch_add(uint64_t *ptr, uint64_t val){
    return (uint64_t)InterlockedExchangeAdd64(
         (volatile LONG64 *)ptr, (LONG64)val);
}

static inline uint64_t
__win_atomic_fetch_sub(uint64_t *ptr, uint64_t val){
    return (uint64_t)InterlockedExchangeAdd64(
         (volatile LONG64 *)ptr, (LONG64)(0 - val));
}

#define __atomic_fetch_add(ptr, val, memorder) __win_atomic_fetch_add(ptr, val)
#define __atomic_fetch_sub(ptr, val, memorder) __win_atomic_fetch_sub(ptr, val)

/* We need ATOMIC RELAXED still */
#define __ATOMIC_RELAXED 0
#endif /* _WIN32 */
    """
    uint64_t __atomic_fetch_add(uint64_t *ptr, uint64_t val, int memorder)
    uint64_t __atomic_fetch_sub(uint64_t *ptr, uint64_t val, int memorder)

    cdef enum:
        __ATOMIC_RELAXED
