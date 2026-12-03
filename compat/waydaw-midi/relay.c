/* Keep the Wine-facing ALSA sender addresses fixed for one WayDAW session. */
#include <alsa/asoundlib.h>
#include <errno.h>
#include <poll.h>
#include <signal.h>
#include <stdbool.h>
#include <stdio.h>
#include <string.h>
#include <time.h>

struct note_state {
    bool held;
    snd_seq_event_type_t release_type;
    unsigned char release_velocity;
};

struct controller {
    const char *name;
    const char *product;
    int output;
    bool connected;
    snd_seq_addr_t source;
    struct note_state notes[16][128];
};

static volatile sig_atomic_t stop_signal;

static void request_stop(int signal_number)
{
    stop_signal = signal_number;
}

static bool usb_property(int card, const char *property, const char *expected)
{
    char path[128], value[8];
    snprintf(path, sizeof(path), "/sys/class/sound/card%d/device/../%s", card, property);
    FILE *file = fopen(path, "r");
    if (file == NULL)
        return false;
    bool matches = fscanf(file, "%7s", value) == 1 && strcmp(value, expected) == 0;
    fclose(file);
    return matches;
}

static bool same_port(snd_seq_addr_t a, snd_seq_addr_t b)
{
    return a.client == b.client && a.port == b.port;
}

static int forward(snd_seq_t *seq, const struct controller *controller, snd_seq_event_t *event)
{
    snd_seq_ev_set_source(event, controller->output);
    snd_seq_ev_set_subs(event);
    snd_seq_ev_set_direct(event);
    return snd_seq_event_output_direct(seq, event);
}

static void retry_release(snd_seq_t *seq, struct controller *controller, int channel, int key)
{
    struct note_state *note = &controller->notes[channel][key];
    snd_seq_event_t event;
    snd_seq_ev_clear(&event);
    if (note->release_type == SND_SEQ_EVENT_NOTEON)
        snd_seq_ev_set_noteon(&event, channel, key, 0);
    else
        snd_seq_ev_set_noteoff(&event, channel, key, note->release_velocity);
    if (forward(seq, controller, &event) >= 0)
        *note = (struct note_state){0};
}

static void relay_event(snd_seq_t *seq, struct controller *controller, snd_seq_event_t *event)
{
    struct note_state *state = NULL;
    const snd_seq_ev_note_t *note = &event->data.note;
    bool note_on = event->type == SND_SEQ_EVENT_NOTEON && note->velocity > 0;
    if ((event->type == SND_SEQ_EVENT_NOTEON || event->type == SND_SEQ_EVENT_NOTEOFF) &&
        note->channel < 16 && note->note < 128)
        state = &controller->notes[note->channel][note->note];
    if (state && note_on && state->release_type) {
        // Deliver the earlier release before another press of the same key.
        retry_release(seq, controller, note->channel, note->note);
        if (state->release_type)
            return;
    }
    int result = forward(seq, controller, event);
    if (result < 0)
        fprintf(stderr, "%s: MIDI send failed: %s\n", controller->name, snd_strerror(result));
    if (!state)
        return;
    // ALSA may report an error after delivering a press to some subscribers.
    if (note_on || result >= 0) {
        *state = (struct note_state){ .held = note_on };
    } else if (state->held) {
        state->release_type = event->type;
        state->release_velocity = note->velocity;
    }
}

static bool release_notes(snd_seq_t *seq, struct controller *controller, bool release_held)
{
    bool pending = false;
    for (int channel = 0; channel < 16; ++channel) {
        for (int key = 0; key < 128; ++key) {
            struct note_state *note = &controller->notes[channel][key];
            if (release_held && note->held && !note->release_type)
                note->release_type = SND_SEQ_EVENT_NOTEOFF;
            if (note->release_type) {
                retry_release(seq, controller, channel, key);
                pending |= note->release_type != 0;
            }
        }
    }
    return pending;
}

