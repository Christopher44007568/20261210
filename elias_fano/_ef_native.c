#include <Python.h>
#include <stdint.h>

int efano_contains(
    uint64_t count,
    uint32_t low_bits,
    uint32_t rank_stride,
    uint64_t high_bit_length,
    uint64_t maximum_value,
    const uint64_t *low_words,
    const uint64_t *high_words,
    const uint64_t *rank_blocks,
    uint64_t query
);

static PyObject *ef_native_contains(PyObject *module, PyObject *arguments) {
    unsigned long long count;
    unsigned int low_bits;
    unsigned int rank_stride;
    unsigned long long high_bit_length;
    unsigned long long maximum_value;
    unsigned long long query;
    PyObject *low_object;
    PyObject *high_object;
    PyObject *rank_object;

    if (!PyArg_ParseTuple(
            arguments,
            "KIIKKKOOO",
            &count,
            &low_bits,
            &rank_stride,
            &high_bit_length,
            &maximum_value,
            &query,
            &low_object,
            &high_object,
            &rank_object)) {
        return NULL;
    }

    Py_buffer low_buffer = {0};
    Py_buffer high_buffer = {0};
    Py_buffer rank_buffer = {0};

    if (PyObject_GetBuffer(low_object, &low_buffer, PyBUF_CONTIG_RO) < 0) {
        return NULL;
    }
    if (PyObject_GetBuffer(high_object, &high_buffer, PyBUF_CONTIG_RO) < 0) {
        PyBuffer_Release(&low_buffer);
        return NULL;
    }
    if (PyObject_GetBuffer(rank_object, &rank_buffer, PyBUF_CONTIG_RO) < 0) {
        PyBuffer_Release(&low_buffer);
        PyBuffer_Release(&high_buffer);
        return NULL;
    }

    int result = efano_contains(
        (uint64_t)count,
        (uint32_t)low_bits,
        (uint32_t)rank_stride,
        (uint64_t)high_bit_length,
        (uint64_t)maximum_value,
        (const uint64_t *)low_buffer.buf,
        (const uint64_t *)high_buffer.buf,
        (const uint64_t *)rank_buffer.buf,
        (uint64_t)query
    );

    PyBuffer_Release(&rank_buffer);
    PyBuffer_Release(&high_buffer);
    PyBuffer_Release(&low_buffer);

    return PyLong_FromLong(result);
}

typedef struct {
    PyObject_HEAD
    uint64_t count;
    uint32_t low_bits;
    uint32_t rank_stride;
    uint64_t high_bit_length;
    uint64_t maximum_value;
    PyObject *low_object;
    PyObject *high_object;
    PyObject *rank_object;
    const uint64_t *low_words;
    const uint64_t *high_words;
    const uint64_t *rank_blocks;
} EfKernelObject;

static void ef_kernel_dealloc(EfKernelObject *self) {
    Py_XDECREF(self->rank_object);
    Py_XDECREF(self->high_object);
    Py_XDECREF(self->low_object);
    Py_TYPE(self)->tp_free((PyObject *)self);
}

static PyObject *ef_kernel_contains(EfKernelObject *self, PyObject *arguments) {
    unsigned long long query;
    if (!PyArg_ParseTuple(arguments, "K", &query)) {
        return NULL;
    }
    int result = efano_contains(
        self->count,
        self->low_bits,
        self->rank_stride,
        self->high_bit_length,
        self->maximum_value,
        self->low_words,
        self->high_words,
        self->rank_blocks,
        (uint64_t)query
    );
    return PyLong_FromLong(result);
}

static PyMethodDef ef_kernel_methods[] = {
    {
        "contains",
        (PyCFunction)ef_kernel_contains,
        METH_VARARGS,
        "Answer one exact membership query.",
    },
    {NULL, NULL, 0, NULL}
};

static PyTypeObject ef_kernel_type = {
    PyVarObject_HEAD_INIT(NULL, 0)
    .tp_name = "_ef_native.Kernel",
    .tp_basicsize = sizeof(EfKernelObject),
    .tp_flags = Py_TPFLAGS_DEFAULT,
    .tp_doc = "Cached exact Elias-Fano query kernel.",
    .tp_methods = ef_kernel_methods,
    .tp_dealloc = (destructor)ef_kernel_dealloc,
};

static PyObject *ef_native_make_kernel(PyObject *module, PyObject *arguments) {
    unsigned long long count;
    unsigned int low_bits;
    unsigned int rank_stride;
    unsigned long long high_bit_length;
    unsigned long long maximum_value;
    PyObject *low_object;
    PyObject *high_object;
    PyObject *rank_object;

    if (!PyArg_ParseTuple(
            arguments,
            "KIIKKOOO",
            &count,
            &low_bits,
            &rank_stride,
            &high_bit_length,
            &maximum_value,
            &low_object,
            &high_object,
            &rank_object)) {
        return NULL;
    }

    Py_buffer low_buffer = {0};
    Py_buffer high_buffer = {0};
    Py_buffer rank_buffer = {0};
    if (PyObject_GetBuffer(low_object, &low_buffer, PyBUF_CONTIG_RO) < 0 ||
        PyObject_GetBuffer(high_object, &high_buffer, PyBUF_CONTIG_RO) < 0 ||
        PyObject_GetBuffer(rank_object, &rank_buffer, PyBUF_CONTIG_RO) < 0) {
        PyBuffer_Release(&low_buffer);
        PyBuffer_Release(&high_buffer);
        PyBuffer_Release(&rank_buffer);
        return NULL;
    }

    EfKernelObject *kernel = PyObject_New(EfKernelObject, &ef_kernel_type);
    if (kernel == NULL) {
        PyBuffer_Release(&rank_buffer);
        PyBuffer_Release(&high_buffer);
        PyBuffer_Release(&low_buffer);
        return NULL;
    }

    kernel->count = (uint64_t)count;
    kernel->low_bits = (uint32_t)low_bits;
    kernel->rank_stride = (uint32_t)rank_stride;
    kernel->high_bit_length = (uint64_t)high_bit_length;
    kernel->maximum_value = (uint64_t)maximum_value;
    kernel->low_object = low_object;
    kernel->high_object = high_object;
    kernel->rank_object = rank_object;
    kernel->low_words = (const uint64_t *)low_buffer.buf;
    kernel->high_words = (const uint64_t *)high_buffer.buf;
    kernel->rank_blocks = (const uint64_t *)rank_buffer.buf;
    Py_INCREF(low_object);
    Py_INCREF(high_object);
    Py_INCREF(rank_object);

    PyBuffer_Release(&rank_buffer);
    PyBuffer_Release(&high_buffer);
    PyBuffer_Release(&low_buffer);
    return (PyObject *)kernel;
}

static PyMethodDef ef_native_methods[] = {
    {
        "contains",
        ef_native_contains,
        METH_VARARGS,
        "Exact Elias-Fano membership query.",
    },
    {
        "make_kernel",
        ef_native_make_kernel,
        METH_VARARGS,
        "Create a cached query kernel for one Elias-Fano table.",
    },
    {NULL, NULL, 0, NULL}
};

static struct PyModuleDef ef_native_module = {
    PyModuleDef_HEAD_INIT,
    "_ef_native",
    "Native CPython binding for the Elias-Fano kernel.",
    -1,
    ef_native_methods,
    NULL,
    NULL,
    NULL,
    NULL
};

PyMODINIT_FUNC PyInit__ef_native(void) {
    if (PyType_Ready(&ef_kernel_type) < 0) {
        return NULL;
    }
    return PyModule_Create(&ef_native_module);
}
