/*******************************************************************************
#                                                                              #
#      MJPG-streamer allows to stream JPG frames from an input-plugin          #
#      to several output plugins                                               #
#                                                                              #
#      Copyright (C) 2007 Tom Stöveken                                         #
#                                                                              #
# This program is free software; you can redistribute it and/or modify         #
# it under the terms of the GNU General Public License as published by         #
# the Free Software Foundation; version 2 of the License.                      #
#                                                                              #
# This program is distributed in the hope that it will be useful,              #
# but WITHOUT ANY WARRANTY; without even the implied warranty of               #
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the                #
# GNU General Public License for more details.                                 #
#                                                                              #
# You should have received a copy of the GNU General Public License            #
# along with this program; if not, write to the Free Software                  #
# Foundation, Inc., 59 Temple Place, Suite 330, Boston, MA  02111-1307  USA    #
#                                                                              #
*******************************************************************************/

/* RTSP/RTP JPEG output using GStreamer's session and transport implementation. */
#include <errno.h>
#include <getopt.h>
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <syslog.h>
#include <time.h>
#include <gst/app/gstappsrc.h>
#include <gst/rtsp-server/rtsp-server.h>
#include "../../utils.h"
#include "../../mjpg_streamer.h"

typedef struct {
    globals *global;
    int input_number;
    char *address, *port, *path;
    GstRTSPServer *server;
    GMainContext *main_context;
    GMainLoop *loop;
    guint source_id, cleanup_id;
    pthread_t worker;
    gint stopping;
    int started;
} rtsp_context;

typedef struct {
    rtsp_context *context;
    int first, width, height;
} media_context;

static rtsp_context servers[MAX_OUTPUT_PLUGINS];
static unsigned int active_servers;

static void help(void)
{
    fprintf(stderr, "RTSP output (RTP/JPEG):\n"
            "  -p, --port PORT     RTSP TCP port (default 8554)\n"
            "  -l, --listen IP     Bind address (default 127.0.0.1)\n"
            "  -m, --mount PATH    Stream path (default /stream)\n"
            "  -i, --input INDEX   Input plugin (default 0)\n");
}

static int number(const char *text, int low, int high)
{
    char *end;
    errno = 0;
    long value = strtol(text, &end, 10);
    return errno || end == text || *end || value < low || value > high ? -1 : (int)value;
}

/* Only parse JPEG framing; RTP payloads and quantization are handled by GStreamer. */
static int jpeg_size(const unsigned char *data, size_t size, int *width, int *height)
{
    size_t offset = 2;
    if (size < 4 || data[0] != 0xff || data[1] != 0xd8)
        return -1;
    while (offset + 3 < size) {
        if (data[offset++] != 0xff)
            return -1;
        while (offset < size && data[offset] == 0xff)
            offset++;
        if (offset >= size)
            return -1;
        unsigned char marker = data[offset++];
        if (marker == 0xda || marker == 0xd9)
            return -1;
        if (marker == 0x01 || (marker >= 0xd0 && marker <= 0xd8))
            continue;
        if (offset + 2 > size)
            return -1;
        size_t length = ((size_t)data[offset] << 8) | data[offset + 1];
        if (length < 2 || length > size - offset)
            return -1;
        if (marker == 0xc0 || marker == 0xc1 || marker == 0xc2) {
            if (length < 8)
                return -1;
            *height = ((int)data[offset + 3] << 8) | data[offset + 4];
            *width = ((int)data[offset + 5] << 8) | data[offset + 6];
            return *width && *height ? 0 : -1;
        }
        offset += length;
    }
    return -1;
}

