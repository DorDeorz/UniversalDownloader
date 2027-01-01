// Python inside the app, and the "programs" it may run (see ios/app/ios_process.py).

#define PY_SSIZE_T_CLEAN
#include <Python/Python.h>
#include <JavaScriptCore/JavaScriptCore.h>
#include <dlfcn.h>
#include <mach-o/getsect.h>
#include <mach-o/loader.h>
#include <pthread.h>
#include <signal.h>
#include <string.h>
#include <unistd.h>

#include "OrbidaCore.h"

// --- FFmpeg and ffprobe --------------------------------------------------------
//
// Both were written to run once per process: they leave their settings in
// global variables. Each library's variables are therefore copied when it is
// loaded, and put back before every run.

#define SEGMENTS 2
static const char *const segment_names[SEGMENTS] = {"__DATA", "__DATA_DIRTY"};

typedef struct {
    const char *name;
    void *library;
    int (*main)(int, char **);
    void (*stop)(void);
    FILE **out, **err;
    int *code;
    uint8_t *data[SEGMENTS];
    unsigned long size[SEGMENTS];
    uint8_t *copy[SEGMENTS];
} Tool;

static Tool tools[] = {{.name = "ffmpeg"}, {.name = "ffprobe"}};
static char frameworks[1024];

static Tool *find_tool(const char *name) {
    for (size_t i = 0; i < sizeof tools / sizeof *tools; i++)
        if (!strcmp(tools[i].name, name)) return &tools[i];
    return NULL;
}

static const char *load_tool(Tool *tool) {
    if (tool->library) return NULL;
    char path[1200];
    snprintf(path, sizeof path, "%s/%s.framework/%s", frameworks, tool->name, tool->name);
    void *library = dlopen(path, RTLD_NOW | RTLD_LOCAL);
    if (!library) return dlerror();
    tool->main = (int (*)(int, char **))dlsym(library, "orbida_main");
    tool->stop = (void (*)(void))dlsym(library, "orbida_stop");
    tool->out = dlsym(library, "orbida_out");
    tool->err = dlsym(library, "orbida_err");
    tool->code = dlsym(library, "orbida_code");
    Dl_info info;
    if (!tool->main || !tool->out || !tool->err || !tool->code || !dladdr((void *)tool->main, &info))
        return "the library lacks a function";
    for (int i = 0; i < SEGMENTS; i++) {
        tool->data[i] = getsegmentdata((const struct mach_header_64 *)info.dli_fbase, segment_names[i], &tool->size[i]);
        if (!tool->data[i]) continue;
        tool->copy[i] = malloc(tool->size[i]);
        if (!tool->copy[i]) return "out of memory";
        memcpy(tool->copy[i], tool->data[i], tool->size[i]);
    }
    tool->library = library;
    return NULL;
}

typedef struct { Tool *tool; int argc; char **argv; } Run;

static void *run_main(void *context) {
    Run *run = context;
    int code = run->tool->main(run->argc, run->argv);
    *run->tool->code = code;  // orbida_exit() sets it when the program leaves early
    return NULL;
}

static int big_thread(void *(*function)(void *), void *context) {
    pthread_attr_t attributes;
    pthread_t thread;
    pthread_attr_init(&attributes);
    pthread_attr_setstacksize(&attributes, 16 << 20);
    int failed = pthread_create(&thread, &attributes, function, context);
    pthread_attr_destroy(&attributes);
    if (!failed) pthread_join(thread, NULL);
    return failed;
}

