#ifndef __COMPAT_H__
#define __COMPAT_H__

#include <errno.h>
#include <stddef.h>
#include <signal.h>
#include <stdint.h> // intptr_t
#ifndef _WIN32
#include <sys/socket.h>
#include <sys/un.h>
#include <arpa/inet.h>
#include <unistd.h>
#else
#include <io.h>
#include <winsock2.h>
#include <shellapi.h> /* For the PyCommandLineToArgvW function */
#endif

#include "Python.h"
// Will add this in later.
// #include "pythoncapi_compat.h" /* backwards & forwards compatibility */
#include "uv.h"


/* We do not want to loose our bytesizes by accident */
#ifdef _WIN32
    typedef SOCKET uvloop_fd_t;
#else 
    typedef int uvloop_fd_t;
#endif

#ifndef EWOULDBLOCK
#define EWOULDBLOCK EAGAIN
#endif

#ifdef __APPLE__
#define PLATFORM_IS_APPLE 1
#else
#define PLATFORM_IS_APPLE 0
#endif


#ifdef __linux__
#  define PLATFORM_IS_LINUX 1
#  include <sys/epoll.h>
#else
#  define PLATFORM_IS_LINUX 0
#  define EPOLL_CTL_DEL 2
/* error C2016: C requires that a struct or union have at least one member on Windows
with default compilation flags. Therefore put dummy field for now. */
struct epoll_event {int dummyfield;};
int epoll_ctl(int epfd, int op, int fd, struct epoll_event *event) {
    return 0;
};
#endif


#ifdef _WIN32
int SIGCHLD = 0;
int SO_REUSEPORT = 0;

struct sockaddr_un {unsigned short sun_family; char* sun_path;};

int socketpair(int domain, int type, int protocol, int socket_vector[2]) {
    return 0;
}

/* redefine write as counterpart of unistd.h/write - Isochole */
int write(uvloop_fd_t fd, const void *buf, unsigned int count) {
    WSABUF wsa;
    unsigned long dbytes;
    wsa.buf = (char*)buf;
    wsa.len = (unsigned long)count;
    errno = WSASend(fd, &wsa, 1, &dbytes, 0, NULL, NULL);
    if (errno == SOCKET_ERROR) {
      errno = WSAGetLastError();
      if (errno == 10035)
        errno = EAGAIN;
      return -1;
    }
    else
      return dbytes;
}
#endif

PyObject *
MakeUnixSockPyAddr(struct sockaddr_un *addr)
{
#ifdef _WIN32
	return NULL;
#else
    if (addr->sun_family != AF_UNIX) {
        PyErr_SetString(
            PyExc_ValueError, "a UNIX socket addr was expected");
        return NULL;
    }

#ifdef __linux__
    int addrlen = sizeof (struct sockaddr_un);
    size_t linuxaddrlen = addrlen - offsetof(struct sockaddr_un, sun_path);
    if (linuxaddrlen > 0 && addr->sun_path[0] == 0) {
        return PyBytes_FromStringAndSize(addr->sun_path, linuxaddrlen);
    }
    else
#endif /* linux */
    {
        /* regular NULL-terminated string */
        return PyUnicode_DecodeFSDefault(addr->sun_path);
    }
#endif /* _WIN32 */
}

#ifdef _WIN32
#define PLATFORM_IS_WINDOWS 1
int getuid() {
	return 0;
}
#else
#define PLATFORM_IS_WINDOWS 0
#endif


#if PY_VERSION_HEX < 0x03070100

PyObject * Context_CopyCurrent(void) {
    return (PyObject *)PyContext_CopyCurrent();
};

int Context_Enter(PyObject *ctx) {
    return PyContext_Enter((PyContext *)ctx);
}

int Context_Exit(PyObject *ctx) {
    return PyContext_Exit((PyContext *)ctx);
}

#else

PyObject * Context_CopyCurrent(void) {
    return PyContext_CopyCurrent();
};

int Context_Enter(PyObject *ctx) {
    return PyContext_Enter(ctx);
}

int Context_Exit(PyObject *ctx) {
    return PyContext_Exit(ctx);
}

#endif

/* inlined from cpython/Modules/signalmodule.c
 * https://github.com/python/cpython/blob/v3.13.0a6/Modules/signalmodule.c#L1931-L1951
 * private _Py_RestoreSignals has been moved to CPython internals in Python 3.13
 * https://github.com/python/cpython/pull/106400 */

