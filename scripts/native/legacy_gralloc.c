#define _GNU_SOURCE
#include "legacy_gralloc.h"
#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <pthread.h>
#include <stdarg.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <unistd.h>

#define BLOB 33
#define FLEX_YUV 35
#define YV12 0x32315659
#define MAGIC 0x44504342
#define MAX_BLOB (64 * 1024 * 1024)
__attribute__((visibility("default"))) Gralloc HMI;
static Gralloc *original;
static Methods methods;
static pthread_mutex_t mutex = PTHREAD_MUTEX_INITIALIZER;
typedef struct Mapping { Buffer handle; void *address; unsigned locks; struct Mapping *next; } Mapping;
static Mapping *mappings;
typedef struct { Alloc base; Alloc *original; } Proxy;

static int is_blob(Buffer b) {
    return b && b->version == (int)sizeof(Handle) && b->numFds == 1 && b->numInts == 3 && b->data[1] == MAGIC;
}
static int valid_blob(Buffer b) {
    struct stat st;
    if (!is_blob(b) || b->data[2] <= 0 || b->data[2] > MAX_BLOB || b->data[3] != BLOB) return -EINVAL;
    int seals = fcntl(b->data[0], F_GET_SEALS);
    if (seals < 0 || !(seals & F_SEAL_SHRINK) || fstat(b->data[0], &st) || !S_ISREG(st.st_mode) || st.st_size < b->data[2]) return -EINVAL;
    return 0;
}
static int register_buffer(const Gralloc *m, Buffer b) {
    (void)m;
    return is_blob(b) ? valid_blob(b) : original->register_buffer(original, b);
}
static int unregister_buffer(const Gralloc *m, Buffer b) {
    (void)m;
    if (!is_blob(b)) return original->unregister_buffer(original, b);
    int result = valid_blob(b);
    pthread_mutex_lock(&mutex);
    for (Mapping *p = mappings; p; p = p->next) if (p->handle == b) result = -EBUSY;
    pthread_mutex_unlock(&mutex);
    return result;
}
static int lock_buffer(const Gralloc *m, Buffer b, int usage, int x, int y, int w, int h, void **out) {
    (void)m;
    if (!is_blob(b)) return original->lock(original, b, usage, x, y, w, h, out);
    if (!out || valid_blob(b) || x < 0 || y != 0 || w < 0 || h != 1 || x > b->data[2] || w > b->data[2] - x) return -EINVAL;
    pthread_mutex_lock(&mutex);
    Mapping *p;
    for (p = mappings; p && p->handle != b; p = p->next) {}
    if (!p) {
        p = calloc(1, sizeof(*p));
        if (!p) { pthread_mutex_unlock(&mutex); return -ENOMEM; }
        p->address = mmap(NULL, b->data[2], PROT_READ | PROT_WRITE, MAP_SHARED, b->data[0], 0);
        if (p->address == MAP_FAILED) { int error = -errno; free(p); pthread_mutex_unlock(&mutex); return error; }
        p->handle = b; p->next = mappings; mappings = p;
    }
    p->locks++; *out = p->address;
    pthread_mutex_unlock(&mutex);
    return 0;
}
static int unlock_buffer(const Gralloc *m, Buffer b) {
    (void)m;
    if (!is_blob(b)) return original->unlock(original, b);
    pthread_mutex_lock(&mutex);
    Mapping **link = &mappings;
    while (*link && (*link)->handle != b) link = &(*link)->next;
    if (!*link) { pthread_mutex_unlock(&mutex); return -EINVAL; }
    Mapping *p = *link;
    if (--p->locks == 0) { munmap(p->address, b->data[2]); *link = p->next; free(p); }
    pthread_mutex_unlock(&mutex);
    return 0;
}
static int lock_ycbcr(const Gralloc *m, Buffer b, int usage, int x, int y, int w, int h, void *out) {
    (void)m;
    return is_blob(b) ? -EINVAL : original->lock_ycbcr(original, b, usage, x, y, w, h, out);
}
static int perform(const Gralloc *m, int op, ...) {
    (void)m;
    va_list args; va_start(args, op);
    int result = -EINVAL;
    if (op == 0x40000002) {
        int *fd = va_arg(args, int *);
        result = original->perform(original, op, fd);
    } else if (op == 4) {
        Buffer b = va_arg(args, Buffer); void *info = va_arg(args, void *);
        if (!is_blob(b)) result = original->perform(original, op, b, info);
    }
    va_end(args); return result;
}
static int allocate(Alloc *d, int w, int h, int format, int usage, Buffer *out, int *stride) {
    if (!out || !stride) return -EINVAL;
    *out = NULL;
    if (format != BLOB) {
        Alloc *a = ((Proxy *)d)->original;
        int result = a->alloc(a, w, h, format == FLEX_YUV ? YV12 : format, usage, out, stride);
        if (!result && format == FLEX_YUV) *stride = 0;
        return result;
    }
    if (w <= 0 || w > MAX_BLOB || h != 1) return -EINVAL;
    int fd = (int)syscall(SYS_memfd_create, "droidpc-camera", MFD_CLOEXEC | MFD_ALLOW_SEALING);
    if (fd < 0) return -errno;
    if (ftruncate(fd, w) || fcntl(fd, F_ADD_SEALS, F_SEAL_SHRINK | F_SEAL_GROW | F_SEAL_SEAL)) { int error = -errno; close(fd); return error; }
    Handle *b = malloc(sizeof(*b) + 4 * sizeof(int));
    if (!b) { close(fd); return -ENOMEM; }
    *b = (Handle){sizeof(*b), 1, 3};
    b->data[0] = fd; b->data[1] = MAGIC; b->data[2] = w; b->data[3] = BLOB;
    *out = b; *stride = w; return 0;
}
static int release(Alloc *d, Buffer b) {
    if (!is_blob(b)) { Alloc *a = ((Proxy *)d)->original; return a->free(a, b); }
    int result = unregister_buffer(&HMI, b);
    if (result) return result;
    close(b->data[0]); free((void *)b); return 0;
}
static int close_device(Device *d) {
    Proxy *p = (Proxy *)d;
    int result = p->original->common.close(&p->original->common);
    free(p); return result;
}
static int open_device(const Module *m, const char *name, Device **out) {
    (void)m;
    if (!original || !out || strcmp(name, "gpu0")) return -EINVAL;
    Device *device = NULL;
    int result = original->common.methods->open(&original->common, name, &device);
    if (result) return result;
    Proxy *p = calloc(1, sizeof(*p));
    if (!p) { device->close(device); return -ENOMEM; }
    p->original = (Alloc *)device; p->base = *p->original;
    p->base.common.module = &HMI.common; p->base.common.close = close_device;
    p->base.alloc = allocate; p->base.free = release; p->base.dump = NULL;
    *out = &p->base.common; return 0;
}
__attribute__((constructor)) static void initialize(void) {
#if UINTPTR_MAX == UINT64_MAX
    const char *path = "/vendor/lib64/libdroidpc_gralloc_original.so";
#else
    const char *path = "/vendor/lib/libdroidpc_gralloc_original.so";
#endif
    void *library = dlopen(path, RTLD_NOW | RTLD_LOCAL);
    if (!library) return;
    original = dlsym(library, "HMI");
    if (!original || original->common.version != 1 || !original->lock || !original->lock_ycbcr || !original->perform) { original = NULL; return; }
    HMI = *original;
    methods.open = open_device; HMI.common.methods = &methods;
    HMI.register_buffer = register_buffer; HMI.unregister_buffer = unregister_buffer;
    HMI.lock = lock_buffer; HMI.unlock = unlock_buffer; HMI.lock_ycbcr = lock_ycbcr; HMI.perform = perform;
}
