#ifndef DROIDPC_LEGACY_GRALLOC_H
#define DROIDPC_LEGACY_GRALLOC_H
#include <stdint.h>
#include <stddef.h>
/* Public Android gralloc 0.x ABI; private allocator state stays in the original module. */
typedef struct Handle { int version, numFds, numInts; int data[]; } Handle;
typedef const Handle *Buffer;
typedef struct Module Module;
typedef struct Device Device;
typedef struct Methods { int (*open)(const Module *, const char *, Device **); } Methods;
struct Module { uint32_t tag; uint16_t version, hal_version; const char *id, *name, *author; Methods *methods; void *dso; uintptr_t reserved[25]; };
struct Device { uint32_t tag, version; Module *module; uintptr_t reserved[12]; int (*close)(Device *); };
typedef struct Gralloc Gralloc;
struct Gralloc {
    Module common;
    int (*register_buffer)(const Gralloc *, Buffer);
    int (*unregister_buffer)(const Gralloc *, Buffer);
    int (*lock)(const Gralloc *, Buffer, int, int, int, int, int, void **);
    int (*unlock)(const Gralloc *, Buffer);
    int (*perform)(const Gralloc *, int, ...);
    int (*lock_ycbcr)(const Gralloc *, Buffer, int, int, int, int, int, void *);
    void *optional[6];
};
typedef struct Alloc Alloc;
struct Alloc { Device common; int (*alloc)(Alloc *, int, int, int, int, Buffer *, int *); int (*free)(Alloc *, Buffer); void (*dump)(Alloc *, char *, int); void *reserved[7]; };
_Static_assert(sizeof(Module) == (sizeof(void *) == 8 ? 248 : 128), "module ABI");
_Static_assert(sizeof(Device) == (sizeof(void *) == 8 ? 120 : 64), "device ABI");
_Static_assert(sizeof(Gralloc) == (sizeof(void *) == 8 ? 344 : 176), "gralloc ABI");
#endif
