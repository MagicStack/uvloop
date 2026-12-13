cdef class Handle:
    cdef:
        Loop loop
        object context
        bint _cancelled

        str meth_name
        int cb_type
        void *callback
        object arg1, arg2, arg3, arg4

        object __weakref__

        readonly _source_traceback

    cdef inline _set_loop(self, Loop loop)
    cdef inline _set_context(self, object context)

    cdef inline _run(self)
    cdef _cancel(self)

    cdef _format_handle(self)


cdef class TimerHandle:
    cdef:
        object callback
        tuple args
        bint _cancelled
        UVTimer timer
        Loop loop
        object context
        tuple _debug_info
        object __weakref__
        object _when

    cdef _run(self)
    cdef _cancel(self)
    cdef inline _clear(self)

# These need exposure in order to be used in other places.
cdef new_Handle(Loop loop, object callback, object args, object context)

cdef new_MethodHandle(Loop loop, str name, method_t callback, object context,
                      object bound_to)

cdef new_MethodHandle1(Loop loop, str name, method1_t callback, object context,
                       object bound_to, object arg)

cdef new_MethodHandle2(Loop loop, str name, method2_t callback, object context,
                       object bound_to, object arg1, object arg2)

cdef new_MethodHandle3(Loop loop, str name, method3_t callback, object context,
                       object bound_to, object arg1, object arg2, object arg3)

