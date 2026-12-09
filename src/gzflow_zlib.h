#ifndef GZFLOW_ZLIB_COMPAT_H
#define GZFLOW_ZLIB_COMPAT_H

#include <stddef.h>
#include <stdint.h>

/*
 * The build links against the system zlib runtime (libz.so.1), but the
 * development package and zlib.h are not guaranteed in a minimal container.
 * This ABI layout is stable for zlib 1.2.x/1.3.x on LP64 platforms.
 */

typedef unsigned char gz_zlib_byte;
typedef unsigned int gz_zlib_u_int;
typedef unsigned long gz_zlib_u_long;

typedef struct gz_zlib_stream_s {
    const gz_zlib_byte *next_in;
    gz_zlib_u_int avail_in;
    gz_zlib_u_long total_in;

    gz_zlib_byte *next_out;
    gz_zlib_u_int avail_out;
    gz_zlib_u_long total_out;

    char *msg;
    void *state;

    void *(*zalloc)(void *opaque, gz_zlib_u_int items,
                    gz_zlib_u_int size);
    void (*zfree)(void *opaque, void *address);
    void *opaque;

    int data_type;
    gz_zlib_u_long adler;
    gz_zlib_u_long reserved;
} gz_zlib_stream;

enum {
    GZ_ZLIB_OK = 0,
    GZ_ZLIB_STREAM_END = 1,
    GZ_ZLIB_NEED_DICT = 2,
    GZ_ZLIB_BUF_ERROR = -5,
    GZ_ZLIB_DATA_ERROR = -3,
    GZ_ZLIB_MEM_ERROR = -4,
    GZ_ZLIB_VERSION_ERROR = -6
};

extern int inflateInit2_(gz_zlib_stream *stream, int window_bits,
                         const char *version, int stream_size);
extern int inflate(gz_zlib_stream *stream, int flush);
extern int inflateEnd(gz_zlib_stream *stream);
extern int inflateSetDictionary(gz_zlib_stream *stream,
                                const gz_zlib_byte *dictionary,
                                gz_zlib_u_int dictionary_length);

extern int deflateInit2_(gz_zlib_stream *stream, int level, int method,
                         int window_bits, int mem_level, int strategy,
                         const char *version, int stream_size);
extern int deflate(gz_zlib_stream *stream, int flush);
extern int deflateEnd(gz_zlib_stream *stream);
extern int deflateSetDictionary(gz_zlib_stream *stream,
                                const gz_zlib_byte *dictionary,
                                gz_zlib_u_int dictionary_length);

#define GZ_ZLIB_NO_FLUSH 0
#define GZ_ZLIB_FINISH 4
#define GZ_ZLIB_DEFLATED 8
#define GZ_ZLIB_DEFAULT_COMPRESSION (-1)
#define GZ_ZLIB_DEFAULT_STRATEGY 0

#endif