// tool(name, arguments, out_fd, err_fd) -> exit code. The caller runs one at a time per tool.
static PyObject *native_tool(PyObject *self, PyObject *args) {
    const char *name;
    PyObject *list;
    int out_fd, err_fd;
    if (!PyArg_ParseTuple(args, "sO!ii", &name, &PyList_Type, &list, &out_fd, &err_fd)) return NULL;
    Tool *tool = find_tool(name);
    const char *problem = tool ? load_tool(tool) : "unknown tool";
    if (problem) return PyErr_Format(PyExc_OSError, "%s: %s", name, problem);

    Py_ssize_t argc = PyList_GET_SIZE(list);
    char **argv = calloc(argc + 1, sizeof *argv);
    if (!argv) return PyErr_NoMemory();
    PyObject *result = NULL;
    for (Py_ssize_t i = 0; i < argc; i++) {
        const char *text = PyUnicode_AsUTF8(PyList_GET_ITEM(list, i));
        if (!text || !(argv[i] = strdup(text))) goto done;
    }
    FILE *out = fdopen(dup(out_fd), "w"), *err = fdopen(dup(err_fd), "w");
    if (out && err) {
        setvbuf(err, NULL, _IOLBF, 0);
        int code = 1, failed;
        Py_BEGIN_ALLOW_THREADS
        for (int i = 0; i < SEGMENTS; i++)
            if (tool->copy[i]) memcpy(tool->data[i], tool->copy[i], tool->size[i]);
        *tool->out = out;
        *tool->err = err;
        *tool->code = 1;
        Run run = {tool, (int)argc, argv};
        failed = big_thread(run_main, &run);
        code = *tool->code;
        // FFmpeg catches these; the app itself must still end when asked to.
        signal(SIGINT, SIG_DFL);
        signal(SIGTERM, SIG_DFL);
        signal(SIGXCPU, SIG_DFL);
        Py_END_ALLOW_THREADS
        result = failed ? PyErr_Format(PyExc_OSError, "%s: no thread (%d)", name, failed) : PyLong_FromLong(code);
    } else {
        PyErr_SetFromErrno(PyExc_OSError);
    }
    if (out) fclose(out);
    if (err) fclose(err);
done:
    for (Py_ssize_t i = 0; i < argc; i++) free(argv[i]);
    free(argv);
    return result;
}

static PyObject *native_stop(PyObject *self, PyObject *args) {
    const char *name;
    if (!PyArg_ParseTuple(args, "s", &name)) return NULL;
    Tool *tool = find_tool(name);
    if (tool && tool->library && tool->stop) tool->stop();
    Py_RETURN_NONE;
}

// --- JavaScript ------------------------------------------------------------------

static char *copy_string(JSStringRef string) {
    size_t size = JSStringGetMaximumUTF8CStringSize(string);
    char *text = malloc(size);
    if (text) JSStringGetUTF8CString(string, text, size);
    JSStringRelease(string);
    return text;
}

typedef struct { const char *source; char *output, *error; } Script;

static JSValueRef evaluate(JSContextRef context, const char *source, char **error) {
    JSStringRef text = JSStringCreateWithUTF8CString(source);
    JSValueRef exception = NULL;
    JSValueRef value = JSEvaluateScript(context, text, NULL, NULL, 1, &exception);
    JSStringRelease(text);
    if (exception) {
        JSStringRef message = JSValueToStringCopy(context, exception, NULL);
        *error = message ? copy_string(message) : strdup("JavaScript error");
        return NULL;
    }
    return value;
}

// A context of this kind has no network, files or timers: only the language itself.
static void *run_script(void *argument) {
    Script *script = argument;
    JSGlobalContextRef context = JSGlobalContextCreate(NULL);
    char *ignored = NULL;
    evaluate(context,
             "var __lines = [];"
             "var print = (...items) => { __lines.push(items.map(String).join(' ')); };"
             "var console = { log: print, info: print, debug: print, warn() {}, error() {} };",
             &ignored);
    evaluate(context, script->source, &script->error);
    JSValueRef lines = evaluate(context, "__lines.map(line => line + '\\n').join('')", &ignored);
    JSStringRef text = lines ? JSValueToStringCopy(context, lines, NULL) : NULL;
    script->output = text ? copy_string(text) : strdup("");
    free(ignored);
    JSGlobalContextRelease(context);
    return NULL;
}

