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

/* UDP snapshot protocol originally by Dimitrios Zachariadis (2010).
 * Datagram filenames are now confined to --folder. */
#include <errno.h>
#include <fcntl.h>
#include <getopt.h>
#include <limits.h>
#include <netdb.h>
#include <poll.h>
#include <pthread.h>
#include <signal.h>
#include <spawn.h>
#include <stdatomic.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <syslog.h>
#include <time.h>
#include <unistd.h>
#include "../../utils.h"
#include "../../mjpg_streamer.h"

extern char **environ;
typedef struct {
    globals *global;
    int input_number, socket_fd, folder_fd, delay, started;
    char *address, *port, *command;
    char folder[PATH_MAX];
    pthread_t worker;
    atomic_int stopping;
    unsigned int counter;
} udp_context;
static udp_context servers[MAX_OUTPUT_PLUGINS];

static void help(void)
{
    fprintf(stderr, "UDP-triggered snapshots:\n"
            "  -p, --port PORT     UDP request port (required)\n"
            "  -l, --listen IP     Bind address (default 127.0.0.1)\n"
            "  -f, --folder DIR    Existing snapshot directory (default /tmp)\n"
            "  -d, --delay MS      Minimum delay after a request (default 0)\n"
            "  -c, --command CMD   Command after saving; MJPG_FILE contains its path\n"
            "  -i, --input INDEX   Input plugin (default 0)\n"
            "Send a basename, e.g. event.jpg; success echoes the datagram.\n");
}

static int number(const char *text, int low, int high)
{
    char *end;
    errno = 0;
    long value = strtol(text, &end, 10);
    return errno || end == text || *end || value < low || value > high ? -1 : (int)value;
}

static int stopped(udp_context *context)
{
    return atomic_load(&context->stopping) || context->global->stop;
}

static void run_command(udp_context *context, const char *filename)
{
    if (!context->command)
        return;
    char full_path[PATH_MAX + 1100], variable[PATH_MAX + 1110];
    snprintf(full_path, sizeof(full_path), "%s/%s", context->folder, filename);
    snprintf(variable, sizeof(variable), "MJPG_FILE=%s", full_path);
    size_t count = 0;
    while (environ[count]) count++;
    char **environment = calloc(count + 2, sizeof(char *));
    char *script = malloc(strlen(context->command) + sizeof(" \"$MJPG_FILE\""));
    if (!environment || !script) {
        free(environment); free(script);
        return;
    }
    size_t used = 0;
    for (size_t i = 0; i < count; ++i)
        if (strncmp(environ[i], "MJPG_FILE=", 10)) environment[used++] = environ[i];
    environment[used] = variable;
    sprintf(script, "%s \"$MJPG_FILE\"", context->command);
    char *arguments[] = {"sh", "-c", script, NULL};
    posix_spawnattr_t attributes;
    posix_spawnattr_init(&attributes);
    posix_spawnattr_setflags(&attributes, POSIX_SPAWN_SETPGROUP);
    posix_spawnattr_setpgroup(&attributes, 0);
    pid_t child;
    int result = posix_spawn(&child, "/bin/sh", NULL, &attributes, arguments, environment);
    posix_spawnattr_destroy(&attributes);
    free(environment); free(script);
    if (result != 0) {
        OPRINT("could not launch snapshot command\n");
        return;
    }
    int status = 0;
    for (int i = 0; i < 50 && !stopped(context); ++i) {
        pid_t waited = waitpid(child, &status, WNOHANG);
        if (waited == child) {
            if (!WIFEXITED(status) || WEXITSTATUS(status))
                OPRINT("snapshot command failed\n");
            return;
        }
        if (waited < 0 && errno != EINTR) return;
        usleep(100000);
    }
    kill(-child, SIGKILL);
    while (waitpid(child, &status, 0) < 0 && errno == EINTR) {}
    OPRINT("snapshot command stopped or timed out\n");
}

static int write_snapshot(udp_context *context, const char *filename)
{
    input *in = &context->global->in[context->input_number];
    unsigned char *frame = NULL;
    size_t size = 0;
    struct timespec until;
    clock_gettime(CLOCK_REALTIME, &until);
    until.tv_sec += 2;
    pthread_mutex_lock(&in->db);
    int result = 0;
    do {
        result = pthread_cond_timedwait(&in->db_update, &in->db, &until);
    } while (result == 0 && !stopped(context) && (in->size <= 0 || !in->buf));
    if (!result && !stopped(context) && in->size > 0 && in->buf) {
        size = in->size;
        frame = malloc(size);
        if (frame) memcpy(frame, in->buf, size);
    }
    pthread_mutex_unlock(&in->db);
    if (!frame) return -1;
    char temporary[96];
    snprintf(temporary, sizeof(temporary), ".mjpg-%ld-%d-%u.tmp", (long)getpid(),
             context->socket_fd, context->counter++);
    int fd = openat(context->folder_fd, temporary, O_CREAT | O_EXCL | O_WRONLY | O_CLOEXEC | O_NOFOLLOW, 0600);
    if (fd < 0) { free(frame); return -1; }
    size_t offset = 0;
    while (offset < size) {
        ssize_t written = write(fd, frame + offset, size - offset);
        if (written < 0 && errno == EINTR) continue;
        if (written <= 0) break;
        offset += written;
    }
    free(frame);
    result = offset == size && fsync(fd) == 0 ? 0 : -1;
    if (close(fd) < 0) result = -1;
    if (!result) result = renameat(context->folder_fd, temporary, context->folder_fd, filename);
    if (result) unlinkat(context->folder_fd, temporary, 0);
    return result;
}

