/* Exercise note handling without an ALSA device. */
#define main relay_main
#define snd_seq_event_output_direct mock_output_direct
#define snd_seq_event_input mock_event_input
#define snd_seq_event_input_pending mock_input_pending
#define poll mock_poll
#define clock_gettime mock_clock_gettime
#define nanosleep mock_nanosleep
#include "../compat/waydaw-midi/relay.c"
#undef nanosleep
#undef clock_gettime
#undef poll
#undef snd_seq_event_input_pending
#undef snd_seq_event_input
#undef snd_seq_event_output_direct
#undef main
#include <assert.h>

static bool drop_next;
static bool drop_all;
static unsigned int delivered;
static snd_seq_event_t output[130];
static const int *input_results;
static size_t input_count;
static snd_seq_event_t input_event;
static bool kernel_ready;
static unsigned int polls;
static int poll_timeout;
static long long fixture_ms;

int mock_clock_gettime(clockid_t clock, struct timespec *now)
{
    assert(clock == CLOCK_MONOTONIC);
    now->tv_sec = fixture_ms / 1000;
    now->tv_nsec = fixture_ms % 1000 * 1000000L;
    return 0;
}

int mock_nanosleep(const struct timespec *delay, struct timespec *remaining)
{
    (void)remaining;
    fixture_ms += delay->tv_sec * 1000LL + delay->tv_nsec / 1000000;
    return 0;
}

int mock_input_pending(snd_seq_t *seq, int fetch_sequencer)
{
    (void)seq;
    assert(!fetch_sequencer);
    return kernel_ready ? 0 : (int)input_count;
}

int mock_poll(struct pollfd *fds, nfds_t count, int timeout)
{
    assert(count == 1 && timeout >= 0);
    ++polls;
    poll_timeout = timeout;
    fds[0].revents = kernel_ready ? POLLIN : 0;
    kernel_ready = false;
    return fds[0].revents != 0;
}

int mock_event_input(snd_seq_t *seq, snd_seq_event_t **event)
{
    (void)seq;
    static snd_seq_event_t received;
    if (!input_count)
        return -EAGAIN;
    --input_count;
    received = input_event;
    *event = &received;
    return *input_results++;
}

int mock_output_direct(snd_seq_t *seq, snd_seq_event_t *event)
{
    (void)seq;
    if (drop_next || drop_all) {
        drop_next = false;
        return -EAGAIN;
    }
    assert(delivered < sizeof(output) / sizeof(*output));
    output[delivered++] = *event;
    return 1;
}

static void send_note(struct controller *controller, snd_seq_event_type_t type, int velocity)
{
    snd_seq_event_t event;
    snd_seq_ev_clear(&event);
    snd_seq_ev_set_noteon(&event, 1, 61, velocity);
    event.type = type;
    relay_event(NULL, controller, &event);
}

static void expect_note(unsigned int index, snd_seq_event_type_t type, int velocity)
{
    assert(index < delivered);
    assert(output[index].type == type && output[index].data.note.velocity == velocity);
    assert(output[index].data.note.channel == 1 && output[index].data.note.note == 61);
}

static void test_input_overflow(void)
{
    struct controller controllers[] = {
        { .name = "First fixture", .output = 1, .connected = true, .source = { 30, 0 } },
        { .name = "Second fixture", .output = 2, .connected = true, .source = { 31, 0 } },
    };
    delivered = 0;
    send_note(&controllers[0], SND_SEQ_EVENT_NOTEON, 64);
    send_note(&controllers[1], SND_SEQ_EVENT_NOTEON, 65);
    drop_next = true;
    send_note(&controllers[0], SND_SEQ_EVENT_NOTEOFF, 23);

    // The first release is still blocked during overflow recovery. It must
    // reach the original output before the fresh press of the same key.
    drop_next = true;
    const int after_overflow[] = { -ENOSPC, 1 };
    input_results = after_overflow;
    input_count = 2;
    snd_seq_ev_clear(&input_event);
    snd_seq_ev_set_noteon(&input_event, 1, 61, 66);
    input_event.source = controllers[0].source;
    input_event.dest.port = 3;
    assert(drain_input(NULL, 3, controllers, 2) == 0);
    assert(delivered == 5);
    expect_note(2, SND_SEQ_EVENT_NOTEOFF, 0);
    assert(output[2].source.port == 2);
    expect_note(3, SND_SEQ_EVENT_NOTEOFF, 23);
    expect_note(4, SND_SEQ_EVENT_NOTEON, 66);
    assert(output[3].source.port == 1 && output[4].source.port == 1);
    assert(controllers[0].connected && controllers[1].connected);

    const int fatal_error[] = { -EIO };
    input_results = fatal_error;
    input_count = 1;
    assert(drain_input(NULL, 3, controllers, 2) == -EIO);
    assert(delivered == 5);
}