static PyObject *native_js(PyObject *self, PyObject *args) {
    Script script = {0};
    if (!PyArg_ParseTuple(args, "s", &script.source)) return NULL;
    int failed;
    Py_BEGIN_ALLOW_THREADS
    failed = big_thread(run_script, &script);
    Py_END_ALLOW_THREADS
    PyObject *result = failed ? PyErr_Format(PyExc_OSError, "no thread (%d)", failed)
                              : Py_BuildValue("sz", script.output, script.error);
    free(script.output);
    free(script.error);
    return result;
}

static PyMethodDef methods[] = {
    {"tool", native_tool, METH_VARARGS, NULL},
    {"stop", native_stop, METH_VARARGS, NULL},
    {"js", native_js, METH_VARARGS, NULL},
    {NULL, NULL, 0, NULL},
};
static struct PyModuleDef module = {PyModuleDef_HEAD_INIT, "_orbida", NULL, -1, methods, NULL, NULL, NULL, NULL};
static PyObject *create_module(void) { return PyModule_Create(&module); }

// --- Python ------------------------------------------------------------------------

static PyObject *api;

static char *problem_text(const char *step) {
    PyObject *error = PyErr_GetRaisedException();
    PyObject *text = error ? PyObject_Repr(error) : NULL;
    const char *utf8 = text ? PyUnicode_AsUTF8(text) : NULL;
    char *result = NULL;
    asprintf(&result, "%s: %s", step, utf8 ? utf8 : "unknown");
    PyErr_Clear();
    Py_XDECREF(text);
    Py_XDECREF(error);
    return result;
}

char *orbida_start(const char *resources) {
    snprintf(frameworks, sizeof frameworks, "%s/Frameworks", resources);

    PyPreConfig preconfig;
    PyPreConfig_InitIsolatedConfig(&preconfig);
    preconfig.utf8_mode = 1;
    PyStatus status = Py_PreInitialize(&preconfig);
    if (PyStatus_Exception(status)) return strdup(status.err_msg);

    PyImport_AppendInittab("_orbida", create_module);
    PyConfig config;
    PyConfig_InitIsolatedConfig(&config);
    config.buffered_stdio = 0;
    config.write_bytecode = 0;  // the app's folder is read-only
    config.install_signal_handlers = 0;

    char path[1200];
    snprintf(path, sizeof path, "%s/python", resources);
    status = PyConfig_SetBytesString(&config, &config.home, path);
    if (!PyStatus_Exception(status)) status = PyConfig_Read(&config);
    const char *const folders[] = {"app", "app_packages"};
    for (int i = 0; i < 2 && !PyStatus_Exception(status); i++) {
        snprintf(path, sizeof path, "%s/%s", resources, folders[i]);
        wchar_t *wide = Py_DecodeLocale(path, NULL);
        status = PyWideStringList_Append(&config.module_search_paths, wide);
        PyMem_RawFree(wide);
    }
    if (!PyStatus_Exception(status)) status = Py_InitializeFromConfig(&config);
    PyConfig_Clear(&config);
    if (PyStatus_Exception(status)) return strdup(status.err_msg ? status.err_msg : "Python did not start");

    char *problem = NULL;
    PyObject *native = PyImport_ImportModule("_orbida");
    PyObject *app = native ? PyImport_ImportModule("orbida_ios") : NULL;
    PyObject *started = app ? PyObject_CallMethod(app, "start", "O", native) : NULL;
    api = started ? PyObject_GetAttrString(app, "api") : NULL;
    if (!api) problem = problem_text("start");
    Py_XDECREF(started);
    Py_XDECREF(app);
    Py_XDECREF(native);
    PyEval_SaveThread();  // from here on every call takes the lock itself
    return problem;
}

char *orbida_call(const char *request) {
    if (!api) return strdup("{\"error\": \"Python is not running\"}");
    PyGILState_STATE state = PyGILState_Ensure();
    PyObject *answer = PyObject_CallFunction(api, "s", request);
    const char *text = answer ? PyUnicode_AsUTF8(answer) : NULL;
    char *result = strdup(text ? text : "{\"error\": \"Python failed\"}");
    if (!text) PyErr_Print();
    Py_XDECREF(answer);
    PyGILState_Release(state);
    return result;
}