static bool subscribed(snd_seq_t *seq, int input, snd_seq_addr_t source)
{
    snd_seq_port_subscribe_t *subscription;
    snd_seq_port_subscribe_alloca(&subscription);
    snd_seq_addr_t destination = { .client = snd_seq_client_id(seq), .port = input };
    snd_seq_port_subscribe_set_sender(subscription, &source);
    snd_seq_port_subscribe_set_dest(subscription, &destination);
    return snd_seq_get_port_subscription(seq, subscription) >= 0;
}

static void follow(snd_seq_t *seq, int input, struct controller *controller)
{
    snd_seq_client_info_t *client;
    snd_seq_port_info_t *port;
    snd_seq_client_info_alloca(&client);
    snd_seq_port_info_alloca(&port);
    snd_seq_client_info_set_client(client, -1);
    snd_seq_addr_t candidate = { 0 };
    int matches = 0;
    while (snd_seq_query_next_client(seq, client) >= 0) {
        if (snd_seq_client_info_get_type(client) != SND_SEQ_KERNEL_CLIENT)
            continue;
        int card = snd_seq_client_info_get_card(client);
        if (card < 0 || !usb_property(card, "idVendor", "1235") ||
            !usb_property(card, "idProduct", controller->product))
            continue;
        int address = snd_seq_client_info_get_client(client);
        unsigned int capabilities = SND_SEQ_PORT_CAP_READ | SND_SEQ_PORT_CAP_SUBS_READ;
        if (snd_seq_get_any_port_info(seq, address, 0, port) < 0 ||
            (snd_seq_port_info_get_capability(port) & capabilities) != capabilities ||
            strncmp(snd_seq_port_info_get_name(port), controller->name, strlen(controller->name)) != 0)
            continue;
        candidate.client = address;
        ++matches;
    }

    if (controller->connected &&
        (matches != 1 || !same_port(controller->source, candidate) || !subscribed(seq, input, candidate))) {
        snd_seq_disconnect_from(seq, input, controller->source.client, controller->source.port);
        controller->connected = false;
        printf("%s: disconnected\n", controller->name);
    }
    release_notes(seq, controller, !controller->connected);
    if (!controller->connected && matches == 1 &&
        snd_seq_connect_from(seq, input, candidate.client, candidate.port) >= 0) {
        controller->source = candidate;
        controller->connected = true;
        printf("%s: connected from %u:%u\n", controller->name, candidate.client, candidate.port);
    }
}

static int drain_input(snd_seq_t *seq, int input, struct controller *controllers, size_t count)
{
    for (int read = 0; read < 128 && !stop_signal; ++read) {
        snd_seq_event_t *event;
        int result = snd_seq_event_input(seq, &event);
        if (result == -EINTR)
            continue;
        if (result == -EAGAIN)
            break;
        if (result == -ENOSPC) {
            // The shared queue may have dropped a release from either controller.
            fputs("ALSA sequencer input overflow. Releasing held controller notes.\n", stderr);
            for (size_t i = 0; i < count; ++i)
                release_notes(seq, &controllers[i], true);
            continue;
        }
        if (result < 0)
            return result;
        if (event->dest.port != input)
            continue;
        for (size_t i = 0; i < count; ++i) {
            struct controller *item = &controllers[i];
            if (!item->connected || !same_port(item->source, event->source))
                continue;
            relay_event(seq, item, event);
            break;
        }
    }
    return 0;
}

static long long milliseconds(void)
{
    struct timespec now;
    clock_gettime(CLOCK_MONOTONIC, &now);
    return 1000LL * now.tv_sec + now.tv_nsec / 1000000;
}

static void release_on_shutdown(snd_seq_t *seq, struct controller *controllers, size_t count)
{
    // Leave headroom for the supervisor's two-second graceful stop.
    long long deadline = milliseconds() + 500;
    do {
        bool pending = false;
        for (size_t i = 0; i < count; ++i)
            pending |= release_notes(seq, &controllers[i], true);
        if (!pending)
            return;
        long long remaining = deadline - milliseconds();
        if (remaining <= 0)
            break;
        const struct timespec delay = { .tv_nsec = (remaining < 20 ? remaining : 20) * 1000000L };
        nanosleep(&delay, NULL);
    } while (milliseconds() < deadline);
    fputs("MIDI note releases still pending at relay shutdown.\n", stderr);
}