static void need_data(GstElement *source, guint requested, gpointer user_data)
{
    media_context *media = user_data;
    rtsp_context *context = media->context;
    input *in = &context->global->in[context->input_number];
    GstBuffer *buffer = NULL;
    int width = 0, height = 0;
    (void)requested;
    pthread_mutex_lock(&in->db);
    /* Bound every wait so camera loss cannot prevent RTSP shutdown. */
    while (!g_atomic_int_get(&context->stopping) && !context->global->stop) {
        if (!media->first || in->size <= 0) {
            struct timespec until;
            clock_gettime(CLOCK_REALTIME, &until);
            until.tv_sec++;
            pthread_cond_timedwait(&in->db_update, &in->db, &until);
        }
        media->first = 0;
        if (g_atomic_int_get(&context->stopping) || context->global->stop)
            break;
        if (in->size > 0 && in->buf &&
            jpeg_size(in->buf, in->size, &width, &height) == 0) {
            buffer = gst_buffer_new_allocate(NULL, in->size, NULL);
            if (buffer)
                gst_buffer_fill(buffer, 0, in->buf, in->size);
            break;
        }
    }
    pthread_mutex_unlock(&in->db);
    if (!buffer) {
        gst_app_src_end_of_stream(GST_APP_SRC(source));
        return;
    }
    if (width != media->width || height != media->height) {
        GstCaps *caps = gst_caps_new_simple("image/jpeg", "width", G_TYPE_INT, width,
                                           "height", G_TYPE_INT, height,
                                           "framerate", GST_TYPE_FRACTION, 0, 1, NULL);
        gst_app_src_set_caps(GST_APP_SRC(source), caps);
        gst_caps_unref(caps);
        media->width = width;
        media->height = height;
    }
    gst_app_src_push_buffer(GST_APP_SRC(source), buffer);
}

static void configure_media(GstRTSPMediaFactory *factory, GstRTSPMedia *media, gpointer user_data)
{
    GstElement *element = gst_rtsp_media_get_element(media);
    GstElement *source = gst_bin_get_by_name_recurse_up(GST_BIN(element), "camera");
    media_context *context = g_new0(media_context, 1);
    (void)factory;
    context->context = user_data;
    context->first = 1;
    /* Lifetime is tied to appsrc: streaming callbacks finish before it is freed. */
    g_object_set_data_full(G_OBJECT(source), "camera-context", context, g_free);
    g_signal_connect(source, "need-data", G_CALLBACK(need_data), context);
    gst_object_unref(source);
    gst_object_unref(element);
}

static gboolean cleanup_sessions(gpointer user_data)
{
    rtsp_context *context = user_data;
    GstRTSPSessionPool *pool = gst_rtsp_server_get_session_pool(context->server);
    gst_rtsp_session_pool_cleanup(pool);
    g_object_unref(pool);
    return G_SOURCE_CONTINUE;
}

static void *worker_thread(void *arg)
{
    rtsp_context *context = arg;
    g_main_context_push_thread_default(context->main_context);
    g_main_loop_run(context->loop);
    g_main_context_pop_thread_default(context->main_context);
    return NULL;
}