static void *worker_thread(void *arg)
{
    udp_context *context = arg;
    while (!stopped(context)) {
        struct pollfd ready = {context->socket_fd, POLLIN, 0};
        if (poll(&ready, 1, 200) <= 0) continue;
        struct sockaddr_storage peer;
        socklen_t peer_size = sizeof(peer);
        char request[1025];
        ssize_t length = recvfrom(context->socket_fd, request, sizeof(request) - 1, MSG_TRUNC,
                                  (struct sockaddr *)&peer, &peer_size);
        if (length < 0) continue;
        const char *reply = "ERROR invalid filename";
        size_t reply_size = strlen(reply);
        if (length > 0 && length < (ssize_t)sizeof(request) - 1 && !memchr(request, 0, length)) {
            request[length] = 0;
            const char *filename = request;
            /* Accept old absolute requests only when they target the configured directory. */
            size_t folder_size = strlen(context->folder);
            if (!strncmp(filename, context->folder, folder_size) && filename[folder_size] == '/')
                filename += folder_size + 1;
            int valid = *filename && !strchr(filename, '/') && strcmp(filename, ".") && strcmp(filename, "..");
            for (const unsigned char *c = (const unsigned char *)filename; *c; ++c)
                if (*c < 32 || *c == 127) valid = 0;
            if (valid) {
                if (write_snapshot(context, filename) == 0) {
                    reply = request; reply_size = length;
                } else {
                    reply = "ERROR snapshot failed"; reply_size = strlen(reply);
                }
            }
            sendto(context->socket_fd, reply, reply_size, 0, (struct sockaddr *)&peer, peer_size);
            if (reply == request) run_command(context, filename);
        } else {
            sendto(context->socket_fd, reply, reply_size, 0, (struct sockaddr *)&peer, peer_size);
        }
        for (int remaining = context->delay; remaining > 0 && !stopped(context); remaining -= 100)
            usleep((remaining < 100 ? remaining : 100) * 1000);
    }
    return NULL;
}

int output_init(output_parameter *param, int id)
{
    if (id < 0 || id >= MAX_OUTPUT_PLUGINS) return 1;
    udp_context *context = &servers[id];
    context->global = param->global;
    context->address = "127.0.0.1";
    context->port = NULL;
    context->folder_fd = context->socket_fd = -1;
    const char *folder = "/tmp";
    param->argv[0] = "UDP snapshots";
    reset_getopt();
    static const struct option options[] = {
        {"help", no_argument, NULL, 'h'}, {"port", required_argument, NULL, 'p'},
        {"listen", required_argument, NULL, 'l'}, {"folder", required_argument, NULL, 'f'},
        {"delay", required_argument, NULL, 'd'}, {"command", required_argument, NULL, 'c'},
        {"input", required_argument, NULL, 'i'}, {NULL, 0, NULL, 0}
    };
    int option;
    while ((option = getopt_long_only(param->argc, param->argv, "hp:l:f:d:c:i:", options, NULL)) != -1) {
        switch (option) {
        case 'p': context->port = optarg; break;
        case 'l': context->address = optarg; break;
        case 'f': folder = optarg; break;
        case 'd': context->delay = number(optarg, 0, 60000); break;
        case 'c': context->command = optarg; break;
        case 'i': context->input_number = number(optarg, 0, context->global->incnt - 1); break;
        default: help(); return 1;
        }
    }
    if (!context->port || number(context->port, 1, 65535) < 0 || context->delay < 0 ||
        context->input_number < 0 || context->input_number >= context->global->incnt ||
        !realpath(folder, context->folder)) {
        OPRINT("invalid UDP port, input, delay or output folder\n");
        return 1;
    }
    context->folder_fd = open(context->folder, O_RDONLY | O_DIRECTORY | O_CLOEXEC);
    if (context->folder_fd < 0) return 1;
    struct addrinfo hints = {0}, *addresses = NULL;
    hints.ai_family = AF_UNSPEC;
    hints.ai_socktype = SOCK_DGRAM;
    if (getaddrinfo(context->address, context->port, &hints, &addresses)) {
        close(context->folder_fd);
        return 1;
    }
    for (struct addrinfo *address = addresses; address; address = address->ai_next) {
        int fd = socket(address->ai_family, address->ai_socktype | SOCK_CLOEXEC, address->ai_protocol);
        if (fd < 0) continue;
        if (bind(fd, address->ai_addr, address->ai_addrlen) == 0) {
            context->socket_fd = fd;
            break;
        }
        close(fd);
    }
    freeaddrinfo(addresses);
    if (context->socket_fd < 0) {
        OPRINT("could not bind UDP listener on %s:%s\n", context->address, context->port);
        close(context->folder_fd);
        return 1;
    }
    OPRINT("UDP snapshots on %s:%s, folder %s, input %d\n", context->address,
           context->port, context->folder, context->input_number);
    return 0;
}

int output_run(int id)
{
    udp_context *context = &servers[id];
    int result = pthread_create(&context->worker, NULL, worker_thread, context);
    context->started = result == 0;
    return result;
}

int output_stop(int id)
{
    udp_context *context = &servers[id];
    atomic_store(&context->stopping, 1);
    input *in = &context->global->in[context->input_number];
    pthread_mutex_lock(&in->db);
    pthread_cond_broadcast(&in->db_update);
    pthread_mutex_unlock(&in->db);
    if (context->started) pthread_join(context->worker, NULL);
    close(context->socket_fd);
    close(context->folder_fd);
    return 0;
}