static int wait_for_input(snd_seq_t *seq, struct pollfd *input, long long scan_due)
{
    // ALSA may already have fetched events from the sequencer file descriptor.
    int result = snd_seq_event_input_pending(seq, 0);
    if (result != 0)
        return result;
    long long remaining = scan_due - milliseconds();
    result = poll(input, 1, remaining > 0 ? (int)remaining : 0);
    if (result < 0)
        return errno == EINTR ? 0 : -errno;
    if (input->revents & (POLLHUP | POLLNVAL))
        return -EIO;
    return result;
}

int main(void)
{
    setvbuf(stdout, NULL, _IOLBF, 0);
    struct sigaction signals = { .sa_handler = request_stop };
    sigemptyset(&signals.sa_mask);
    if (sigaction(SIGTERM, &signals, NULL) < 0 || sigaction(SIGINT, &signals, NULL) < 0 ||
        sigaction(SIGHUP, &signals, NULL) < 0) {
        perror("Could not register MIDI relay stop handlers");
        return 1;
    }
    snd_seq_t *seq;
    int result = snd_seq_open(&seq, "default", SND_SEQ_OPEN_DUPLEX, SND_SEQ_NONBLOCK);
    if (result < 0) {
        fprintf(stderr, "Could not open the ALSA sequencer: %s\n", snd_strerror(result));
        return 1;
    }
    struct controller controllers[] = {
        { .name = "Launchpad S", .product = "0020" },
        { .name = "Launch Control XL", .product = "0061" },
    };
    size_t count = sizeof(controllers) / sizeof(*controllers);
    int status = 1;
    if (snd_seq_set_client_name(seq, "WayDAW Controllers") < 0)
        goto done;
    for (size_t i = 0; i < count; ++i) {
        char name[40];
        snprintf(name, sizeof(name), "WayDAW %s", controllers[i].name);
        controllers[i].output = snd_seq_create_simple_port(seq, name,
            SND_SEQ_PORT_CAP_READ | SND_SEQ_PORT_CAP_SUBS_READ,
            SND_SEQ_PORT_TYPE_MIDI_GENERIC | SND_SEQ_PORT_TYPE_APPLICATION);
        if (controllers[i].output < 0)
            goto done;
    }
    int input = snd_seq_create_simple_port(seq, "Controller input",
        SND_SEQ_PORT_CAP_WRITE | SND_SEQ_PORT_CAP_NO_EXPORT, SND_SEQ_PORT_TYPE_APPLICATION);
    struct pollfd poll_input = { 0 };
    if (input < 0 || snd_seq_poll_descriptors(seq, &poll_input, 1, POLLIN) != 1)
        goto done;
    int client = snd_seq_client_id(seq);
    if (client < 0)
        goto done;
    printf("controller_relay=ready launchpad=%d:%d xl=%d:%d\n",
           client, controllers[0].output, client, controllers[1].output);

    long long next_scan = 0;
    while (!stop_signal) {
        long long now = milliseconds();
        if (now >= next_scan) {
            for (size_t i = 0; i < count; ++i)
                follow(seq, input, &controllers[i]);
            next_scan = now + 300;
        }
        result = wait_for_input(seq, &poll_input, next_scan);
        if (result < 0)
            break;
        if (result > 0 && drain_input(seq, input, controllers, count) < 0)
            break;
    }
    release_on_shutdown(seq, controllers, count);
    if (stop_signal)
        status = 128 + stop_signal;

done:
    snd_seq_close(seq);
    if (status == 1)
        fputs("The WayDAW MIDI relay could not keep its ALSA ports open.\n", stderr);
    return status;
}