int output_init(output_parameter *param, int id)
{
    if (id < 0 || id >= MAX_OUTPUT_PLUGINS)
        return 1;
    rtsp_context *context = &servers[id];
    context->global = param->global;
    context->address = "127.0.0.1";
    context->port = "8554";
    context->path = "/stream";
    context->input_number = 0;
    param->argv[0] = "RTSP output";
    reset_getopt();
    static const struct option options[] = {
        {"help", no_argument, NULL, 'h'}, {"port", required_argument, NULL, 'p'},
        {"listen", required_argument, NULL, 'l'}, {"mount", required_argument, NULL, 'm'},
        {"input", required_argument, NULL, 'i'}, {NULL, 0, NULL, 0}
    };
    int option;
    while ((option = getopt_long_only(param->argc, param->argv, "hp:l:m:i:", options, NULL)) != -1) {
        switch (option) {
        case 'p': context->port = optarg; break;
        case 'l': context->address = optarg; break;
        case 'm': context->path = optarg; break;
        case 'i': context->input_number = number(optarg, 0, context->global->incnt - 1); break;
        default: help(); return 1;
        }
    }
    if (number(context->port, 1, 65535) < 0 || context->input_number < 0 ||
        context->input_number >= context->global->incnt || context->path[0] != '/' ||
        strpbrk(context->path, " \t\r\n?#")) {
        OPRINT("invalid RTSP port, input or mount path\n");
        return 1;
    }
    GError *error = NULL;
    if (!gst_init_check(NULL, NULL, &error)) {
        OPRINT("GStreamer initialization failed: %s\n", error ? error->message : "unknown");
        g_clear_error(&error);
        return 1;
    }
    GstElement *payloader = gst_element_factory_make("rtpjpegpay", NULL);
    GstElement *source = gst_element_factory_make("appsrc", NULL);
    if (!payloader || !source) {
        OPRINT("missing GStreamer appsrc/rtpjpegpay; install base and good plugins\n");
        if (payloader) gst_object_unref(payloader);
        if (source) gst_object_unref(source);
        return 1;
    }
    gst_object_unref(payloader);
    gst_object_unref(source);
    context->main_context = g_main_context_new();
    context->loop = g_main_loop_new(context->main_context, FALSE);
    context->server = gst_rtsp_server_new();
    gst_rtsp_server_set_address(context->server, context->address);
    gst_rtsp_server_set_service(context->server, context->port);
    GstRTSPMountPoints *mounts = gst_rtsp_server_get_mount_points(context->server);
    GstRTSPMediaFactory *factory = gst_rtsp_media_factory_new();
    gst_rtsp_media_factory_set_launch(factory,
        "( appsrc name=camera is-live=true format=time do-timestamp=true block=false "
        "max-bytes=0 ! queue max-size-buffers=2 leaky=downstream ! rtpjpegpay name=pay0 pt=26 )");
    gst_rtsp_media_factory_set_shared(factory, TRUE);
    g_signal_connect(factory, "media-configure", G_CALLBACK(configure_media), context);
    gst_rtsp_mount_points_add_factory(mounts, context->path, factory);
    g_object_unref(mounts);
    context->source_id = gst_rtsp_server_attach(context->server, context->main_context);
    if (!context->source_id) {
        OPRINT("could not bind RTSP listener on %s:%s\n", context->address, context->port);
        g_object_unref(context->server);
        g_main_loop_unref(context->loop);
        g_main_context_unref(context->main_context);
        return 1;
    }
    GSource *cleanup = g_timeout_source_new_seconds(2);
    g_source_set_callback(cleanup, cleanup_sessions, context, NULL);
    context->cleanup_id = g_source_attach(cleanup, context->main_context);
    g_source_unref(cleanup);
    active_servers++;
    OPRINT("RTSP listening on %s:%s%s (input %d)\n", context->address, context->port,
           context->path, context->input_number);
    return 0;
}

int output_run(int id)
{
    rtsp_context *context = &servers[id];
    int result = pthread_create(&context->worker, NULL, worker_thread, context);
    context->started = result == 0;
    return result;
}

static GstRTSPFilterResult remove_client(GstRTSPServer *server, GstRTSPClient *client, gpointer data)
{
    (void)server; (void)data;
    gst_rtsp_client_close(client);
    return GST_RTSP_FILTER_REMOVE;
}

static GstRTSPFilterResult remove_session(GstRTSPSessionPool *pool, GstRTSPSession *session, gpointer data)
{
    (void)pool; (void)session; (void)data;
    return GST_RTSP_FILTER_REMOVE;
}

int output_stop(int id)
{
    rtsp_context *context = &servers[id];
    g_atomic_int_set(&context->stopping, 1);
    input *in = &context->global->in[context->input_number];
    pthread_mutex_lock(&in->db);
    pthread_cond_broadcast(&in->db_update);
    pthread_mutex_unlock(&in->db);
    gst_rtsp_server_client_filter(context->server, remove_client, NULL);
    g_main_loop_quit(context->loop);
    if (context->started)
        pthread_join(context->worker, NULL);
    GstRTSPSessionPool *pool = gst_rtsp_server_get_session_pool(context->server);
    gst_rtsp_session_pool_filter(pool, remove_session, NULL);
    g_object_unref(pool);
    GSource *cleanup = g_main_context_find_source_by_id(context->main_context, context->cleanup_id);
    if (cleanup) g_source_destroy(cleanup);
    GSource *source = g_main_context_find_source_by_id(context->main_context, context->source_id);
    if (source) g_source_destroy(source);
    g_object_unref(context->server);
    g_main_loop_unref(context->loop);
    g_main_context_unref(context->main_context);
    if (--active_servers == 0) {
        /* dlclose follows output_stop: no library task may outlive this module. */
        gst_rtsp_thread_pool_cleanup();
        gst_deinit();
    }
    return 0;
}