void
_Py_RestoreSignals(void)
{
#ifdef SIGPIPE
    PyOS_setsig(SIGPIPE, SIG_DFL);
#endif
#ifdef SIGXFZ
    PyOS_setsig(SIGXFZ, SIG_DFL);
#endif
#ifdef SIGXFSZ
    PyOS_setsig(SIGXFSZ, SIG_DFL);
#endif
}

#ifdef _WIN32
void PyOS_BeforeFork() {
    return;
}
void PyOS_AfterFork_Parent() {
    return;
}
void PyOS_AfterFork_Child() {
    return;
}
#endif


#ifdef _WIN32
/* For some strange reason this structure does not want to show up
 * when compiling in debug mode on 3.13+ on windows so lets redefine it as a macro */

/* IDK How big to make this so will just leave it at 1 in case somehow accidentally exposed */
#ifndef __Pyx_MonitoringEventTypes_CyGen_count
#define __Pyx_MonitoringEventTypes_CyGen_count 1
#endif /* __Pyx_MonitoringEventTypes_CyGen_count */
#endif


/* There is a bug with CX-Freeze on windows when compiled
 * to an exe this tries to fix it by seeing if alternate
 * workarounds like DEVNULL need to be provided.
 * SEE: https://github.com/Vizonex/Winloop/issues/126
 * There are several alternate workarounds to the problem but
 * what were going to attempt to do here is see if stdin, stdout, or stderr
 * are all mapped properly to 0, 1, 2. If these are -2 then the implementation
 * seen in subprocess.py will need to be applied where a handle is open with one closed
 * off... */

#ifdef _WIN32
#include <stdio.h>

/* if these show up as -2 console is deemed absent */
#define __UVLOOP_STDIN_BAD (_fileno(stdin) == -2)
#define __UVLOOP_STDOUT_BAD (_fileno(stdout) == -2)
#define __UVLOOP_STDERR_BAD (_fileno(stderr) == -2)


#include <windows.h>
#include <Python.h>


/* This comes from python itself as a well needed shortcut for 
 * helping to supply commandline arguments into uvloop on windows. 
 * part of sysmodule.c under the name make_sys_argv */
static PyObject *
MakeArgv(int argc, wchar_t * const * argv)
{
    PyObject *list = PyList_New(argc);
    if (list == NULL) {
        return NULL;
    }

    for (Py_ssize_t i = 0; i < argc; i++) {
        PyObject *v = PyUnicode_FromWideChar(argv[i], -1);
        if (v == NULL) {
            Py_DECREF(list);
            return NULL;
        }
        PyList_SET_ITEM(list, i, v);
    }
    return list;
}

PyObject* PyCommandLineToArgvW(PyObject* cmdline){
    PyObject* args;
    Py_ssize_t cmdline_length;
    int n_args;
    wchar_t* lpcmdline = PyUnicode_AsWideCharString(cmdline, &cmdline_length);

    if (lpcmdline == NULL){
        return NULL;
    }

    if (cmdline_length == 0){
        return PyList_New(0);
    }
    
    LPWSTR* data = CommandLineToArgvW(lpcmdline, &n_args);
    if (data == NULL){
        PyErr_SetFromWindowsErr(GetLastError());
        return NULL;
    }

    args = MakeArgv(n_args, data);
    LocalFree(data);
    return args;
}

#else

PyObject* PyCommandLineToArgvW(PyObject* cmdline){
    PyErr_SetString(PyExc_NotImplementedError, 
        "This function is not meant for unix based systems."
    );
    return NULL;
};


/* On Unix these are not needed, but we define it anyways so the
compiler doesn't wind up throwing a fit about it */
#define __UVLOOP_STDIN_BAD 0
#define __UVLOOP_STDOUT_BAD 0
#define __UVLOOP_STDERR_BAD 0
#endif


/* Leaving this here until futher notice. It's an optimization
will add in later... */

/* equivalent to sys._getframe in CPython.
 * It is brought here since calling sys._getframe in debug mode
 * or other scenarios can get costly.
 */
// PyObject* Sys_GetFrame(int depth){
//     PyFrameObject *f = PyThreadState_GetFrame(PyThreadState_Get());
//     while (depth > 0 && f != NULL) {
//         PyFrameObject *back = PyFrame_GetBack(f);
//         Py_DECREF(f);
//         f = back;
//         --depth;
//     }
//     if (f == NULL) {
//         PyErr_SetString(PyExc_ValueError,
//                         "call stack is not deep enough");
//         return NULL;
//     }
//     return (PyObject*)f;
// }



#endif // __COMPAT_H__