static void test_buffered_input_after_full_batch(void)
{
    struct controller controller = {
        .name = "Burst fixture", .output = 1, .connected = true, .source = { 30, 0 },
    };
    struct pollfd input = { .events = POLLIN };
    int burst[129];
    for (size_t i = 0; i < sizeof(burst) / sizeof(*burst); ++i)
        burst[i] = 1;
    delivered = 0;
    send_note(&controller, SND_SEQ_EVENT_NOTEON, 64);
    input_results = burst;
    input_count = sizeof(burst) / sizeof(*burst);
    kernel_ready = true;
    snd_seq_ev_clear(&input_event);
    snd_seq_ev_set_controller(&input_event, 1, 12, 1);
    input_event.source = controller.source;
    input_event.dest.port = 3;
    assert(wait_for_input(NULL, &input, milliseconds() + 300) > 0);
    assert(drain_input(NULL, 3, &controller, 1) == 0);
    // Return to the caller after a full batch so it can service controller scans.
    assert(polls == 1 && delivered == 129 && input_count == 1);
    assert(controller.notes[1][61].held);

    // The last event is now buffered in ALSA, with no input on the kernel fd.
    snd_seq_ev_set_noteoff(&input_event, 1, 61, 0);
    assert(wait_for_input(NULL, &input, milliseconds() + 300) > 0);
    assert(drain_input(NULL, 3, &controller, 1) == 0);
    assert(polls == 1 && delivered == 130 && !controller.notes[1][61].held);
    expect_note(129, SND_SEQ_EVENT_NOTEOFF, 0);
    assert(wait_for_input(NULL, &input, milliseconds() - 1) == 0);
    assert(polls == 2 && poll_timeout == 0);
}

static void test_shutdown_releases(void)
{
    struct controller controllers[] = {
        { .name = "First fixture", .output = 1, .connected = true },
        { .name = "Second fixture", .output = 2, .connected = true },
    };
    delivered = 0;
    send_note(&controllers[0], SND_SEQ_EVENT_NOTEON, 64);
    send_note(&controllers[1], SND_SEQ_EVENT_NOTEON, 65);
    request_stop(SIGTERM);
    const int queued_input[] = { 1 };
    input_results = queued_input;
    input_count = 1;
    assert(drain_input(NULL, 3, controllers, 2) == 0 && input_count == 1);
    input_count = 0;

    drop_next = true;
    release_on_shutdown(NULL, controllers, 2);
    assert(delivered == 4);
    expect_note(2, SND_SEQ_EVENT_NOTEOFF, 0);
    expect_note(3, SND_SEQ_EVENT_NOTEOFF, 0);
    assert(output[2].source.port == 2 && output[3].source.port == 1);
    assert(!controllers[0].notes[1][61].held && !controllers[1].notes[1][61].held);
    stop_signal = 0;

    delivered = 0;
    send_note(&controllers[0], SND_SEQ_EVENT_NOTEON, 64);
    drop_all = true;
    long long started = milliseconds();
    release_on_shutdown(NULL, controllers, 2);
    drop_all = false;
    assert(delivered == 1 && milliseconds() - started == 500);
    assert(controllers[0].notes[1][61].release_type == SND_SEQ_EVENT_NOTEOFF);
}

int main(void)
{
    struct controller controller = { .name = "Fixture", .connected = true };

    // A failed physical release can recover on a later scan while connected.
    send_note(&controller, SND_SEQ_EVENT_NOTEON, 64);
    drop_next = true;
    send_note(&controller, SND_SEQ_EVENT_NOTEOFF, 23);
    release_notes(NULL, &controller, false);
    expect_note(1, SND_SEQ_EVENT_NOTEOFF, 23);
    release_notes(NULL, &controller, false);
    assert(delivered == 2);

    // A release generated on unplug survives another failure and a reconnect.
    delivered = 0;
    send_note(&controller, SND_SEQ_EVENT_NOTEON, 64);
    drop_next = true;
    release_notes(NULL, &controller, true);
    assert(delivered == 1);
    release_notes(NULL, &controller, false);
    expect_note(1, SND_SEQ_EVENT_NOTEOFF, 0);
    release_notes(NULL, &controller, false);
    assert(delivered == 2);

    // A repeat press must follow the earlier release and preserve its event type.
    delivered = 0;
    send_note(&controller, SND_SEQ_EVENT_NOTEON, 64);
    drop_next = true;
    send_note(&controller, SND_SEQ_EVENT_NOTEON, 0);
    drop_next = true;
    send_note(&controller, SND_SEQ_EVENT_NOTEON, 65);
    assert(delivered == 1);
    send_note(&controller, SND_SEQ_EVENT_NOTEON, 66);
    expect_note(1, SND_SEQ_EVENT_NOTEON, 0);
    expect_note(2, SND_SEQ_EVENT_NOTEON, 66);
    release_notes(NULL, &controller, false);
    assert(delivered == 3);
    send_note(&controller, SND_SEQ_EVENT_NOTEOFF, 0);

    // An error can mean partial delivery. A later disconnect must release
    // the note, even if the first release also fails.
    delivered = 0;
    drop_next = true;
    send_note(&controller, SND_SEQ_EVENT_NOTEON, 64);
    assert(controller.notes[1][61].held);
    release_notes(NULL, &controller, false);
    assert(delivered == 0);
    drop_next = true;
    release_notes(NULL, &controller, true);
    assert(delivered == 0);
    release_notes(NULL, &controller, false);
    expect_note(0, SND_SEQ_EVENT_NOTEOFF, 0);
    release_notes(NULL, &controller, false);
    assert(delivered == 1 && !controller.notes[1][61].held);
    test_input_overflow();
    test_buffered_input_after_full_batch();
    test_shutdown_releases();
    puts("MIDI relay note delivery, retry, overflow, buffered input, and shutdown checks passed.");
    return 0;
}
